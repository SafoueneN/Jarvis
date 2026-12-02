"""Résumé, voix (TTS / transcription), organisation et assistant conversationnel."""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlmodel import Session

from .. import llm
from ..db import get_session
from ..services import assistant, organizer, summarizer

router = APIRouter(tags=["ia"])
MAX_AUDIO = 25 * 1024 * 1024  # limite Groq Whisper (offre gratuite)


class SummarizeIn(BaseModel):
    text: str = Field(min_length=1, max_length=400_000)
    style: str = "points"
    language: str = "français"


class TTSIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


class BraindumpIn(BaseModel):
    text: str = Field(min_length=3, max_length=20_000)


class ChatIn(BaseModel):
    messages: list[dict] = Field(min_length=1)


async def _read_audio(file: UploadFile) -> bytes:
    data = await file.read()
    if not data:
        raise HTTPException(400, "Fichier audio vide")
    if len(data) > MAX_AUDIO:
        raise HTTPException(413, "Fichier audio > 25 Mo")
    return data


# ---------- Résumé
@router.post("/summarize")
def summarize(body: SummarizeIn):
    return {"summary": summarizer.summarize(body.text, body.style, body.language)}


@router.post("/summarize/audio")
async def summarize_audio(file: UploadFile = File(...), style: str = Form("points"),
                          language: str | None = Form(None)):
    transcript = llm.transcribe(file.filename or "audio.webm", await _read_audio(file), language)
    return {"transcript": transcript, "summary": summarizer.summarize(transcript, style)}


# ---------- Voix
@router.post("/voice/tts", response_class=Response)
def tts(body: TTSIn):
    return Response(llm.speech(body.text), media_type="audio/wav")


@router.post("/voice/transcribe")
async def transcribe(file: UploadFile = File(...), language: str | None = Form(None)):
    return {"text": llm.transcribe(file.filename or "audio.webm", await _read_audio(file), language)}


# ---------- Organisation
@router.post("/organize/braindump")
def braindump(body: BraindumpIn, session: Session = Depends(get_session)):
    return organizer.braindump(session, body.text)


@router.get("/organize/briefing")
def briefing(session: Session = Depends(get_session)):
    return {"briefing": organizer.daily_briefing(session)}


# ---------- Assistant
@router.post("/assistant/chat")
def chat(body: ChatIn, session: Session = Depends(get_session)):
    return assistant.chat(session, body.messages)
