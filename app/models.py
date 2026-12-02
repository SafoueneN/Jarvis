"""Modèles persistés. Toutes les dates sont stockées en UTC naïf."""
from datetime import date, datetime, timezone

from sqlalchemy import DateTime
from sqlmodel import Field, SQLModel

RECURRENCES = ("none", "daily", "weekly", "monthly")
EMAIL_CATEGORIES = ("urgent", "travail", "personnel", "finance", "rendez-vous", "newsletter", "promotion", "autre")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso_utc(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=timezone.utc).isoformat() if dt else None


# sa_type=DateTime : stockage naïf explicite (les versions récentes de SQLModel exigent sinon des dates "aware")
class Reminder(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    notes: str | None = None
    due_at: datetime = Field(index=True, sa_type=DateTime)
    recurrence: str = "none"
    status: str = Field(default="pending", index=True)  # pending | fired | done | cancelled
    notified: bool = False
    created_at: datetime = Field(default_factory=utcnow, sa_type=DateTime)
    fired_at: datetime | None = Field(default=None, sa_type=DateTime)

    def out(self) -> dict:
        d = self.model_dump()
        for k in ("due_at", "created_at", "fired_at"):
            d[k] = iso_utc(getattr(self, k))
        return d


class Task(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    notes: str | None = None
    priority: int = 2  # 1 = haute, 2 = normale, 3 = basse
    category: str = "général"
    due_date: date | None = None
    done: bool = False
    source: str = "manual"  # manual | email | braindump | assistant
    email_id: int | None = Field(default=None, foreign_key="emailmessage.id")
    created_at: datetime = Field(default_factory=utcnow, sa_type=DateTime)


class EmailMessage(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    message_id: str = Field(index=True, unique=True)
    sender: str
    subject: str
    received_at: datetime | None = Field(default=None, sa_type=DateTime)
    snippet: str = ""
    body: str = ""
    category: str | None = None
    priority: int | None = None
    summary: str | None = None
    action_required: bool = False
    organized: bool = Field(default=False, index=True)

    def out(self, with_body: bool = False) -> dict:
        d = self.model_dump(exclude=None if with_body else {"body"})
        d["received_at"] = iso_utc(self.received_at)
        return d
