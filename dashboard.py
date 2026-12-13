"""
Dashboard: the public results portal and the reviewer console.

    /                 public portal: totals, party bars, LGA → ward → PU drill-down, map
    /pu/29-30-05-004  one polling unit: IReV sheet vs citizen sheet, uploads, comments
    /admin            reviewer console (login required)

Everything public here is public on purpose: results are public records. What is
never shown is who uploaded a sheet: reporter pseudonyms and WhatsApp
numbers stay server-side.
"""

import asyncio
import base64
import csv
import hashlib
import hmac
import io
import logging
import os
import re
import secrets
import time
from datetime import datetime, timezone
from typing import Awaitable, Callable, Optional

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import pipeline
import results
import units
from anonymiser import scrub_text
from config import (
    DASHBOARD_OFFICERS, DASHBOARD_PASSWORDS, DASHBOARD_USER, MAP_CENTER,
    MATCH_TOLERANCE, MAX_UPLOAD_MB, PUBLIC_BASE_URL, PUBLIC_WHATSAPP_NUMBER, SESSION_SECRET,
    TRUST_GOOD, TRUST_REVIEW,
)
from forensics import VERDICT_LABELS

logger = logging.getLogger(__name__)

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard")
SESSION_COOKIE = "ee_session"
SESSION_HOURS = 12

router = APIRouter()
_notify: Optional[Callable[[str, str], Awaitable[bool]]] = None
_secret = (SESSION_SECRET or secrets.token_hex(32)).encode()


def configure(notify) -> None:
    global _notify
    _notify = notify


def mount_static(app: FastAPI) -> None:
    app.mount("/static", StaticFiles(directory=os.path.join(STATIC_DIR, "static")), name="static")


# ── Sessions ─────────────────────────────────────────────────────────────────

def _sign(value: str) -> str:
    return hmac.new(_secret, value.encode(), hashlib.sha256).hexdigest()


def _make_session(user: str) -> str:
    payload = f"{user}|{int(time.time()) + SESSION_HOURS * 3600}"
    return f"{base64.urlsafe_b64encode(payload.encode()).decode()}.{_sign('session:' + payload)}"


def _read_session(token: str) -> Optional[str]:
    try:
        encoded, sig = (token or "").rsplit(".", 1)
        payload = base64.urlsafe_b64decode(encoded.encode()).decode()
        if not hmac.compare_digest(sig, _sign("session:" + payload)):
            return None
        user, expiry = payload.rsplit("|", 1)
        return user if int(expiry) > time.time() else None
    except Exception:
        return None


def officer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    user = _read_session(token) or _read_session(request.cookies.get(SESSION_COOKIE, ""))
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required")
    return user


# ── Rate limiting (per client address, in memory) ────────────────────────────

_hits: dict = {}


def _client(request: Request) -> str:
    cf = request.headers.get("cf-connecting-ip", "").strip()       # set by the Cloudflare tunnel
    fwd = request.headers.get("x-forwarded-for", "")
    return cf or (fwd.split(",")[0].strip() if fwd else "") or (request.client.host if request.client else "?")


def _limit(request: Request, bucket: str, per_hour: int) -> None:
    key = (bucket, _client(request))
    now = time.time()
    recent = [t for t in _hits.get(key, []) if now - t < 3600]
    if len(recent) >= per_hour:
        raise HTTPException(status_code=429, detail="Too many requests. Please try again later.")
    recent.append(now)
    _hits[key] = recent
    if len(_hits) > 20000:
        _hits.clear()


# ── Pages ────────────────────────────────────────────────────────────────────

def _page(name: str) -> FileResponse:
    return FileResponse(os.path.join(STATIC_DIR, name), headers={"Cache-Control": "no-cache"})


@router.get("/", include_in_schema=False)
async def portal_page():
    return _page("portal.html")


@router.get("/pu/{code}", include_in_schema=False)
async def unit_page(code: str):
    return _page("portal.html")


@router.get("/admin", include_in_schema=False)
async def admin_page(request: Request):
    if not _read_session(request.cookies.get(SESSION_COOKIE, "")):
        return RedirectResponse("/admin/login", status_code=303)
    return _page("admin.html")


@router.get("/admin/login", include_in_schema=False)
async def login_page():
    return _page("login.html")


