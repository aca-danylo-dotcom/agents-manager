"""Снимок данных для дашбордов: клиенты, агенты и метрики, посчитанные из сырых событий.

Вёрстка этапа 2 умеет работать с готовым объектом `window.MOCK`, поэтому снимок
намеренно повторяет его структуру один в один — страницы просто меняют источник
данных, а не способ счёта. Отсюда camelCase в ключах: это контракт с браузером,
а не питоновский код.

Метрики считаются на лету по таблице `events`. Предпосчёт в `daily_stats` —
отдельный этап (7), тогда меняется только внутренность этого модуля.

Два слоя из плана MVP различает флаг `internal`:

* `internal=True`  — агентство: токены, себестоимость, лог ошибок, ключи агентов;
* `internal=False` — кабинет клиента: тех же полей в ответе просто нет.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta

from sqlalchemy.orm import Session

from app.config import OFFLINE_AFTER_MIN, TZ_OFFSET_MIN
from app.models import Agent, Client, Event, utcnow

# глубина истории по умолчанию — столько же, сколько было в тестовых данных
DEFAULT_DAYS = 90
MAX_DAYS = 365

# периоды, которые умеет переключать вёрстка; уникальные клиенты за каждый
# считаются честным distinct, а не суммой по дням (один человек за неделю — один)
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


def _parse_moment(raw: object) -> datetime | None:
    """Время из payload: бот прислал ISO-строку, схема события уже привела её к UTC."""
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, str) and raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            return None
    return None


def _number(raw: object) -> float:
    """Число из payload: бот может прислать строку или мусор — метрика не должна падать."""
    if isinstance(raw, bool):
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str):
        try:
            return float(raw)
        except ValueError:
            return 0.0
    return 0.0


def _empty_day(day: date) -> dict:
    """День без событий — не пропуск в ряду, а честный ноль: иначе рвутся графики."""
    return {
        "date": day.isoformat(),
        "ops": 0,
        "automated": 0,
        "users": 0,
        "repeatUsers": 0,
        "replySum": 0.0,
        "waitSum": 0.0,
        "tokensIn": 0,
        "tokensOut": 0,
        "cost": 0.0,
        "errors": 0,
    }


class _AgentBuffer:
    """Копилка по одному агенту: заполняется за один проход по его событиям."""

    def __init__(self) -> None:
        self.days: dict[date, dict] = {}
        # день → сколько операций у каждого внешнего пользователя
        self.users: dict[date, Counter] = defaultdict(Counter)
        self.hours = [0] * 24
        self.errors: list[dict] = []

    def day(self, day: date) -> dict:
        bucket = self.days.get(day)
        if bucket is None:
            bucket = self.days[day] = _empty_day(day)
        return bucket


def _collect(events: list[Event]) -> dict[int, _AgentBuffer]:
    """Разложить сырые события по агентам и дням. Один проход, без запросов в базу."""
    buffers: dict[int, _AgentBuffer] = defaultdict(_AgentBuffer)

    for event in events:
        buffer = buffers[event.agent_id]
        local = _local(event.occurred_at)
        day = local.date()
        bucket = buffer.day(day)
        payload = event.payload if isinstance(event.payload, dict) else {}

        if event.type == "operation_completed":
            bucket["ops"] += 1
            if payload.get("result") != "escalated":
                bucket["automated"] += 1
            buffer.hours[local.hour] += 1

            external_id = payload.get("external_user_id")
            if external_id is not None:
                buffer.users[day][str(external_id)] += 1

            started = _parse_moment(payload.get("started_at"))
            responded = _parse_moment(payload.get("responded_at"))
            reply_ms = 0.0
            if started and responded and responded >= started:
                reply_ms = (responded - started).total_seconds() * 1000
            bucket["replySum"] += reply_ms
            # время ожидания глазами пользователя: бот присылает его отдельно,
            # когда оно отличается от времени ответа модели (очередь, ретраи)
            wait_ms = _number(payload.get("wait_ms")) if "wait_ms" in payload else reply_ms
            bucket["waitSum"] += wait_ms

        elif event.type == "error":
            bucket["errors"] += 1
            message = payload.get("message") or payload.get("kind") or "ошибка без описания"
            buffer.errors.append({"at": local.isoformat(timespec="seconds"), "msg": str(message)})

        elif event.type == "tokens_used":
            bucket["tokensIn"] += int(_number(payload.get("tokens_in")))
            bucket["tokensOut"] += int(_number(payload.get("tokens_out")))
            bucket["cost"] += _number(payload.get("cost"))

    return buffers


def _periods(users_by_day: dict[date, Counter], last_day: date, depth: int) -> dict[str, dict]:
    """Уникальные и повторные клиенты за 1 / 7 / 30 / 90 дней.

    Складывать дневные значения нельзя: один и тот же человек, заходивший три дня
    подряд, — это один уникальный клиент за неделю, а не три.
    """
    result: dict[str, dict] = {}
    for period in PERIODS:
        window = min(period, depth)
        first_day = last_day - timedelta(days=window - 1)
        total: Counter = Counter()
        for day, counter in users_by_day.items():
            if first_day <= day <= last_day:
                total.update(counter)
        repeat = sum(1 for count in total.values() if count > 1)
        result[str(period)] = {"users": len(total), "repeat": repeat}
    return result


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

    events: list[Event] = []
    if agents:
        # запас в сутки по краям: смещение часового пояса сдвигает границу дня
        since = datetime.combine(first_day, time.min) - timedelta(minutes=TZ_OFFSET_MIN)
        events = (
            db.query(Event)
            .filter(Event.agent_id.in_([a.id for a in agents]), Event.occurred_at >= since)
            .order_by(Event.occurred_at)
            .all()
        )

    buffers = _collect(events)
    calendar = [first_day + timedelta(days=offset) for offset in range(days)]

    agents_out: dict[str, dict] = {}
    for agent in agents:
        buffer = buffers.get(agent.id) or _AgentBuffer()

        series = []
        for day in calendar:
            bucket = buffer.days.get(day)
            if bucket is None:
                bucket = _empty_day(day)
            else:
                counter = buffer.users.get(day) or Counter()
                bucket["users"] = len(counter)
                bucket["repeatUsers"] = sum(1 for count in counter.values() if count > 1)
                bucket["cost"] = round(bucket["cost"], 4)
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
            "hours": buffer.hours,
            "periods": _periods(buffer.users, last_day, days),
        }
        if internal:
            item["apiKey"] = agent.api_key
            item["errorLog"] = sorted(buffer.errors, key=lambda e: e["at"], reverse=True)[:ERROR_LOG_LIMIT]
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
