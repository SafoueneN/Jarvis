import logging
from contextlib import asynccontextmanager
from pathlib import Path

import groq
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import init_db
from .llm import LLMError
from .routers import ai, emails, reminders, tasks
from .services.emails import EmailConfigError
from .services.organizer import auto_sync_job
from .services.reminders import scheduler_job

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("assistant")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    scheduler = None
    if settings.scheduler_enabled:
        scheduler = BackgroundScheduler(timezone="UTC")
        scheduler.add_job(scheduler_job, "interval", seconds=settings.reminder_poll_seconds,
                          max_instances=1, coalesce=True, id="reminders")
        if settings.email_auto_sync_minutes > 0 and settings.imap_configured:
            scheduler.add_job(auto_sync_job, "interval", minutes=settings.email_auto_sync_minutes,
                              max_instances=1, coalesce=True, id="email-sync")
        scheduler.start()
        log.info("Scheduler démarré (rappels toutes les %ss)", settings.reminder_poll_seconds)
    if not settings.groq_api_key:
        log.warning("GROQ_API_KEY absent : les fonctions IA renverront une erreur.")
    try:
        yield
    finally:
        if scheduler:
            scheduler.shutdown(wait=False)


app = FastAPI(title="Assistant Groq", version="1.0.0", lifespan=lifespan)


@app.exception_handler(LLMError)
async def _llm_error(_: Request, exc: LLMError):
    return JSONResponse(status_code=502, content={"detail": str(exc)})


@app.exception_handler(groq.APIError)
async def _groq_error(_: Request, exc: groq.APIError):
    log.warning("Erreur Groq : %s", exc)
    status = getattr(exc, "status_code", 502)
    return JSONResponse(status_code=429 if status == 429 else 502, content={"detail": f"Groq : {exc.message}"})


@app.exception_handler(EmailConfigError)
async def _email_config(_: Request, exc: EmailConfigError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.get("/api/health")
def health():
    return {"ok": True, "groq": bool(settings.groq_api_key), "imap": settings.imap_configured,
            "smtp": settings.smtp_configured, "timezone": settings.timezone}


for r in (reminders.router, tasks.router, emails.router, ai.router):
    app.include_router(r, prefix="/api")

app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
