"""Свернуть события в суточные агрегаты руками, не дожидаясь ночной джобы.

Обычно агрегацию делает планировщик внутри приложения (`app/scheduler.py`). Этот
скрипт нужен, когда сервер не поднят: первое заполнение после переезда, пересчёт
после правки данных, проверка цифр глазами.

    python scripts/rollup.py                 # догнать всё: от первого события до вчера
    python scripts/rollup.py --days 7        # последние 7 закрытых суток
    python scripts/rollup.py --day 2026-07-25
    python scripts/rollup.py --show 2026-07-25

Пересчёт безопасен: сутки перезаписываются, дубли не появляются.
Сегодняшний день не сворачивается — он ещё идёт, дашборд считает его на лету.
"""

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import SessionLocal  # noqa: E402
from app.models import Agent, DailyStat  # noqa: E402
from app.rollup import backfill, local_today, rollup_day, rollup_range  # noqa: E402


def show(day: date) -> None:
    """Показать, что лежит в агрегате за день, — по одной строке на агента."""
    with SessionLocal() as db:
        rows = (
            db.query(DailyStat, Agent)
            .join(Agent, Agent.id == DailyStat.agent_id)
            .filter(DailyStat.day == day)
            .order_by(Agent.name)
            .all()
        )
        if not rows:
            print(f"{day}: агрегатов нет")
            return

        print(f"\n{day}")
        for stat, agent in rows:
            # делим на сообщения, а не на обращения: обращение — это разговор,
            # в нём реплик несколько, и «среднее время ответа» относится к реплике
            reply = stat.reply_sum_ms / stat.messages / 1000 if stat.messages else 0
            goals = ", ".join(f"{name}: {count}" for name, count in sorted((stat.goals or {}).items()))
            print(f"  [{agent.id}] {agent.name}")
            print(f"       обращений: {stat.ops}  сообщений: {stat.messages}")
            print(f"       автоматом: {stat.automated}  на человека: {stat.escalated}")
            print(f"       клиентов: {stat.unique_users}  повторных: {stat.repeat_users}  ошибок: {stat.errors}")
            print(f"       среднее время ответа: {reply:.1f} с")
            print(f"       цели: {goals or '—'}")
            print(f"       токены: {stat.tokens_in} + {stat.tokens_out}  себестоимость: {stat.cost}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--day", help="свернуть одни сутки, формат ГГГГ-ММ-ДД")
    parser.add_argument("--days", type=int, help="свернуть N последних закрытых суток")
    parser.add_argument("--show", help="показать готовый агрегат за день, формат ГГГГ-ММ-ДД")
    args = parser.parse_args()

    if args.show:
        show(date.fromisoformat(args.show))
        return

    with SessionLocal() as db:
        if args.day:
            day = date.fromisoformat(args.day)
            written = rollup_day(db, day)
            print(f"{day}: записано строк — {written}")
        elif args.days:
            last_day = local_today() - timedelta(days=1)
            first_day = last_day - timedelta(days=max(1, args.days) - 1)
            written = rollup_range(db, first_day, last_day)
            print(f"{first_day}…{last_day}: записано строк — {written}")
        else:
            written = backfill(db)
            print(f"Догоняющая свёртка: записано строк — {written}")


if __name__ == "__main__":
    main()
