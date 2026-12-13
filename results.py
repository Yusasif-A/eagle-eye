"""
Results storage, comparison and roll-ups.

Collections (MongoDB, db `eagleeye`):

    submissions   one document per uploaded sheet photo (WhatsApp or web)
    irev          INEC's own result per polling unit, as published on IReV
    contacts      submission reference -> WhatsApp id, kept OUT of the
                  submission so the public record never carries a number
    comments      public discussion, one thread per polling unit
    counters      running number behind references (EE-2026-0001)
    media.*       GridFS: every sheet image, citizen and IReV

For each polling unit, the citizen view is a CONSENSUS across uploads. Uploads
that read the same numbers back each other up, and a later upload that disagrees
(a "dispute") does not replace the earlier one. Both stay on the record and
the unit is marked contested until one side has more support or a reviewer
settles it. Suspicious uploads (low trust score) are shown but not counted
unless a reviewer accepts them.
"""

import logging
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import gridfs
from bson import ObjectId
from pymongo import ASCENDING, DESCENDING, ReturnDocument

import db as database
import units
from anonymiser import scrub_text
from config import MATCH_TOLERANCE, REF_PREFIX, get_party

logger = logging.getLogger(__name__)

DB_NAME = os.getenv("MONGO_DB_NAME", "eagleeye")

PENDING_UNIT = "pending_unit"   # sheet read, polling unit not confirmed yet
PUBLISHED = "published"
REJECTED = "rejected"           # reviewer: not a genuine sheet
HIDDEN = "hidden"               # reviewer: hide (e.g. a face in the photo)

PENDING_TTL = timedelta(hours=3)

STATUS_LABELS = {
    "match": "Match",
    "mismatch": "Mismatch",
    "contested": "Disputed",
    "citizen_only": "Not on IReV yet",
    "irev_only": "No photo yet",
    "no_data": "No results yet",
}

_db = _subs = _irev = _contacts = _comments = _counters = _fs = _reactions = None
_connected = False


def _connect():
    global _db, _subs, _irev, _contacts, _comments, _counters, _fs, _reactions, _connected
    if _connected:
        return _subs
    _connected = True
    _db = database.get_db()
    if _db is None:
        return None
    try:
        _subs = _db.get_collection("submissions")
        _irev = _db.get_collection("irev")
        _contacts = _db.get_collection("contacts")
        _comments = _db.get_collection("comments")
        _counters = _db.get_collection("counters")
        _reactions = _db.get_collection("reactions")
        _reactions.create_index([("pu_code", ASCENDING), ("voter", ASCENDING)], unique=True)
        _fs = gridfs.GridFS(_db, collection="media")
        _subs.create_index([("ref", ASCENDING)], unique=True)
        _subs.create_index([("pu_code", ASCENDING), ("created_at", ASCENDING)])
        _subs.create_index([("reporter_ref", ASCENDING), ("created_at", DESCENDING)])
        _irev.create_index([("pu_code", ASCENDING)], unique=True)
        _contacts.create_index([("ref", ASCENDING)], unique=True)
        _comments.create_index([("pu_code", ASCENDING), ("created_at", ASCENDING)])
    except Exception as e:
        logger.error(f"❌ Results collections could not be set up: {e}")
        _subs = None
    return _subs


def _now() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def _iso(value) -> Optional[str]:
    value = as_utc(value)
    return value.isoformat().replace("+00:00", "Z") if value else None


def _invalidate():
    _snapshot_cache.update(at=0.0, data=None)


# ── References and media ─────────────────────────────────────────────────────

def next_ref() -> str:
    year = _now().year
    _connect()
    if _counters is not None:
        try:
            doc = _counters.find_one_and_update({"_id": f"{REF_PREFIX}-{year}"}, {"$inc": {"seq": 1}},
                                                upsert=True, return_document=ReturnDocument.AFTER)
            return f"{REF_PREFIX}-{year}-{int(doc['seq']):04d}"
        except Exception as e:
            logger.error(f"❌ Reference counter failed: {e}")
    return f"{REF_PREFIX}-{year}-{secrets.randbelow(900000) + 100000}"


