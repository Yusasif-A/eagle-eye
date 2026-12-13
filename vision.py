"""
Reading a result sheet (Form EC8A) with the vision model.

One pass over the photo returns everything Eagle Eye needs:

  * the four codes in the header (state, LGA, ward, polling unit) — these tie
    the sheet to one polling unit without asking the citizen anything
  * the summary box (#1 registered … #8 used ballot papers)
  * every party row, figures AND words, so a "9" read as "4" is caught when the
    words say "NINE"
  * the model's opinion on whether the photo is a real paper form or something
    generated, composited or retouched

Arithmetic is never left to the model: `check_arithmetic` recomputes it here.
A failed or malformed reply degrades to `unreadable()`, never an exception.
"""

import logging
import re
from typing import Optional

import ocr
from config import READER
from llm import ask_json, to_data_uri
from units import election, make_code

logger = logging.getLogger(__name__)

_PROMPT = f"""You read Nigerian election result sheets for Eagle Eye, a citizen election-monitoring service.

The image should be INEC Form EC8A ("Statement of Poll Result from Polling Unit"). Read it exactly as written. Never guess a number you cannot see — use null.

Return ONE JSON object and nothing else:

{{
  "is_result_sheet": true/false,
  "form_type": "EC8A" or another form name, or "",
  "election_title": "as printed, e.g. GOVERNORSHIP ELECTION",
  "state": "", "state_code": "2 digits or empty",
  "lga": "", "lga_code": "2 digits or empty",
  "ward": "the Registration Area / Ward name", "ward_code": "2 digits or empty",
  "polling_unit": "", "pu_code": "3 digits or empty",
  "serial_number": "",
  "registered_voters": int or null,
  "accredited_voters": int or null,
  "ballots_issued": int or null,
  "unused_ballots": int or null,
  "spoiled_ballots": int or null,
  "rejected_ballots": int or null,
  "total_valid_votes": int or null,
  "total_used_ballots": int or null,
  "votes": [{{"party": "ACRONYM as printed", "figures": int or null, "words": "as written"}}],
  "presiding_officer_signed": true/false,
  "stamped": true/false,
  "legibility": "clear" | "partly_legible" | "illegible",
  "looks_genuine": "likely_real" | "uncertain" | "likely_synthetic",
  "ai_generated_likelihood": number between 0 and 1,
  "tampering_signs": ["short phrases: overwritten figures, digits in a different ink or hand, pasted boxes, inconsistent fonts, warped grid lines, smooth AI texture, gibberish text, impossible logo"],
  "notes": "one sentence on anything unusual"
}}

Rules:
- is_result_sheet is false for anything that is not a polling-unit result sheet.
- Read the boxed code digits carefully; they matter more than the names.
- Party acronyms in upper case exactly as printed in the party column (e.g. A, AA, ADC, APC, PDP, LP). Include every row, even zero votes.
- "figures": the number in the figures column. A figure struck through with lines on both sides (e.g. "=149=") is normal practice, not tampering. If a figure was written over another figure, give the final one and add a tampering sign naming the field. When figures are unclear, use the words column.
- looks_genuine is about the photograph itself: a phone photo of real paper on a table is "likely_real"; perfect flat digital rendering, melted text, nonsense characters or impossible stamps are "likely_synthetic".
Never refuse."""


def unreadable(reason: str = "") -> dict:
    return {"ok": False, "error": reason, "is_result_sheet": False, "votes": {}, "pu_code": None,
            "looks_genuine": "uncertain", "ai_generated_likelihood": None, "tampering_signs": [],
            "legibility": "illegible"}


def _int(value) -> Optional[int]:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    digits = re.sub(r"[^\d]", "", str(value))
    return int(digits) if digits else None


_WORDS = {
    "zero": 0, "nil": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90,
}


def words_to_int(text: str) -> Optional[int]:
    """'Two hundred and fifty-one' -> 251. None when it is not number words."""
    tokens = re.findall(r"[a-z]+", (text or "").lower())
    if not tokens:
        return None
    total, current, seen = 0, 0, False
    for tok in tokens:
        if tok in ("and",):
            continue
        if tok in _WORDS:
            current += _WORDS[tok]
            seen = True
        elif tok == "hundred":
            current = max(current, 1) * 100
            seen = True
        elif tok == "thousand":
            total += max(current, 1) * 1000
            current = 0
            seen = True
        else:
            return None
    return total + current if seen else None


def _code(value, width: int) -> Optional[str]:
    n = _int(value)
    return f"{n:0{width}d}" if n is not None else None


