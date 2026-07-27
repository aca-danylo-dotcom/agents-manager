"""Модели данных.

Пять таблиц из плана MVP: клиенты, пользователи, агенты, сырые события и суточные
агрегаты. Всё, что показывают дашборды, считается из `events`; `daily_stats` —
предпосчитанные сутки, чтобы страницы не пересчитывали сырой лог на каждый заход.
"""

import secrets
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    """Текущее время в UTC. Все отметки времени храним в UTC, переводим при показе."""
    return datetime.now(timezone.utc)


# по префиксу ключ узнаётся в логах и в чужом .env
KEY_PREFIX = "as_"


def generate_api_key() -> str:
    """Ключ агента: префикс + 43 случайных символа. Проверка ключа — в app/security.py."""
    return KEY_PREFIX + secrets.token_urlsafe(32)


class Client(Base):
    """Клиент агентства. Параметры экономии общие для всех его агентов."""

    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    contact: Mapped[str | None] = mapped_column(String(200))

    # параметры расчёта экономии — задаёт админ в карточке клиента
    hourly_rate: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=250)
    manual_min: Mapped[int] = mapped_column(Integer, nullable=False, default=6)

    # абонплата клиента: нужна для маржи, клиенту не показывается
    fee: Mapped[float | None] = mapped_column(Numeric(10, 2))

    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    users: Mapped[list["User"]] = relationship(back_populates="client", cascade="all, delete-orphan")
    agents: Mapped[list["Agent"]] = relationship(back_populates="client", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<Client {self.id} {self.name!r}>"


class User(Base):
    """Учётная запись для входа. Роль `client` привязана к своему клиенту, `admin` — ко всем."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="client")

    # у админа клиента нет
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))

    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    client: Mapped["Client | None"] = relationship(back_populates="users")

    def __repr__(self) -> str:
        return f"<User {self.id} {self.email!r} {self.role}>"


class Agent(Base):
    """Агент (бот) клиента. Ключ подставляется в .env бота и подписывает события."""

    __tablename__ = "agents"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    platform: Mapped[str] = mapped_column(String(50), nullable=False, default="Telegram")
    note: Mapped[str | None] = mapped_column(String(500))

    # ключ выдаётся сам: агента нельзя завести без него
    api_key: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True, default=generate_api_key
    )

    # время последнего события: по нему считается «активен / нет связи»
    last_seen: Mapped[datetime | None] = mapped_column(DateTime)

    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    client: Mapped["Client"] = relationship(back_populates="agents")
    events: Mapped[list["Event"]] = relationship(back_populates="agent", cascade="all, delete-orphan")
    daily_stats: Mapped[list["DailyStat"]] = relationship(back_populates="agent", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<Agent {self.id} {self.name!r}>"


class Event(Base):
    """Сырое событие от бота: operation_completed, error или tokens_used.

    Поля, специфичные для типа, лежат в `payload` — так протокол расширяется без миграций.
    """

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)

    type: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    # копия payload.external_user_id отдельной колонкой: уникальных клиентов за
    # неделю и месяц нельзя сложить из суточных агрегатов (один человек, писавший
    # три дня подряд, — один уникальный), их всегда считает distinct по событиям,
    # а по JSON-полю такой запрос базе не по силам
    external_user_id: Mapped[str | None] = mapped_column(String(200))

    # когда событие произошло у бота; created_at — когда доехало до нас
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    agent: Mapped["Agent"] = relationship(back_populates="events")

    __table_args__ = (
        # выборка «события агента за период» — основной запрос агрегации и аудита
        Index("ix_events_agent_occurred", "agent_id", "occurred_at"),
        Index("ix_events_type_occurred", "type", "occurred_at"),
        # distinct-подсчёт уникальных клиентов за период идёт целиком по индексу
        Index("ix_events_agent_user", "agent_id", "external_user_id", "occurred_at"),
    )

    def __repr__(self) -> str:
        return f"<Event {self.id} {self.type} agent={self.agent_id}>"


class DailyStat(Base):
    """Сутки работы одного агента в готовом виде — источник цифр для дашбордов.

    Сутки местные (см. `TZ_OFFSET_MIN`), а не UTC: пользователь смотрит на свой день.
    """

    __tablename__ = "daily_stats"

    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)

    # нагрузка. ops — разговоры (серии сообщений одного клиента, см. SESSION_GAP_MIN),
    # messages — сами сообщения. Разговор — то, что заменило живого оператора, по нему
    # считается экономия; сообщения нужны для средней скорости ответа.
    ops: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    messages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unique_users: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    repeat_users: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # как закрывались обращения (счёт по разговорам: одна эскалация внутри —
    # весь разговор escalated, бот его сам не закрыл)
    automated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    escalated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # достигнутые цели: {"booking": 3, "cancel": 1}. Словарём, а не колонкой на
    # каждую цель — у разных ботов они разные, и новая не потребует миграции
    goals: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    # скорость: суммы, а не средние. Среднее за неделю — не среднее из средних по
    # дням: день с тремя обращениями весит столько же, сколько день с тремя сотнями.
    # Сумма складывается по любому периоду и делится на его messages.
    reply_sum_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    wait_sum_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    # 24 корзины «сколько обращений в этот час» — гистограмма нагрузки на дашборде.
    # Лежит в агрегате, иначе часы пик пришлось бы считать по сырому логу за 90 дней.
    hours: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)

    # расход — только для агентства
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False, default=0)

    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    agent: Mapped["Agent"] = relationship(back_populates="daily_stats")

    __table_args__ = (
        # пересчёт суток должен обновлять строку, а не плодить дубли
        UniqueConstraint("agent_id", "day", name="uq_daily_agent_day"),
        Index("ix_daily_day", "day"),
    )

    def __repr__(self) -> str:
        return f"<DailyStat agent={self.agent_id} {self.day} ops={self.ops}>"


__all__ = [
    "Base",
    "Client",
    "User",
    "Agent",
    "Event",
    "DailyStat",
    "utcnow",
    "generate_api_key",
    "KEY_PREFIX",
]
