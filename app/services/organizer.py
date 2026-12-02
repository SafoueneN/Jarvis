"""Organisation : tri des emails, extraction de tâches, brain dump, briefing quotidien."""
import json
import logging
from datetime import date, timedelta

from sqlmodel import Session, select

from .. import llm
from ..config import settings
from ..db import engine
from ..models import EMAIL_CATEGORIES, EmailMessage, Reminder, Task, utcnow
from . import emails as email_service
from .reminders import local_now, to_local

log = logging.getLogger(__name__)
BATCH = 8


def _parse_date(value) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _priority(value, default: int = 2) -> int:
    try:
        return min(3, max(1, int(value)))
    except (TypeError, ValueError):
        return default


def organize_emails(session: Session, limit: int = 24) -> dict:
    pending = session.exec(select(EmailMessage).where(EmailMessage.organized == False)  # noqa: E712
                           .order_by(EmailMessage.received_at.desc()).limit(limit)).all()
    today = local_now().date().isoformat()
    system = (
        "Tu es un assistant qui trie une boîte mail. Pour chaque email, donne : "
        f"category parmi {list(EMAIL_CATEGORIES)}, priority (1=haute, 2=normale, 3=basse), "
        "summary (1 phrase en français), action_required (bool), "
        "tasks (liste de {title, due_date: YYYY-MM-DD|null}, vide si aucune action concrète). "
        f"Aujourd'hui : {today}. Réponds en JSON : {{\"emails\": [{{\"id\": int, ...}}]}}."
    )
    stats = {"organized": 0, "tasks_created": 0}
    for i in range(0, len(pending), BATCH):
        batch = {e.id: e for e in pending[i:i + BATCH]}
        payload = [{"id": e.id, "from": e.sender, "subject": e.subject, "body": e.body[:1500]}
                   for e in batch.values()]
        result = llm.complete_json(system, json.dumps(payload, ensure_ascii=False), max_tokens=3000)
        for item in result.get("emails", []):
            e = batch.get(item.get("id"))
            if not e:
                continue  # id halluciné
            e.category = item.get("category") if item.get("category") in EMAIL_CATEGORIES else "autre"
            e.priority = _priority(item.get("priority"))
            e.summary = (item.get("summary") or "")[:500]
            e.action_required = bool(item.get("action_required"))
            e.organized = True
            stats["organized"] += 1
            for t in item.get("tasks") or []:
                if t.get("title"):
                    session.add(Task(title=t["title"][:200], due_date=_parse_date(t.get("due_date")),
                                     priority=e.priority, category=e.category, source="email", email_id=e.id))
                    stats["tasks_created"] += 1
        session.commit()
    return stats


def braindump(session: Session, text: str) -> list[Task]:
    """Transforme un texte libre (« faut que je… ») en tâches priorisées."""
    system = (
        "Transforme ce brain dump en tâches concrètes et actionnables. "
        f"Aujourd'hui : {local_now():%Y-%m-%d (%A)}. "
        'Réponds en JSON : {"tasks": [{"title": str, "priority": 1|2|3, "category": str, '
        '"due_date": "YYYY-MM-DD"|null, "notes": str|null}]}. Catégories courtes en français.'
    )
    data = llm.complete_json(system, text)
    tasks = [Task(title=t["title"][:200], priority=_priority(t.get("priority")),
                  category=(t.get("category") or "général")[:40], due_date=_parse_date(t.get("due_date")),
                  notes=t.get("notes"), source="braindump")
             for t in data.get("tasks", []) if t.get("title")]
    session.add_all(tasks); session.commit()
    for t in tasks:
        session.refresh(t)
    return tasks


def daily_briefing(session: Session) -> str:
    now = utcnow()
    tasks = session.exec(select(Task).where(Task.done == False)  # noqa: E712
                         .order_by(Task.priority, Task.due_date).limit(25)).all()
    reminders = session.exec(select(Reminder).where(Reminder.status == "pending",
                                                    Reminder.due_at <= now + timedelta(hours=24))
                             .order_by(Reminder.due_at)).all()
    mails = session.exec(select(EmailMessage).where(EmailMessage.priority == 1)
                         .order_by(EmailMessage.received_at.desc()).limit(10)).all()
    context = {
        "taches": [{"titre": t.title, "priorite": t.priority, "echeance": str(t.due_date or "")} for t in tasks],
        "rappels_24h": [{"titre": r.title, "heure_locale": f"{to_local(r.due_at):%Y-%m-%d %H:%M}"}
                        for r in reminders],
        "emails_importants": [{"de": m.sender, "objet": m.subject, "resume": m.summary} for m in mails],
    }
    system = (
        f"Tu es un assistant personnel. Nous sommes le {local_now():%A %d %B %Y, %H:%M} ({settings.timezone}). "
        "Rédige un briefing oral en français (sera lu à voix haute) : salutation brève, les 3 priorités du jour, "
        "les rappels à venir avec l'heure locale, les emails qui demandent une réponse, puis un conseil "
        "d'organisation. Pas de markdown, phrases courtes, 150 mots max."
    )
    return llm.complete(system, json.dumps(context, ensure_ascii=False), max_tokens=600)


def auto_sync_job() -> None:
    try:
        with Session(engine) as s:
            n = email_service.sync_inbox(s)
            if n:
                log.info("%s nouveaux emails, organisation…", n)
                organize_emails(s)
    except Exception:
        log.exception("Échec de la synchronisation email automatique")
