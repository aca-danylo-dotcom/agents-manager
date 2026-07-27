"""Схемы входящих событий.

Три типа из плана. Поля, специфичные для типа, лежат в `payload`; неизвестные поля
не отбрасываются и не роняют запрос — так протокол расширяется без миграций и без
одновременного обновления всех ботов.
"""

from datetime import datetime, timezone
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator


def to_utc_naive(value: datetime | None) -> datetime | None:
    """Привести время к UTC и снять таймзону: в базе всё хранится в UTC без смещения."""
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc)
    return value.replace(tzinfo=None)


class _Payload(BaseModel):
    """Общая часть: лишние поля бот может слать свободно, они сохранятся как есть."""

    model_config = ConfigDict(extra="allow")


class OperationPayload(_Payload):
    """Операция завершена — основа почти всех метрик."""

    external_user_id: str = Field(min_length=1, max_length=200)
    started_at: datetime | None = None
    responded_at: datetime | None = None
    result: Literal["automated", "escalated"] = "automated"


class ErrorPayload(_Payload):
    """Ошибка у бота — для error rate и админского лога."""

    kind: str = Field(default="unknown", max_length=100)
    message: str = Field(default="", max_length=2000)


class TokensPayload(_Payload):
    """Расход модели — только для агентства."""

    tokens_in: int = Field(default=0, ge=0)
    tokens_out: int = Field(default=0, ge=0)
    cost: float = Field(default=0, ge=0)
    provider: str | None = Field(default=None, max_length=50)


class _Event(BaseModel):
    """Конверт события. `occurred_at` — время у бота; пустое означает «сейчас»."""

    occurred_at: datetime | None = None

    @field_validator("occurred_at")
    @classmethod
    def _normalize_time(cls, value: datetime | None) -> datetime | None:
        return to_utc_naive(value)


class OperationEvent(_Event):
    type: Literal["operation_completed"]
    payload: OperationPayload


class ErrorEvent(_Event):
    type: Literal["error"]
    payload: ErrorPayload


class TokensEvent(_Event):
    type: Literal["tokens_used"]
    payload: TokensPayload


EventIn = Annotated[
    Union[OperationEvent, ErrorEvent, TokensEvent],
    Field(discriminator="type"),
]


class EventAccepted(BaseModel):
    """Ответ на принятое событие."""

    status: Literal["accepted"] = "accepted"
    event_id: int