_REF_RE = re.compile(rf"\b{REF_PREFIX}[\s\-.]*(\d{{4}})[\s\-.]*(\d{{3,6}})\b", re.IGNORECASE)


def find_ref(text: str) -> Optional[str]:
    m = _REF_RE.search(text or "")
    return f"{REF_PREFIX}-{m.group(1)}-{int(m.group(2)):04d}".upper() if m else None


def store_image(data: bytes, kind: str, content_type: str = "image/jpeg") -> Optional[str]:
    _connect()
    if _fs is None or not data:
        return None
    try:
        return str(_fs.put(data, content_type=content_type, kind=kind, uploaded_at=_now()))
    except Exception as e:
        logger.error(f"❌ Could not store image: {e}")
        return None


def get_media(file_id: str) -> Optional[Tuple[bytes, str]]:
    _connect()
    if _fs is None:
        return None
    try:
        out = _fs.get(ObjectId(file_id))
        return out.read(), getattr(out, "content_type", None) or "image/jpeg"
    except Exception:
        return None


# ── Citizen submissions ──────────────────────────────────────────────────────

def create_submission(*, file_id: Optional[str], reading: dict, arithmetic: list, evidence: dict,
                      trust: dict, source: str, reporter_ref: str, pu_code: Optional[str] = None,
                      note: str = "", disputes: Optional[str] = None, user_id: str = "") -> dict:
    subs = _connect()
    sub = {
        "sub_id": uuid.uuid4().hex,
        "ref": next_ref(),
        "pu_code": pu_code,
        "status": PUBLISHED if pu_code else PENDING_UNIT,
        "source": source,                  # whatsapp | web | seed
        "reporter_ref": reporter_ref,
        "file_id": file_id,
        "reading": reading,
        "votes": reading.get("votes") or {},
        "total_valid": reading.get("total_valid_votes"),
        "arithmetic": arithmetic,
        # Only what says something about authenticity; never GPS or a serial.
        "evidence": {k: evidence.get(k) for k in ("software", "editor", "generator_marker", "camera",
                                                  "width", "height", "format")},
        "trust": trust,
        "note": scrub_text(note or "")[:400],
        "disputes": disputes,
        "review": None,
        "created_at": _now(),
        "published_at": _now() if pu_code else None,
    }
    if subs is not None:
        try:
            subs.insert_one(dict(sub))
            if user_id and _contacts is not None:
                _contacts.update_one({"ref": sub["ref"]},
                                     {"$set": {"ref": sub["ref"], "user_id": user_id, "created_at": _now()}},
                                     upsert=True)
        except Exception as e:
            logger.error(f"❌ Could not save submission: {e}")
    _invalidate()
    logger.info(f"📥 {sub['ref']} {source} pu={pu_code} trust={trust.get('score')}")
    return sub


def get_submission(ref: str) -> Optional[dict]:
    subs = _connect()
    if subs is None or not ref:
        return None
    try:
        return subs.find_one({"ref": ref.strip().upper()}, {"_id": 0})
    except Exception:
        return None


def pending_for(reporter_ref: str) -> Optional[dict]:
    """The citizen's latest sheet that is still waiting for its polling unit."""
    subs = _connect()
    if subs is None:
        return None
    try:
        doc = subs.find_one({"reporter_ref": reporter_ref, "status": PENDING_UNIT}, {"_id": 0},
                            sort=[("created_at", DESCENDING)])
    except Exception:
        return None
    if doc and _now() - as_utc(doc["created_at"]) < PENDING_TTL:
        return doc
    return None


