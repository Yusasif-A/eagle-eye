"""
Demo community uploads, for showing Eagle Eye before real voters have sent anything.

    python seed_demo.py            # add demo citizen uploads to the IReV units already imported
    python seed_demo.py --reset    # remove the demo uploads and demo comments again
    DEMO_UPLOADS=true python app.py  # same, when the app starts

Only the community side is invented. INEC's IReV sheets are never touched. Every
demo upload is drawn here, stamped "DEMO DATA", stored with source="demo" and
labelled as a demo on the dashboard, so it can't be mistaken for a real photo.
Most demo copies agree with IReV; a few disagree, dispute each other, or are
fakes (AI-made or edited) to show the checks at work.
"""

import argparse
import io
import os
import random
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

load_dotenv()

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

import forensics  # noqa: E402
import results  # noqa: E402
import units  # noqa: E402
import vision  # noqa: E402

rng = random.Random(2026)

PU_NAMES = ["L.A. Primary School", "Town Hall", "Oja Oba Open Space", "Methodist Primary School",
            "Baptist Day School", "Health Centre", "Community High School", "Oke-Ola Open Space",
            "Ansar-Ud-Deen Primary School", "St. Peter's Anglican School", "Market Square",
            "Palace Frontage", "C.A.C. Grammar School", "Front of Baale's House", "Motor Park"]


def election_day() -> datetime:
    try:
        return datetime.fromisoformat(units.election()["date"]).replace(hour=15, minute=30, tzinfo=timezone.utc)
    except Exception:
        return datetime.now(timezone.utc) - timedelta(days=1)

COMMENTS_MISMATCH = [
    "I was at this unit when the result was announced. The sheet pasted on the wall is the citizen copy here.",
    "Why is the IReV upload different from what the presiding officer read out?",
    "Our party agent has the same figures as the citizen upload. INEC should explain this.",
    "The IReV image for this unit looks like a different handwriting.",
    "Please everyone at this PU, upload your own photo so we can confirm.",
]
COMMENTS_GENERAL = [
    "Peaceful voting here, BVAS worked well.",
    "Collation started late but result was pasted by 4pm.",
    "Confirmed. Same figures as my photo.",
    "Thank you Eagle Eye, this is how we protect our votes.",
]


# ── Fonts ────────────────────────────────────────────────────────────────────

from functools import lru_cache  # noqa: E402


