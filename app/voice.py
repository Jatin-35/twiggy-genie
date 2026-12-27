"""Speech in and out through Sarvam. Voice is only another way to type: the text goes through the same chat."""
import json
import logging
import re
from collections.abc import AsyncIterator

import httpx2

from . import config
from .errors import AppError

_dishes = json.loads((config.ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))
# Dish names, given to the recogniser as hints. The dataset has fewer than the 50 the API allows.
DISH_NAMES = sorted({re.sub(r" \(.*\)$", "", d["name"]) for d in _dishes})[:50]


async def _post(path: str, **kwargs) -> dict:
    if not config.LLM_API_KEY:
        raise AppError("VOICE_NOT_CONFIGURED", "Voice is not configured.", 503)
    try:
        async with httpx2.AsyncClient(timeout=30) as http:
            r = await http.post(f"https://api.sarvam.ai/{path}", headers={"api-subscription-key": config.LLM_API_KEY}, **kwargs)
            if r.is_error:
                logging.warning("Sarvam %s failed: %s %s", path, r.status_code, r.text[:300])
            r.raise_for_status()
            return r.json()
    except httpx2.HTTPError as e:
        raise AppError("VOICE_FAILED", "Voice is not available right now. Please type instead.", 502) from e


async def transcribe(audio: bytes, content_type: str) -> dict:
    """'translit' writes Hindi in Roman letters, which is what the limits and yes checks read."""
    data = await _post("speech-to-text", files={"file": ("speech", audio, content_type)},
                       data={"model": "saaras:v4", "mode": "translit", "language_code": "unknown", "keyterms": json.dumps(DISH_NAMES)})
    return {"text": data["transcript"].strip(), "language": data.get("language_code") or "en-IN"}


def speakable(text: str) -> str:
    """Leave out what is no use to hear: order ids, symbols and long lists."""
    text = re.sub(r"(?im)^.*\bord(?:er)?[ _]id\b.*$|\bord_\w+", "", text)
    text = re.sub(r"\s*[×x]\s*(?=\d)", ", quantity ", text)
    text = re.sub(r"(?m)^\s*[-•*]\s*|[*#_•]|[^\w\s\u0900-\u097F.,!?₹:;'()%&/-]", " ", text)
    return re.sub(r"\s*\n+\s*", ". ", text.strip())[:900]


_HINGLISH = re.compile(r"\b(hai|hain|aap|aapka|aapke|aapki|kya|ka|ki|ke|ko|kar|karoon|karun|doon|mein|se|nahi|haan|yeh|aur|chahiye|"
                       r"gaya|liye|abhi)\b", re.I)


async def speak(text: str, language: str) -> AsyncIterator[bytes]:
    """Streams MP3 as Sarvam makes it, so the voice starts sooner. Bulbul reads Hindi well only in Hindi script, so
    Hinglish is converted before it is spoken."""
    if not config.LLM_API_KEY:
        raise AppError("VOICE_NOT_CONFIGURED", "Voice is not configured.", 503)
    text = speakable(text)
    if text.isascii() or not re.search(r"[\u0900-\u0DFF]", text):
        language = "en-IN"
        if len(_HINGLISH.findall(text)) >= 2:
            language = "hi-IN"
            text = (await _post("transliterate", json={"input": text, "source_language_code": "hi-IN",
                                                       "target_language_code": "hi-IN"}))["transliterated_text"]
    body = {"text": text, "target_language_code": language, "model": "bulbul:v4-flash", "speaker": config.VOICE_SPEAKER,
            "output_audio_codec": "mp3", "speech_sample_rate": 24000}  # the most the streaming API allows
    try:
        async with httpx2.AsyncClient(timeout=30) as http, http.stream(
                "POST", "https://api.sarvam.ai/text-to-speech/stream", json=body,
                headers={"api-subscription-key": config.LLM_API_KEY}) as r:
            if r.is_error:
                logging.warning("Sarvam speech failed: %s %s", r.status_code, (await r.aread())[:300])
            r.raise_for_status()
            async for chunk in r.aiter_bytes():
                yield chunk
    except httpx2.HTTPError as e:
        raise AppError("VOICE_FAILED", "Voice is not available right now. Please type instead.", 502) from e