def set_unit(ref: str, pu_code: str) -> Optional[dict]:
    """Attach a pending sheet to its polling unit and publish it."""
    subs = _connect()
    if subs is None:
        return None
    existing = [s for s in submissions_for(pu_code) if s["ref"] != ref]
    patch = {"pu_code": pu_code, "status": PUBLISHED, "published_at": _now()}
    sub = get_submission(ref)
    if sub and existing and not sub.get("disputes"):
        # Different numbers from what is already there: record it as a dispute.
        if all(e.get("votes") != sub.get("votes") for e in existing):
            patch["disputes"] = existing[0]["ref"]
    try:
        subs.update_one({"ref": ref}, {"$set": patch})
    except Exception as e:
        logger.error(f"❌ Could not set unit on {ref}: {e}")
        return None
    _invalidate()
    return get_submission(ref)


def patch_submission(ref: str, fields: dict) -> None:
    subs = _connect()
    if subs is not None:
        subs.update_one({"ref": ref}, {"$set": fields})
        _invalidate()


def discard_pending(ref: str) -> None:
    subs = _connect()
    if subs is not None:
        subs.delete_one({"ref": ref, "status": PENDING_UNIT})


def submissions_for(pu_code: str, include_hidden: bool = False) -> List[dict]:
    subs = _connect()
    if subs is None:
        return []
    statuses = [PUBLISHED, REJECTED, HIDDEN] if include_hidden else [PUBLISHED]
    try:
        return list(subs.find({"pu_code": pu_code, "status": {"$in": statuses}}, {"_id": 0})
                    .sort("created_at", ASCENDING))
    except Exception:
        return []


def list_submissions(status: str = "", verdict: str = "", limit: int = 100, skip: int = 0) -> Tuple[List[dict], int]:
    subs = _connect()
    if subs is None:
        return [], 0
    query: Dict = {"status": {"$ne": PENDING_UNIT}}
    if status:
        query["status"] = status
    if verdict:
        query["trust.verdict"] = verdict
    try:
        total = subs.count_documents(query)
        rows = list(subs.find(query, {"_id": 0}).sort("created_at", DESCENDING).skip(skip).limit(limit))
        return rows, total
    except Exception:
        return [], 0


def review(ref: str, action: str, by: str, note: str = "") -> Optional[dict]:
    """A reviewer accepts (counts it even if scored low), rejects, hides or restores."""
    subs = _connect()
    if subs is None:
        return None
    status = {"accept": PUBLISHED, "restore": PUBLISHED, "reject": REJECTED, "hide": HIDDEN}.get(action)
    if not status:
        raise ValueError("Unknown action")
    try:
        subs.update_one({"ref": ref}, {"$set": {
            "status": status,
            "review": {"action": action, "by": by, "note": scrub_text(note)[:300], "at": _now()},
        }})
    except Exception as e:
        logger.error(f"❌ Review failed on {ref}: {e}")
        return None
    _invalidate()
    return get_submission(ref)


def contact_for(ref: str) -> Optional[str]:
    _connect()
    if _contacts is None:
        return None
    doc = _contacts.find_one({"ref": ref})
    return (doc or {}).get("user_id")


def submissions_by_reporter(reporter_ref: str, limit: int = 10) -> List[dict]:
    subs = _connect()
    if subs is None:
        return []
    try:
        return list(subs.find({"reporter_ref": reporter_ref, "status": {"$ne": PENDING_UNIT}}, {"_id": 0})
                    .sort("created_at", DESCENDING).limit(limit))
    except Exception:
        return []


# ── IReV ─────────────────────────────────────────────────────────────────────

def save_irev(pu_code: str, *, file_id: Optional[str], reading: dict, image_url: str = "",
              source: str = "irev", irev_id: str = "", image_file: str = "") -> None:
    _connect()
    if _irev is None:
        return
    doc = {
        "pu_code": pu_code,
        "file_id": file_id,
        "image_file": image_file,          # original, byte for byte, in data/irev/
        "image_url": image_url,
        "irev_id": irev_id,
        "reading": reading,
        "votes": reading.get("votes") or {},
        "total_valid": reading.get("total_valid_votes"),
        # INEC's own sheet gets the same checks as a citizen's photo.
        "issues": _sheet_issues(reading),
        "notes": _sheet_notes(reading),
        "source": source,
        "imported_at": _now(),
    }
    _irev.update_one({"pu_code": pu_code}, {"$set": doc}, upsert=True)
    _invalidate()


