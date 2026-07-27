"""Ночная джоба: раз в сутки сворачивает вчерашний день в `daily_stats`.

Живёт внутри процесса приложения (APScheduler), а не в системном cron: одно
разворачивание, одна конфигурация, ничего не надо прописывать в crontab на сервере.
Цена решения — джоба работает, только пока поднят uvicorn; поэтому при старте
приложение сначала догоняет пропущенное (`backfill`), а уже потом ждёт полуночи.

Все расчёты по местному времени (`TZ_OFFSET_MIN`), а расписание задаётся в UTC:
на сервере часовой пояс может быть любым, полагаться на него нельзя.
"""

from __future__ import annotations

import logging
from datetime import timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import ROLLUP_AT, ROLLUP_CATCHUP_DAYS, ROLLUP_ENABLED, TZ_OFFSET_MIN
from app.db import SessionLocal
from app.rollup import backfill, local_today, rollup_range

log = logging.getLogger("agent_stats.rollup")

_scheduler: BackgroundScheduler | None = None


def _utc_schedule() -> tuple[int, int]:
    """Местное «HH:MM» из настроек → час и минута в UTC, как их понимает cron."""
    try:
        hour, minute = (int(part) for part in ROLLUP_AT.split(":", 1))
    except ValueError:
        log.warning("ROLLUP_AT=%r не разбирается, беру 00:20", ROLLUP_AT)
        hour, minute = 0, 20

    total = (hour * 60 + minute - TZ_OFFSET_MIN) % (24 * 60)
    return total // 60, total % 60


def run_rollup() -> int:
    """Пересчитать последние закрытые сутки. Возвращает число записанных строк."""
    yesterday = local_today() - timedelta(days=1)
    first_day = yesterday - timedelta(days=max(1, ROLLUP_CATCHUP_DAYS) - 1)

    with SessionLocal() as db:
        written = rollup_range(db, first_day, yesterday)

    log.info("свёрнуто дней-агентов: %s (%s…%s)", written, first_day, yesterday)
    return written


def run_backfill() -> int:
    """Догнать всё несвёрнутое: первый запуск, простой сервера, восстановление базы."""
    with SessionLocal() as db:
        written = backfill(db)

    if written:
        log.info("догоняющая свёртка при старте: %s строк", written)
    return written


def start() -> BackgroundScheduler | None:
    """Поднять планировщик. Возвращает None, если агрегация выключена настройкой."""
    global _scheduler

    if not ROLLUP_ENABLED:
        log.info("агрегация выключена (ROLLUP_ENABLED=0)")
        return None
    if _scheduler is not None:
        return _scheduler

    # старт не должен ронять приложение: без агрегатов дашборд покажет неполные
    # цифры, а вот упавший сервер не покажет ничего
    try:
        run_backfill()
    except Exception:
        log.exception("догоняющая свёртка при старте не удалась")

    hour, minute = _utc_schedule()
    _scheduler = BackgroundScheduler(timezone=timezone.utc)
    _scheduler.add_job(
        run_rollup,
        CronTrigger(hour=hour, minute=minute, timezone=timezone.utc),
        id="daily_rollup",
        # пропущенный запуск (сервер спал) догоняется при старте, дублировать незачем
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    _scheduler.start()

    log.info("ночная агрегация: %s местного времени (%02d:%02d UTC)", ROLLUP_AT, hour, minute)
    return _scheduler


def shutdown() -> None:
    """Остановить планировщик при выключении приложения."""
    global _scheduler

    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
