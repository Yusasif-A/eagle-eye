"""
One path for every sheet, whoever sends it: WhatsApp, the web form, a dispute
upload or the IReV import.

    original bytes ─► file evidence (EXIF/C2PA, read BEFORE removing it)
                   ─► remove location metadata (losslessly: pixels untouched)
                   ─► AI read of the EC8A
                   ─► arithmetic check
                   ─► trust score
"""

import logging
from dataclasses import dataclass, field
from typing import Optional

import forensics
import units
import vision
from anonymiser import strip_image_metadata

logger = logging.getLogger(__name__)

# JPEG segments that can identify a person or place: EXIF/XMP (APP1, holds GPS),
# IPTC (APP13) and comments. Everything else, including the image data and the
# colour profile, is copied byte for byte.
_DROP = {0xE1, 0xED, 0xFE}


def strip_jpeg_metadata(data: bytes) -> Optional[bytes]:
    """Remove identifying metadata from a JPEG without re-encoding it.

    Returns None if the file is not a well-formed JPEG (the caller then falls
    back to re-encoding, which also removes everything).
    """
    if not data.startswith(b"\xff\xd8"):
        return None
    out = bytearray(b"\xff\xd8")
    i = 2
    n = len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xDA:                      # start of scan: image data follows to the end
            out += data[i:]
            return bytes(out)
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            out += data[i:i + 2]
            i += 2
            continue
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if length < 2 or i + 2 + length > n:
            return None
        if marker not in _DROP:
            out += data[i:i + 2 + length]
        i += 2 + length
    return None


def remove_metadata(data: bytes) -> tuple:
    """(clean bytes, ok). Lossless for JPEG; other formats are re-encoded."""
    clean = strip_jpeg_metadata(data)
    if clean is not None:
        return clean, True
    clean, report = strip_image_metadata(data)
    return clean, bool(report.get("stripped"))


@dataclass
class Processed:
    clean_bytes: Optional[bytes]      # None when metadata could not be removed: never store the original
    reading: dict
    arithmetic: list
    evidence: dict
    trust: dict
    unit: Optional[dict] = None       # the polling unit the printed codes point to
    problems: list = field(default_factory=list)


async def process(image_bytes: bytes, hint: str = "") -> Processed:
    evidence = forensics.file_evidence(image_bytes)
    clean, ok = remove_metadata(image_bytes)
    storable = clean if ok else None
    if storable is None:
        logger.error("⚠️ Metadata could not be removed — image will not be stored")

    reading = await vision.read_sheet(clean, hint)
    arithmetic = vision.check_arithmetic(reading) if reading.get("ok") else []
    trust = forensics.assess(reading, arithmetic, evidence) if reading.get("ok") else \
        {"score": 0, "verdict": "needs_review", "reasons": ["The sheet could not be read automatically."]}
    unit = units.resolve(reading) if reading.get("ok") else None
    return Processed(storable, reading, arithmetic, evidence, trust, unit)