def _sheet_issues(reading: dict) -> List[str]:
    import vision
    return vision.check_arithmetic(reading) if reading.get("ok") else []


def _sheet_notes(reading: dict) -> List[str]:
    import vision
    return vision.check_notes(reading) if reading.get("ok") else []


def irev_for(pu_code: str) -> Optional[dict]:
    _connect()
    if _irev is None:
        return None
    return _irev.find_one({"pu_code": pu_code}, {"_id": 0})


# ── Consensus and comparison ─────────────────────────────────────────────────

def counts(sub: dict) -> bool:
    """Does this upload count towards the citizen figure?"""
    if sub.get("status") != PUBLISHED or not sub.get("votes"):
        return False
    if (sub.get("review") or {}).get("action") == "accept":
        return True
    return (sub.get("trust") or {}).get("verdict") != "suspicious"


def consensus(subs: List[dict]) -> Optional[dict]:
    """The citizen figure for one unit: the reading most uploads agree on."""
    eligible = [s for s in subs if counts(s)]
    if not eligible:
        return None
    groups: Dict[tuple, List[dict]] = {}
    for s in eligible:
        key = tuple(sorted((p, int(v)) for p, v in s["votes"].items() if int(v) > 0))
        groups.setdefault(key, []).append(s)
    def on_site(g):
        return sum(1 for s in g if (s.get("location") or {}).get("on_site"))

    # Reviewer-accepted copies first, then the most photos, then the most sent
    # from the polling unit itself (an On site photo breaks a tie).
    ranked = sorted(groups.values(), key=lambda g: (
        -sum(1 for s in g if (s.get("review") or {}).get("action") == "accept"),
        -len(g), -on_site(g), -max((s.get("trust") or {}).get("score", 0) for s in g)))
    best = ranked[0]
    lead = max(best, key=lambda s: (s.get("trust") or {}).get("score", 0))
    tied = (len(ranked) > 1 and len(ranked[1]) == len(best) and on_site(ranked[1]) == on_site(best)
            and not any((s.get("review") or {}).get("action") == "accept" for s in best))
    return {
        "votes": dict(lead["votes"]),
        "total_valid": lead.get("total_valid"),
        "ref": lead["ref"],
        "supporters": len(best),
        "versions": len(ranked),
        "contested": tied,
        "trust": (lead.get("trust") or {}).get("score"),
    }


def compare(irev_votes: dict, citizen_votes: dict) -> dict:
    parties = sorted(set(irev_votes) | set(citizen_votes),
                     key=lambda p: (-max(irev_votes.get(p) or 0, citizen_votes.get(p) or 0), p))
    rows, mismatched = [], False
    for p in parties:
        a, b = irev_votes.get(p), citizen_votes.get(p)
        diff = None if a is None or b is None else int(b) - int(a)
        bad = (a or 0) != (b or 0) and abs((b or 0) - (a or 0)) > MATCH_TOLERANCE
        mismatched = mismatched or bad
        rows.append({"party": p, "irev": a, "citizen": b, "diff": diff if diff is not None else (b or 0) - (a or 0),
                     "mismatch": bad})
    return {"rows": rows, "mismatch": mismatched}


def _leader(votes: dict) -> Optional[str]:
    return max(votes, key=votes.get) if votes and max(votes.values()) > 0 else None


def _thumb_url(code: str, irev: Optional[dict]) -> str:
    """Small preview of INEC's sheet, for cards (the original opens on click)."""
    if not irev:
        return ""
    if irev.get("image_file"):
        return f"/api/public/irev-image/{code}?w=480"
    return f"/api/public/media/{irev['file_id']}?w=480" if irev.get("file_id") else ""


def _photo_thumb(con: Optional[dict], subs: List[dict]) -> str:
    """Small preview of the voters' photo that counts (or the latest one)."""
    pick = next((s for s in subs if con and s.get("ref") == con.get("ref")), None) or (subs[-1] if subs else None)
    fid = (pick or {}).get("file_id")
    return f"/api/public/media/{fid}?w=480" if fid else ""


