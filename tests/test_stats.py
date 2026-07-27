"""Снимок для дашбордов: цифры на страницах.

Проверяем то, что раньше сверялось глазами: суммы за день совпадают с событиями,
уникальные клиенты за период — честный distinct, а в кабинете клиента нет ни токенов,
ни себестоимости, ни ключей.

Здесь почти всё про сегодняшний день — его снимок считает на лету по событиям.
Прошлые дни он берёт из агрегата, это отдельный файл `test_rollup.py`.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.models import Agent, Client, Event
from app.stats import build_snapshot

URL = "/api/v1/stats/snapshot"


def _now() -> datetime:
    """Время как в базе: UTC без таймзоны."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _add(db, agent, kind, payload, days_ago=0):
    """Событие в прошлом. Сдвиг ровно на сутки — местная дата уезжает на столько же."""
    external_id = payload.get("external_user_id")
    db.add(
        Event(
            agent_id=agent.id,
            type=kind,
            payload=payload,
            # то же, что делает роутер приёма: копия в колонку, по ней идёт distinct
            external_user_id=str(external_id) if external_id is not None else None,
            occurred_at=_now() - timedelta(days=days_ago),
        )
    )
    db.commit()


def _operation(db, agent, *, user="u1", days_ago=0, result="automated", reply_ms=3000, wait_ms=None):
    started = _now() - timedelta(days=days_ago)
    payload = {
        "external_user_id": user,
        "started_at": started.isoformat(),
        "responded_at": (started + timedelta(milliseconds=reply_ms)).isoformat(),
        "result": result,
    }
    if wait_ms is not None:
        payload["wait_ms"] = wait_ms
    _add(db, agent, "operation_completed", payload, days_ago)


def _agent_of(snapshot, agent):
    return snapshot["agents"][str(agent.id)]


def _today(snapshot, agent):
    """Последний день ряда — «сегодня» по местному времени."""
    return _agent_of(snapshot, agent)["days"][-1]


@pytest.fixture()
def second_client(db):
    """Второй клиент со своим агентом — чтобы ловить утечку чужих данных."""
    owner = Client(name="Второй клиент", contact="two@example.com", hourly_rate=300, manual_min=8, fee=9000)
    db.add(owner)
    db.flush()
    other = Agent(client_id=owner.id, name="Чужой агент")
    db.add(other)
    db.commit()
    yield other
    db.delete(owner)
    db.commit()


def test_empty_base(client):
    """Пустая база — не ошибка: страница должна получить корректный пустой снимок."""
    r = client.get(URL)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["live"] is True
    assert body["scope"] == "admin"
    assert body["clients"] == {}
    assert body["agents"] == {}
    assert "currentClientId" not in body  # None не отдаём вовсе


def test_days_are_continuous(client, agent):
    """Дни идут подряд и без пропусков — иначе рвутся графики."""
    body = client.get(f"{URL}?days=30").json()
    days = _agent_of(body, agent)["days"]
    assert len(days) == 30
    assert body["days"] == 30
    assert days[-1]["date"] == body["today"]

    dates = [datetime.fromisoformat(d["date"]).date() for d in days]
    assert all(b - a == timedelta(days=1) for a, b in zip(dates, dates[1:]))


def test_operations_counted(client, db, agent):
    _operation(db, agent, user="u1", reply_ms=2000)
    _operation(db, agent, user="u2", reply_ms=4000, result="escalated")

    day = _today(client.get(URL).json(), agent)
    assert day["ops"] == 2
    assert day["messages"] == 2           # разные клиенты — разговоры не склеиваются
    assert day["automated"] == 1          # escalated ушёл человеку
    assert day["users"] == 2
    assert day["repeatUsers"] == 0
    assert day["replySum"] == pytest.approx(6000, rel=1e-3)
    assert day["waitSum"] == pytest.approx(6000, rel=1e-3)  # ожидание = ответу, если не прислали своё


def test_wait_ms_overrides_reply(client, db, agent):
    """Бот может прислать своё время ожидания — очередь и ретраи модель не видит."""
    _operation(db, agent, reply_ms=1000, wait_ms=7000)

    day = _today(client.get(URL).json(), agent)
    assert day["replySum"] == pytest.approx(1000, rel=1e-3)
    assert day["waitSum"] == pytest.approx(7000, rel=1e-3)


def test_messages_glue_into_one_talk(client, db, agent):
    """Три реплики подряд от двух клиентов — два обращения, а не три.

    Обращение — это разговор: пока клиент пишет без длинной паузы, это всё ещё
    одно обращение, сколько бы раз бот ему ни ответил.
    """
    _operation(db, agent, user="u1")
    _operation(db, agent, user="u1")
    _operation(db, agent, user="u2")

    day = _today(client.get(URL).json(), agent)
    assert day["ops"] == 2
    assert day["messages"] == 3
    assert day["users"] == 2       # людей двое, а не трое
    assert day["repeatUsers"] == 0  # каждый пришёл по одному разу


