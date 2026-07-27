"""Агрегация: сырые события → `daily_stats` → снимок для дашборда.

Главное, что здесь проверяется, — свёртка не искажает цифры. Дашборд теперь
показывает прошлые дни не по событиям, а по агрегату, и если они разойдутся,
никто этого не заметит: страница нарисует что дали.

Отдельно проверяются вещи, ради которых этап и делался: пересчёт можно повторять
сколько угодно, опоздавшее событие подхватывается, сутки местные, а средние за
период считаются из сумм, а не как среднее из дневных средних.
"""

from datetime import date, datetime, time, timedelta

import pytest

from app.config import TZ_OFFSET_MIN
from app.models import DailyStat, Event
from app.rollup import backfill, day_bounds, local_today, rollup_day, rollup_range
from app.scheduler import _utc_schedule
from app.stats import build_snapshot


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    """Местные дата и время → отметка в UTC, как её хранит база."""
    return datetime.combine(day, time(hour, minute)) - timedelta(minutes=TZ_OFFSET_MIN)


def _add(db, agent, kind, payload, when: datetime):
    external_id = payload.get("external_user_id")
    db.add(
        Event(
            agent_id=agent.id,
            type=kind,
            payload=payload,
            external_user_id=str(external_id) if external_id is not None else None,
            occurred_at=when,
        )
    )
    db.commit()


def _operation(db, agent, when: datetime, *, user="u1", result="automated", reply_ms=3000, wait_ms=None):
    payload = {
        "external_user_id": user,
        "started_at": when.isoformat(),
        "responded_at": (when + timedelta(milliseconds=reply_ms)).isoformat(),
        "result": result,
    }
    if wait_ms is not None:
        payload["wait_ms"] = wait_ms
    _add(db, agent, "operation_completed", payload, when)


def _stat(db, agent, day) -> DailyStat | None:
    return (
        db.query(DailyStat)
        .filter(DailyStat.agent_id == agent.id, DailyStat.day == day)
        .one_or_none()
    )


@pytest.fixture()
def yesterday():
    return local_today() - timedelta(days=1)


def test_day_bounds_are_local(yesterday):
    """Сутки в базе — местные: окно сдвинуто на TZ_OFFSET_MIN относительно UTC."""
    start, end = day_bounds(yesterday)
    assert end - start == timedelta(days=1)
    assert start == datetime.combine(yesterday, time.min) - timedelta(minutes=TZ_OFFSET_MIN)


def test_rollup_matches_manual_count(db, agent, yesterday):
    """Цифры в агрегате сходятся с ручным подсчётом по событиям."""
    _operation(db, agent, _at(yesterday, 10), user="u1", reply_ms=2000)
    _operation(db, agent, _at(yesterday, 11), user="u1", reply_ms=4000, wait_ms=9000)
    _operation(db, agent, _at(yesterday, 12), user="u2", reply_ms=6000, result="escalated")
    _add(db, agent, "error", {"message": "сбой"}, _at(yesterday, 13))
    _add(db, agent, "tokens_used", {"tokens_in": 1200, "tokens_out": 300, "cost": 0.42}, _at(yesterday, 14))

    assert rollup_day(db, yesterday) == 1

    row = _stat(db, agent, yesterday)
    assert row.ops == 2                 # две реплики u1 в пределах часа — одно обращение
    assert row.messages == 3
    assert row.automated == 1
    assert row.escalated == 1
    assert row.unique_users == 2
    assert row.repeat_users == 0        # у каждого по одному разговору за день
    assert row.errors == 1
    assert row.reply_sum_ms == 12000
    assert row.wait_sum_ms == 2000 + 9000 + 6000   # своё ожидание перебивает время ответа
    assert row.tokens_in == 1200
    assert row.tokens_out == 300
    assert float(row.cost) == pytest.approx(0.42)
    assert sum(row.hours) == 2          # час считается по началу разговора
    assert row.hours[10] == 1 and row.hours[12] == 1


def test_pause_over_gap_starts_new_talk(db, agent, yesterday):
    """Пауза длиннее `SESSION_GAP_MIN` — клиент пришёл заново, это второе обращение."""
    for minute in (0, 3, 7, 10):
        _operation(db, agent, _at(yesterday, 10, minute))
    _operation(db, agent, _at(yesterday, 12))          # через два часа

    rollup_day(db, yesterday)

    row = _stat(db, agent, yesterday)
    assert row.ops == 2
    assert row.messages == 5
    assert row.unique_users == 1
    assert row.repeat_users == 1       # тот же человек, но два разных разговора


def test_talk_over_midnight_belongs_to_first_day(db, agent, yesterday):
    """Разговор, начатый под полночь, целиком относится ко дню первого сообщения."""
    _operation(db, agent, _at(yesterday, 23, 40))
    _operation(db, agent, _at(yesterday + timedelta(days=1), 0, 5))

    rollup_day(db, yesterday)
    rollup_day(db, yesterday + timedelta(days=1))

    first = _stat(db, agent, yesterday)
    second = _stat(db, agent, yesterday + timedelta(days=1))
    assert first.ops == 1
    assert second.ops == 0             # продолжение вчерашнего разговора, новых нет
    assert second.messages == 1        # но само сообщение посчитано сегодняшним днём