def _unit_state(unit: dict, irev: Optional[dict], subs: List[dict]) -> dict:
    con = consensus(subs)
    irev_votes = (irev or {}).get("votes") or {}
    if irev_votes and con:
        cmp = compare(irev_votes, con["votes"])
        status = "contested" if con["contested"] else ("mismatch" if cmp["mismatch"] else "match")
    else:
        cmp = None
        status = "irev_only" if irev_votes else ("contested" if con and con["contested"] else
                                           "citizen_only" if con else "no_data")
    return {
        "pu_code": unit["pu_code"],
        "name": unit.get("name") or f"PU {unit['pu_num']}",
        "lga": unit.get("lga"), "lga_code": unit["lga_code"],
        "ward": unit.get("ward"), "ward_code": unit["ward_code"],
        "lat": unit.get("lat"), "lon": unit.get("lon"),
        "registered": unit.get("registered_voters"),
        "status": status,
        "status_label": STATUS_LABELS[status],
        "irev_votes": irev_votes,
        "citizen_votes": (con or {}).get("votes") or {},
        "uploads": len(subs),
        "supporters": (con or {}).get("supporters", 0),
        "flagged": sum(1 for s in subs if (s.get("trust") or {}).get("verdict") == "suspicious"),
        "irev_issues": len((irev or {}).get("issues") or []),
        "irev_valid": sum((irev_votes or {}).values()),
        "leader_irev": _leader(irev_votes),
        "leader_citizen": _leader((con or {}).get("votes") or {}),
        "gap": sum(abs(r["diff"]) for r in cmp["rows"]) if cmp and cmp["mismatch"] else 0,
        "comment_count": 0,
        "irev_thumb": _thumb_url(unit["pu_code"], irev),
        "photo_thumb": _photo_thumb(con, subs),
        "last_activity": max([as_utc(s.get("published_at") or s.get("created_at")) for s in subs] or [None],
                             key=lambda d: d or datetime.min.replace(tzinfo=timezone.utc)),
    }


_snapshot_cache = {"at": 0.0, "data": None}


def snapshot() -> List[dict]:
    """The state of every polling unit. Cached briefly — every write clears it."""
    if _snapshot_cache["data"] is not None and time.time() - _snapshot_cache["at"] < 30:
        return _snapshot_cache["data"]
    _connect()
    registry = units.all_units()
    irev_map, sub_map, comment_map = {}, {}, {}
    if _irev is not None:
        irev_map = {d["pu_code"]: d for d in _irev.find({}, {"_id": 0, "pu_code": 1, "votes": 1, "total_valid": 1,
                                                             "issues": 1, "image_file": 1, "file_id": 1})}
    if _subs is not None:
        for s in _subs.find({"status": PUBLISHED, "pu_code": {"$ne": None}},
                            {"_id": 0, "ref": 1, "pu_code": 1, "votes": 1, "total_valid": 1, "trust": 1, "file_id": 1,
                             "review": 1, "status": 1, "created_at": 1, "published_at": 1}):
            sub_map.setdefault(s["pu_code"], []).append(s)
    if _comments is not None:
        for c in _comments.aggregate([{"$match": {"hidden": {"$ne": True}}},
                                      {"$group": {"_id": "$pu_code", "n": {"$sum": 1}}}]):
            comment_map[c["_id"]] = c["n"]
    react_map = reaction_counts()
    data = []
    for u in registry:
        state = _unit_state(u, irev_map.get(u["pu_code"]), sub_map.get(u["pu_code"], []))
        state["comment_count"] = comment_map.get(u["pu_code"], 0)
        state.update(react_map.get(u["pu_code"], {"likes": 0, "dislikes": 0}))
        data.append(state)
    _snapshot_cache.update(at=time.time(), data=data)
    return data


