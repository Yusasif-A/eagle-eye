"""
Eagle Eye: citizens check INEC's IReV uploads against the result sheets pasted
at their polling units.

A voter snaps Form EC8A at their polling unit and sends it on WhatsApp (or
uploads it on the dashboard). The vision model reads the party votes and the
polling-unit codes, forensics checks whether the photo is real, and the numbers
are compared with INEC's IReV upload for the same unit. Every comparison is
public on the dashboard (dashboard.py), where anyone can comment or dispute an
upload with a better copy.

Runs without WhatsApp credentials too (dashboard-only), which is handy for a demo.
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import List, Optional

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s:%(name)s:%(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger(__name__)
load_dotenv()

import dashboard
import pipeline
import results
import store
import units
from anonymiser import reporter_pseudonym
from config import DASHBOARD_ALLOWED_ORIGINS, PUBLIC_BASE_URL
from hmac_validator import validate_whatsapp_hmac
from messages import MESSAGES, t

WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_VERIFY_TOKEN = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
GRAPH_API = f"https://graph.facebook.com/{os.environ.get('WHATSAPP_GRAPH_VERSION', 'v20.0')}"
WHATSAPP_ON = all([WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_VERIFY_TOKEN])


# ── WhatsApp transport ───────────────────────────────────────────────────────

def _headers() -> dict:
    return {"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"}


async def _post(payload: dict, to_number: str, what: str) -> bool:
    if not WHATSAPP_ON:
        logger.info(f"(WhatsApp off) {what} to {to_number}: {str(payload)[:200]}")
        return False
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post(f"{GRAPH_API}/{WHATSAPP_PHONE_NUMBER_ID}/messages", headers=_headers(),
                                  json={"messaging_product": "whatsapp", "to": to_number, **payload})
        if r.status_code != 200:
            logger.error(f"❌ {what} to {to_number} failed: {r.status_code} {r.text}")
            return False
        return True
    except Exception as e:
        logger.error(f"❌ {what} to {to_number} errored: {e}")
        return False


async def download_media(media_id: str) -> bytes:
    async with httpx.AsyncClient(timeout=30.0) as client:
        meta = await client.get(f"{GRAPH_API}/{media_id}", headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        meta.raise_for_status()
        url = meta.json().get("url")
        if not url:
            raise HTTPException(status_code=404, detail="Media URL not found")
        media = await client.get(url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        media.raise_for_status()
        return media.content


async def send_message(to_number: str, text: str) -> bool:
    return await _post({"type": "text", "text": {"body": text[:4096], "preview_url": True}}, to_number, "Text")


async def send_buttons(to_number: str, body: str, buttons: List[dict]) -> bool:
    if len(body) > 1024:
        await send_message(to_number, body)
        body = "What next?"
    return await _post({"type": "interactive", "interactive": {
        "type": "button", "body": {"text": body},
        "action": {"buttons": [{"type": "reply", "reply": {"id": b["id"][:256], "title": b["title"][:20]}}
                               for b in buttons[:3]]},
    }}, to_number, "Buttons")


async def send_location_request(to_number: str, body: str) -> bool:
    return await _post({"type": "interactive", "interactive": {
        "type": "location_request_message", "body": {"text": body[:1024]},
        "action": {"name": "send_location"},
    }}, to_number, "Location request")


async def send_list(to_number: str, body: str, button: str, rows: List[dict]) -> bool:
    return await _post({"type": "interactive", "interactive": {
        "type": "list", "body": {"text": body[:1024]},
        "action": {"button": button[:20], "sections": [{"title": "Polling units", "rows": [
            {"id": r["id"][:200], "title": r["title"][:24],
             **({"description": r["description"][:72]} if r.get("description") else {})}
            for r in rows[:10]]}]},
    }}, to_number, "List")


async def mark_read_and_typing(message_id: str) -> None:
    if message_id:
        if WHATSAPP_ON:
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    await client.post(f"{GRAPH_API}/{WHATSAPP_PHONE_NUMBER_ID}/messages", headers=_headers(),
                                      json={"messaging_product": "whatsapp", "status": "read",
                                            "message_id": message_id, "typing_indicator": {"type": "text"}})
            except Exception:
                pass


# ── Helpers ──────────────────────────────────────────────────────────────────

GREETINGS = {"hi", "hello", "hey", "menu", "start", "help", "good morning", "good afternoon",
             "good evening", "bawo", "bawo ni", "e kaaro", "e kaasan", "e kaale"}
CANCEL_WORDS = {"cancel", "stop"}
SKIP_WORDS = {"skip", "no", "not there", "later"}


def dashboard_link() -> str:
    return PUBLIC_BASE_URL or "(dashboard link not configured)"


def unit_link(code: str) -> str:
    return f"{PUBLIC_BASE_URL}/pu/{code}" if PUBLIC_BASE_URL else ""


def menu_buttons() -> List[dict]:
    return [{"id": "menu_upload", "title": t("btn_upload")},
            {"id": "menu_check", "title": t("btn_check")},
            {"id": "menu_dash", "title": t("btn_dashboard")}]


async def send_menu(to: str, body: str = "") -> None:
    await send_buttons(to, body or t("menu", election=units.election()["name"], dashboard=dashboard_link()), menu_buttons())


def votes_lines(votes: dict, limit: int = 12) -> str:
    if not votes:
        return "—"
    ordered = [(p, v) for p, v in sorted(votes.items(), key=lambda kv: -kv[1]) if v][:limit]
    zero = len(votes) - len(ordered)
    lines = "\n".join(f"• {p}: *{v:,}*" for p, v in ordered)
    return lines + (f"\n• {zero} other part{'y' if zero == 1 else 'ies'}: 0" if zero else "")


def trust_line(trust: dict) -> str:
    verdict = trust.get("verdict", "needs_review")
    reasons = "\n".join(f"  – {r}" for r in (trust.get("reasons") or [])[:3])
    return t(f"trust_{verdict}", score=trust.get("score", 0), reasons=reasons)


def comparison_text(detail: dict, sub: dict) -> str:
    parts = []
    state = detail.get("state") or {}
    if state.get("status") != "contested" and sub.get("disputes") and (detail.get("consensus") or {}).get("ref") != sub.get("ref"):
        parts.append(t("cmp_outweighed"))
    irev = detail.get("irev")
    if not irev or not irev.get("votes"):
        parts.append(t("cmp_no_irev"))
    else:
        cmp = results.compare(irev.get("votes") or {}, sub.get("votes") or {})
        if cmp["mismatch"]:
            rows = "\n".join(f"• {r['party']}: IReV {r['irev'] if r['irev'] is not None else '—'} · "
                             f"sheet {r['citizen'] if r['citizen'] is not None else '—'} "
                             f"({'+' if r['diff'] > 0 else ''}{r['diff']})"
                             for r in cmp["rows"] if r["mismatch"])
            parts.append(t("cmp_mismatch", rows=rows))
        else:
            parts.append(t("cmp_match"))
    return "\n\n".join(parts)


# ── Sheet flow ───────────────────────────────────────────────────────────────

async def ask_location(to: str, user_id: str, ref: str, pu_code: str) -> None:
    """Unit confirmed: offer to mark the upload On site before publishing it."""
    results.patch_submission(ref, {"suggested_pu": pu_code})
    store.set_fields(user_id, {"stage": "ask_location", "pending_ref": ref})
    await send_buttons(to, t("ask_location"), [
        {"id": f"loc_share:{ref}", "title": t("btn_at_unit")},
        {"id": f"loc_skip:{ref}", "title": t("btn_skip")},
    ])


def _own_pending(ref: str, user_id: str) -> Optional[dict]:
    sub = results.get_submission(ref)
    if sub and sub.get("status") == results.PENDING_UNIT and sub.get("reporter_ref") == reporter_pseudonym(user_id):
        return sub
    return None


def site_line(sub: dict) -> str:
    loc = sub.get("location") or {}
    if not loc:
        return ""
    if loc.get("on_site"):
        return t("site_on")
    return t("site_off", km=loc["km"]) if loc.get("km") is not None else t("site_unknown")


def unit_now_text(before: dict, after: dict) -> str:
    """Where the unit stands after this upload, and whether this voter was first."""
    b, a = before.get("state") or {}, after.get("state") or {}
    counted = sum(1 for s in after.get("submissions") or [] if results.counts(s))
    lines = [t("first_photo") if counted <= 1 else t("more_photos", n=counted)]
    status = a.get("status")
    if status:
        was = (t("unit_was", label=b.get("status_label"))
               if b.get("status_label") and b.get("status") != status else "")
        why = t(f"why_{status}") if f"why_{status}" in MESSAGES else ""
        lines.append(t("unit_now", label=a.get("status_label") or status, was=was, why=why).rstrip())
    return "\n\n".join(lines)


async def publish_and_reply(to: str, user_id: str, ref: str, pu_code: str) -> None:
    before = results.unit_detail(pu_code) or {}
    sub = results.set_unit(ref, pu_code)
    store.set_fields(user_id, {"stage": None, "last_ref": ref})
    if not sub:
        await send_message(to, t("error"))
        return
    detail = results.unit_detail(pu_code) or {}
    await send_buttons(to, t(
        "published", ref=ref, unit=units.label(units.get(pu_code)),
        votes=votes_lines(sub.get("votes") or {}),
        total=f"{sub['total_valid']:,}" if sub.get("total_valid") is not None else "—",
        trust="\n".join(x for x in (trust_line(sub.get("trust") or {}), site_line(sub)) if x),
        comparison=comparison_text(detail, sub),
        unit_now=unit_now_text(before, detail),
        link=(unit_link(pu_code) + f"?photo={ref}") if unit_link(pu_code) else dashboard_link(),
    ), menu_buttons())


async def handle_image(message: dict, to: str, user_id: str) -> None:
    caption = (message.get("image") or {}).get("caption", "") or ""
    image = None
    for attempt in range(3):
        try:
            image = await download_media(message["image"]["id"])
            break
        except Exception as e:
            logger.warning(f"Image download attempt {attempt + 1} failed: {e}")
            await asyncio.sleep(1.5 * (attempt + 1))
    if not image:
        await send_message(to, t("photo_failed"))
        return

    await send_message(to, t("reading"))
    done = await pipeline.process(image, caption)
    reading = done.reading
    if not reading.get("ok"):
        await send_message(to, t("unreadable"))
        return
    if not reading.get("is_result_sheet"):
        await send_message(to, t("not_sheet"))
        return
    code = reading.get("pu_code")
    state_code = units.election().get("state_code")
    if code and state_code and units.split_code(code)["state_code"] != f"{int(state_code):02d}":
        await send_message(to, t("other_state", state=reading.get("state") or code[:2], election=units.election()["name"]))
        return

    file_id = results.store_image(done.clean_bytes, "citizen") if done.clean_bytes else None
    reporter = reporter_pseudonym(user_id)
    caption_code = units.find_code(caption)
    sub = results.create_submission(file_id=file_id, reading=reading, arithmetic=done.arithmetic,
                                    evidence=done.evidence, trust=done.trust, source="whatsapp",
                                    reporter_ref=reporter, user_id=user_id, note=caption)

    unit = (units.get(caption_code) if caption_code else None) or done.unit
    if unit:
        results.patch_submission(sub["ref"], {"suggested_pu": unit["pu_code"]})
        store.set_fields(user_id, {"stage": "confirm_unit", "pending_ref": sub["ref"]})
        await send_buttons(to, t("confirm_unit", state=units.election().get("state") or reading.get("state") or "—",
                                 lga=unit.get("lga") or "—", ward=unit.get("ward") or "—",
                                 name=unit.get("name") or f"PU {unit['pu_code'][-3:]}", code=unit["pu_code"]), [
            {"id": f"pu_yes:{sub['ref']}:{unit['pu_code']}", "title": t("btn_yes_unit")},
            {"id": f"pu_no:{sub['ref']}", "title": t("btn_no_unit")},
        ])
        return
    store.set_fields(user_id, {"stage": "awaiting_unit", "pending_ref": sub["ref"]})
    await send_message(to, t("ask_unit"))


async def offer_units(to: str, found: List[dict], ref: Optional[str]) -> None:
    rows = [{
        "id": f"pu_yes:{ref}:{u['pu_code']}" if ref else f"pu_view:{u['pu_code']}",
        "title": (u.get("name") or u["pu_code"])[:24],
        "description": f"{u['pu_code']} · {u.get('ward')} · {u.get('lga')}"
                       + (f" · {u['distance_km']} km" if u.get("distance_km") is not None else ""),
    } for u in found]
    await send_list(to, t("pick_unit"), "Choose unit", rows)


async def handle_location(message: dict, to: str, user_id: str, settings: dict) -> None:
    loc = message.get("location") or {}
    lat, lon = loc.get("latitude"), loc.get("longitude")
    if lat is None or lon is None:
        return
    if settings.get("stage") == "ask_location":
        sub = _own_pending(settings.get("pending_ref") or "", user_id)
        unit = units.get(sub.get("suggested_pu") or "") if sub else None
        if unit:
            # Only the result of the check is kept, never the coordinates.
            results.patch_submission(sub["ref"], {"location": units.site_check(unit, float(lat), float(lon))})
            await publish_and_reply(to, user_id, sub["ref"], unit["pu_code"])
            return
    found = units.nearest(float(lat), float(lon), limit=8)
    if not found:
        await send_message(to, t("no_units_near"))
        return
    pending = results.pending_for(reporter_pseudonym(user_id))
    await offer_units(to, found, pending["ref"] if pending else None)


async def send_unit_status(to: str, code: str) -> None:
    detail = results.unit_detail(code)
    if not detail:
        await send_message(to, t("unit_not_found", code=code, election=units.election()["name"]))
        return
    state = detail["state"]
    await send_buttons(to, t(
        "unit_status", unit=units.label(detail["unit"]), code=code, status=state["status_label"],
        irev=votes_lines(state["irev_votes"]) if state["irev_votes"] else "Not uploaded yet",
        citizen=votes_lines(state["citizen_votes"]) if state["citizen_votes"] else "No citizen copy yet",
        uploads=state["uploads"], link=unit_link(code),
    ), menu_buttons())


async def handle_text(raw: str, to: str, user_id: str, settings: dict) -> None:
    key = raw.lower().strip(" .!?")
    stage = settings.get("stage")
    pending = results.pending_for(reporter_pseudonym(user_id))

    if key in CANCEL_WORDS:
        if pending:
            results.discard_pending(pending["ref"])
        store.set_stage(user_id, None)
        await send_menu(to, t("cancelled"))
        return
    if key in GREETINGS and not pending:
        await send_menu(to)
        return

    ref = results.find_ref(raw)
    if ref:
        sub = results.get_submission(ref)
        if not sub:
            await send_message(to, t("not_found", ref=ref))
            return
        trust = sub.get("trust") or {}
        await send_message(to, t("sub_status", ref=ref, unit=units.label(units.get(sub.get("pu_code") or "")),
                                 status=sub["status"].replace("_", " "), verdict=trust.get("verdict", "—"),
                                 score=trust.get("score", 0), link=unit_link(sub.get("pu_code") or "")))
        return

    if pending and stage == "ask_location" and pending.get("suggested_pu"):
        if key in SKIP_WORDS:
            await publish_and_reply(to, user_id, pending["ref"], pending["suggested_pu"])
        else:
            await ask_location(to, user_id, pending["ref"], pending["suggested_pu"])
        return

    code = units.find_code(raw)
    if pending and (stage in ("awaiting_unit", "confirm_unit") or code):
        if code:
            if units.get(code):
                await ask_location(to, user_id, pending["ref"], code)
            else:
                await send_message(to, t("unit_not_found", code=code, election=units.election()["name"]))
            return
        found = units.search(raw)
        if found:
            await offer_units(to, found, pending["ref"])
        else:
            await send_message(to, t("no_unit_found", text=raw[:60]))
        return

    if code:
        await send_unit_status(to, code)
        return
    found = units.search(raw)
    if found:
        await offer_units(to, found, None)
        return
    await send_menu(to)


async def handle_interactive(message: dict, to: str, user_id: str, settings: dict) -> bool:
    inter = message.get("interactive") or {}
    choice = (inter.get("button_reply") or inter.get("list_reply") or {}).get("id", "")
    if not choice:
        return False

    if choice == "agree_terms":
        store.set_terms_accepted(user_id)
        pending = settings.get("pending_message")
        store.set_fields(user_id, {"pending_message": None})
        if pending and pending.get("type") in ("image", "location"):
            await process_message(pending, to)
        else:
            await send_menu(to)
        return True
    if not settings.get("terms_accepted"):
        return False

    if choice == "menu_upload":
        await send_message(to, "📸 Send a clear photo of the whole EC8A result sheet pasted at your polling unit.")
    elif choice == "menu_check":
        await send_message(to, "🔎 Type a polling-unit code (e.g. 29-30-05-004) or its name, or share your location.")
    elif choice == "menu_dash":
        await send_message(to, f"📊 Live results and comparisons: {dashboard_link()}")
    elif choice.startswith("pu_yes:"):
        _, ref, code = choice.split(":", 2)
        if _own_pending(ref, user_id):
            await ask_location(to, user_id, ref, code)
        else:
            await send_unit_status(to, code)
    elif choice.startswith("loc_share:"):
        if _own_pending(choice.split(":", 1)[1], user_id):
            await send_location_request(to, t("send_location"))
    elif choice.startswith("loc_skip:"):
        sub = _own_pending(choice.split(":", 1)[1], user_id)
        if sub and sub.get("suggested_pu"):
            await publish_and_reply(to, user_id, sub["ref"], sub["suggested_pu"])
    elif choice.startswith("pu_no:"):
        store.set_fields(user_id, {"stage": "awaiting_unit"})
        await send_message(to, t("ask_unit"))
    elif choice.startswith("pu_view:"):
        await send_unit_status(to, choice.split(":", 1)[1])
    else:
        return False
    return True


async def process_message(message: dict, from_number: str) -> None:
    user_id = from_number.replace("+", "")
    kind = message.get("type", "unknown")
    settings = store.get_user_settings(user_id) or {}
    try:
        if kind == "interactive" and await handle_interactive(message, from_number, user_id, settings):
            return
        if not settings.get("terms_accepted"):
            if kind in ("image", "location"):
                store.set_fields(user_id, {"pending_message": message})
            await send_buttons(from_number, t("terms"), [{"id": "agree_terms", "title": t("btn_agree")}])
            return
        await mark_read_and_typing(message.get("id"))
        if kind == "image":
            await handle_image(message, from_number, user_id)
        elif kind == "document" and str((message.get("document") or {}).get("mime_type", "")).startswith("image/"):
            message = {**message, "image": message["document"]}
            await handle_image(message, from_number, user_id)
        elif kind == "location":
            await handle_location(message, from_number, user_id, settings)
        elif kind == "text":
            await handle_text(message["text"]["body"].strip(), from_number, user_id, settings)
        elif kind == "audio":
            await send_message(from_number, t("no_voice"))
        else:
            await send_menu(from_number, t("unsupported"))
    except Exception:
        logger.exception(f"Unhandled error for {from_number}")
        await send_message(from_number, t("error"))


async def notify_reporter(ref: str, text: str) -> bool:
    """Used by the reviewer console when it accepts or rejects a WhatsApp upload."""
    user_id = results.contact_for(ref)
    return await send_message(user_id, text) if user_id else False


# ── App ──────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("🦅 Eagle Eye starting — %s", units.election()["name"])
    logger.info("💬 WhatsApp: %s", "on" if WHATSAPP_ON else "off (dashboard-only)")
    # Load the IReV sheets that import_irev.py has already read (data/irev), so
    # the dashboard has INEC's results from the first request, even on the
    # in-memory database. Sheets not read yet are read in the background.
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "irev")
    if not units.all_units() and os.path.isdir(folder):
        import import_irev
        await import_irev.load_folder(folder, read_missing=False, progress=logger.info)
        if os.getenv("AUTO_READ", "true").lower() not in ("0", "false", "no"):
            asyncio.create_task(import_irev.load_folder(folder, read_missing=True, progress=logger.info))
    if os.getenv("DEMO_UPLOADS", "").lower() in ("1", "true", "yes"):
        import seed_demo
        asyncio.get_running_loop().run_in_executor(None, seed_demo.seed)
    yield


app = FastAPI(title="Eagle Eye", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=DASHBOARD_ALLOWED_ORIGINS, allow_credentials=False,
                   allow_methods=["GET", "POST", "OPTIONS"],
                   allow_headers=["Content-Type", "Authorization", "X-Citizen-Token"], max_age=86400)
dashboard.configure(notify=notify_reporter)
app.include_router(dashboard.router)
dashboard.mount_static(app)


@app.get("/health", include_in_schema=False)
async def health():
    return {"ok": True, "service": "Eagle Eye", "whatsapp": WHATSAPP_ON}


@app.api_route("/whatsapp", methods=["GET", "POST"])
async def whatsapp_handler(request: Request) -> Response:
    if request.method == "GET":
        p = request.query_params
        if WHATSAPP_VERIFY_TOKEN and p.get("hub.verify_token") == WHATSAPP_VERIFY_TOKEN:
            return Response(content=p.get("hub.challenge"), status_code=200)
        return Response(content="Verification token mismatch", status_code=403)
    await validate_whatsapp_hmac(request)
    try:
        value = (await request.json())["entry"][0]["changes"][0]["value"]
        message = (value.get("messages") or [None])[0]
    except Exception:
        return Response(status_code=200)
    if not message:
        return Response(status_code=200)
    task = asyncio.create_task(process_message(message, message["from"]))
    task.add_done_callback(lambda f: f.exception() and logger.error(f"Background task failed: {f.exception()}"))
    return Response(status_code=200)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "5010")))