class LoginBody(BaseModel):
    username: str
    password: str


@router.post("/admin/login", include_in_schema=False)
async def login(body: LoginBody):
    if not (DASHBOARD_USER and DASHBOARD_PASSWORDS) and not DASHBOARD_OFFICERS:
        raise HTTPException(status_code=503, detail="Set DASHBOARD_USER and DASHBOARD_PASSWORD in .env")
    username = body.username.strip()
    user_ok = bool(DASHBOARD_USER) and secrets.compare_digest(username, DASHBOARD_USER)
    password_ok = False
    for candidate in DASHBOARD_PASSWORDS:
        if secrets.compare_digest(body.password, candidate):
            password_ok = True
    officer_ok = False
    for email, password in DASHBOARD_OFFICERS.items():
        if secrets.compare_digest(username.lower(), email.strip().lower()) & secrets.compare_digest(body.password, password.strip()):
            officer_ok = True
    if not ((user_ok and password_ok) or officer_ok):
        await asyncio.sleep(0.6)
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    token = _make_session(username)
    response = JSONResponse({"ok": True, "token": token, "expires_in": SESSION_HOURS * 3600})
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True, samesite="lax",
                        secure=PUBLIC_BASE_URL.startswith("https"))
    return response


@router.post("/admin/logout", include_in_schema=False)
async def logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE)
    return response


# ── Public API ───────────────────────────────────────────────────────────────

_CODE2 = re.compile(r"^\d{2}$")


def _code2(value: str) -> str:
    return value if _CODE2.match(value or "") else ""


@router.get("/api/public/meta")
async def meta():
    return {
        "election": units.election(),
        "parties": results.party_meta(),
        "lgas": units.lgas(),
        "statuses": [{"key": k, "label": v} for k, v in results.STATUS_LABELS.items()],
        "verdicts": [{"key": k, "label": v} for k, v in VERDICT_LABELS.items()],
        "trust": {"good": TRUST_GOOD, "review": TRUST_REVIEW},
        "match_tolerance": MATCH_TOLERANCE,
        "map_center": {"lat": MAP_CENTER[0], "lon": MAP_CENTER[1]},
        "whatsapp_number": PUBLIC_WHATSAPP_NUMBER,
        "public_base_url": PUBLIC_BASE_URL,
    }


@router.get("/api/public/wards")
async def wards(lga: str):
    return {"rows": units.wards(_code2(lga))}


@router.get("/api/public/units-in")
async def units_in(lga: str = "", ward: str = ""):
    return {"rows": [{"pu_code": u["pu_code"], "name": u.get("name"), "pu_num": u["pu_num"]}
                     for u in units.units_in(_code2(lga), _code2(ward))]}


@router.get("/api/public/summary")
async def summary(lga: str = "", ward: str = "", party: str = "", status: str = ""):
    return results.summary(lga=_code2(lga), ward=_code2(ward), party=party.upper(), status=status)


@router.get("/api/public/units")
async def list_units(lga: str = "", ward: str = "", status: str = "", party: str = "", q: str = "",
                     sort: str = "gap", limit: int = 30, skip: int = 0):
    rows, total = results.list_units(lga=_code2(lga), ward=_code2(ward), status=status, party=party.upper(),
                                     q=q[:60], sort=sort, limit=min(max(limit, 1), 200), skip=max(skip, 0))
    return {"rows": [results.state_json(r) for r in rows], "total": total}


@router.get("/api/public/map")
async def map_points(lga: str = "", ward: str = "", status: str = "", party: str = ""):
    return {"points": results.map_points(_code2(lga), _code2(ward), status, party.upper())}


@router.get("/api/public/activity")
async def activity():
    return {"rows": results.recent_activity(14)}


def _public_irev(irev: Optional[dict]) -> Optional[dict]:
    if not irev:
        return None
    out = {k: irev.get(k) for k in ("pu_code", "votes", "total_valid", "image_url", "source", "file_id")}
    if irev.get("image_file"):
        out["image_path"] = f"/api/public/irev-image/{irev['pu_code']}"
    out["reading"] = {k: (irev.get("reading") or {}).get(k) for k in (
        "registered_voters", "accredited_voters", "ballots_issued", "unused_ballots", "spoiled_ballots",
        "rejected_ballots", "total_valid_votes", "total_used_ballots", "serial_number")}
    out["imported_at"] = results._iso(irev.get("imported_at"))
    return out


