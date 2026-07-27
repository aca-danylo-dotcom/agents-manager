"""Приём событий от ботов: POST /api/v1/events.

Ответ 202: событие принято и записано в сырой лог. Считает метрики из него
агрегация (`app/rollup.py`) — здесь запись должна быть максимально дешёвой, потому
что боты шлют события в горячем пути и ждать нас не должны.
"""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Agent, Event, utcnow
from app.schemas import EventAccepted, EventIn
from app.security import require_agent

router = APIRouter(prefix="/api/v1", tags=["events"])


@router.post("/events", status_code=status.HTTP_202_ACCEPTED, response_model=EventAccepted)
def ingest_event(
    event: EventIn,
    agent: Agent = Depends(require_agent),
    db: Session = Depends(get_db),
) -> EventAccepted:
    """Записать событие агента, чей ключ пришёл в заголовке."""
    payload = event.payload.model_dump(mode="json")
    external_user_id = payload.get("external_user_id")

    row = Event(
        agent_id=agent.id,
        type=event.type,
        # mode="json" — чтобы вложенные даты легли в JSON-колонку строками
        payload=payload,
        # копией в колонку: по ней считаются уникальные клиенты за период,
        # запрос distinct по JSON-полю база не потянет
        external_user_id=str(external_user_id) if external_user_id is not None else None,
        occurred_at=event.occurred_at or utcnow(),
    )
    db.add(row)

    # по last_seen страницы показывают «активен / нет связи»
    agent.last_seen = utcnow()

    db.commit()
    return EventAccepted(event_id=row.id)
