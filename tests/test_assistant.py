"""Teste la boucle de tool calling avec un faux client Groq."""
import json
from types import SimpleNamespace as NS

from sqlmodel import select

from app.llm import _chunks
from app.models import Reminder, Task


def _tool_call(name, args, id_="call_1"):
    fn = NS(name=name, arguments=json.dumps(args))
    return NS(id=id_, function=fn, model_dump=lambda: {"id": id_, "type": "function",
                                                       "function": {"name": name, "arguments": json.dumps(args)}})


def test_assistant_creates_reminder_and_task(client, session, monkeypatch):
    replies = iter([
        NS(content=None, tool_calls=[
            _tool_call("create_reminder", {"title": "Dentiste", "due_at": "2026-12-03T10:00"}, "c1"),
            _tool_call("create_task", {"title": "Préparer la démo", "priority": 1}, "c2"),
        ]),
        NS(content="C'est noté !", tool_calls=None),
    ])
    seen = []
    def fake_chat(messages, **kw):
        seen.append(messages)
        return next(replies)
    monkeypatch.setattr("app.llm.chat", fake_chat)

    r = client.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "..."}]}).json()

    assert r["reply"] == "C'est noté !" and r["changed"] is True
    assert session.exec(select(Reminder)).one().title == "Dentiste"
    assert session.exec(select(Task)).one().priority == 1
    assert [m["role"] for m in seen[1][-2:]] == ["tool", "tool"]


def test_assistant_cannot_send_email_only_draft(client, monkeypatch):
    replies = iter([
        NS(content=None, tool_calls=[_tool_call("draft_email", {"to": "a@b.fr", "subject": "Hi", "body": "Yo"})]),
        NS(content="Brouillon prêt.", tool_calls=None),
    ])
    monkeypatch.setattr("app.llm.chat", lambda *a, **k: next(replies))
    sent = []
    monkeypatch.setattr("app.services.emails.send", lambda *a: sent.append(a))

    r = client.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "écris à a@b.fr"}]}).json()

    assert r["drafts"] == [{"to": "a@b.fr", "subject": "Hi", "body": "Yo"}]
    assert sent == []


def test_unknown_tool_is_reported_not_raised(client, monkeypatch):
    replies = iter([NS(content=None, tool_calls=[_tool_call("rm_rf", {})]), NS(content="ok", tool_calls=None)])
    monkeypatch.setattr("app.llm.chat", lambda *a, **k: next(replies))
    assert client.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "x"}]}).status_code == 200


def test_tts_chunks_respect_limit():
    text = "Bonjour. " * 50 + "x" * 400
    chunks = _chunks(text, 180)
    assert all(len(c) <= 180 for c in chunks)
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")


def test_tasks_crud(client):
    t = client.post("/api/tasks", json={"title": "Écrire le README", "priority": 1}).json()
    client.patch(f"/api/tasks/{t['id']}", json={"done": True})
    assert client.get("/api/tasks").json() == []
    assert client.get("/api/tasks?include_done=true").json()[0]["done"] is True