def _filter(rows: List[dict], lga: str = "", ward: str = "", status: str = "", party: str = "") -> List[dict]:
    out = [r for r in rows if (not lga or r["lga_code"] == lga) and (not ward or r["ward_code"] == ward)]
    if status == "problems":
        out = [r for r in out if r["status"] in ("mismatch", "contested")]
    elif status == "irev_flagged":
        out = [r for r in out if r.get("irev_issues")]
    elif status:
        out = [r for r in out if r["status"] == status]
    if party:
        out = [r for r in out if party in r["irev_votes"] or party in r["citizen_votes"]]
    return out


def _sum_votes(rows: List[dict], key: str) -> Dict[str, int]:
    total: Dict[str, int] = {}
    for r in rows:
        for p, v in (r.get(key) or {}).items():
            total[p] = total.get(p, 0) + int(v or 0)
    return total


def _rollup(rows: List[dict]) -> dict:
    by_status = {k: 0 for k in STATUS_LABELS}
    for r in rows:
        by_status[r["status"]] += 1
    irev = _sum_votes(rows, "irev_votes")
    citizen = _sum_votes(rows, "citizen_votes")
    compared = [r for r in rows if r["status"] in ("match", "mismatch", "contested")]
    return {
        "units": len(rows),
        "with_irev": sum(1 for r in rows if r["irev_votes"]),
        "with_citizen": sum(1 for r in rows if r["citizen_votes"]),
        "compared": len(compared),
        "by_status": by_status,
        "mismatch": by_status["mismatch"],
        "contested": by_status["contested"],
        "flagged_uploads": sum(r["flagged"] for r in rows),
        "irev_flagged": sum(1 for r in rows if r.get("irev_issues")),
        "irev_valid": sum(r.get("irev_valid") or 0 for r in rows),
        "uploads": sum(r["uploads"] for r in rows),
        "votes_in_question": sum(r["gap"] for r in rows),
        "irev_totals": irev,
        "citizen_totals": citizen,
        # Like-for-like: both sides summed over the same, compared units only.
        "compared_irev": _sum_votes(compared, "irev_votes"),
        "compared_citizen": _sum_votes(compared, "citizen_votes"),
        "leader_irev": _leader(irev),
        "leader_citizen": _leader(citizen),
        "match_rate": round(100 * by_status["match"] / len(compared), 1) if compared else None,
    }


def summary(lga: str = "", ward: str = "", party: str = "", status: str = "") -> dict:
    """Headline numbers for the selected area, plus one row per child area.

    No LGA picked → one row per LGA; an LGA → one row per ward; a ward → one
    row per polling unit. Clicking a row on the dashboard drills one level down.
    """
    rows = _filter(snapshot(), lga=lga, ward=ward, party=party, status=status)
    head = _rollup(rows)
    if ward:
        level = "unit"
        children = [{**{k: r[k] for k in ("pu_code", "name", "status", "status_label", "uploads", "gap",
                                          "leader_irev", "leader_citizen", "comment_count", "irev_issues")},
                     "irev_flagged": int(bool(r["irev_issues"])), "irev_valid": r["irev_valid"],
                     "code": r["pu_code"], "irev_totals": r["irev_votes"], "citizen_totals": r["citizen_votes"],
                     "units": 1, "mismatch": int(r["status"] == "mismatch"),
                     "contested": int(r["status"] == "contested"),
                     "with_irev": int(bool(r["irev_votes"])), "with_citizen": int(bool(r["citizen_votes"]))}
                    for r in rows]
    else:
        level = "ward" if lga else "lga"
        key, name_key = ("ward_code", "ward") if lga else ("lga_code", "lga")
        groups: Dict[str, List[dict]] = {}
        for r in rows:
            groups.setdefault(r[key], []).append(r)
        children = []
        for code, items in sorted(groups.items()):
            roll = _rollup(items)
            children.append({"code": code, "name": items[0][name_key], **{k: roll[k] for k in (
                "units", "with_irev", "with_citizen", "mismatch", "contested", "votes_in_question",
                "irev_totals", "citizen_totals", "leader_irev", "leader_citizen", "match_rate", "uploads",
                "irev_flagged", "irev_valid")}})
    return {"level": level, "totals": head, "children": children}


