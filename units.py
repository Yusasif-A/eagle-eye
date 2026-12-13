"""
The polling-unit registry: State → LGA → Ward (Registration Area) → Polling Unit,
and the election being watched.

Every result hangs off a polling-unit code in INEC's own format, the four codes
printed at the top of every EC8A:

    29 - 30 - 01 - 016
    │    │    │    └─ polling unit (3 digits)
    │    │    └────── ward / registration area (2 digits)
    │    └─────────── LGA (2 digits)
    └──────────────── state (2 digits)

Nothing here is specific to one state. The units, their names and the election
come from the IReV import; an LGA's map position is looked up once by name
(OpenStreetMap) and cached. A sheet naming a unit we have not seen adds it, so
a citizen upload is never refused because the registry is incomplete.
"""

import logging
import math
import re
from difflib import SequenceMatcher
from typing import Dict, List, Optional

import requests
from pymongo import ASCENDING

import db as database

logger = logging.getLogger(__name__)

_units = _places = _election = None
_connected = False


def _connect():
    global _units, _places, _election, _connected
    if _connected:
        return _units
    _connected = True
    db = database.get_db()
    if db is None:
        return None
    try:
        _units = db.get_collection("polling_units")
        _units.create_index([("pu_code", ASCENDING)], unique=True)
        _units.create_index([("lga_code", ASCENDING), ("ward_code", ASCENDING)])
        _places = db.get_collection("places")
        _election = db.get_collection("election")
    except Exception as e:
        logger.error(f"❌ Registry DB connection failed: {e}")
        _units = None
    return _units


# ── The election ─────────────────────────────────────────────────────────────

def election() -> dict:
    """The election being watched, as recorded by the IReV import."""
    _connect()
    doc = (_election.find_one({"_id": "current"}, {"_id": 0}) if _election is not None else None) or {}
    name = doc.get("name") or "Election results"
    return {
        "name": name,
        "short": doc.get("short") or name,
        "date": doc.get("date") or "",
        "state": doc.get("state") or "",
        "state_code": doc.get("state_code") or "",
        "irev_url": doc.get("irev_url") or "https://irev.inecnigeria.org",
    }


def save_election(meta: dict) -> None:
    _connect()
    if _election is None:
        return
    name = meta.get("name") or ""
    # "Governorship election - 2026-08-15 - OSUN" → "Osun Governorship Election 2026"
    m = re.match(r"(?i)\s*(.+?)\s*-\s*(\d{4})-\d\d-\d\d\s*-\s*(.+)$", name)
    if m:
        kind, year, place = m.groups()
        name = f"{place.title()} {kind.title()} {year}"
        # The date in IReV's own name is the local polling day (the timestamp is UTC).
        day = re.search(r"\d{4}-\d\d-\d\d", meta.get("name") or "")
        meta = {**meta, "date": day.group(0) if day else meta.get("date") or "",
                "short": f"{place.title()} {kind.split()[0].title()} {year}"}
    _election.update_one({"_id": "current"}, {"$set": {**meta, "name": name}}, upsert=True)


# ── Names ────────────────────────────────────────────────────────────────────

_ROMAN = {"I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"}
_KEEP = {"LA", "L.A.", "UMC", "CAC", "C.A.C.", "AUD", "A.U.D.", "NUD", "N.U.D", "LGEA", "ECWA", "RCM", "U.N.A.",
         "D.C.", "PRY.", "O/S", "LG", "L.G.", "UPE", "CMS", "ADS", "M/S", "UNA"}


def nice(name: str) -> str:
    """'ATAOJA 'A'' → "Ataoja 'A'", keeping roman numerals and initials upper case."""
    out = []
    for word in (name or "").split():
        bare = word.strip("(),'`\"")
        if bare.upper() in _ROMAN or bare.upper() in _KEEP or (len(bare) <= 3 and "." in bare) or len(bare) == 1:
            out.append(word.upper() if bare.upper() != "PRY." else "Pry.")
        else:
            out.append(word.capitalize() if not word[:1] in "('\"" else word[0] + word[1:].capitalize())
    return " ".join(out).replace("`", "").strip()


# ── Codes ────────────────────────────────────────────────────────────────────

_CODE_RE = re.compile(r"\b(\d{1,2})\s*[-/.\s]\s*(\d{1,2})\s*[-/.\s]\s*(\d{1,2})\s*[-/.\s]\s*(\d{1,3})\b")


