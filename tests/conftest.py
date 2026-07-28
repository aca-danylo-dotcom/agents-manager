"""Общая обвязка тестов: отдельная временная база, чистая на каждый запуск.

По умолчанию база — временный файл SQLite. Чтобы прогнать тот же набор на рабочем
Postgres, задайте `TEST_DATABASE_URL` (тесты создают и сносят схему целиком, поэтому
подставлять туда боевую базу нельзя — только пустую проверочную).
"""

import os
import tempfile
from pathlib import Path

# адрес базы читается при импорте app.config, поэтому подменяем его до импортов ниже
_TMP_DB = Path(tempfile.mkdtemp(prefix="agent-stats-tests-")) / "test.db"
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{_TMP_DB}"
os.environ["DB_PATH"] = str(_TMP_DB)

# ночная агрегация в тестах не нужна: свёртку тесты вызывают сами и проверяют
# результат, а фоновый планировщик только мешал бы — он бы дописывал строки
# посреди чужих проверок
os.environ["ROLLUP_ENABLED"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Agent, Client  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _schema():
    """Схема поднимается из моделей: миграции проверяются отдельно, командой alembic."""
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture()
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def agent(db):
    """Клиент с одним агентом. Ключ генерируется моделью."""
    owner = Client(name="Тестовый клиент")
    db.add(owner)
    db.flush()
    created = Agent(client_id=owner.id, name="Тестовый агент")
    db.add(created)
    db.commit()
    yield created
    db.delete(owner)
    db.commit()


@pytest.fixture()
def auth(agent):
    return {"Authorization": f"Bearer {agent.api_key}"}
