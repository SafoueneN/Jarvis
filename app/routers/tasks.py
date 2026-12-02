from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from ..db import get_session
from ..models import Task

router = APIRouter(prefix="/tasks", tags=["tâches"])


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    notes: str | None = None
    priority: int = Field(2, ge=1, le=3)
    category: str = "général"
    due_date: date | None = None


class TaskPatch(BaseModel):
    title: str | None = None
    notes: str | None = None
    priority: int | None = Field(None, ge=1, le=3)
    category: str | None = None
    due_date: date | None = None
    done: bool | None = None


@router.get("")
def list_tasks(include_done: bool = False, session: Session = Depends(get_session)):
    q = select(Task).order_by(Task.done, Task.priority, Task.due_date, Task.id)
    if not include_done:
        q = q.where(Task.done == False)  # noqa: E712
    return session.exec(q).all()


@router.post("", status_code=201)
def create_task(body: TaskIn, session: Session = Depends(get_session)):
    t = Task(**body.model_dump())
    session.add(t); session.commit(); session.refresh(t)
    return t


@router.patch("/{tid}")
def update_task(tid: int, body: TaskPatch, session: Session = Depends(get_session)):
    t = session.get(Task, tid)
    if not t:
        raise HTTPException(404, "Tâche introuvable")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(t, k, v)
    session.commit(); session.refresh(t)
    return t


@router.delete("/{tid}", status_code=204)
def delete_task(tid: int, session: Session = Depends(get_session)):
    t = session.get(Task, tid)
    if not t:
        raise HTTPException(404, "Tâche introuvable")
    session.delete(t); session.commit()