def make_code(state: str, lga: str, ward: str, pu: str) -> str:
    return f"{int(state):02d}-{int(lga):02d}-{int(ward):02d}-{int(pu):03d}"


def find_code(text: str) -> Optional[str]:
    """'29-30-01-016', '29/30/01/16' or '29 30 01 016' in a message or file name."""
    match = _CODE_RE.search(text or "")
    if not match:
        return None
    try:
        return make_code(*match.groups())
    except ValueError:
        return None


def split_code(code: str) -> dict:
    s, l, w, p = code.split("-")
    return {"state_code": s, "lga_code": l, "ward_code": w, "pu_num": p}


# ── Places (map positions, looked up once) ───────────────────────────────────

def lga_center(lga_name: str, state: str) -> Optional[tuple]:
    """Where an LGA is, from OpenStreetMap, cached in the database."""
    _connect()
    key = f"{lga_name}|{state}".lower()
    if _places is not None:
        hit = _places.find_one({"_id": key})
        if hit:
            return (hit["lat"], hit["lon"]) if hit.get("lat") is not None else None
    found = None
    for query in (f"{lga_name} Local Government Area, {state} State, Nigeria", f"{lga_name}, {state} State, Nigeria"):
        try:
            r = requests.get("https://nominatim.openstreetmap.org/search",
                             params={"q": query, "format": "json", "limit": 1, "countrycodes": "ng"},
                             headers={"User-Agent": "EagleEye/1.0 (election results map)"}, timeout=20)
            rows = r.json() if r.ok else []
            if rows:
                found = (float(rows[0]["lat"]), float(rows[0]["lon"]))
                break
        except Exception as e:
            logger.warning(f"Map lookup failed for {lga_name}: {e}")
    if _places is not None:
        _places.update_one({"_id": key}, {"$set": {"lat": found[0] if found else None,
                                                    "lon": found[1] if found else None}}, upsert=True)
    return found


def spot(code: str, center: tuple) -> tuple:
    """A stable spot near the LGA centre until the unit's own coordinates are known."""
    import hashlib
    h = hashlib.sha256(code.encode()).digest()
    return round(center[0] + (h[0] / 255 - 0.5) * 0.1, 5), round(center[1] + (h[1] / 255 - 0.5) * 0.1, 5)


# ── Writing ──────────────────────────────────────────────────────────────────

def upsert(pu_code: str, **fields) -> Optional[dict]:
    """Create or fill in one polling unit. Empty values never overwrite known ones."""
    units = _connect()
    if units is None:
        return None
    doc = {"pu_code": pu_code, **split_code(pu_code)}
    doc.update({k: v for k, v in fields.items() if v not in (None, "", [])})
    try:
        units.update_one({"pu_code": pu_code}, {"$set": doc}, upsert=True)
    except Exception as e:
        logger.error(f"❌ Could not save polling unit {pu_code}: {e}")
        return None
    unit = get(pu_code)
    if unit and not unit.get("ward"):
        units.update_one({"pu_code": pu_code}, {"$set": {"ward": f"Ward {unit['ward_code']}"}})
        unit["ward"] = f"Ward {unit['ward_code']}"
    return unit


def ensure_from_reading(reading: dict) -> Optional[dict]:
    code = reading.get("pu_code")
    if not code:
        return None
    existing = get(code)
    if existing:
        return existing
    lga = next((u.get("lga") for u in all_units() if u["lga_code"] == split_code(code)["lga_code"]), None)
    return upsert(code, lga=lga or nice(reading.get("lga") or ""), ward=nice(reading.get("ward") or ""),
                  name=nice(reading.get("polling_unit") or ""), source="sheet")


# ── Reading ──────────────────────────────────────────────────────────────────

def get(pu_code: str) -> Optional[dict]:
    units = _connect()
    if units is None or not pu_code:
        return None
    try:
        return units.find_one({"pu_code": pu_code}, {"_id": 0})
    except Exception:
        return None


def all_units() -> List[dict]:
    units = _connect()
    if units is None:
        return []
    try:
        return list(units.find({}, {"_id": 0}).sort("pu_code", ASCENDING))
    except Exception:
        return []