@lru_cache(maxsize=64)
def _font(candidates, size):
    for name in candidates:
        for folder in ("", "C:/Windows/Fonts/", "/usr/share/fonts/truetype/dejavu/", "/usr/share/fonts/TTF/"):
            try:
                return ImageFont.truetype(folder + name, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def fonts():
    return {
        "bold": lambda s: _font(("arialbd.ttf", "DejaVuSans-Bold.ttf"), s),
        "reg": lambda s: _font(("arial.ttf", "DejaVuSans.ttf"), s),
        "hand": lambda s: _font(("segoepr.ttf", "Inkfree.ttf", "comic.ttf", "DejaVuSans-Oblique.ttf"), s),
    }


F = fonts()

_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
         "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def in_words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")
    if n < 1000:
        rest = n % 100
        return _ONES[n // 100] + " hundred" + (" and " + in_words(rest) if rest else "")
    return in_words(n // 1000) + " thousand" + (" " + in_words(n % 1000) if n % 1000 else "")


def render_sheet(unit: dict, votes: dict, summary: dict, *, photo: bool, smudge: bool = False) -> bytes:
    """Draw an EC8A-style result sheet. `photo` tilts it onto a table like a phone shot."""
    W, H = 1240, 1754
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    green, red, ink, blue = (18, 120, 60), (200, 30, 40), (30, 30, 30), (25, 45, 160)

    d.text((W // 2 + 60, 70), "INDEPENDENT NATIONAL ELECTORAL COMMISSION", fill=green, font=F["bold"](34), anchor="mm")
    d.text((W // 2 + 60, 130), "STATEMENT OF POLL RESULT FROM POLLING UNIT", fill=red, font=F["bold"](30), anchor="mm")
    d.text((W // 2, 180), units.election()["name"].upper()[:60], fill=ink, font=F["bold"](24), anchor="mm")
    d.rectangle((1000, 215, 1190, 255), outline=ink, width=2)
    d.text((1095, 235), "FORM EC8A", fill=ink, font=F["bold"](22), anchor="mm")
    d.ellipse((40, 40, 140, 140), outline=green, width=4)
    d.text((90, 90), "INEC", fill=green, font=F["bold"](26), anchor="mm")

    parts = units.split_code(unit["pu_code"])
    rows = [("State", (units.election()["state"] or "").upper(), parts["state_code"]),
            ("Local Government Area", (unit.get("lga") or "").upper(), parts["lga_code"]),
            ("Registration Area", (unit.get("ward") or "").upper(), parts["ward_code"]),
            ("Polling Unit", (unit.get("name") or "").upper(), parts["pu_num"])]
    y = 300
    for label, value, code in rows:
        d.text((60, y), label, fill=ink, font=F["reg"](22))
        d.text((300, y - 2), value[:24], fill=blue, font=F["hand"](22))
        d.line((290, y + 26, 600, y + 26), fill=(150, 150, 150), width=1)
        for i, ch in enumerate(code):
            x = 620 + i * 42
            d.rectangle((x, y - 8, x + 38, y + 34), outline=ink, width=2)
            d.text((x + 19, y + 13), ch, fill=ink, font=F["bold"](26), anchor="mm")
        y += 70

    box = [("#1 Voters on the Register", summary["registered"]), ("#2 Accredited Voters", summary["accredited"]),
           ("#5 Spoiled Ballot Papers", summary["spoiled"]), ("#6 Rejected Ballots", summary["rejected"]),
           ("#7 Total Valid Votes", summary["valid"]), ("#8 Total Used Ballot Papers", summary["used"])]
    y = 290
    for label, value in box:
        d.rectangle((790, y, 1190, y + 48), outline=ink, width=2)
        d.line((1080, y, 1080, y + 48), fill=ink, width=2)
        d.text((800, y + 24), label, fill=ink, font=F["reg"](17), anchor="lm")
        d.text((1135, y + 24), str(value), fill=blue, font=F["hand"](26), anchor="mm")
        y += 48

    top = 610
    cols = [60, 120, 320, 520, 900, 1190]
    d.rectangle((cols[0], top, cols[-1], top + 60), outline=ink, width=2)
    for x in cols[1:-1]:
        d.line((x, top, x, top + 60), fill=ink, width=2)
    for text, a, b in (("S/N", 0, 1), ("Political Party", 1, 2), ("Votes in Figures", 2, 3),
                       ("Votes in Words", 3, 4), ("Agent Signature", 4, 5)):
        d.text(((cols[a] + cols[b]) // 2, top + 30), text, fill=ink, font=F["bold"](19), anchor="mm")
    y = top + 60
    parties = list(votes)[:15]
    row_h = min(62, 860 // max(len(parties), 1))
    for i, party in enumerate(parties):
        d.rectangle((cols[0], y, cols[-1], y + row_h), outline=ink, width=2)
        for x in cols[1:-1]:
            d.line((x, y, x, y + row_h), fill=ink, width=2)
        d.text(((cols[0] + cols[1]) // 2, y + row_h // 2), str(i + 1), fill=ink, font=F["reg"](20), anchor="mm")
        d.text(((cols[1] + cols[2]) // 2, y + row_h // 2), party, fill=ink, font=F["bold"](22), anchor="mm")
        v = votes.get(party, 0)
        d.text(((cols[2] + cols[3]) // 2, y + row_h // 2), f"{v:03d}", fill=blue, font=F["hand"](30), anchor="mm")
        d.text((cols[3] + 16, y + row_h // 2), in_words(v).upper()[:28], fill=blue, font=F["hand"](20), anchor="lm")
        if rng.random() < 0.6:
            sx = cols[4] + 40 + rng.randint(0, 120)
            d.line((sx, y + 40, sx + 60, y + 18, sx + 110, y + 38), fill=blue, width=2)
        y += row_h
    d.rectangle((cols[0], y, cols[-1], y + row_h), outline=ink, width=2)
    d.text((cols[1] + 10, y + row_h // 2), "TOTAL VALID VOTES", fill=ink, font=F["bold"](20), anchor="lm")
    d.text(((cols[2] + cols[3]) // 2, y + row_h // 2), str(summary["valid"]), fill=blue, font=F["hand"](30), anchor="mm")

    y += 120
    d.text((60, y), "I hereby certify that the information contained here is a true and accurate account",
           fill=ink, font=F["reg"](20))
    d.text((60, y + 30), "of votes cast in this Polling Unit.", fill=ink, font=F["reg"](20))
    d.line((640, y + 130, 1100, y + 130), fill=ink, width=1)
    d.line((700, y + 110, 760, y + 80, 820, y + 118, 900, y + 90), fill=blue, width=3)
    d.text((870, y + 150), "Signature/Stamp of Presiding Officer", fill=ink, font=F["reg"](18), anchor="mm")
    d.ellipse((380, y + 70, 540, y + 190), outline=(120, 40, 150), width=4)
    d.text((460, y + 130), "INEC\nPO STAMP", fill=(120, 40, 150), font=F["bold"](18), anchor="mm", align="center")

    if smudge:
        for _ in range(3):
            x0, y0 = rng.randint(340, 480), rng.randint(top + 80, top + 600)
            d.rectangle((x0, y0, x0 + 90, y0 + 40), fill=(250, 250, 250))
            d.text((x0 + 45, y0 + 20), f"{rng.randint(100, 400)}", fill=(10, 10, 10), font=F["bold"](30), anchor="mm")

    # Work at 60% from here on: plenty for a screen, and seeding stays fast.
    W, H = int(W * 0.6), int(H * 0.6)
    img = img.resize((W, H), Image.BILINEAR)
    # Unmissable demo stamp.
    mark = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    md = ImageDraw.Draw(mark)
    md.text((W // 2, H // 2), "DEMO DATA", fill=(220, 40, 40, 70), font=F["bold"](114), anchor="mm")
    mark = mark.rotate(32, resample=Image.BILINEAR)
    img = Image.alpha_composite(img.convert("RGBA"), mark).convert("RGB")

    if photo:
        table = Image.new("RGB", (W + 150, H + 150), (196 + rng.randint(-15, 15), 170, 140))
        sheet = img.rotate(rng.uniform(-3.5, 3.5), expand=True, fillcolor=table.getpixel((0, 0)),
                           resample=Image.BILINEAR)
        table.paste(sheet, ((table.width - sheet.width) // 2, (table.height - sheet.height) // 2))
        img = table
    out = io.BytesIO()
    img.save(out, "JPEG", quality=78)
    return out.getvalue()


# ── Numbers ──────────────────────────────────────────────────────────────────

def reading_for(unit: dict, votes: dict, summary: dict, **extra) -> dict:
    return {
        "ok": True, "is_result_sheet": True, "form_type": "EC8A", "election_title": units.election()["name"].upper(),
        "state": (units.election()["state"] or "").upper(), "lga": unit.get("lga"), "ward": unit.get("ward"),
        "polling_unit": unit.get("name"), "pu_code": unit["pu_code"], "serial_number": "",
        "registered_voters": summary["registered"], "accredited_voters": summary["accredited"],
        "ballots_issued": None, "unused_ballots": None, "spoiled_ballots": summary["spoiled"],
        "rejected_ballots": summary["rejected"], "total_valid_votes": summary["valid"],
        "total_used_ballots": summary["used"], "votes": dict(votes), "words_mismatch": [],
        "presiding_officer_signed": True, "stamped": True, "legibility": "clear",
        "looks_genuine": "likely_real", "ai_generated_likelihood": 0.05, "tampering_signs": [], "notes": "",
        **extra,
    }


def tamper(votes: dict, summary: dict) -> tuple:
    """Shift votes between the two leading parties, as a doctored sheet would."""
    votes, summary = dict(votes), dict(summary)
    top = sorted(votes, key=votes.get, reverse=True)[:2]
    if len(top) < 2:
        top = top + [p for p in ("ACCORD", "APC") if p not in top]
        votes.setdefault(top[1], 0)
    loser, gainer = (top[0], top[1]) if rng.random() < 0.5 else (top[1], top[0])
    moved = min(votes[loser], rng.randint(25, 140))
    votes[loser] -= moved
    votes[gainer] += moved
    if not summary.pop("_no_pad", False) and rng.random() < 0.35:   # sometimes padding, not just shifting
        pad = rng.randint(20, 90)
        votes[gainer] += pad
        summary["valid"] += pad
        summary["used"] += pad
    return votes, summary


_image_cache = {}


def add_citizen(unit, votes, summary, *, at, trust_kind="real", disputes=None, smudge=False):
    key = (unit["pu_code"], tuple(sorted(votes.items())), smudge)
    if key not in _image_cache:     # neighbours photographing the same sheet share one image
        _image_cache[key] = render_sheet(unit, votes, summary, photo=True, smudge=smudge)
    image = _image_cache[key]
    extra = {}
    evidence = {"software": "", "editor": "", "generator_marker": "", "camera": "", "width": None,
                "height": None, "format": "JPEG"}
    if trust_kind == "ai":
        extra = {"looks_genuine": "likely_synthetic", "ai_generated_likelihood": round(rng.uniform(0.75, 0.95), 2),
                 "tampering_signs": ["uniform synthetic texture across the paper", "INEC logo distorted"]}
    elif trust_kind == "edited":
        evidence["software"], evidence["editor"] = "Adobe Photoshop 25.0", "photoshop"
        extra = {"tampering_signs": ["figures for two parties overwritten in different ink"]}
    elif trust_kind == "blurry":
        extra = {"legibility": "partly_legible", "looks_genuine": "uncertain"}
    reading = reading_for(unit, votes, summary, **extra)
    arithmetic = vision.check_arithmetic(reading)
    trust = forensics.assess(reading, arithmetic, evidence)
    sub = results.create_submission(file_id=results.store_image(image, "citizen"), reading=reading,
                                    arithmetic=arithmetic, evidence=evidence, trust=trust, source="demo",
                                    reporter_ref=f"EE-DEMO{rng.randint(1000, 9999)}", pu_code=unit["pu_code"],
                                    disputes=disputes)
    results.patch_submission(sub["ref"], {"created_at": at, "published_at": at})
    return sub


# ── Main ─────────────────────────────────────────────────────────────────────

def reset():
    results._connect()
    db = results._db
    demo = list(db.submissions.find({"source": "demo"}, {"file_id": 1, "ref": 1}))
    for d in demo:
        if d.get("file_id"):
            try:
                results._fs.delete(results.ObjectId(d["file_id"]))
            except Exception:
                pass
    db.submissions.delete_many({"source": "demo"})
    db.comments.delete_many({"author_ref": "demo"})
    results._invalidate()
    print(f"Removed {len(demo)} demo uploads and their comments.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--share", type=float, default=0.55, help="share of IReV units that get demo uploads")
    args = ap.parse_args()
    if results._connect() is None:
        raise SystemExit("Set MONGO_URI in .env first.")
    if args.reset:
        reset()
        return
    seed(args.share)


def seed(share: float = 0.55):
    counts = {"units": 0, "uploads": 0, "mismatch": 0, "dispute": 0, "suspicious": 0, "comments": 0}
    if results._connect().submissions.count_documents({"source": "demo"}, limit=1):
        return counts                     # already seeded: the database persists
    day = election_day()
    for unit in units.all_units():
        irev = results.irev_for(unit["pu_code"])
        if not irev or not irev.get("votes") or results.submissions_for(unit["pu_code"]):
            continue
        if rng.random() > share:
            continue
        counts["units"] += 1
        votes = dict(irev["votes"])
        r = irev.get("reading") or {}
        valid = sum(votes.values())
        rejected = r.get("rejected_ballots") or 0
        summary = {"registered": r.get("registered_voters") or valid * 3,
                   "accredited": max(r.get("accredited_voters") or 0, valid + rejected),
                   "spoiled": r.get("spoiled_ballots") or 0, "rejected": rejected, "valid": valid}
        summary["used"] = valid + rejected + summary["spoiled"]
        at = day + timedelta(minutes=rng.randint(0, 600))
        roll = rng.random()
        if roll < 0.14:                                   # community copy differs from IReV
            c_votes, c_summary = tamper(votes, dict(summary, _no_pad=True))
            add_citizen(unit, c_votes, c_summary, at=at)
            counts["mismatch"] += 1
            for _ in range(rng.randint(0, 2)):
                add_citizen(unit, c_votes, c_summary, at=at + timedelta(minutes=rng.randint(5, 90)))
                counts["uploads"] += 1
            for text in rng.sample(COMMENTS_MISMATCH, rng.randint(1, 3)):
                results.add_comment(unit["pu_code"], "demo", rng.choice(
                    ["Citizen", "Tunde · Citizen", "Aisha · Citizen", "Observer · Citizen"]), text,
                    at=at + timedelta(minutes=rng.randint(30, 900)))
                counts["comments"] += 1
        elif roll < 0.20:                                 # two community copies disagree
            first = add_citizen(unit, votes, summary, at=at)
            d_votes, d_summary = tamper(votes, dict(summary, _no_pad=True))
            add_citizen(unit, d_votes, d_summary, at=at + timedelta(minutes=rng.randint(20, 200)),
                        disputes=first["ref"], smudge=True)
            counts["dispute"] += 1
            counts["uploads"] += 1
        elif roll < 0.27:                                 # a fake: AI-made or edited
            f_votes, f_summary = tamper(votes, summary)
            add_citizen(unit, f_votes, f_summary, at=at, trust_kind=rng.choice(["ai", "edited"]))
            counts["suspicious"] += 1
        else:                                             # the honest majority
            add_citizen(unit, votes, summary, at=at, trust_kind="blurry" if rng.random() < 0.08 else "real")
            for _ in range(rng.choice([0, 0, 1, 2])):
                add_citizen(unit, votes, summary, at=at + timedelta(minutes=rng.randint(5, 120)))
                counts["uploads"] += 1
            if rng.random() < 0.15:
                results.add_comment(unit["pu_code"], "demo", "Citizen", rng.choice(COMMENTS_GENERAL),
                                    at=at + timedelta(minutes=rng.randint(30, 600)))
                counts["comments"] += 1
        counts["uploads"] += 1
    print("Demo community uploads:", ", ".join(f"{k} {v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
