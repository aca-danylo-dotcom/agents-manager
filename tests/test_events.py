"""Приём событий: доступ по ключу, три типа события, проверка полей."""

from datetime import datetime, timedelta, timezone

from app.models import Agent, Event

URL = "/api/v1/events"

OPERATION = {
    "type": "operation_completed",
    "payload": {
        "external_user_id": "42",
        "started_at": "2026-07-27T10:00:00+00:00",
        "responded_at": "2026-07-27T10:00:03+00:00",
        "result": "automated",
    },
}


def test_without_key_401(client):
    assert client.post(URL, json=OPERATION).status_code == 401


def test_wrong_key_401(client):
    r = client.post(URL, json=OPERATION, headers={"Authorization": "Bearer as_no-such-key"})
    assert r.status_code == 401


def test_wrong_scheme_401(client, agent):
    r = client.post(URL, json=OPERATION, headers={"Authorization": agent.api_key})
    assert r.status_code == 401


def test_operation_saved(client, db, agent, auth):
    r = client.post(URL, json=OPERATION, headers=auth)
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "accepted"

    row = db.get(Event, r.json()["event_id"])
    assert row.agent_id == agent.id
    assert row.type == "operation_completed"
    assert row.payload["external_user_id"] == "42"
    assert row.payload["result"] == "automated"


def test_error_and_tokens_saved(client, db, agent, auth):
    error = {"type": "error", "payload": {"kind": "openai_timeout", "message": "нет ответа за 30 с"}}
    tokens = {
        "type": "tokens_used",
        "payload": {"tokens_in": 1200, "tokens_out": 350, "cost": 0.0042, "provider": "openai"},
    }
    for body in (error, tokens):
        assert client.post(URL, json=body, headers=auth).status_code == 202

    saved = {e.type: e.payload for e in db.query(Event).filter(Event.agent_id == agent.id)}
    assert saved["error"]["kind"] == "openai_timeout"
    assert saved["tokens_used"]["tokens_in"] == 1200
    assert saved["tokens_used"]["cost"] == 0.0042


def test_goal_saved(client, db, agent, auth):
    """Цель — отдельное событие: бот шлёт его, когда довёл клиента до результата."""
    body = {"type": "goal_reached", "payload": {"goal": "booking", "external_user_id": "42"}}
    event_id = client.post(URL, json=body, headers=auth).json()["event_id"]

    row = db.get(Event, event_id)
    assert row.type == "goal_reached"
    assert row.payload["goal"] == "booking"
    assert row.external_user_id == "42"     # копия в колонку, как у операций

    # имя цели обязательно: пустое склеило бы в дашборде безымянную кучу
    assert client.post(URL, json={"type": "goal_reached", "payload": {}}, headers=auth).status_code == 422


def test_last_seen_updated(client, db, agent, auth):
    assert agent.last_seen is None
    client.post(URL, json=OPERATION, headers=auth)
    db.expire_all()
    fresh = db.get(Agent, agent.id)
    assert fresh.last_seen is not None
    # время пишем в UTC без смещения
    assert abs(fresh.last_seen - datetime.now(timezone.utc).replace(tzinfo=None)) < timedelta(minutes=5)


def test_occurred_at_from_bot(client, db, agent, auth):
    body = dict(OPERATION, occurred_at="2026-07-20T08:30:00+02:00")
    event_id = client.post(URL, json=body, headers=auth).json()["event_id"]
    row = db.get(Event, event_id)
    # 08:30 в +02:00 — это 06:30 UTC
    assert row.occurred_at == datetime(2026, 7, 20, 6, 30)


def test_unknown_type_rejected(client, auth):
    r = client.post(URL, json={"type": "чего-то новое", "payload": {}}, headers=auth)
    assert r.status_code == 422


def test_broken_payload_rejected(client, auth):
    # у операции обязателен external_user_id
    r = client.post(URL, json={"type": "operation_completed", "payload": {}}, headers=auth)
    assert r.status_code == 422

    # отрицательных токенов не бывает
    r = client.post(URL, json={"type": "tokens_used", "payload": {"tokens_in": -5}}, headers=auth)
    assert r.status_code == 422


def test_extra_fields_kept(client, db, auth):
    """Незнакомые поля не ломают запрос и доезжают до базы — протокол расширяется без миграций."""
    body = {
        "type": "operation_completed",
        "payload": {"external_user_id": "7", "intent": "запись на тренировку", "trainer": "Игорь"},
    }
    r = client.post(URL, json=body, headers=auth)
    assert r.status_code == 202
    row = db.get(Event, r.json()["event_id"])
    assert row.payload["intent"] == "запись на тренировку"
    assert row.payload["trainer"] == "Игорь"


def test_key_is_unique_and_prefixed(db):
    from app.models import generate_api_key

    keys = {generate_api_key() for _ in range(100)}
    assert len(keys) == 100
    assert all(k.startswith("as_") and len(k) <= 64 for k in keys)
