from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from ..db import get_session
from ..models import Reminder
from ..services import reminders as svc

router = APIRouter(prefix="/reminders", tags=["rappels"])


class ReminderIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    due_at: datetime  # sans fuseau = heure locale (TIMEZONE)
    recurrence: str = "none"
    notes: str | None = None


class ParseIn(BaseModel):
    text: str = Field(min_length=3)
    create: bool = True


class StatusIn(BaseModel):
    status: str = Field(pattern="^(pending|done|cancelled)$")


def _get(session: Session, rid: int) -> Reminder:
    r = session.get(Reminder, rid)
    if not r:
        raise HTTPException(404, "Rappel introuvable")
    return r


@router.get("")
def list_reminders(status: str | None = None, session: Session = Depends(get_session)):
    q = select(Reminder).order_by(Reminder.due_at)
    if status:
        q = q.where(Reminder.status == status)
    return [r.out() for r in session.exec(q).all()]


@router.post("", status_code=201)
def create_reminder(body: ReminderIn, session: Session = Depends(get_session)):
    try:
        return svc.create(session, body.title, body.due_at, body.recurrence, body.notes).out()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/parse")
def parse_reminder(body: ParseIn, session: Session = Depends(get_session)):
    draft = svc.parse_natural(body.text)
    if not body.create:
        return {**draft, "due_at": draft["due_at"].isoformat()}
    return svc.create(session, **draft).out()


@router.get("/notifications")
def notifications(session: Session = Depends(get_session)):
    """Rappels déclenchés que l'interface n'a pas encore affichés."""
    rows = session.exec(select(Reminder).where(Reminder.status == "fired", Reminder.notified == False)).all()  # noqa: E712
    return [r.out() for r in rows]


@router.post("/{rid}/ack")
def ack(rid: int, session: Session = Depends(get_session)):
    r = _get(session, rid)
    r.notified = True
    session.commit()
    return r.out()


@router.patch("/{rid}")
def set_status(rid: int, body: StatusIn, session: Session = Depends(get_session)):
    r = _get(session, rid)
    r.status = body.status
    session.commit()
    return r.out()


@router.delete("/{rid}", status_code=204)
def delete(rid: int, session: Session = Depends(get_session)):
    session.delete(_get(session, rid))
    session.commit()
