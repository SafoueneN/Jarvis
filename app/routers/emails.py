from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from .. import llm
from ..config import settings
from ..db import get_session
from ..models import EmailMessage
from ..services import emails as svc
from ..services import organizer, summarizer

router = APIRouter(prefix="/emails", tags=["emails"])


class SendIn(BaseModel):
    to: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1)


class ReplyIn(BaseModel):
    instructions: str = "Réponse polie et concise."


def _get(session: Session, eid: int) -> EmailMessage:
    e = session.get(EmailMessage, eid)
    if not e:
        raise HTTPException(404, "Email introuvable")
    return e


@router.get("/status")
def status():
    return {"imap": settings.imap_configured, "smtp": settings.smtp_configured}


@router.post("/sync")
def sync(limit: int = 20, organize: bool = True, session: Session = Depends(get_session)):
    new = svc.sync_inbox(session, min(limit, 100))
    stats = organizer.organize_emails(session) if organize and new else {}
    return {"new": new, **stats}


@router.post("/organize")
def organize(session: Session = Depends(get_session)):
    return organizer.organize_emails(session)


@router.get("")
def list_emails(category: str | None = None, priority: int | None = None, limit: int = 50,
                session: Session = Depends(get_session)):
    q = select(EmailMessage).order_by(EmailMessage.received_at.desc()).limit(min(limit, 200))
    if category:
        q = q.where(EmailMessage.category == category)
    if priority:
        q = q.where(EmailMessage.priority == priority)
    return [e.out() for e in session.exec(q).all()]


@router.get("/{eid}")
def get_email(eid: int, session: Session = Depends(get_session)):
    return _get(session, eid).out(with_body=True)


@router.post("/{eid}/summarize")
def summarize_email(eid: int, style: str = "court", session: Session = Depends(get_session)):
    e = _get(session, eid)
    return {"summary": summarizer.summarize(f"De : {e.sender}\nObjet : {e.subject}\n\n{e.body}", style)}


@router.post("/{eid}/reply-draft")
def reply_draft(eid: int, body: ReplyIn, session: Session = Depends(get_session)):
    e = _get(session, eid)
    text = llm.complete(
        "Tu rédiges des réponses email en français. Donne uniquement le corps du message, sans objet.",
        f"Email reçu de {e.sender}, objet « {e.subject} » :\n{e.body[:6000]}\n\nConsignes : {body.instructions}",
        max_tokens=800,
    )
    subject = e.subject if e.subject.lower().startswith("re:") else f"Re: {e.subject}"
    return {"to": e.sender, "subject": subject, "body": text}


@router.post("/send")
def send(body: SendIn):
    svc.send(body.to, body.subject, body.body)
    return {"sent": True}