def lgas() -> List[dict]:
    groups: Dict[str, dict] = {}
    for u in all_units():
        g = groups.setdefault(u["lga_code"], {"code": u["lga_code"], "name": u.get("lga") or f"LGA {u['lga_code']}",
                                              "wards": set(), "units": 0})
        g["wards"].add(u["ward_code"])
        g["units"] += 1
    return [{**g, "wards": len(g["wards"])} for g in sorted(groups.values(), key=lambda g: g["name"])]


def wards(lga_code: str) -> List[dict]:
    groups: Dict[str, dict] = {}
    for u in all_units():
        if u["lga_code"] == lga_code:
            g = groups.setdefault(u["ward_code"], {"code": u["ward_code"], "name": u.get("ward"), "units": 0})
            g["units"] += 1
    return sorted(groups.values(), key=lambda w: w["code"])


def units_in(lga_code: str = "", ward_code: str = "") -> List[dict]:
    return [u for u in all_units()
            if (not lga_code or u["lga_code"] == lga_code) and (not ward_code or u["ward_code"] == ward_code)]


def _km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0 * math.asin(math.sqrt(a))


def nearest(lat: float, lon: float, limit: int = 8) -> List[dict]:
    """Units near a shared WhatsApp pin.

    IReV publishes no coordinates for polling units, so until a unit has its own
    the nearest LGA is found from its centre and that LGA's units are offered.
    """
    located = [u for u in all_units() if u.get("lat") is not None]
    if not located:
        return []
    exact = [u for u in located if u.get("geo") == "exact"]
    pool = exact if exact else located
    for u in pool:
        u["distance_km"] = round(_km(lat, lon, u["lat"], u["lon"]), 1)
    pool.sort(key=lambda u: u["distance_km"])
    if exact:
        return pool[:limit]
    lga = pool[0]["lga_code"]
    for u in pool:
        u.pop("distance_km", None)
    return [u for u in pool if u["lga_code"] == lga][:limit]


def site_check(unit: dict, lat: float, lon: float) -> dict:
    """Was a shared WhatsApp location at this polling unit?

    IReV gives no unit coordinates, so unless a unit has exact ones this checks
    the unit's area (its LGA) rather than the building itself.
    """
    if unit.get("geo") == "exact" and unit.get("lat") is not None:
        km = _km(lat, lon, unit["lat"], unit["lon"])
        return {"on_site": km <= 1.0, "km": round(km, 1), "basis": "unit"}
    center = lga_center(unit.get("lga") or "", election().get("state") or "") if unit.get("lga") else None
    if not center and unit.get("lat") is not None:
        center = (unit["lat"], unit["lon"])
    if not center:
        return {"on_site": False, "km": None, "basis": "unknown"}
    km = _km(lat, lon, center[0], center[1])
    return {"on_site": km <= 15.0, "km": round(km, 1), "basis": "area"}


def search(text: str, limit: int = 8) -> List[dict]:
    needle = (text or "").strip().lower()
    if len(needle) < 3:
        return []
    scored = []
    for u in all_units():
        hay = f"{u.get('name', '')} {u.get('ward', '')} {u.get('lga', '')}".lower()
        score = 1.0 if needle in hay else SequenceMatcher(None, needle, (u.get("name") or "").lower()).ratio()
        if score >= 0.55:
            scored.append((score, u))
    scored.sort(key=lambda s: -s[0])
    return [u for _, u in scored[:limit]]


def resolve(reading: dict) -> Optional[dict]:
    """The unit a sheet belongs to, from the codes printed on it. Codes beat names:
    names are handwritten and abbreviated, the boxed digits are not."""
    code = reading.get("pu_code")
    if not code:
        return None
    state_code = election().get("state_code")
    if state_code and split_code(code)["state_code"] != f"{int(state_code):02d}":
        return None
    known = get(code)
    if known:
        return known
    # A code we don't know is more often a misread box than a new unit. Only
    # add it when we know nothing about that ward yet; otherwise the citizen
    # is asked to confirm the unit.
    parts = split_code(code)
    if parts["pu_num"] != "000" and not units_in(parts["lga_code"], parts["ward_code"]):
        return ensure_from_reading(reading)
    return None


def label(unit: Optional[dict]) -> str:
    if not unit:
        return ""
    return f"{unit.get('name') or 'PU ' + unit['pu_num']} · {unit.get('ward')} · {unit.get('lga')} LGA"