@router.get("/api/public/unit/{code}")
async def unit_detail(code: str):
    detail = results.unit_detail(code)
    if not detail:
        raise HTTPException(status_code=404, detail="No polling unit with that code")
    return {
        "unit": detail["unit"],
        "state": results.state_json(detail["state"]),
        "irev": _public_irev(detail["irev"]),
        "consensus": detail["consensus"],
        "comparison": detail["comparison"],
        "submissions": [results.sub_json(s) for s in detail["submissions"]],
        "comments": [results.comment_json(c) for c in results.list_comments(code)],
    }


@router.get("/api/public/sub/{ref}")
async def submission(ref: str):
    sub = results.get_submission(ref)
    if not sub or sub.get("status") not in (results.PUBLISHED, results.REJECTED):
        raise HTTPException(status_code=404, detail="Not found")
    return results.sub_json(sub)


IREV_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "irev")
THUMB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "thumbs")


def _preview_size(w: Optional[int]) -> int:
    """Card previews come in a few fixed widths, so the cache stays small."""
    if not w:
        return 0
    return min((240, 480, 960), key=lambda x: abs(x - w))


async def _preview(key: str, size: int, load: Callable[[], Optional[bytes]]) -> Optional[str]:
    """A resized JPEG copy for cards and thumbnails, cached on disk. Originals are never touched."""
    os.makedirs(THUMB_DIR, exist_ok=True)
    path = os.path.join(THUMB_DIR, f"{key}_{size}.jpg")
    if os.path.isfile(path):
        return path

    def make() -> Optional[str]:
        data = load()
        if not data:
            return None
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((size, size * 2))
            tmp = path + ".tmp"
            img.save(tmp, "JPEG", quality=78, optimize=True)
        os.replace(tmp, path)
        return path
    return await asyncio.to_thread(make)


@router.get("/api/public/irev-image/{code}")
async def irev_image(code: str, w: Optional[int] = None):
    """INEC's sheet exactly as IReV published it: the original file, unchanged.
    With ?w=, a small preview copy for cards instead."""
    irev = results.irev_for(code) if re.fullmatch(r"\d\d-\d\d-\d\d-\d{3}", code or "") else None
    name = os.path.basename((irev or {}).get("image_file") or "")
    path = os.path.join(IREV_DIR, name)
    if not name or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Not found")
    size = _preview_size(w)
    if size:
        def load():
            with open(path, "rb") as f:
                return f.read()
        thumb = await _preview("irev_" + os.path.splitext(name)[0], size, load)
        if thumb:
            return FileResponse(thumb, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})
    return FileResponse(path, headers={"Cache-Control": "public, max-age=604800"})


@router.get("/api/public/media/{file_id}")
async def media(file_id: str, w: Optional[int] = None):
    """Sheet images are public records. Hidden uploads are not served."""
    if not re.fullmatch(r"[0-9a-f]{24}", file_id or ""):
        raise HTTPException(status_code=404, detail="Not found")
    results._connect()
    allowed = False
    if results._irev is not None and results._irev.find_one({"file_id": file_id}, {"_id": 1}):
        allowed = True
    elif results._subs is not None and results._subs.find_one(
            {"file_id": file_id, "status": {"$in": [results.PUBLISHED, results.REJECTED]}}, {"_id": 1}):
        allowed = True
    found = results.get_media(file_id) if allowed else None
    if not found:
        raise HTTPException(status_code=404, detail="Not found")
    data, content_type = found
    size = _preview_size(w)
    if size:
        thumb = await _preview("m_" + file_id, size, lambda: data)
        if thumb:
            return FileResponse(thumb, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})
    return Response(content=data, media_type=content_type, headers={"Cache-Control": "public, max-age=86400"})


async def _read_upload(image: UploadFile) -> bytes:
    data = await image.read()
    if not data:
        raise HTTPException(status_code=400, detail="Choose a photo of the result sheet")
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"Photo is larger than {MAX_UPLOAD_MB:g} MB")
    if not (image.content_type or "").startswith("image/"):
        raise HTTPException(status_code=400, detail="That file is not an image")
    return data


