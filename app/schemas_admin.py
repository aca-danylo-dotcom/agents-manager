"""Схемы админки: клиенты, их параметры экономии и агенты.

Отделены от `schemas.py`: там протокол ботов, который расширяется свободно, здесь —
внутренние операции агентства, где лишние поля лучше отвергать, а не сохранять.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    """Опечатка в поле должна быть ошибкой, а не молча проигнорированной правкой."""

    model_config = ConfigDict(extra="forbid")


class _FromDb(BaseModel):
    """Ответ собирается прямо из объекта SQLAlchemy."""

    model_config = ConfigDict(from_attributes=True)


class ClientCreate(_Strict):
    """Новый клиент. Параметры экономии имеют разумные значения по умолчанию."""

    name: str = Field(min_length=1, max_length=200)
    contact: str | None = Field(default=None, max_length=200)

    # ставка человека и время на одно обращение вручную — из них считается экономия
    hourly_rate: float = Field(default=250, ge=0)
    manual_min: int = Field(default=6, ge=1, le=600)

    # абонплата: нужна для маржи, клиенту не показывается
    fee: float | None = Field(default=None, ge=0)


class ClientUpdate(_Strict):
    """Правка клиента. Меняются только присланные поля, остальные остаются как были."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    contact: str | None = Field(default=None, max_length=200)
    hourly_rate: float | None = Field(default=None, ge=0)
    manual_min: int | None = Field(default=None, ge=1, le=600)
    fee: float | None = Field(default=None, ge=0)


class AgentCreate(_Strict):
    """Новый агент клиента. Ключ выдаёт система, задать его снаружи нельзя."""

    name: str = Field(min_length=1, max_length=200)
    platform: str = Field(default="Telegram", max_length=50)
    note: str | None = Field(default=None, max_length=500)


class AgentOut(_FromDb):
    """Агент вместе с ключом: ключ нужен админу, чтобы вписать его в `.env` бота."""

    id: int
    client_id: int
    name: str
    platform: str
    note: str | None
    api_key: str
    last_seen: datetime | None
    created_at: datetime


class ClientOut(_FromDb):
    """Клиент со своими агентами — карточка целиком, без отдельного запроса за агентами."""

    id: int
    name: str
    contact: str | None
    hourly_rate: float
    manual_min: int
    fee: float | None
    created_at: datetime
    agents: list[AgentOut] = []
