"""
Is this photo real? — every signal Eagle Eye has, folded into one trust score.

Two independent sources, because neither is enough alone:

1. File evidence, read from the ORIGINAL bytes before metadata is stripped:
   editing software in the EXIF (Photoshop, Snapseed, Canva…), generator
   fingerprints (C2PA "trainedAlgorithmicMedia", Midjourney, DALL·E, Firefly,
   Stable Diffusion), and whether a camera wrote the file at all.
   WhatsApp strips EXIF from photos it sends, so absence proves nothing — only
   presence counts.
2. The vision model's reading of the pixels (vision.read_sheet): synthetic
   texture, gibberish text, overwritten figures, mismatched ink.

The score is a triage aid for people, not a verdict: anything below TRUST_GOOD
is shown with its reasons, and reviewers can overrule it.
"""

import io
import logging
from typing import Optional

from config import TRUST_GOOD, TRUST_REVIEW

logger = logging.getLogger(__name__)

_EDITORS = ("photoshop", "lightroom", "gimp", "snapseed", "picsart", "canva", "pixelmator",
            "affinity", "facetune", "fotor", "remini", "meitu", "photoroom", "paint.net")
_GENERATORS = (b"trainedalgorithmicmedia", b"midjourney", b"dall-e", b"dall\xc2\xb7e", b"openai",
               b"stable diffusion", b"stablediffusion", b"firefly", b"imagen", b"ideogram",
               b"flux", b"leonardo.ai", b"c2pa")


def file_evidence(image_bytes: bytes) -> dict:
    """What the file itself says about where it came from."""
    out = {"software": "", "camera": "", "editor": "", "generator_marker": "", "width": None,
           "height": None, "format": ""}
    if not image_bytes:
        return out
    lowered = image_bytes[:2_000_000].lower()
    for marker in _GENERATORS:
        if marker in lowered:
            out["generator_marker"] = marker.decode("utf-8", "ignore")
            break
    try:
        from PIL import Image
        with Image.open(io.BytesIO(image_bytes)) as img:
            out["width"], out["height"], out["format"] = img.width, img.height, img.format or ""
            exif = img.getexif()
            software = str(exif.get(305) or "").strip()          # Software
            make, model = str(exif.get(271) or "").strip(), str(exif.get(272) or "").strip()
            out["software"] = software[:80]
            out["camera"] = f"{make} {model}".strip()[:80]
            low = software.lower()
            out["editor"] = next((e for e in _EDITORS if e in low), "")
            # PNG text chunks are where Stable Diffusion front-ends write prompts.
            info_text = " ".join(str(v) for v in (img.info or {}).values() if isinstance(v, (str, bytes)))[:4000].lower()
            if not out["generator_marker"] and ("prompt" in info_text and "steps" in info_text):
                out["generator_marker"] = "generation parameters in PNG metadata"
    except Exception as e:
        logger.info(f"Could not read image header: {e}")
    return out


def assess(reading: dict, arithmetic: list, evidence: dict) -> dict:
    """Combine everything into {score, verdict, reasons}."""
    score = 100
    reasons = []

    if evidence.get("generator_marker"):
        score -= 70
        reasons.append(f"The file carries an AI-generator marker ({evidence['generator_marker']}).")
    if evidence.get("editor"):
        score -= 45
        reasons.append(f"The photo was saved by editing software ({evidence['software']}).")

    genuine = reading.get("looks_genuine")
    if genuine == "likely_synthetic":
        score -= 50
        reasons.append("The image looks computer-generated rather than photographed.")
    elif genuine == "uncertain":
        score -= 8

    ai_like: Optional[float] = reading.get("ai_generated_likelihood")
    if ai_like is not None and ai_like >= 0.5 and genuine != "likely_synthetic":
        score -= int(40 * ai_like)
        reasons.append(f"AI-generation likelihood estimated at {round(ai_like * 100)}%.")

    signs = reading.get("tampering_signs") or []
    if signs:
        score -= min(36, 12 * len(signs))
        reasons.extend(f"Possible tampering: {s}." for s in signs[:4])

    # The sheet's own arithmetic (sums, figures vs words) is not scored: it
    # says nothing about whether the photo is genuine.

    if reading.get("legibility") == "illegible":
        score -= 35
        reasons.append("Most of the sheet cannot be read.")
    elif reading.get("legibility") == "partly_legible":
        score -= 10
        reasons.append("Parts of the sheet are hard to read.")

    if not reading.get("stamped") and not reading.get("presiding_officer_signed"):
        score -= 10
        reasons.append("No presiding officer's signature or stamp is visible.")

    score = max(0, min(100, score))
    verdict = "trusted" if score >= TRUST_GOOD else "needs_review" if score >= TRUST_REVIEW else "suspicious"
    return {"score": score, "verdict": verdict, "reasons": reasons}


VERDICT_LABELS = {
    "trusted": "Verified",
    "needs_review": "Needs a human check",
    "suspicious": "Suspicious",
}