@router.post("/api/public/upload")
async def upload(request: Request, image: UploadFile = File(...), pu_code: str = Form(""),
                 note: str = Form(""), disputes: str = Form("")):
    """A sheet uploaded from the website: a first copy, or a dispute of an existing one."""
    _limit(request, "upload", 12)
    data = await _read_upload(image)
    done = await pipeline.process(data, note)
    reading = done.reading
    if not reading.get("ok"):
        raise HTTPException(status_code=422, detail="We couldn't read that photo. Try a clearer, straight-on shot.")
    if not reading.get("is_result_sheet"):
        raise HTTPException(status_code=422, detail="That doesn't look like a Form EC8A result sheet.")

    chosen = units.get(pu_code.strip()) if pu_code.strip() else None
    unit = chosen or done.unit
    if not unit:
        raise HTTPException(status_code=422, detail="We couldn't read the polling-unit code on the sheet. "
                                                    "Pick the LGA, ward and polling unit, then upload again.")
    warning = ""
    if chosen and done.unit and done.unit["pu_code"] != chosen["pu_code"]:
        warning = (f"The codes printed on this sheet point to {done.unit['pu_code']}, not {chosen['pu_code']}. "
                   "It was filed under the unit you picked and flagged for review.")
        done.trust["score"] = max(0, done.trust["score"] - 25)
        done.trust["reasons"].append(f"Sheet codes say {done.unit['pu_code']} but it was uploaded for {chosen['pu_code']}.")
        done.trust["verdict"] = "suspicious" if done.trust["score"] < TRUST_REVIEW else "needs_review"

    file_id = results.store_image(done.clean_bytes, "citizen") if done.clean_bytes else None
    dispute_of = results.find_ref(disputes) if disputes else None
    sub = results.create_submission(
        file_id=file_id, reading=reading, arithmetic=done.arithmetic, evidence=done.evidence, trust=done.trust,
        source="web", reporter_ref=f"web-{hashlib.sha256(_client(request).encode()).hexdigest()[:10]}",
        pu_code=None, note=note, disputes=dispute_of)
    sub = results.set_unit(sub["ref"], unit["pu_code"]) or sub
    detail = results.unit_detail(unit["pu_code"])
    return {"submission": results.sub_json(sub), "warning": warning,
            "state": results.state_json(detail["state"]) if detail else None,
            "comparison": results.compare(((detail or {}).get("irev") or {}).get("votes") or {}, sub.get("votes") or {})
            if detail and detail.get("irev") else None}


class CommentBody(BaseModel):
    body: str
    name: str = ""


@router.get("/api/public/unit/{code}/comments")
async def comments(code: str):
    return {"rows": [results.comment_json(c) for c in results.list_comments(code)]}


@router.post("/api/public/unit/{code}/comments")
async def post_comment(code: str, body: CommentBody, request: Request):
    _limit(request, "comment", 20)
    text = body.body.strip()
    if len(text) < 3:
        raise HTTPException(status_code=400, detail="Write a little more")
    name = re.sub(r"[^\w .'-]", "", scrub_text(body.name or ""))[:30].strip()
    label = f"{name} · Citizen" if name else "Citizen"
    author = f"web-{hashlib.sha256(_client(request).encode()).hexdigest()[:10]}"
    comment = results.add_comment(code, author, label, text)
    if not comment:
        raise HTTPException(status_code=404, detail="No polling unit with that code")
    return results.comment_json(comment)


class ReactBody(BaseModel):
    kind: str            # "up", "down", or "" to take it back
    reason: str = ""     # with a 👎: why they disagree (posted to the discussion)


@router.post("/api/public/unit/{code}/react")
async def react(code: str, body: ReactBody, request: Request):
    """👍 / 👎 on a unit's result. No login: one per visitor, known by a hash of their address."""
    _limit(request, "react", 120)
    voter = hashlib.sha256(("react|" + _client(request)).encode()).hexdigest()[:16]
    counts = results.react(code, voter, body.kind)
    if counts is None:
        raise HTTPException(status_code=404, detail="No polling unit with that code")
    reason = body.reason.strip()
    comment = None
    if body.kind == "down" and len(reason) >= 3:
        _limit(request, "comment", 20)
        author = f"web-{hashlib.sha256(_client(request).encode()).hexdigest()[:10]}"
        comment = results.add_comment(code, author, "👎 Disagrees", reason)
    return {**counts, "mine": body.kind, "comment": results.comment_json(comment) if comment else None}