async def read_sheet(image_bytes: bytes, hint: str = "", reader: str = "") -> dict:
    """Read one EC8A photo. Never raises.

    reader "gemma": Gemma reads the image alone.
    reader "paddle+gemma": PaddleOCR transcribes first; Gemma gets image + transcript.
    """
    if not image_bytes:
        return unreadable("empty_image")
    reader = reader or (READER if READER != "auto" else ("paddle+gemma" if ocr.enabled() else "gemma"))
    transcript = await ocr.read_text(image_bytes) if reader == "paddle+gemma" else ""
    text = (f"Context from the sender: {hint.strip()}\n\n" if hint and hint.strip() else "")
    if transcript:
        text += ("An OCR engine transcribed this sheet as follows. It is usually right about printed text "
                 "but can misread handwriting; trust the image when they disagree.\n\n"
                 f"<ocr>\n{transcript[:8000]}\n</ocr>\n\n")
    content = [
        {"type": "image_url", "image_url": {"url": to_data_uri(ocr.for_model(image_bytes))}},
        {"type": "text", "text": text + "Read this result sheet and return the JSON object."},
    ]
    raw = await ask_json(_PROMPT, content, vision=True)
    if raw is None:
        return unreadable("no_usable_response")
    reading = normalise(raw)

    # Second look: if the party votes don't add up to the total, re-read once,
    # saying which sum failed. The second reading is kept only if it adds up;
    # otherwise the sheet really doesn't add up and that is reported.
    votes, valid = reading.get("votes") or {}, reading.get("total_valid_votes")
    if reading.get("is_result_sheet") and votes and valid is not None and sum(votes.values()) != valid:
        reading = await second_look(content, reading)
    reading["reader"] = reader if (transcript or reader == "gemma") else "gemma"
    reading["ocr_text"] = transcript[:6000]
    return reading


async def second_look(content: list, reading: dict) -> dict:
    votes, valid = reading.get("votes") or {}, reading.get("total_valid_votes")
    first = ", ".join(f"{p} {v}" for p, v in votes.items())
    retry = content[:-1] + [{"type": "text", "text": content[-1]["text"] + (
        f"\n\nA first reading gave: {first}. Those add up to {sum(votes.values())}, but total valid votes "
        f"was read as {valid}. Look again at every figure AND its words, digit by digit, and return the "
        "corrected JSON object. If the sheet itself really doesn't add up, return what is written.")}]
    raw2 = await ask_json(_PROMPT, retry, vision=True)
    if raw2:
        second = normalise(raw2)
        v2, t2 = second.get("votes") or {}, second.get("total_valid_votes")
        if v2 and t2 is not None and sum(v2.values()) == t2:
            second["second_look"] = True
            return second
    reading["second_look"] = "still_off"
    return reading


def normalise(raw: dict) -> dict:
    """Turn the model's JSON into the shape the rest of Eagle Eye uses."""
    votes, words_mismatch = {}, []
    for row in raw.get("votes") or []:
        if not isinstance(row, dict):
            continue
        party = re.sub(r"[^A-Z0-9]", "", str(row.get("party") or "").upper())
        if not party:
            continue
        figures = _int(row.get("figures"))
        in_words = words_to_int(row.get("words") or "")
        if figures is None and in_words is not None:
            figures = in_words
        if figures is not None and in_words is not None and figures != in_words:
            words_mismatch.append({"party": party, "figures": figures, "words": in_words})
        if figures is not None:
            votes[party] = votes.get(party, 0) + figures

    state_code = _code(raw.get("state_code"), 2)
    lga_code, ward_code, pu_num = _code(raw.get("lga_code"), 2), _code(raw.get("ward_code"), 2), _code(raw.get("pu_code"), 3)
    pu_code = None
    if lga_code and ward_code and pu_num:
        state = state_code or election().get("state_code")
        pu_code = make_code(state, lga_code, ward_code, pu_num) if state else None

    genuine = str(raw.get("looks_genuine") or "uncertain").lower()
    try:
        ai_like = max(0.0, min(1.0, float(raw.get("ai_generated_likelihood"))))
    except (TypeError, ValueError):
        ai_like = None
    legibility = str(raw.get("legibility") or "clear").lower()

    reading = {
        "ok": True,
        "is_result_sheet": bool(raw.get("is_result_sheet", True)),
        "form_type": str(raw.get("form_type") or "")[:40],
        "election_title": str(raw.get("election_title") or "")[:120],
        "state": str(raw.get("state") or "")[:40],
        "lga": str(raw.get("lga") or "")[:60],
        "ward": str(raw.get("ward") or "")[:80],
        "polling_unit": str(raw.get("polling_unit") or "")[:120],
        "pu_code": pu_code,
        "serial_number": str(raw.get("serial_number") or "")[:30],
        "registered_voters": _int(raw.get("registered_voters")),
        "accredited_voters": _int(raw.get("accredited_voters")),
        "ballots_issued": _int(raw.get("ballots_issued")),
        "unused_ballots": _int(raw.get("unused_ballots")),
        "spoiled_ballots": _int(raw.get("spoiled_ballots")),
        "rejected_ballots": _int(raw.get("rejected_ballots")),
        "total_valid_votes": _int(raw.get("total_valid_votes")),
        "total_used_ballots": _int(raw.get("total_used_ballots")),
        "votes": votes,
        "words_mismatch": words_mismatch,
        "presiding_officer_signed": bool(raw.get("presiding_officer_signed", False)),
        "stamped": bool(raw.get("stamped", False)),
        "legibility": legibility if legibility in ("clear", "partly_legible", "illegible") else "partly_legible",
        "looks_genuine": genuine if genuine in ("likely_real", "uncertain", "likely_synthetic") else "uncertain",
        "ai_generated_likelihood": ai_like,
        "tampering_signs": [str(s)[:120] for s in (raw.get("tampering_signs") or []) if str(s).strip()][:8],
        "notes": str(raw.get("notes") or "")[:300],
    }
    reading = reconcile(reading)
    votes = reading["votes"]
    logger.info("🧾 Sheet read: %s · %d parties · valid=%s · %s",
                reading["pu_code"], len(votes), reading["total_valid_votes"], reading["looks_genuine"])
    return reading


