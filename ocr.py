"""
PaddleOCR-VL: optional first pass that turns the sheet into text.

Gemma can read a sheet on its own. OCR helps when handwriting is messy: Paddle
transcribes the table, and Gemma then gets the image AND the transcript, and
decides what each number is. Whether it helps is measured by compare_readers.py,
and READER in .env picks the winner.
"""

import io
import logging

from openai import AsyncOpenAI

from config import OCR_API_KEY, OCR_ENDPOINT, OCR_MODEL

logger = logging.getLogger(__name__)
_client = None


def enabled() -> bool:
    return bool(OCR_ENDPOINT)


def for_model(image_bytes: bytes, max_side: int = 2048) -> bytes:
    """A smaller JPEG copy to SEND to a model. The stored image is never touched."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(image_bytes)) as img:
            if max(img.size) <= max_side and img.format == "JPEG":
                return image_bytes
            img = img.convert("RGB")
            img.thumbnail((max_side, max_side))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=90)
            return out.getvalue()
    except Exception:
        return image_bytes


async def read_text(image_bytes: bytes, task: str = "OCR:") -> str:
    """Transcribe the sheet. "" on any failure, so reading falls back to Gemma alone."""
    global _client
    if not enabled():
        return ""
    if _client is None:
        _client = AsyncOpenAI(base_url=OCR_ENDPOINT, api_key=OCR_API_KEY or "none", timeout=180)
    from llm import to_data_uri
    try:
        resp = await _client.chat.completions.create(
            model=OCR_MODEL, temperature=0, max_tokens=4096,
            messages=[{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": to_data_uri(for_model(image_bytes))}},
                {"type": "text", "text": task},
            ]}],
        )
        text = (resp.choices[0].message.content or "").strip()
        logger.info(f"🔠 PaddleOCR: {len(text)} chars")
        return text
    except Exception as e:
        logger.error(f"❌ PaddleOCR failed: {e}")
        return ""