# ── Reviewer API ─────────────────────────────────────────────────────────────

@router.get("/api/me")
async def whoami(user: str = Depends(officer)):
    return {"user": user}


@router.get("/api/admin/submissions")
async def admin_submissions(status: str = "", verdict: str = "", limit: int = 50, skip: int = 0,
                            user: str = Depends(officer)):
    rows, total = results.list_submissions(status=status, verdict=verdict, limit=min(limit, 200), skip=skip)
    out = []
    for r in rows:
        item = results.sub_json(r, public=False)
        item["unit_label"] = units.label(units.get(r.get("pu_code") or ""))
        out.append(item)
    return {"rows": out, "total": total}


class ReviewBody(BaseModel):
    action: str          # accept | reject | hide | restore
    note: str = ""
    notify: bool = True


@router.post("/api/admin/submissions/{ref}/review")
async def admin_review(ref: str, body: ReviewBody, user: str = Depends(officer)):
    try:
        sub = results.review(ref, body.action, user, body.note)
    except ValueError:
        raise HTTPException(status_code=400, detail="Unknown action")
    if not sub:
        raise HTTPException(status_code=404, detail="Not found")
    notified = False
    if body.notify and _notify and sub.get("source") == "whatsapp" and body.action in ("accept", "reject"):
        text = (f"✅ A reviewer confirmed your sheet {ref}. It now counts on the dashboard."
                if body.action == "accept" else
                f"Your sheet {ref} was reviewed and not accepted as a genuine result sheet."
                + (f"\nNote: {body.note}" if body.note else ""))
        notified = await _notify(ref, text)
    return {"ok": True, "notified": notified, "submission": results.sub_json(sub, public=False)}


@router.post("/api/admin/irev")
async def admin_irev(image: UploadFile = File(...), pu_code: str = Form(""), image_url: str = Form(""),
                     user: str = Depends(officer)):
    """Add INEC's IReV sheet for a unit by hand (the importer does this in bulk)."""
    data = await _read_upload(image)
    done = await pipeline.process(data, "This is the official copy published by INEC on IReV.")
    unit = units.get(pu_code.strip()) if pu_code.strip() else done.unit
    if not unit:
        raise HTTPException(status_code=422, detail="Couldn't tell which polling unit this is. Enter its code.")
    if not done.reading.get("ok"):
        raise HTTPException(status_code=422, detail="The sheet could not be read")
    file_id = results.store_image(done.clean_bytes, "irev") if done.clean_bytes else None
    results.save_irev(unit["pu_code"], file_id=file_id, reading=done.reading, image_url=image_url.strip(),
                      source="irev-manual")
    return {"ok": True, "pu_code": unit["pu_code"], "votes": done.reading.get("votes")}


class HideBody(BaseModel):
    hidden: bool = True


@router.post("/api/admin/comments/{comment_id}/hide")
async def admin_hide_comment(comment_id: str, body: HideBody, user: str = Depends(officer)):
    if not results.hide_comment(comment_id, body.hidden):
        raise HTTPException(status_code=404, detail="Comment not found")
    return {"ok": True}


@router.get("/api/admin/comments")
async def admin_comments(code: str, user: str = Depends(officer)):
    return {"rows": [results.comment_json(c, public=False) for c in results.list_comments(code, include_hidden=True)]}


@router.get("/api/admin/export.csv")
async def export_csv(lga: str = "", user: str = Depends(officer)):
    rows, _ = results.list_units(lga=_code2(lga), sort="code", limit=100000)
    parties = [p["key"] for p in results.party_meta()]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["pu_code", "name", "ward", "lga", "status", "uploads", "gap"]
                    + [f"irev_{p}" for p in parties] + [f"citizen_{p}" for p in parties])
    for r in rows:
        writer.writerow([r["pu_code"], r["name"], r["ward"], r["lga"], r["status"], r["uploads"], r["gap"]]
                        + [r["irev_votes"].get(p, "") for p in parties]
                        + [r["citizen_votes"].get(p, "") for p in parties])
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return Response(content=buffer.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="eagle-eye-{stamp}.csv"'})