def reconcile(reading: dict) -> dict:
    """Use the words column to correct misread figures.

    Every row is written twice, as figures and as words. When they disagree and
    taking the words makes the party votes add up to the total valid votes, the
    words were right and the figure was misread (by the model, or scrawled by
    the officer). Words equal to the total are the total row bleeding into a
    party row and are ignored. Safe to run more than once.
    """
    from itertools import combinations
    votes = dict(reading.get("votes") or {})
    valid = reading.get("total_valid_votes")
    mism = [m for m in reading.get("words_mismatch") or []
            if not (valid is not None and m["words"] == valid and m["figures"] != valid)]
    corrected = list(reading.get("corrected_from_words") or [])
    if valid is not None and votes and sum(votes.values()) != valid and mism:
        for k in range(1, min(len(mism), 4) + 1):
            hit = None
            for combo in combinations(mism, k):
                trial = dict(votes)
                for m in combo:
                    trial[m["party"]] = m["words"]
                if sum(trial.values()) == valid:
                    hit = combo
                    break
            if hit:
                for m in hit:
                    votes[m["party"]] = m["words"]
                    corrected.append(m)
                mism = [m for m in mism if m not in hit]
                break
    return {**reading, "votes": votes, "words_mismatch": mism, "corrected_from_words": corrected}


def check_arithmetic(reading: dict) -> list:
    """Serious problems: the sums an EC8A must satisfy. One plain sentence each."""
    issues = []
    votes = reading.get("votes") or {}
    valid = reading.get("total_valid_votes")
    party_sum = sum(votes.values())
    if valid is not None and votes and party_sum != valid:
        issues.append(f"Party votes add up to {party_sum}, but total valid votes is written as {valid}.")
    accredited = reading.get("accredited_voters")
    if accredited is not None and valid is not None and valid > accredited:
        issues.append(f"More valid votes ({valid}) than accredited voters ({accredited}): over-voting.")
    registered = reading.get("registered_voters")
    if registered is not None and accredited is not None and accredited > registered:
        issues.append(f"More accredited voters ({accredited}) than registered voters ({registered}).")
    return issues


def check_notes(reading: dict) -> list:
    """Smaller things worth a look, but common on honest sheets."""
    notes = []
    valid = reading.get("total_valid_votes")
    used = reading.get("total_used_ballots")
    parts = [reading.get("spoiled_ballots"), reading.get("rejected_ballots"), valid]
    if used is not None and all(p is not None for p in parts) and sum(parts) != used:
        notes.append(f"Spoiled + rejected + valid = {sum(parts)}, but used ballot papers is written as {used}.")
    for m in reading.get("words_mismatch") or []:
        notes.append(f"{m['party']}: figures read as {m['figures']}, words as {m['words']}. Check the image.")
    for m in reading.get("corrected_from_words") or []:
        notes.append(f"{m['party']}: figure read as {m['figures']} but words say {m['words']}; "
                     f"the words add up to the total, so {m['words']} is used.")
    for t in reading.get("tampering_signs") or []:
        notes.append(f"Written over: {t}")
    return notes
