"""
One place to talk to the model.

The vision model reads every result sheet in Eagle Eye: party votes, the
polling-unit codes printed on the form, and the signs that a photo was edited
or generated. Any OpenAI-compatible endpoint works (LLM_ENDPOINT / LLM_MODEL).

Small models are unreliable about returning bare JSON, so `extract_json` is
forgiving: fenced blocks, leading prose and trailing commas are all tolerated.
"""

import asyncio
import base64
import json
import logging
import re
from typing import Optional

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from config import LLM_API_KEY, LLM_ENDPOINT, LLM_MODEL, LLM_VISION_MODEL

logger = logging.getLogger(__name__)

_clients = {}


def get_llm(model: str = None, temperature: float = 0.0, timeout: int = 90) -> ChatOpenAI:
    """Lazily built so importing never requires a reachable model."""
    model = model or LLM_MODEL
    key = (model, temperature)
    if key not in _clients:
        _clients[key] = ChatOpenAI(
            base_url=LLM_ENDPOINT,
            api_key=LLM_API_KEY or "not-needed",
            model=model,
            temperature=temperature,
            streaming=False,
            max_retries=1,
            timeout=timeout,
        )
    return _clients[key]


def to_data_uri(image_bytes: bytes, mime_type: str = "image/jpeg") -> str:
    return f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode()}"


def _text_of(content) -> str:
    if isinstance(content, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return str(content or "")


def extract_json(text: str) -> Optional[dict]:
    """Pull the first JSON object out of a model reply."""
    if not text:
        return None

    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fenced.group(1) if fenced else None

    if candidate is None:
        start = text.find("{")
        if start == -1:
            return None
        depth, in_string, escaped = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start:i + 1]
                    break

    if not candidate:
        return None
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        try:
            return json.loads(re.sub(r",\s*([}\]])", r"\1", candidate))
        except json.JSONDecodeError as e:
            logger.warning(f"⚠️ Model JSON unparseable: {e}")
            return None


async def ask_json(system: str, user, *, vision: bool = False) -> Optional[dict]:
    """Send one prompt and parse a JSON object back. Never raises."""
    if not LLM_ENDPOINT:
        logger.error("❌ LLM_ENDPOINT is not set — sheets cannot be read")
        return None
    try:
        llm = get_llm(LLM_VISION_MODEL if vision else LLM_MODEL, 0.0)
        response = await llm.ainvoke([SystemMessage(content=system), HumanMessage(content=user)])
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.error(f"❌ Gemma call failed: {e}")
        return None
    content = _text_of(response.content)
    parsed = extract_json(content)
    if parsed is None:
        logger.warning(f"⚠️ Gemma returned no usable JSON: {content[:200]}")
    return parsed


async def ask_text(system: str, user: str, temperature: float = 0.2, timeout: int = 120) -> str:
    """Send one prompt and return plain text, or "" on failure."""
    if not LLM_ENDPOINT:
        return ""
    try:
        llm = get_llm(LLM_MODEL, temperature, timeout)
        response = await llm.ainvoke([SystemMessage(content=system), HumanMessage(content=user)])
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.error(f"❌ Gemma call failed: {e}")
        return ""
    text = _text_of(response.content)
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    return text.strip()
