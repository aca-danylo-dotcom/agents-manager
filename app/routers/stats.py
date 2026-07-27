"""Данные для дашбордов: /api/v1/stats.

Страница делает один запрос и получает всё, что ей нужно, одним объектом — клиентов,
агентов и метрики по дням. Формат повторяет `mock-data.js`, поэтому вёрстка этапа 2
работает без переделки, а без сервера (GitHub Pages, открытый файл) откатывается на
тестовые данные.

`client_id` включает клиентский слой: в ответе нет ни токенов, ни себестоимости, ни
ключей агентов, ни лога ошибок. Проверки прав пока нет — это этап 9; до тех пор адрес
открыт ровно так же, как и остальная админка.
"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Client
from app.schemas_stats import Snapshot
from app.stats import DEFAULT_DAYS, MAX_DAYS, build_snapshot

router = APIRouter(prefix="/api/v1/stats", tags=["stats"])


@router.get(
    "/snapshot",
    response_model=Snapshot,
    # внутренние поля объявлены необязательными: в клиентском слое их нет вовсе,
    # а не «есть, но null» — так на странице неоткуда взяться пустой колонке
    response_model_exclude_none=True,
)
def snapshot(
    days: int = Query(DEFAULT_DAYS, ge=1, le=MAX_DAYS, description="глубина истории в днях"),
    client_id: int | None = Query(None, description="только этот клиент, без внутренних метрик"),
    db: Session = Depends(get_db),
) -> dict:
    """Снимок данных для страниц: клиенты, агенты, метрики по дням."""
    if client_id is not None and db.get(Client, client_id) is None:
        raise HTTPException(status_code=404, detail=f"Клиент {client_id} не найден")

    return build_snapshot(db, days=days, client_id=client_id, internal=client_id is None)
