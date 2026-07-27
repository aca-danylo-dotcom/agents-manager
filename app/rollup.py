"""Агрегация: сырые события → суточные строки `daily_stats`.

Зачем. Раньше каждый заход на дашборд поднимал все события за 90 дней и считал их
в памяти. На сотне событий это незаметно, на сотнях тысяч — секунды ожидания на
каждое нажатие. Сутки не меняются задним числом, поэтому их достаточно посчитать
один раз: страница потом читает готовые строки.

Что здесь важно.

* **Сутки местные**, а не UTC (см. `TZ_OFFSET_MIN`): пользователь смотрит на свой
  день, а не на день по Гринвичу. Поэтому выборка событий за местные сутки берёт
  сдвинутое окно по `occurred_at`.
* **Свёртка идемпотентна**: повторный прогон за тот же день перезаписывает строку,
  а не добавляет вторую (`agent_id + day` — уникальный ключ). Значит пересчитывать
  можно сколько угодно раз, в том числе после того, как опоздавшие события доехали.
* **Сегодняшний день сюда не попадает** — он ещё не закончился и меняется каждую
  минуту. Его `app/stats.py` считает на лету по событиям одних суток; это дёшево.
* **Обращение — это разговор, а не сообщение.** Бот шлёт событие на каждый свой
  ответ, но шесть реплик подряд — одно обращение. Склейка живёт в `Sessions`,
  её же импортирует `app/stats.py`, чтобы «сегодня» считалось теми же правилами.

Правила счёта повторяют `app/stats.py` один в один — иначе цифры разъехались бы на
границе «вчера из агрегата, сегодня на лету».
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import SESSION_GAP_MIN, TZ_OFFSET_MIN
from app.models import Agent, DailyStat, Event, utcnow

__all__ = [
    "DayBucket",
    "Sessions",
    "day_bounds",
    "local_today",
    "prime_window",
    "rollup_day",
    "rollup_range",
    "backfill",
]


def local_today(now: datetime | None = None) -> date:
    """Сегодняшняя местная дата. От неё считается граница «уже можно сворачивать»."""
    moment = now or utcnow().replace(tzinfo=None)
    return (moment + timedelta(minutes=TZ_OFFSET_MIN)).date()


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """Местные сутки → полуинтервал [начало, конец) в UTC, как лежит в `occurred_at`."""
    start = datetime.combine(day, time.min) - timedelta(minutes=TZ_OFFSET_MIN)
    return start, start + timedelta(days=1)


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
    """Число из payload: бот может прислать строку или мусор — свёртка не должна падать."""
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


SESSION_GAP = timedelta(minutes=SESSION_GAP_MIN)


def prime_window(day_start: datetime) -> datetime:
    """С какого момента подтягивать хвост предыдущих суток.

    Разговор, начавшийся вчера в 23:40, продолжается сегодня в 00:05 — и это всё
    ещё одно обращение. Не заглянув на `SESSION_GAP` назад, мы бы записали его
    вторым: каждая полночь давала бы лишнее обращение на каждом активном клиенте.
    """
    return day_start - SESSION_GAP


def _user_key(event: Event, payload: dict) -> str | None:
    """Кто написал. None — бот не прислал идентификатор, склеивать не с чем."""
    external_id = event.external_user_id
    if external_id is None:
        external_id = payload.get("external_user_id")
    return str(external_id) if external_id is not None else None


class Sessions:
    """Кто когда писал в последний раз — по этому и определяется граница разговора."""

    def __init__(self) -> None:
        self._last: dict[str, datetime] = {}

    def is_new(self, key: str | None, moment: datetime) -> bool:
        """True, если событие открывает новый разговор. Порядок вызовов — хронологический."""
        if key is None:
            # неизвестный отправитель: приклеить не к чему, считаем отдельным обращением
            return True
        previous = self._last.get(key)
        self._last[key] = moment
        return previous is None or (moment - previous) > SESSION_GAP


class DayBucket:
    """Копилка на один день одного агента.

    События подаются строго по возрастанию времени: склейка в разговоры смотрит на
    предыдущее сообщение того же клиента и другого порядка не переживёт.
    """

    def __init__(self) -> None:
        self.messages = 0
        self.errors = 0
        self.reply_sum_ms = 0.0
        self.wait_sum_ms = 0.0
        self.tokens_in = 0
        self.tokens_out = 0
        self.cost = 0.0
        self.hours = [0] * 24
        self.users: Counter = Counter()
        self.goals: Counter = Counter()

        self._sessions = Sessions()
        # по разговору, начавшемуся в этот день: ушёл ли он в итоге на человека
        self._escalated_flags: list[bool] = []
        # ключ клиента → индекс его текущего разговора; None означает «разговор
        # начался до наших суток», его результат засчитан вчерашней строке
        self._open: dict[str, int | None] = {}

    def add(self, event: Event, *, counted: bool = True) -> None:
        """Учесть событие. `counted=False` — прогрев хвостом вчерашних суток.

        Прогревочные события только двигают границы разговоров и ни во что не
        считаются: их цифры уже лежат во вчерашней строке агрегата.
        """
        payload = event.payload if isinstance(event.payload, dict) else {}
        local = event.occurred_at + timedelta(minutes=TZ_OFFSET_MIN)

        if event.type == "operation_completed":
            key = _user_key(event, payload)
            is_new = self._sessions.is_new(key, event.occurred_at)

            if not counted:
                # разговор (новый или продолжающийся) относится ко вчера
                if key is not None:
                    self._open[key] = None
                return

            self.messages += 1

            if is_new:
                index = len(self._escalated_flags)
                self._escalated_flags.append(False)
                self.hours[local.hour] += 1
                if key is not None:
                    self._open[key] = index
                    self.users[key] += 1
            else:
                index = self._open.get(key) if key is not None else None

            # одна эскалация внутри разговора — весь разговор ушёл на человека:
            # бот его сам не закрыл, и считать такое «обработанным ботом» нельзя
            if index is not None and payload.get("result") == "escalated":
                self._escalated_flags[index] = True

            started = _parse_moment(payload.get("started_at"))
            responded = _parse_moment(payload.get("responded_at"))
            reply_ms = 0.0
            if started and responded and responded >= started:
                reply_ms = (responded - started).total_seconds() * 1000
            self.reply_sum_ms += reply_ms
            # время ожидания глазами пользователя: бот присылает его отдельно,
            # когда оно отличается от времени ответа модели (очередь, ретраи)
            self.wait_sum_ms += _number(payload.get("wait_ms")) if "wait_ms" in payload else reply_ms

        elif not counted:
            # прогрев нужен только для склейки разговоров, остальное уже посчитано
            return

        elif event.type == "error":
            self.errors += 1

        elif event.type == "tokens_used":
            self.tokens_in += int(_number(payload.get("tokens_in")))
            self.tokens_out += int(_number(payload.get("tokens_out")))
            self.cost += _number(payload.get("cost"))

        elif event.type == "goal_reached":
            goal = payload.get("goal")
            if goal:
                self.goals[str(goal)[:50]] += 1

    @property
    def ops(self) -> int:
        """Обращения — это разговоры, начавшиеся в этот день."""
        return len(self._escalated_flags)

    @property
    def escalated(self) -> int:
        return sum(1 for flag in self._escalated_flags if flag)

    @property
    def automated(self) -> int:
        return self.ops - self.escalated

    @property
    def empty(self) -> bool:
        """День без единого события: строку заводить незачем, дашборд и так рисует ноль.

        Сообщения проверяются отдельно от обращений: день может состоять из одних
        продолжений вчерашнего разговора — обращений ноль, а реплики были, и их
        время ответа должно попасть в средние.
        """
        return not (
            self.messages
            or self.errors
            or self.tokens_in
            or self.tokens_out
            or self.cost
            or self.goals
        )


def _write(db: Session, agent_id: int, day: date, bucket: DayBucket) -> DailyStat | None:
    """Записать сутки: обновить строку, создать или убрать, если событий не осталось."""
    row = db.execute(
        select(DailyStat).where(DailyStat.agent_id == agent_id, DailyStat.day == day)
    ).scalar_one_or_none()

    if bucket.empty:
        # события за день могли удалить (чистка, каскад) — старый агрегат врал бы
        if row is not None:
            db.delete(row)
        return None

    if row is None:
        row = DailyStat(agent_id=agent_id, day=day)
        db.add(row)

    row.ops = bucket.ops
    row.messages = bucket.messages
    row.unique_users = len(bucket.users)
    # «вернулся» — тот, у кого за день больше одного разговора, а не больше одного
    # сообщения: иначе любой, кто написал две реплики подряд, считался бы вернувшимся
    row.repeat_users = sum(1 for count in bucket.users.values() if count > 1)
    row.automated = bucket.automated
    row.escalated = bucket.escalated
    row.errors = bucket.errors
    row.goals = dict(bucket.goals)
    row.reply_sum_ms = int(round(bucket.reply_sum_ms))
    row.wait_sum_ms = int(round(bucket.wait_sum_ms))
    row.hours = list(bucket.hours)
    row.tokens_in = bucket.tokens_in
    row.tokens_out = bucket.tokens_out
    row.cost = round(bucket.cost, 4)
    row.updated_at = utcnow().replace(tzinfo=None)
    return row


def rollup_day(db: Session, day: date, *, agent_ids: list[int] | None = None) -> int:
    """Свернуть одни местные сутки. Возвращает число записанных строк.

    `agent_ids=None` — все агенты. Пустой список означает «агентов нет», не «все»:
    иначе удаление последнего агента приводило бы к пересчёту всей базы.
    """
    if agent_ids is None:
        agent_ids = list(db.execute(select(Agent.id)).scalars())
    if not agent_ids:
        return 0

    start, end = day_bounds(day)
    # хвост предыдущих суток нужен, чтобы разговор через полночь не посчитался дважды
    events = db.execute(
        select(Event)
        .where(
            Event.agent_id.in_(agent_ids),
            Event.occurred_at >= prime_window(start),
            Event.occurred_at < end,
        )
        .order_by(Event.occurred_at, Event.id)
    ).scalars()

    buckets: dict[int, DayBucket] = {agent_id: DayBucket() for agent_id in agent_ids}
    for event in events:
        bucket = buckets.get(event.agent_id)
        if bucket is not None:
            bucket.add(event, counted=event.occurred_at >= start)

    written = 0
    for agent_id, bucket in buckets.items():
        if _write(db, agent_id, day, bucket) is not None:
            written += 1

    db.commit()
    return written


def rollup_range(
    db: Session, first_day: date, last_day: date, *, agent_ids: list[int] | None = None
) -> int:
    """Свернуть каждый день отрезка включительно. Возвращает число записанных строк."""
    if first_day > last_day:
        return 0
    if agent_ids is None:
        agent_ids = list(db.execute(select(Agent.id)).scalars())

    written = 0
    day = first_day
    while day <= last_day:
        written += rollup_day(db, day, agent_ids=agent_ids)
        day += timedelta(days=1)
    return written


def backfill(db: Session, *, now: datetime | None = None) -> int:
    """Досчитать всё, что накопилось: от первого события до вчера включительно.

    Нужен и при первом запуске (события уже есть, агрегатов ещё нет), и после
    простоя сервера — ночная джоба не отрабатывала, дни остались несвёрнутыми.
    """
    first_event = db.execute(select(func.min(Event.occurred_at))).scalar_one_or_none()
    if first_event is None:
        return 0

    first_day = (first_event + timedelta(minutes=TZ_OFFSET_MIN)).date()
    yesterday = local_today(now) - timedelta(days=1)
    return rollup_range(db, first_day, yesterday)
