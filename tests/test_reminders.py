from datetime import datetime, timedelta

from sqlmodel import select

from app.models import Reminder
from app.services import reminders as svc


def test_next_occurrence_monthly_clamps_end_of_month():
    assert svc.next_occurrence(datetime(2026, 1, 31, 9), "monthly") == datetime(2026, 2, 28, 9)
    assert svc.next_occurrence(datetime(2026, 12, 15, 9), "monthly") == datetime(2027, 1, 15, 9)
    assert svc.next_occurrence(datetime(2026, 1, 1), "none") is None


def test_naive_input_is_local_time():
    # Paris en hiver = UTC+1
    assert svc.to_utc_naive(datetime(2026, 12, 1, 15, 0)) == datetime(2026, 12, 1, 14, 0)


def test_fire_due_marks_fired_and_schedules_next(session):
    now = datetime(2026, 12, 1, 12, 0)
    svc.create(session, "Stand-up", datetime(2026, 12, 1, 10, 0), "daily")   # échu
    svc.create(session, "Plus tard", datetime(2026, 12, 2, 10, 0))           # futur

    fired = svc.fire_due(session, now=now)

    assert [r.title for r in fired] == ["Stand-up"]
    pending = [r for r in session.exec(select(Reminder)).all() if r.status == "pending"]
    nxt = next(r for r in pending if r.title == "Stand-up")
    assert nxt.due_at == datetime(2026, 12, 2, 9, 0)  # 10h Paris = 9h UTC, J+1


def test_fire_due_skips_missed_occurrences(session):
    svc.create(session, "Daily", datetime(2026, 11, 1, 10, 0), "daily")
    now = datetime(2026, 12, 1, 12, 0)
    svc.fire_due(session, now=now)
    nxt = [r for r in session.exec(select(Reminder)).all() if r.status == "pending"][0]
    assert now < nxt.due_at <= now + timedelta(days=1)


def test_notification_flow(client, session):
    r = svc.create(session, "Appeler Paul", datetime(2000, 1, 1, 9))
    svc.fire_due(session)
    assert [n["id"] for n in client.get("/api/reminders/notifications").json()] == [r.id]
    client.post(f"/api/reminders/{r.id}/ack")
    assert client.get("/api/reminders/notifications").json() == []


def test_parse_natural_creates_reminder(client, monkeypatch):
    monkeypatch.setattr("app.llm.complete_json", lambda *a, **k: {
        "title": "Appeler Paul", "due_at": "2026-12-02T15:00", "recurrence": "none", "notes": None})
    r = client.post("/api/reminders/parse", json={"text": "rappelle-moi d'appeler Paul demain à 15h"}).json()
    assert r["title"] == "Appeler Paul"
    assert r["due_at"].startswith("2026-12-02T14:00")  # renvoyé en UTC