def test_unique_users_over_period(client, db, agent):
    """Один человек три дня подряд — один уникальный за неделю, а не три."""
    for shift in (0, 1, 2):
        _operation(db, agent, user="постоянный", days_ago=shift)
    _operation(db, agent, user="разовый", days_ago=1)

    periods = _agent_of(client.get(URL).json(), agent)["periods"]
    assert periods["1"] == {"users": 1, "repeat": 0}
    assert periods["7"] == {"users": 2, "repeat": 1}
    assert periods["30"]["users"] == 2


def test_tokens_and_errors(client, db, agent):
    _add(db, agent, "tokens_used", {"tokens_in": 1200, "tokens_out": 300, "cost": 0.42})
    _add(db, agent, "tokens_used", {"tokens_in": 800, "tokens_out": 100, "cost": 0.08})
    _add(db, agent, "error", {"kind": "openai_timeout", "message": "нет ответа за 30 с"})

    data = _agent_of(client.get(URL).json(), agent)
    day = data["days"][-1]
    assert day["tokensIn"] == 2000
    assert day["tokensOut"] == 400
    assert day["cost"] == pytest.approx(0.5)
    assert day["errors"] == 1
    assert data["errorLog"][0]["msg"] == "нет ответа за 30 с"


def test_broken_payload_does_not_break_metrics(client, db, agent):
    """Мусор в payload не должен ронять страницу — цифры просто не растут."""
    _add(db, agent, "tokens_used", {"tokens_in": "много", "cost": None})
    _add(db, agent, "operation_completed", {"external_user_id": "u1", "started_at": "вчера"})

    day = _today(client.get(URL).json(), agent)
    assert day["tokensIn"] == 0
    assert day["cost"] == 0
    assert day["ops"] == 1
    assert day["replySum"] == 0


def test_hours_distribution(client, db, agent):
    _operation(db, agent)
    hours = _agent_of(client.get(URL).json(), agent)["hours"]
    assert len(hours) == 24
    assert sum(hours) == 1


def test_last_seen_absent_without_events(client, agent):
    """Агент, от которого не было ни одного события, — не «активен», а «связи не было»."""
    assert "lastSeenMin" not in _agent_of(client.get(URL).json(), agent)


def test_last_seen_minutes(client, db, agent):
    agent.last_seen = _now() - timedelta(minutes=45)
    db.commit()
    assert _agent_of(client.get(URL).json(), agent)["lastSeenMin"] == 45


def test_client_layer_hides_internals(client, db, agent):
    """Кабинет клиента: ни токенов, ни себестоимости, ни ключей, ни лога ошибок."""
    _operation(db, agent)
    _add(db, agent, "tokens_used", {"tokens_in": 100, "tokens_out": 50, "cost": 0.1})
    _add(db, agent, "error", {"message": "сбой"})

    body = client.get(f"{URL}?client_id={agent.client_id}").json()
    assert body["scope"] == "client"

    data = _agent_of(body, agent)
    assert "apiKey" not in data
    assert "errorLog" not in data
    for day in data["days"]:
        assert "tokensIn" not in day
        assert "tokensOut" not in day
        assert "cost" not in day
    # клиентские метрики на месте
    assert data["days"][-1]["ops"] == 1
    assert data["days"][-1]["errors"] == 1


def test_client_layer_shows_only_own_data(client, db, agent, second_client):
    _operation(db, agent)
    _operation(db, second_client)

    body = client.get(f"{URL}?client_id={agent.client_id}").json()
    assert list(body["clients"]) == [str(agent.client_id)]
    assert str(second_client.id) not in body["agents"]
    assert body["currentClientId"] == str(agent.client_id)


def test_admin_sees_all_clients(client, agent, second_client):
    body = client.get(URL).json()
    assert str(agent.client_id) in body["clients"]
    assert str(second_client.client_id) in body["clients"]
    assert str(second_client.id) in body["agents"]


def test_client_fields_for_savings(client, agent, second_client):
    """Ставка и время на обращение вручную — из них считается экономия на странице."""
    c = client.get(URL).json()["clients"][str(second_client.client_id)]
    assert c["hourlyRate"] == 300
    assert c["manualMin"] == 8
    assert c["fee"] == 9000
    assert c["contact"] == "two@example.com"
    assert c["agentIds"] == [str(second_client.id)]
    assert c["since"]  # дата подключения словами


def test_unknown_client_404(client):
    assert client.get(f"{URL}?client_id=999999").status_code == 404


@pytest.mark.parametrize("days", [0, -5, 400])
def test_days_out_of_range_422(client, days):
    assert client.get(f"{URL}?days={days}").status_code == 422


def test_build_snapshot_direct(db, agent):
    """Тот же расчёт без HTTP — так его дёргают скрипты и тесты агрегации."""
    _operation(db, agent)
    snapshot = build_snapshot(db, days=7, internal=False)
    assert snapshot["scope"] == "admin"          # слой задаётся отдельно от выборки
    assert snapshot["agents"][str(agent.id)]["days"][-1]["ops"] == 1
    assert "apiKey" not in snapshot["agents"][str(agent.id)]
