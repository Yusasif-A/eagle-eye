"""
Eagle Eye configuration.

One election per deployment. The election, its state and the parties on the
ballot come from .env so the same code watches Osun today and any other
election tomorrow.
"""

import os
from dataclasses import dataclass
from typing import Optional

from dotenv import load_dotenv

load_dotenv()


# ── Language (text only — Eagle Eye has no voice) ───────────────────────────

DEFAULT_LANGUAGE = "english"
LANGUAGES = {"english": "English"}


# ── Model ───────────────────────────────────────────────────────────────────

# Gemma (any OpenAI-compatible vision model) reads the EC8A sheets.
LLM_ENDPOINT = os.getenv("LLM_ENDPOINT", "")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "google/gemma-4-E4B-it")
LLM_VISION_MODEL = os.getenv("LLM_VISION_MODEL", LLM_MODEL)

# PaddleOCR-VL (optional). When set, the sheet is OCR'd first and the text is
# handed to Gemma together with the image.
OCR_ENDPOINT = os.getenv("OCR_ENDPOINT", "")
OCR_MODEL = os.getenv("OCR_MODEL", "PaddlePaddle/PaddleOCR-VL")
OCR_API_KEY = os.getenv("OCR_API_KEY", "")
# "gemma" = Gemma reads the image alone; "paddle+gemma" = OCR text + image to Gemma.
READER = os.getenv("READER", "auto")


# ── Parties ──────────────────────────────────────────────────────────────────
#
# The parties on a ballot are whatever the sheets say. This table only gives
# the familiar ones their name and colour; an acronym not listed here still
# counts and gets a stable colour of its own.

@dataclass(frozen=True)
class Party:
    key: str      # acronym as printed on the EC8A, upper case
    name: str
    color: str


_KNOWN = {
    "A": ("Accord", "#1f8a3c"), "ACCORD": ("Accord", "#1f8a3c"),
    "AA": ("Action Alliance", "#8e44ad"), "AAC": ("African Action Congress", "#b0302f"),
    "ADC": ("African Democratic Congress", "#d2691e"), "ADP": ("Action Democratic Party", "#16a085"),
    "APC": ("All Progressives Congress", "#1b5fae"), "APGA": ("All Progressives Grand Alliance", "#2e7d32"),
    "APM": ("Allied Peoples Movement", "#7f8c8d"), "APP": ("Action Peoples Party", "#c0681c"),
    "BP": ("Boot Party", "#5d4037"), "LP": ("Labour Party", "#27ae60"),
    "NNPP": ("New Nigeria Peoples Party", "#7a3fb0"), "NRM": ("National Rescue Movement", "#34495e"),
    "PDP": ("Peoples Democratic Party", "#c0392b"), "PRP": ("Peoples Redemption Party", "#8b5a2b"),
    "SDP": ("Social Democratic Party", "#e0a800"), "YPP": ("Young Progressives Party", "#0f9bb3"),
    "ZLP": ("Zenith Labour Party", "#6d7a85"),
}
_SPARE = ["#e67e22", "#9b59b6", "#1abc9c", "#d35400", "#2c3e50", "#c2185b", "#00897b", "#6d4c41"]


def get_party(key: Optional[str]) -> Party:
    key = (key or "").upper()
    if key in _KNOWN:
        name, color = _KNOWN[key]
        return Party(key, name, color)
    return Party(key, key, _SPARE[sum(map(ord, key)) % len(_SPARE)])


# ── Comparing and trusting ───────────────────────────────────────────────────

# A party count may differ by this many votes before a polling unit is called a
# mismatch. 0 means any difference is flagged.
MATCH_TOLERANCE = int(os.getenv("MATCH_TOLERANCE", "0"))

# Trust score bands (0–100) for an uploaded sheet.
TRUST_GOOD = int(os.getenv("TRUST_GOOD", "70"))
TRUST_REVIEW = int(os.getenv("TRUST_REVIEW", "40"))

# References look like EE-2026-0147.
REF_PREFIX = os.getenv("REF_PREFIX", "EE")


# ── Public site ──────────────────────────────────────────────────────────────

PUBLIC_BASE_URL = (os.getenv("PUBLIC_BASE_URL", "") or f"http://localhost:{os.getenv('PORT', '5010')}").rstrip("/")
PUBLIC_WHATSAPP_NUMBER = "".join(ch for ch in os.getenv("PUBLIC_WHATSAPP_NUMBER", "") if ch.isdigit())
# Until results arrive the map shows all of Nigeria; it then zooms to the data.
MAP_CENTER = (9.08, 8.68)


# ── Reviewer console and security ────────────────────────────────────────────

REPORT_SALT = os.getenv("REPORT_SALT", "")
SESSION_SECRET = os.getenv("SESSION_SECRET", "") or REPORT_SALT
DASHBOARD_USER = os.getenv("DASHBOARD_USER", "")
DASHBOARD_PASSWORDS = [p.strip() for p in os.getenv("DASHBOARD_PASSWORD", "").split(",") if p.strip()]
DASHBOARD_OFFICERS = dict(
    pair.strip().split(":", 1) for pair in os.getenv("DASHBOARD_OFFICERS", "").split(",") if ":" in pair
)

FIREBASE_PROJECT = os.getenv("FIREBASE_PROJECT", "eagle-eye-ng")
DASHBOARD_ALLOWED_ORIGINS = sorted({
    o.strip().rstrip("/") for o in os.getenv("DASHBOARD_ALLOWED_ORIGINS", "").split(",") if o.strip()
} | {f"https://{FIREBASE_PROJECT}.web.app", f"https://{FIREBASE_PROJECT}.firebaseapp.com"})

# Largest upload accepted from the web form.
MAX_UPLOAD_MB = float(os.getenv("MAX_UPLOAD_MB", "12"))