def list_units(lga: str = "", ward: str = "", status: str = "", party: str = "", q: str = "",
               sort: str = "gap", limit: int = 50, skip: int = 0) -> Tuple[List[dict], int]:
    rows = _filter(snapshot(), lga=lga, ward=ward, status=status, party=party)
    if q:
        needle = q.strip().lower()
        rows = [r for r in rows if needle in f"{r['pu_code']} {r['name']} {r['ward']} {r['lga']}".lower()]
    keyers = {
        "gap": lambda r: (-r["gap"], -r["uploads"], r["pu_code"]),
        "recent": lambda r: -(r["last_activity"].timestamp() if r["last_activity"] else 0),
        "discussed": lambda r: (-r["comment_count"], -r["gap"]),
        "code": lambda r: r["pu_code"],
    }
    if party and sort == "party":
        rows.sort(key=lambda r: -(r["citizen_votes"].get(party) or r["irev_votes"].get(party) or 0))
    else:
        rows.sort(key=keyers.get(sort, keyers["gap"]))
    return rows[skip:skip + limit], len(rows)


def map_points(lga: str = "", ward: str = "", status: str = "", party: str = "") -> List[dict]:
    return [{k: r.get(k) for k in ("pu_code", "name", "lat", "lon", "status", "status_label", "lga", "ward",
                                   "leader_irev", "leader_citizen", "gap", "likes", "dislikes", "comment_count")}
            for r in _filter(snapshot(), lga=lga, ward=ward, status=status, party=party)
            if r.get("lat") is not None]


def unit_detail(pu_code: str) -> Optional[dict]:
    unit = units.get(pu_code)
    if not unit:
        return None
    subs = submissions_for(pu_code)
    irev = irev_for(pu_code)
    state = _unit_state(unit, irev, subs)
    con = consensus(subs)
    state.update(reaction_counts(pu_code))
    return {
        "unit": unit,
        "state": state,
        "irev": irev,
        "consensus": con,
        "comparison": compare((irev or {}).get("votes") or {}, (con or {}).get("votes") or {})
        if irev and con else None,
        "submissions": subs,
    }


def recent_activity(limit: int = 12) -> List[dict]:
    subs = _connect()
    if subs is None:
        return []
    out = []
    try:
        for s in subs.find({"status": PUBLISHED}, {"_id": 0, "ref": 1, "pu_code": 1, "created_at": 1,
                                                   "trust": 1, "disputes": 1, "source": 1}
                           ).sort("created_at", DESCENDING).limit(limit):
            unit = units.get(s["pu_code"]) or {}
            out.append({"kind": "dispute" if s.get("disputes") else "upload", "ref": s["ref"],
                        "pu_code": s["pu_code"], "place": units.label(unit), "at": _iso(s["created_at"]),
                        "verdict": (s.get("trust") or {}).get("verdict"), "source": s.get("source")})
        if _comments is not None:
            for c in _comments.find({"hidden": {"$ne": True}}, {"_id": 0}).sort("created_at", DESCENDING).limit(limit):
                unit = units.get(c["pu_code"]) or {}
                out.append({"kind": "comment", "pu_code": c["pu_code"], "place": units.label(unit),
                            "at": _iso(c["created_at"]), "body": c["body"][:120], "author": c["author_label"]})
    except Exception:
        return []
    out.sort(key=lambda a: a["at"] or "", reverse=True)
    return out[:limit]


# ── Comments ─────────────────────────────────────────────────────────────────

def list_comments(pu_code: str, include_hidden: bool = False) -> List[dict]:
    _connect()
    if _comments is None:
        return []
    query = {"pu_code": pu_code}
    if not include_hidden:
        query["hidden"] = {"$ne": True}
    return list(_comments.find(query, {"_id": 0}).sort("created_at", ASCENDING).limit(300))


