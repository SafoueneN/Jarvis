import calendar
import logging
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from .. import llm
from ..config import settings
from ..db import engine
from ..models import RECURRENCES, Reminder, utcnow

log = logging.getLogger(__name__)


def to_utc_naive(dt: datetime) -> datetime:
    """Datetime naïf = heure locale (settings.timezone) ; aware = converti. Retour : UTC naïf."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=settings.tz)
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def to_local(dt: datetime) -> datetime:
    """UTC naïf -> heure locale aware."""
    return dt.replace(tzinfo=timezone.utc).astimezone(settings.tz)


def local_now() -> datetime:
    return datetime.now(settings.tz)


def next_occurrence(dt: datetime, recurrence: str) -> datetime | None:
    if recurrence == "daily":
        return dt + timedelta(days=1)
    if recurrence == "weekly":
        return dt + timedelta(weeks=1)
    if recurrence == "monthly":
        y, m = (dt.year + 1, 1) if dt.month == 12 else (dt.year, dt.month + 1)
        return dt.replace(year=y, month=m, day=min(dt.day, calendar.monthrange(y, m)[1]))
    return None


def create(session: Session, title: str, due_at: datetime, recurrence: str = "none",
           notes: str | None = None) -> Reminder:
    if recurrence not in RECURRENCES:
        raise ValueError(f"recurrence doit être parmi {RECURRENCES}")
    r = Reminder(title=title.strip(), due_at=to_utc_naive(due_at), recurrence=recurrence, notes=notes)
    session.add(r); session.commit(); session.refresh(r)
    return r


def parse_natural(text: str) -> dict:
    """« rappelle-moi d'appeler Paul demain à 15h » -> {title, due_at(local), recurrence, notes}."""
    now = local_now()
    system = (
        "Tu extrais un rappel d'une phrase en langage naturel. "
        f"Maintenant : {now:%Y-%m-%dT%H:%M} ({now:%A}), fuseau {settings.timezone}. "
        'Réponds en JSON : {"title": str, "due_at": "YYYY-MM-DDTHH:MM" (heure locale), '
        '"recurrence": "none"|"daily"|"weekly"|"monthly", "notes": str|null}. '
        "Si aucune heure n'est donnée, utilise 09:00. Le titre est court et à l'infinitif."
    )
    data = llm.complete_json(system, text, model=settings.groq_fast_model, max_tokens=300)
    try:
        due = datetime.fromisoformat(data["due_at"])
    except (KeyError, TypeError, ValueError) as exc:
        raise llm.LLMError(f"Date de rappel introuvable dans : {data}") from exc
    rec = data.get("recurrence") if data.get("recurrence") in RECURRENCES else "none"
    return {"title": data.get("title") or text, "due_at": due, "recurrence": rec, "notes": data.get("notes")}


def fire_due(session: Session, now: datetime | None = None) -> list[Reminder]:
    """Passe les rappels échus à 'fired' et planifie l'occurrence suivante s'ils sont récurrents."""
    now = now or utcnow()
    due = session.exec(select(Reminder).where(Reminder.status == "pending", Reminder.due_at <= now)).all()
    for r in due:
        r.status, r.fired_at, r.notified = "fired", now, False
        nxt = next_occurrence(r.due_at, r.recurrence)
        while nxt and nxt <= now:  # rattrape les occurrences manquées (serveur éteint)
            nxt = next_occurrence(nxt, r.recurrence)
        if nxt:
            session.add(Reminder(title=r.title, notes=r.notes, due_at=nxt, recurrence=r.recurrence))
    session.commit()
    return list(due)


def scheduler_job() -> None:
    try:
        with Session(engine) as s:
            for r in fire_due(s):
                log.info("Rappel déclenché : #%s %s", r.id, r.title)
    except Exception:  # le scheduler ne doit jamais mourir
        log.exception("Échec de la vérification des rappels")