def test_escalation_marks_whole_talk(db, agent, yesterday):
    """Одна передача человеку внутри разговора — весь разговор считается ушедшим человеку."""
    _operation(db, agent, _at(yesterday, 10, 0))
    _operation(db, agent, _at(yesterday, 10, 5), result="escalated")
    _operation(db, agent, _at(yesterday, 10, 9))

    rollup_day(db, yesterday)

    row = _stat(db, agent, yesterday)
    assert row.ops == 1
    assert row.escalated == 1
    assert row.automated == 0


def test_goals_counted_by_name(db, agent, yesterday):
    """Цели складываются по именам: записи отдельно, отмены отдельно."""
    _add(db, agent, "goal_reached", {"goal": "booking", "external_user_id": "u1"}, _at(yesterday, 10))
    _add(db, agent, "goal_reached", {"goal": "booking", "external_user_id": "u2"}, _at(yesterday, 11))
    _add(db, agent, "goal_reached", {"goal": "cancel", "external_user_id": "u1"}, _at(yesterday, 12))

    rollup_day(db, yesterday)
    assert _stat(db, agent, yesterday).goals == {"booking": 2, "cancel": 1}

    day = build_snapshot(db, days=7)["agents"][str(agent.id)]["days"][-2]
    assert day["goals"] == {"booking": 2, "cancel": 1}


def test_rollup_is_idempotent(db, agent, yesterday):
    """Повторный прогон переписывает сутки, а не добавляет вторые."""
    _operation(db, agent, _at(yesterday, 9))
    rollup_day(db, yesterday)
    rollup_day(db, yesterday)
    rollup_day(db, yesterday)

    rows = db.query(DailyStat).filter(DailyStat.agent_id == agent.id).all()
    assert len(rows) == 1
    assert rows[0].ops == 1


def test_late_event_is_picked_up(db, agent, yesterday):
    """Событие доехало после свёртки — пересчёт обязан его учесть."""
    _operation(db, agent, _at(yesterday, 9))
    rollup_day(db, yesterday)
    assert _stat(db, agent, yesterday).ops == 1

    _operation(db, agent, _at(yesterday, 23, 50), user="u2")
    rollup_day(db, yesterday)

    row = _stat(db, agent, yesterday)
    assert row.ops == 2
    assert row.unique_users == 2


def test_day_without_events_has_no_row(db, agent, yesterday):
    """Пустые сутки строку не заводят: снимок и так рисует ноль."""
    assert rollup_day(db, yesterday) == 0
    assert _stat(db, agent, yesterday) is None


def test_stale_row_is_removed(db, agent, yesterday):
    """События за день удалили — старый агрегат врал бы, его надо убрать."""
    _operation(db, agent, _at(yesterday, 9))
    rollup_day(db, yesterday)
    assert _stat(db, agent, yesterday) is not None

    start, end = day_bounds(yesterday)
    db.query(Event).filter(Event.occurred_at >= start, Event.occurred_at < end).delete()
    db.commit()

    rollup_day(db, yesterday)
    assert _stat(db, agent, yesterday) is None


def test_local_midnight_border(db, agent, yesterday):
    """Событие в 00:30 по местному времени — это уже новые сутки, хотя в UTC ещё вчера."""
    before = yesterday - timedelta(days=1)
    _operation(db, agent, _at(yesterday, 0, 30))

    rollup_day(db, before)
    rollup_day(db, yesterday)

    assert _stat(db, agent, before) is None
    assert _stat(db, agent, yesterday).ops == 1


def test_today_is_not_rolled_up(db, agent):
    """Сегодняшний день ещё идёт: свёртка его не трогает, снимок считает на лету."""
    today = local_today()
    _operation(db, agent, _at(today, 0, 1))
    backfill(db)

    assert _stat(db, agent, today) is None
    assert build_snapshot(db, days=7)["agents"][str(agent.id)]["days"][-1]["ops"] == 1


def test_backfill_covers_history(db, agent):
    """Первый запуск: событий уже гора, агрегатов ещё нет — догнать надо все дни."""
    today = local_today()
    for shift in (1, 2, 5):
        _operation(db, agent, _at(today - timedelta(days=shift), 12))

    assert backfill(db) == 3
    for shift in (1, 2, 5):
        assert _stat(db, agent, today - timedelta(days=shift)).ops == 1