def add_comment(pu_code: str, author_ref: str, author_label: str, body: str,
                at: Optional[datetime] = None) -> Optional[dict]:
    _connect()
    if _comments is None or not units.get(pu_code):
        return None
    comment = {
        "comment_id": uuid.uuid4().hex,
        "pu_code": pu_code,
        "author_ref": author_ref,
        "author_label": author_label[:60],
        "body": scrub_text(body.strip())[:800],
        "hidden": False,
        "created_at": at or _now(),
    }
    _comments.insert_one(dict(comment))
    _invalidate()
    return comment


# ── 👍 / 👎 on a polling unit: one per visitor, no login ──────────────────────

def reaction_counts(pu_code: Optional[str] = None) -> dict:
    """{pu_code: {"likes": n, "dislikes": n}}, or one unit's counts when pu_code is given."""
    _connect()
    out = {}
    if _reactions is not None:
        match = {"pu_code": pu_code} if pu_code else {}
        for r in _reactions.aggregate([{"$match": match},
                                       {"$group": {"_id": {"pu": "$pu_code", "k": "$kind"}, "n": {"$sum": 1}}}]):
            row = out.setdefault(r["_id"]["pu"], {"likes": 0, "dislikes": 0})
            row["likes" if r["_id"]["k"] == "up" else "dislikes"] += r["n"]
    return out.get(pu_code, {"likes": 0, "dislikes": 0}) if pu_code else out


def react(pu_code: str, voter: str, kind: str) -> Optional[dict]:
    """Set (or clear, with kind="") this visitor's reaction to a polling unit's result."""
    _connect()
    if _reactions is None or not units.get(pu_code) or kind not in ("up", "down", ""):
        return None
    if kind:
        _reactions.update_one({"pu_code": pu_code, "voter": voter},
                              {"$set": {"kind": kind, "at": _now()}}, upsert=True)
    else:
        _reactions.delete_one({"pu_code": pu_code, "voter": voter})
    _invalidate()
    return reaction_counts(pu_code)


def hide_comment(comment_id: str, hidden: bool = True) -> bool:
    _connect()
    if _comments is None:
        return False
    found = _comments.update_one({"comment_id": comment_id}, {"$set": {"hidden": hidden}}).matched_count > 0
    _invalidate()
    return found


# ── Serialisation ────────────────────────────────────────────────────────────

def sub_json(sub: dict, public: bool = True) -> dict:
    out = {k: v for k, v in sub.items() if k not in ("_id",)}
    for key in ("created_at", "published_at"):
        out[key] = _iso(sub.get(key))
    if isinstance(sub.get("review"), dict):
        out["review"] = {**sub["review"], "at": _iso(sub["review"].get("at"))}
        if public:
            out["review"].pop("by", None)
    if public:
        out.pop("reporter_ref", None)
        out.pop("sub_id", None)
        if isinstance(sub.get("location"), dict):      # only whether it was sent on site
            out["location"] = {"on_site": bool(sub["location"].get("on_site"))}
        if isinstance(out.get("reading"), dict):     # how a sheet was read is internal
            out["reading"] = {k: v for k, v in out["reading"].items() if k not in ("reader", "ocr_text")}
    out["counts"] = counts(sub)
    return out


def comment_json(c: dict, public: bool = True) -> dict:
    out = {k: v for k, v in c.items() if not (public and k == "author_ref")}
    out["created_at"] = _iso(c.get("created_at"))
    return out


def state_json(state: dict) -> dict:
    return {**state, "last_activity": _iso(state.get("last_activity"))}


def party_meta() -> List[dict]:
    """Every party on the sheets, biggest first. Nothing is assumed about the ballot."""
    totals: Dict[str, int] = {}
    for r in snapshot():
        for p, v in list(r["irev_votes"].items()) + list(r["citizen_votes"].items()):
            totals[p] = totals.get(p, 0) + int(v or 0)
    return [{"key": p.key, "name": p.name, "color": p.color}
            for p in [get_party(k) for k in sorted(totals, key=lambda k: (-totals[k], k))]]
