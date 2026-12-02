import os
import tempfile
from pathlib import Path

import pytest

# Configuration isolée AVANT l'import de l'application
_tmp = Path(tempfile.mkdtemp())
os.environ.update(
    DATABASE_URL=f"sqlite:///{(_tmp / 'test.db').as_posix()}",
    SCHEDULER_ENABLED="false",
    GROQ_API_KEY="test-key",
    TIMEZONE="Europe/Paris",
    IMAP_HOST="", SMTP_HOST="",
)

from fastapi.testclient import TestClient  # noqa: E402
from sqlmodel import Session, SQLModel  # noqa: E402

from app.db import engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def clean_db():
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    yield


@pytest.fixture
def session():
    with Session(engine) as s:
        yield s


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
