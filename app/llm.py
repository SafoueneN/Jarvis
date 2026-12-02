"""Point d'accès unique à Groq : chat, JSON structuré, TTS et transcription."""
import io
import json
import re
import struct
import wave
from functools import lru_cache

from groq import Groq

from .config import settings


class LLMError(RuntimeError):
    pass


@lru_cache
def client() -> Groq:
    if not settings.groq_api_key:
        raise LLMError("GROQ_API_KEY manquant : copiez .env.example vers .env et renseignez votre clé.")
    return Groq(api_key=settings.groq_api_key, timeout=60, max_retries=2)


def chat(messages: list[dict], *, model: str | None = None, temperature: float = 0.3,
         max_tokens: int = 1024, tools: list[dict] | None = None):
    kwargs = dict(model=model or settings.groq_chat_model, messages=messages,
                  temperature=temperature, max_tokens=max_tokens)
    if tools:
        kwargs.update(tools=tools, tool_choice="auto")
    return client().chat.completions.create(**kwargs).choices[0].message


def complete(system: str, user: str, **kw) -> str:
    msg = chat([{"role": "system", "content": system}, {"role": "user", "content": user}], **kw)
    return (msg.content or "").strip()


def complete_json(system: str, user: str, *, model: str | None = None, max_tokens: int = 2048) -> dict:
    resp = client().chat.completions.create(
        model=model or settings.groq_chat_model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        response_format={"type": "json_object"},
        temperature=0.1,
        max_tokens=max_tokens,
    )
    raw = resp.choices[0].message.content or "{}"
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LLMError(f"Réponse JSON invalide du modèle : {raw[:200]}") from exc


def transcribe(filename: str, data: bytes, language: str | None = None) -> str:
    kwargs = dict(file=(filename, data), model=settings.groq_stt_model)
    if language:
        kwargs["language"] = language
    return client().audio.transcriptions.create(**kwargs).text.strip()


# ---------------------------------------------------------------- TTS
def _chunks(text: str, limit: int) -> list[str]:
    """Découpe par phrases en morceaux <= limit (les modèles TTS ont une limite d'entrée)."""
    out, cur = [], ""
    for sentence in re.split(r"(?<=[.!?;:])\s+", text.strip()):
        if len(sentence) > limit and cur:  # vider le tampon d'abord pour garder l'ordre
            out.append(cur); cur = ""
        while len(sentence) > limit:  # phrase trop longue : coupe sur un espace
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            out.append(sentence[:cut]); sentence = sentence[cut:].strip()
        if len(cur) + len(sentence) + 1 > limit and cur:
            out.append(cur); cur = sentence
        else:
            cur = f"{cur} {sentence}".strip()
    if cur:
        out.append(cur)
    return out


def _wav_parts(buf: bytes) -> tuple[tuple[int, int, int], bytes]:
    """Extrait (canaux, fréquence, octets/échantillon) et les données PCM, tolérant aux tailles 'streaming'."""
    pos, fmt, data = 12, None, b""
    while pos + 8 <= len(buf):
        cid, size = buf[pos:pos + 4], struct.unpack("<I", buf[pos + 4:pos + 8])[0]
        body = buf[pos + 8:] if pos + 8 + size > len(buf) else buf[pos + 8:pos + 8 + size]
        if cid == b"fmt ":
            _, ch, rate, _, _, bits = struct.unpack("<HHIIHH", body[:16])
            fmt = (ch, rate, bits // 8)
        elif cid == b"data":
            data = body
            break
        pos += 8 + size + (size & 1)
    if not fmt:
        raise LLMError("Audio TTS illisible (en-tête WAV absent).")
    return fmt, data


def speech(text: str) -> bytes:
    parts = []
    for chunk in _chunks(text[:5000], settings.tts_chunk_chars):
        resp = client().audio.speech.create(model=settings.groq_tts_model, voice=settings.groq_tts_voice,
                                            input=chunk, response_format="wav")
        parts.append(_wav_parts(resp.read()))
    if not parts:
        raise LLMError("Texte vide.")
    (ch, rate, width), _ = parts[0]
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(ch); w.setframerate(rate); w.setsampwidth(width)
        for _, data in parts:
            w.writeframes(data)
    return out.getvalue()
