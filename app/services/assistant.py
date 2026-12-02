"""Agent conversationnel : Groq tool calling sur les rappels, tâches et emails.

Sécurité : l'agent ne peut PAS envoyer d'email. Il produit des brouillons que
l'utilisateur valide dans l'interface (POST /api/emails/send).
"""
import json
import logging
from datetime import date, datetime

from sqlmodel import Session, select

from .. import llm
from ..models import EmailMessage, Reminder, Task
from . import organizer, reminders
from .reminders import local_now, to_local

log = logging.getLogger(__name__)
MAX_STEPS = 5


def _fn(name: str, description: str, properties: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {}, "required": required or []}}}


TOOLS = [
    _fn("create_reminder", "Crée un rappel à une date/heure précise.", {
        "title": {"type": "string"},
        "due_at": {"type": "string", "description": "Heure locale ISO YYYY-MM-DDTHH:MM"},
        "recurrence": {"type": "string", "enum": ["none", "daily", "weekly", "monthly"]},
    }, ["title", "due_at"]),
    _fn("list_reminders", "Liste les rappels à venir."),
    _fn("cancel_reminder", "Annule un rappel par son id.", {"id": {"type": "integer"}}, ["id"]),
    _fn("create_task", "Ajoute une tâche à la liste.", {
        "title": {"type": "string"},
        "priority": {"type": "integer", "enum": [1, 2, 3], "description": "1=haute, 3=basse"},
        "due_date": {"type": "string", "description": "YYYY-MM-DD"},
        "category": {"type": "string"},
    }, ["title"]),
    _fn("list_tasks", "Liste les tâches non terminées, triées par priorité."),
    _fn("complete_task", "Marque une tâche comme terminée.", {"id": {"type": "integer"}}, ["id"]),
    _fn("get_emails", "Lit les emails synchronisés (déjà triés et résumés).", {
        "only_important": {"type": "boolean"}, "limit": {"type": "integer"}}),
    _fn("draft_email", "Prépare un brouillon d'email que l'utilisateur validera avant envoi.", {
        "to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"},
    }, ["to", "subject", "body"]),
    _fn("daily_briefing", "Génère le briefing du jour (priorités, rappels, emails importants)."),
]


class ToolRunner:
    def __init__(self, session: Session):
        self.s = session
        self.drafts: list[dict] = []
        self.changed = False  # pour que l'UI rafraîchisse ses listes

    def run(self, name: str, args: dict):
        handler = getattr(self, f"t_{name}", None)
        if not handler:
            return {"error": f"outil inconnu : {name}"}
        try:
            return handler(**args)
        except Exception as exc:  # renvoyé au modèle pour qu'il corrige
            log.warning("Outil %s en échec : %s", name, exc)
            return {"error": str(exc)}

    def t_create_reminder(self, title, due_at, recurrence="none"):
        r = reminders.create(self.s, title, datetime.fromisoformat(due_at), recurrence or "none")
        self.changed = True
        return {"id": r.id, "title": r.title, "due_local": f"{to_local(r.due_at):%Y-%m-%d %H:%M}"}

    def t_list_reminders(self):
        rows = self.s.exec(select(Reminder).where(Reminder.status == "pending").order_by(Reminder.due_at)).all()
        return [{"id": r.id, "title": r.title, "due_local": f"{to_local(r.due_at):%Y-%m-%d %H:%M}",
                 "recurrence": r.recurrence} for r in rows]

    def t_cancel_reminder(self, id):
        r = self.s.get(Reminder, id)
        if not r:
            return {"error": "rappel introuvable"}
        r.status = "cancelled"; self.s.commit(); self.changed = True
        return {"ok": True}

    def t_create_task(self, title, priority=2, due_date=None, category="général"):
        t = Task(title=title, priority=organizer._priority(priority), category=category or "général",
                 due_date=date.fromisoformat(due_date) if due_date else None, source="assistant")
        self.s.add(t); self.s.commit(); self.s.refresh(t); self.changed = True
        return {"id": t.id, "title": t.title}

    def t_list_tasks(self):
        rows = self.s.exec(select(Task).where(Task.done == False).order_by(Task.priority, Task.due_date)).all()  # noqa: E712
        return [{"id": t.id, "title": t.title, "priority": t.priority, "due_date": str(t.due_date or ""),
                 "category": t.category} for t in rows]

    def t_complete_task(self, id):
        t = self.s.get(Task, id)
        if not t:
            return {"error": "tâche introuvable"}
        t.done = True; self.s.commit(); self.changed = True
        return {"ok": True}

    def t_get_emails(self, only_important=False, limit=10):
        q = select(EmailMessage).order_by(EmailMessage.received_at.desc()).limit(min(int(limit or 10), 25))
        if only_important:
            q = q.where(EmailMessage.priority == 1)
        return [{"id": m.id, "from": m.sender, "subject": m.subject, "summary": m.summary or m.snippet,
                 "category": m.category, "action_required": m.action_required} for m in self.s.exec(q).all()]

    def t_draft_email(self, to, subject, body):
        self.drafts.append({"to": to, "subject": subject, "body": body})
        return {"ok": True, "note": "Brouillon affiché à l'utilisateur, il doit cliquer sur Envoyer."}

    def t_daily_briefing(self):
        return {"briefing": organizer.daily_briefing(self.s)}


def _system_prompt() -> str:
    now = local_now()
    return (
        "Tu es un assistant personnel efficace qui parle français. Tu gères les rappels, les tâches, "
        "les emails et l'organisation de l'utilisateur grâce à tes outils. "
        f"Date et heure locales : {now:%Y-%m-%d %H:%M} ({now:%A}). "
        "Utilise les outils plutôt que d'inventer. Pour envoyer un email, prépare toujours un brouillon "
        "avec draft_email : tu ne peux pas envoyer toi-même. Réponses brèves et concrètes."
    )


def chat(session: Session, history: list[dict]) -> dict:
    messages = [{"role": "system", "content": _system_prompt()}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-20:]
                 if m.get("role") in ("user", "assistant") and m.get("content")]
    runner = ToolRunner(session)

    for _ in range(MAX_STEPS):
        msg = llm.chat(messages, tools=TOOLS, max_tokens=1024)
        if not msg.tool_calls:
            return {"reply": msg.content or "", "drafts": runner.drafts, "changed": runner.changed}
        messages.append({"role": "assistant", "content": msg.content or "",
                         "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            result = runner.run(tc.function.name, args)
            messages.append({"role": "tool", "tool_call_id": tc.id,
                             "content": json.dumps(result, ensure_ascii=False, default=str)})

    return {"reply": "Je n'ai pas pu terminer cette demande, peux-tu la reformuler ?",
            "drafts": runner.drafts, "changed": runner.changed}
