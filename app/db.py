"""Подключение к базе: engine, фабрика сессий, базовый класс моделей."""

from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import DATABASE_URL

_IS_SQLITE = DATABASE_URL.startswith("sqlite")

# check_same_thread нужен только SQLite: сессию создаёт один поток, работает другой
_connect_args = {"check_same_thread": False} if _IS_SQLITE else {}

# Postgres у нас облачный (Neon) и гасит вычисления после нескольких минут тишины:
# соединение в пуле к этому моменту уже мертво. pool_pre_ping проверяет его перед
# выдачей и переоткрывает молча, pool_recycle не даёт залежаться совсем старым.
_pool_args = {} if _IS_SQLITE else {"pool_pre_ping": True, "pool_recycle": 300}

engine = create_engine(DATABASE_URL, connect_args=_connect_args, future=True, **_pool_args)

if _IS_SQLITE:

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _record):
        """SQLite по умолчанию игнорирует внешние ключи — включаем на каждом соединении."""
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    """Базовый класс всех моделей."""


def get_db() -> Iterator[Session]:
    """Зависимость FastAPI: сессия на время запроса."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
