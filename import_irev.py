"""
Load IReV result sheets into Eagle Eye.

    python import_irev.py data/irev            # read every sheet with AI, save to the database
    python import_irev.py data/irev --limit 20

For every image in the folder:
  1. the AI reads it (the same reader citizens' photos go through) and the
     reading is cached in readings.json, so a sheet is only ever read once,
  2. the polling unit is registered with its real name, ward and LGA,
  3. the image is stored EXACTLY as IReV served it, byte for byte, as INEC's
     official copy for that unit.

The app calls `load_folder` on start-up too, so with the in-memory database the
dashboard comes up with every sheet already read.
"""

import argparse
import asyncio
import csv
import json
import logging
import os
import sys

from dotenv import load_dotenv

load_dotenv()

import results  # noqa: E402
import units  # noqa: E402
import vision  # noqa: E402

logger = logging.getLogger(__name__)
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def _manifest(folder: str) -> dict:
    path = os.path.join(folder, "manifest.csv")
    if not os.path.exists(path):
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {row["image_file"]: row for row in csv.DictReader(f)}


def _cache_path(folder: str) -> str:
    return os.path.join(folder, "readings.json")


def _load_cache(folder: str) -> dict:
    try:
        with open(_cache_path(folder), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cache(folder: str, cache: dict) -> None:
    tmp = _cache_path(folder) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f)
    os.replace(tmp, _cache_path(folder))


def _content_type(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    return {".png": "image/png", ".webp": "image/webp"}.get(ext, "image/jpeg")


def store_one(folder: str, name: str, row: dict, reading: dict, centers: dict, state: str) -> str:
    """Register the unit and save INEC's copy. Returns the PU code, or ""."""
    code = row.get("pu_code") or reading.get("pu_code") or units.find_code(name)
    if not code:
        return ""
    lga_name = units.nice(row.get("lga") or reading.get("lga") or "")
    parts = units.split_code(code)
    if lga_name and parts["lga_code"] not in centers:
        centers[parts["lga_code"]] = units.lga_center(lga_name, state) if state else None
    center = centers.get(parts["lga_code"])
    existing = units.get(code) or {}
    lat, lon = (existing.get("lat"), existing.get("lon"))
    if lat is None and center:
        lat, lon = units.spot(code, center)
    units.upsert(code, lga=lga_name or None, ward=units.nice(row.get("ward") or reading.get("ward") or "") or None,
                 name=units.nice(row.get("pu_name") or reading.get("polling_unit") or "") or None,
                 registered_voters=reading.get("registered_voters"), lat=lat, lon=lon,
                 geo=existing.get("geo") or ("lga" if center else None), source="irev")
    # The image stays on disk exactly as IReV served it and is sent as-is.
    results.save_irev(code, file_id=None, reading=reading, image_url=row.get("image_url", ""),
                      irev_id=row.get("irev_id", ""), image_file=name)
    return code


def _off(reading: dict) -> bool:
    """Party votes don't add up to the total, and no second look has been tried."""
    r = vision.reconcile(reading)
    votes, valid = r.get("votes") or {}, r.get("total_valid_votes")
    return bool(votes) and valid is not None and sum(votes.values()) != valid and not r.get("second_look")


async def load_folder(folder: str, read_missing: bool = True, limit: int = 0, concurrency: int = 3,
                      progress=print, recheck: bool = False) -> int:
    """Import a folder of IReV sheets. Returns how many units were stored."""
    meta_path = os.path.join(folder, "election.json")
    election = {}
    if os.path.exists(meta_path):
        with open(meta_path, encoding="utf-8") as f:
            election = json.load(f)
        units.save_election(election)
    state = units.election().get("state") or election.get("state", "")

    manifest = _manifest(folder)
    files = sorted(manifest) if manifest else sorted(
        f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in IMAGE_EXT)
    files = [f for f in files if os.path.exists(os.path.join(folder, f))]
    if limit:
        files = files[:limit]
    cache = _load_cache(folder)
    centers: dict = {}
    sem = asyncio.Semaphore(concurrency)
    stored = 0

    async def read(name: str):
        async with sem:
            with open(os.path.join(folder, name), "rb") as f:
                data = f.read()
            reading = await vision.read_sheet(data, "Official copy published by INEC on IReV.")
            if reading.get("ok"):
                if name in cache and not reading.get("second_look"):
                    reading["second_look"] = "still_off"
                cache[name] = reading
                _save_cache(folder, cache)
            return name, reading

    todo = [f for f in files if f not in cache or (recheck and _off(cache[f]))]
    if todo and read_missing:
        progress(f"Reading {len(todo)} sheets with AI ({len(files) - len(todo)} already read)…")
        for coro in asyncio.as_completed([read(f) for f in todo]):
            name, reading = await coro
            votes = reading.get("votes") or {}
            top = ", ".join(f"{p} {v}" for p, v in sorted(votes.items(), key=lambda kv: -kv[1])[:3])
            progress(f"  {'✓' if reading.get('ok') else '✗'} {name}  {top or reading.get('error', '')}")

    for name in files:
        reading = cache.get(name)
        if not reading:
            continue
        reading = vision.reconcile(reading)
        if store_one(folder, name, manifest.get(name, {}), reading, centers, state):
            stored += 1
    progress(f"Stored {stored} IReV units.")
    return stored


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--recheck", action="store_true", help="re-read sheets whose votes don't add up")
    args = ap.parse_args()
    if not os.path.isdir(args.folder):
        sys.exit(f"No folder {args.folder}")
    asyncio.run(load_folder(args.folder, limit=args.limit, recheck=args.recheck))