def test_snapshot_reads_past_days_from_rollup(db, agent, yesterday):
    """Прошлый день в снимке приходит из агрегата — цифры те же, что положила свёртка."""
    _operation(db, agent, _at(yesterday, 10), user="u1", reply_ms=2500)
    _operation(db, agent, _at(yesterday, 10), user="u1", reply_ms=1500)
    _add(db, agent, "tokens_used", {"tokens_in": 900, "tokens_out": 100, "cost": 0.25}, _at(yesterday, 11))

    before = build_snapshot(db, days=7)["agents"][str(agent.id)]["days"][-2]
    assert before["ops"] == 0, "до свёртки прошлые сутки пустые — их наполняет джоба"

    rollup_range(db, yesterday, yesterday)

    day = build_snapshot(db, days=7)["agents"][str(agent.id)]["days"][-2]
    assert day["date"] == yesterday.isoformat()
    assert day["ops"] == 1              # два сообщения одного клиента — одно обращение
    assert day["messages"] == 2
    assert day["users"] == 1
    assert day["repeatUsers"] == 0
    assert day["replySum"] == pytest.approx(4000)
    assert day["tokensIn"] == 900
    assert day["cost"] == pytest.approx(0.25)


def test_snapshot_hours_join_rollup_and_today(db, agent, yesterday):
    """Часы пик собираются из агрегата за прошлые дни плюс сегодняшние события."""
    today = local_today()
    _operation(db, agent, _at(yesterday, 15))
    _operation(db, agent, _at(today, 15))
    rollup_day(db, yesterday)

    hours = build_snapshot(db, days=7)["agents"][str(agent.id)]["hours"]
    assert len(hours) == 24
    assert hours[15] == 2
    assert sum(hours) == 2


def test_period_users_come_from_events(db, agent):
    """Уникальные за неделю — distinct по событиям, а не сумма суточных."""
    today = local_today()
    for shift in (0, 1, 2):
        _operation(db, agent, _at(today - timedelta(days=shift), 12), user="постоянный")
    _operation(db, agent, _at(today - timedelta(days=1), 13), user="разовый")
    rollup_range(db, today - timedelta(days=2), today - timedelta(days=1))

    periods = build_snapshot(db, days=30)["agents"][str(agent.id)]["periods"]
    assert periods["1"] == {"users": 1, "repeat": 0}
    assert periods["7"] == {"users": 2, "repeat": 1}   # один человек за три дня — один


def test_average_over_period_is_weighted(db, agent):
    """Среднее за период — из сумм, а не среднее из дневных средних.

    Делим на сообщения, а не на обращения: «среднее время ответа» — это время
    ответа на реплику. День с одним медленным сообщением не должен весить столько
    же, сколько день с тремя быстрыми: 13 секунд на 4 сообщения — 3.25 с, не 5.5 с.
    """
    today = local_today()
    _operation(db, agent, _at(today - timedelta(days=2), 10), reply_ms=10000)
    for hour in (10, 11, 12):
        _operation(db, agent, _at(today - timedelta(days=1), hour), reply_ms=1000)
    rollup_range(db, today - timedelta(days=2), today - timedelta(days=1))

    days = build_snapshot(db, days=7)["agents"][str(agent.id)]["days"]
    messages = sum(d["messages"] for d in days)
    reply = sum(d["replySum"] for d in days)
    assert messages == 4
    assert reply / messages == pytest.approx(3250)


def test_errors_stay_in_raw_log(db, agent, yesterday):
    """Текст ошибки в агрегате не хранится — лог для админки идёт по сырым событиям."""
    _add(db, agent, "error", {"message": "нет ответа за 30 с"}, _at(yesterday, 8))
    rollup_day(db, yesterday)

    data = build_snapshot(db, days=7)["agents"][str(agent.id)]
    assert data["days"][-2]["errors"] == 1
    assert data["errorLog"][0]["msg"] == "нет ответа за 30 с"


def test_rollup_separates_agents(db, agent, yesterday):
    """Свёртка идёт по всем агентам сразу — чужие события не должны смешиваться."""
    from app.models import Agent

    other = Agent(client_id=agent.client_id, name="Второй агент")
    db.add(other)
    db.commit()

    _operation(db, agent, _at(yesterday, 9))
    _operation(db, other, _at(yesterday, 9), user="u1")
    _operation(db, other, _at(yesterday, 10), user="u2")

    assert rollup_day(db, yesterday) == 2
    assert _stat(db, agent, yesterday).ops == 1
    assert _stat(db, other, yesterday).ops == 2


def test_rollup_range_ignores_reversed(db, agent, yesterday):
    """Отрезок «с завтра по вчера» — не ошибка вызова, а пустая работа."""
    assert rollup_range(db, yesterday, yesterday - timedelta(days=3)) == 0


def test_schedule_converted_to_utc():
    """Расписание задаётся местным временем, cron живёт в UTC — сдвиг обязан примениться."""
    hour, minute = _utc_schedule()
    local_total = (hour * 60 + minute + TZ_OFFSET_MIN) % (24 * 60)
    assert local_total == 20   # ROLLUP_AT по умолчанию 00:20
