"""
Download a SAMPLE of real result sheets from INEC's IReV: a few polling units
from every LGA, enough to show how Eagle Eye works. It does not mirror the
whole election.

    python fetch_irev.py https://irev.inecnigeria.org/elections/<id>      # 3 units per LGA
    python fetch_irev.py <id> --per-lga 5
    python import_irev.py data/irev         # then read them into Eagle Eye

It walks the same public pages the IReV website shows, LGA → ward →
polling units, and saves each unit's result-sheet image as
data/irev/<pu_code>.<ext>, plus data/irev/manifest.csv with the unit names.
It waits between requests so it doesn't hammer INEC's servers.

If IReV changes its API, or asks for a login, download a few sheets by hand
from https://irev.inecnigeria.org (open a unit, then "Download"), save them in
data/irev/, and run import_irev.py. The importer reads the codes off the
sheets themselves, so file names don't matter.
"""

import argparse
import csv
import json
import os
import re
import sys
import time

import requests
from dotenv import load_dotenv

load_dotenv()

API = os.getenv("IREV_API", "https://dolphin-app-sleqh.ondigitalocean.app/api/v1/").rstrip("/") + "/"
HEADERS = {"User-Agent": "EagleEye/1.0 (election-results sample; contact via project README)",
           "Accept": "application/json"}


def get(path: str, params: dict = None) -> dict:
    for attempt in range(3):
        try:
            r = requests.get(API + path, params=params or {}, headers=HEADERS, timeout=40)
            if r.status_code == 401:
                sys.exit("IReV asked for a login. Download a few sheets by hand instead (see the top of this file).")
            r.raise_for_status()
            body = r.json()
            if body.get("success") is False:
                raise RuntimeError(body.get("message") or "IReV said no")
            return body
        except Exception as e:
            print(f"  ! {path} attempt {attempt + 1}: {e}")
            time.sleep(3 * (attempt + 1))
    return {}


def pu_code_of(item: dict) -> str:
    raw = (item.get("polling_unit") or {}).get("pu_code") or item.get("pu_code") or ""
    parts = re.findall(r"\d+", raw)
    if len(parts) >= 4:
        s, l, w, p = parts[-4:]
        return f"{int(s):02d}-{int(l):02d}-{int(w):02d}-{int(p):03d}"
    return ""


def doc_url(item: dict) -> str:
    doc = item.get("document") or {}
    return doc.get("url") or doc.get("document_url") or ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("election", nargs="?", default=os.getenv("IREV_ELECTION", ""),
                    help="IReV election URL or id (any election, any state)")
    ap.add_argument("--per-lga", type=int, default=3, help="polling units to fetch from each LGA")
    ap.add_argument("--out", default=os.path.join("data", "irev"))
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    args = ap.parse_args()
    election = election_id(args.election)
    os.makedirs(args.out, exist_ok=True)
    manifest_path = os.path.join(args.out, "manifest.csv")
    fields = ["pu_code", "lga", "ward", "pu_name", "image_file", "image_url", "irev_id"]
    have = set()
    if os.path.exists(manifest_path):
        with open(manifest_path, newline="", encoding="utf-8") as f:
            have = {row["pu_code"] for row in csv.DictReader(f)}
    manifest = open(manifest_path, "a", newline="", encoding="utf-8")
    writer = csv.DictWriter(manifest, fieldnames=fields)
    if not have:
        writer.writeheader()

    lgas = get(f"elections/{election}/lga").get("data") or []
    print(f"IReV election {election}: {len(lgas)} LGAs")
    saved = 0
    for entry in lgas:
        lga = entry.get("lga") or {}
        print(f"\n▶ {lga.get('name')} (LGA {lga.get('code')})")
        got = 0
        # The LGA list already carries each LGA's wards.
        for ward in sorted(entry.get("wards") or [], key=lambda w: w.get("code") or ""):
            if got >= args.per_lga:
                break
            time.sleep(args.delay)
            body = get(f"elections/{election}/pus", {"election": election, "ward": ward.get("_id")})
            if body.get("election") and not os.path.exists(os.path.join(args.out, "election.json")):
                with open(os.path.join(args.out, "election.json"), "w", encoding="utf-8") as f:
                    json.dump(election_meta(body["election"], entry.get("state") or {}, election), f, indent=2)
            # At most two units per ward, so the sample spreads across wards.
            for item in [p for p in body.get("data") or [] if doc_url(p)][:2]:
                if got >= args.per_lga:
                    break
                code, url = pu_code_of(item), doc_url(item)
                if not code:
                    continue
                ext = os.path.splitext(url.split("?")[0])[1].lower() or ".jpg"
                path = os.path.join(args.out, f"{code}{ext}")
                if code in have:
                    got += 1
                    continue
                if not os.path.exists(path):
                    time.sleep(args.delay)
                    try:
                        img = requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=90)
                        img.raise_for_status()
                    except Exception as e:
                        print(f"  ! image for {code}: {e}")
                        continue
                    with open(path, "wb") as f:      # saved exactly as IReV serves it
                        f.write(img.content)
                pu = item.get("polling_unit") or {}
                writer.writerow({
                    "pu_code": code, "lga": lga.get("name", ""), "ward": ward.get("name", ""),
                    "pu_name": pu.get("name") or item.get("name") or "", "image_file": os.path.basename(path),
                    "image_url": url, "irev_id": item.get("_id", ""),
                })
                manifest.flush()                     # an interrupted run keeps what it fetched
                have.add(code)
                got += 1
                saved += 1
                print(f"  ✓ {code} {pu.get('name') or ''}")
    manifest.close()
    print(f"\nRecorded {saved} sheets in {args.out}. Next: python import_irev.py {args.out}")


def election_id(value: str) -> str:
    """Accept an IReV election id or the URL of its page."""
    match = re.search(r"[0-9a-f]{24}", value or "")
    if not match:
        sys.exit("Give the IReV election id or URL, e.g. https://irev.inecnigeria.org/elections/<id>")
    return match.group(0)


def election_meta(e: dict, state: dict, eid: str) -> dict:
    """What the dashboard needs to know about the election, straight from IReV."""
    return {
        "irev_id": eid,
        "name": e.get("full_name") or "",
        "date": (e.get("election_date") or "")[:10],
        "state": (state.get("name") or "").title(),
        "state_code": state.get("code") or "",
        "irev_url": f"https://irev.inecnigeria.org/elections/{eid}",
    }


if __name__ == "__main__":
    main()
