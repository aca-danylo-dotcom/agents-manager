"""Ключи агентов: выдача и проверка.

Ключ выдаётся один раз при создании агента и живёт в `.env` бота. Им подписывается
каждое событие: заголовок `Authorization: Bearer <ключ>`. Это доступ бота к записи
своих событий — не вход человека на сайт, вход появится на этапе 9.
"""

from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.db import get_db

# сама генерация живёт рядом с моделью: это значение по умолчанию для колонки api_key
from app.models import Agent, generate_api_key  # noqa: F401 — реэкспорт для админки и скриптов


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_agent(
    authorization: Annotated[str | None, Header()] = None,
    db: Session = Depends(get_db),
) -> Agent:
    """Достать агента по ключу из заголовка. Без ключа или с чужим — 401."""
    if not authorization:
        raise _unauthorized("Нужен заголовок Authorization: Bearer <api_key>")

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized("Ожидается схема Bearer")

    agent = db.query(Agent).filter(Agent.api_key == token.strip()).one_or_none()
    if agent is None:
        raise _unauthorized("Неизвестный ключ агента")
    return agent
