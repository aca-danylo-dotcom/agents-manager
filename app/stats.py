"""Снимок данных для дашбордов: клиенты, агенты и метрики по дням.

Вёрстка этапа 2 умеет работать с готовым объектом `window.MOCK`, поэтому снимок
намеренно повторяет его структуру один в один — страницы просто меняют источник
данных, а не способ счёта. Отсюда camelCase в ключах: это контракт с браузером,
а не питоновский код.

Откуда берутся цифры:

* **прошедшие дни** — из `daily_stats`, их сворачивает `app/rollup.py`. Сутки не
  меняются задним числом, пересчитывать их на каждый заход незачем;
* **сегодня** — считается на лету по событиям одних суток тем же `DayBucket`, что
  и ночная свёртка: день ещё идёт, и дашборд должен показывать свежее число, а не
  вчерашний слепок, но правила счёта на полуночной границе меняться не должны;
* **уникальные клиенты за 7/30/90 дней** — отдельным запросом по событиям.
  Их нельзя сложить из суточных: человек, писавший три дня подряд, — это один
  уникальный клиент за неделю, а не три;
* **лог ошибок** — по сырым `events`: это аудит, там нужен текст, а не счётчик.

Два слоя из плана MVP различает флаг `internal`:

* `internal=True`  — агентство: токены, себестоимость, лог ошибок, ключи агентов;
* `internal=False` — кабинет клиента: тех же полей в ответе просто нет.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import OFFLINE_AFTER_MIN, TZ_OFFSET_MIN
from app.models import Agent, Client, DailyStat, Event, utcnow
from app.rollup import DayBucket, Sessions, day_bounds, prime_window

# глубина истории по умолчанию — столько же, сколько было в тестовых данных
DEFAULT_DAYS = 90
MAX_DAYS = 365

# периоды, которые умеет переключать вёрстка
PERIODS = (1, 7, 30, 90)

# сколько последних ошибок показывает админка
ERROR_LOG_LIMIT = 40

MONTHS_RU = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)


def _local(moment: datetime) -> datetime:
    """UTC из базы → местное время. Смещение фиксированное, см. TZ_OFFSET_MIN."""
    return moment + timedelta(minutes=TZ_OFFSET_MIN)


def _ru_date(moment: datetime | None) -> str | None:
    """«12 марта 2026» — в таком виде вёрстка показывает дату подключения клиента."""
    if moment is None:
        return None
    local = _local(moment)
    return f"{local.day} {MONTHS_RU[local.month - 1]} {local.year}"


def _empty_day(day: date) -> dict:
    """День без событий — не пропуск в ряду, а честный ноль: иначе рвутся графики."""
    return {
        "date": day.isoformat(),
        "ops": 0,
        "messages": 0,
        "automated": 0,
        "users": 0,
        "repeatUsers": 0,
        "replySum": 0.0,
        "waitSum": 0.0,
        "tokensIn": 0,
        "tokensOut": 0,
        "cost": 0.0,
        "errors": 0,
        "goals": {},
    }


def _day_from_row(row: DailyStat) -> dict:
    """Строка агрегата → день в формате вёрстки."""
    return {
        "date": row.day.isoformat(),
        "ops": row.ops,
        "messages": row.messages,
        "automated": row.automated,
        "users": row.unique_users,
        "repeatUsers": row.repeat_users,
        "replySum": float(row.reply_sum_ms),
        "waitSum": float(row.wait_sum_ms),
        "tokensIn": row.tokens_in,
        "tokensOut": row.tokens_out,
        "cost": float(row.cost or 0),
        "errors": row.errors,
        "goals": dict(row.goals or {}),
    }


def _day_from_bucket(bucket: DayBucket, day: date) -> dict:
    """Копилка сегодняшних суток → день в том же формате, что и строка агрегата.

    Считает ровно тот же `DayBucket`, что и ночная свёртка: иначе на полуночной
    границе цифры дёргались бы — вчера по одним правилам, сегодня по другим.
    """
    return {
        "date": day.isoformat(),
        "ops": bucket.ops,
        "messages": bucket.messages,
        "automated": bucket.automated,
        "users": len(bucket.users),
        "repeatUsers": sum(1 for count in bucket.users.values() if count > 1),
        "replySum": bucket.reply_sum_ms,
        "waitSum": bucket.wait_sum_ms,
        "tokensIn": bucket.tokens_in,
        "tokensOut": bucket.tokens_out,
        "cost": round(bucket.cost, 4),
        "errors": bucket.errors,
        "goals": dict(bucket.goals),
    }


def _fetch_daily(
    db: Session, agent_ids: list[int], first_day: date, last_day: date
) -> dict[int, dict[date, DailyStat]]:
    """Готовые сутки из агрегата: агент → день → строка."""
    rows = db.execute(
        select(DailyStat).where(
            DailyStat.agent_id.in_(agent_ids),
            DailyStat.day >= first_day,
            DailyStat.day <= last_day,
        )
    ).scalars()

    result: dict[int, dict[date, DailyStat]] = defaultdict(dict)
    for row in rows:
        result[row.agent_id][row.day] = row
    return result


def _fetch_today(db: Session, agent_ids: list[int], today: date) -> dict[int, DayBucket]:
    """События сегодняшних местных суток — единственное, что считается на лету.

    Хвост предыдущих суток (`prime_window`) поднимается вместе с ними: без него
    разговор, начатый вчера под полночь, посчитался бы сегодня заново.
    """
    start, end = day_bounds(today)
    events = db.execute(
        select(Event)
        .where(
            Event.agent_id.in_(agent_ids),
            Event.occurred_at >= prime_window(start),
            Event.occurred_at < end,
        )
        .order_by(Event.occurred_at, Event.id)
    ).scalars()

    buckets: dict[int, DayBucket] = defaultdict(DayBucket)
    for event in events:
        buckets[event.agent_id].add(event, counted=event.occurred_at >= start)
    return buckets


def _fetch_periods(
    db: Session, agent_ids: list[int], last_day: date, depth: int
) -> dict[int, dict[str, dict]]:
    """Уникальные и повторные клиенты за 1 / 7 / 30 / 90 дней.

    «Вернулся» — тот, у кого за период больше одного разговора, поэтому одним
    `count(*)` в базе не обойтись: пять реплик за один вечер — это один разговор,
    а не пять. Границы разговоров считаются здесь же, за один проход по времени.

    Из базы едут три колонки, а не события целиком: JSON-payload для этого счёта
    не нужен, а он и есть самое тяжёлое в строке. Считать из `daily_stats` нельзя —
    суточные уникальные не складываются: писавший три дня подряд за неделю один.
    """
    result: dict[int, dict[str, dict]] = {
        agent_id: {str(period): {"users": 0, "repeat": 0} for period in PERIODS}
        for agent_id in agent_ids
    }

    window = min(max(PERIODS), depth)
    start, _ = day_bounds(last_day - timedelta(days=window - 1))
    _, end = day_bounds(last_day)

    rows = db.execute(
        select(Event.agent_id, Event.external_user_id, Event.occurred_at)
        .where(
            Event.agent_id.in_(agent_ids),
            Event.type == "operation_completed",
            Event.external_user_id.is_not(None),
            Event.occurred_at >= start,
            Event.occurred_at < end,
        )
        .order_by(Event.occurred_at, Event.id)
    ).all()

    # у каждого периода свой отсчёт разговоров: одно и то же сообщение попадает
    # и в «за неделю», и в «за месяц», но границу разговора каждый видит свою
    trackers = {period: Sessions() for period in PERIODS}
    talks: dict[int, dict[int, Counter]] = {
        agent_id: {period: Counter() for period in PERIODS} for agent_id in agent_ids
    }

    for period in PERIODS:
        period_start, _ = day_bounds(last_day - timedelta(days=min(period, depth) - 1))
        tracker = trackers[period]
        for agent_id, user, occurred_at in rows:
            if occurred_at < period_start:
                continue
            # разговоры разных агентов не склеиваются даже у одного человека
            if tracker.is_new(f"{agent_id}:{user}", occurred_at):
                talks[agent_id][period][user] += 1

    for agent_id, per_period in talks.items():
        for period, counter in per_period.items():
            bucket = result[agent_id][str(period)]
            bucket["users"] = len(counter)
            bucket["repeat"] = sum(1 for count in counter.values() if count > 1)

    return result


def _fetch_errors(db: Session, agent_id: int, since: datetime) -> list[dict]:
    """Последние ошибки агента: аудит идёт по сырому логу, в агрегате текста нет."""
    rows = db.execute(
        select(Event)
        .where(Event.agent_id == agent_id, Event.type == "error", Event.occurred_at >= since)
        .order_by(Event.occurred_at.desc())
        .limit(ERROR_LOG_LIMIT)
    ).scalars()

    log = []
    for event in rows:
        payload = event.payload if isinstance(event.payload, dict) else {}
        message = payload.get("message") or payload.get("kind") or "ошибка без описания"
        log.append(
            {"at": _local(event.occurred_at).isoformat(timespec="seconds"), "msg": str(message)}
        )
    return log


def _minutes_since(moment: datetime | None, now: datetime) -> int | None:
    """Сколько минут назад агент подавал признаки жизни. None — событий ещё не было."""
    if moment is None:
        return None
    return max(0, int((now - moment).total_seconds() // 60))


def build_snapshot(
    db: Session,
    *,
    days: int = DEFAULT_DAYS,
    client_id: int | None = None,
    internal: bool = True,
) -> dict:
    """Собрать снимок для дашбордов. При `client_id` — только этот клиент и его агенты."""
    days = max(1, min(days, MAX_DAYS))
    now = utcnow().replace(tzinfo=None)
    last_day = _local(now).date()
    first_day = last_day - timedelta(days=days - 1)

    clients_query = db.query(Client).order_by(Client.name, Client.id)
    if client_id is not None:
        clients_query = clients_query.filter(Client.id == client_id)
    clients = clients_query.all()

    agents: list[Agent] = []
    for client in clients:
        agents.extend(sorted(client.agents, key=lambda a: (a.name, a.id)))

    agent_ids = [agent.id for agent in agents]
    daily: dict[int, dict[date, DailyStat]] = {}
    today_buckets: dict[int, DayBucket] = {}
    periods: dict[int, dict[str, dict]] = {}
    if agent_ids:
        # вчера и раньше — из агрегата, сегодня — по событиям
        daily = _fetch_daily(db, agent_ids, first_day, last_day - timedelta(days=1))
        today_buckets = _fetch_today(db, agent_ids, last_day)
        periods = _fetch_periods(db, agent_ids, last_day, days)

    calendar = [first_day + timedelta(days=offset) for offset in range(days)]
    since, _ = day_bounds(first_day)

    agents_out: dict[str, dict] = {}
    for agent in agents:
        rows = daily.get(agent.id) or {}
        today_bucket = today_buckets.get(agent.id) or DayBucket()

        hours = [0] * 24
        for row in rows.values():
            stored = row.hours if isinstance(row.hours, list) else []
            for index, count in enumerate(stored[:24]):
                hours[index] += int(count or 0)
        for index, count in enumerate(today_bucket.hours):
            hours[index] += count

        series = []
        for day in calendar:
            if day == last_day:
                bucket = _day_from_bucket(today_bucket, day)
            else:
                row = rows.get(day)
                bucket = _day_from_row(row) if row is not None else _empty_day(day)
            if not internal:
                bucket = {k: v for k, v in bucket.items() if k not in ("tokensIn", "tokensOut", "cost")}
            series.append(bucket)

        item = {
            "id": str(agent.id),
            "name": agent.name,
            "platform": agent.platform,
            "clientId": str(agent.client_id),
            "lastSeenMin": _minutes_since(agent.last_seen, now),
            "days": series,
            "hours": hours,
            "periods": periods.get(agent.id)
            or {str(period): {"users": 0, "repeat": 0} for period in PERIODS},
        }
        if internal:
            item["apiKey"] = agent.api_key
            item["errorLog"] = _fetch_errors(db, agent.id, since)
        agents_out[item["id"]] = item

    clients_out: dict[str, dict] = {}
    for client in clients:
        entry = {
            "id": str(client.id),
            "name": client.name,
            "contact": client.contact,
            "since": _ru_date(client.created_at),
            "hourlyRate": float(client.hourly_rate or 0),
            "manualMin": int(client.manual_min or 0),
            # абонплату клиент и так знает — она нужна ему для ROI и «сравнения затрат»
            "fee": float(client.fee) if client.fee is not None else None,
            "agentIds": [str(a.id) for a in agents if a.client_id == client.id],
        }
        clients_out[entry["id"]] = entry

    return {
        "live": True,
        "scope": "client" if client_id is not None else "admin",
        "today": last_day.isoformat(),
        "days": days,
        "clients": clients_out,
        "agents": agents_out,
        # чей кабинет открывать по умолчанию на клиентском дашборде
        "currentClientId": next(iter(clients_out), None),
        "offlineAfterMin": OFFLINE_AFTER_MIN,
    }
