"""Управление клиентами и агентами: /api/v1/admin."""

import pytest

from app.models import KEY_PREFIX, Client

ADMIN = "/api/v1/admin"


@pytest.fixture()
def made(db):
    """Клиенты, созданные тестом через API: база должна оставаться чистой для соседей."""
    created: list[int] = []
    yield created
    for client_id in created:
        row = db.get(Client, client_id)
        if row is not None:
            db.delete(row)
    db.commit()


def new_client(client, made, **fields) -> dict:
    body = {"name": "Вымпел", **fields}
    response = client.post(f"{ADMIN}/clients", json=body)
    assert response.status_code == 201, response.text
    data = response.json()
    made.append(data["id"])
    return data


def test_create_client_defaults(client, made):
    """Клиента достаточно завести по имени: параметры экономии получают значения по умолчанию."""
    data = new_client(client, made)

    assert data["name"] == "Вымпел"
    assert data["hourly_rate"] == 250
    assert data["manual_min"] == 6
    assert data["fee"] is None
    assert data["agents"] == []


def test_create_client_with_params(client, made):
    """Параметры экономии и абонплата сохраняются как присланы."""
    data = new_client(
        client, made, contact="@vympel", hourly_rate=320.5, manual_min=12, fee=15000
    )

    assert (data["contact"], data["hourly_rate"], data["manual_min"], data["fee"]) == (
        "@vympel",
        320.5,
        12,
        15000,
    )


@pytest.mark.parametrize(
    "body",
    [
        {"name": ""},
        {"name": "Х", "hourly_rate": -1},
        {"name": "Х", "manual_min": 0},
        {"name": "Х", "fee": -5},
        {"name": "Х", "id": 999},  # id назначает база, а не запрос
        {"name": "Х", "hourly_rat": 300},  # опечатка не должна проходить молча
    ],
)
def test_create_client_validation(client, body):
    assert client.post(f"{ADMIN}/clients", json=body).status_code == 422


def test_list_and_get_client(client, made):
    """Созданный клиент виден и в списке, и в своей карточке."""
    created = new_client(client, made, name="Бокс-клуб")

    listed = client.get(f"{ADMIN}/clients").json()
    assert created["id"] in [row["id"] for row in listed]

    single = client.get(f"{ADMIN}/clients/{created['id']}")
    assert single.status_code == 200
    assert single.json()["name"] == "Бокс-клуб"


def test_get_missing_client_404(client):
    assert client.get(f"{ADMIN}/clients/999999").status_code == 404


def test_patch_touches_only_sent_fields(client, made):
    """Форма параметров шлёт ставку и время — контакт и название остаются прежними."""
    created = new_client(client, made, contact="@vympel", fee=15000)

    response = client.patch(
        f"{ADMIN}/clients/{created['id']}", json={"hourly_rate": 400, "manual_min": 9}
    )
    assert response.status_code == 200

    updated = response.json()
    assert (updated["hourly_rate"], updated["manual_min"]) == (400, 9)
    assert (updated["name"], updated["contact"], updated["fee"]) == ("Вымпел", "@vympel", 15000)


def test_patch_validation_and_404(client, made):
    created = new_client(client, made)

    assert client.patch(f"{ADMIN}/clients/{created['id']}", json={"manual_min": 0}).status_code == 422
    assert client.patch(f"{ADMIN}/clients/999999", json={"name": "Нет"}).status_code == 404


def test_create_agent_issues_key(client, made):
    """Агент заводится с готовым ключом и сразу виден в карточке клиента."""
    owner = new_client(client, made)

    response = client.post(
        f"{ADMIN}/clients/{owner['id']}/agents",
        json={"name": "Консультант", "note": "первый бот"},
    )
    assert response.status_code == 201

    agent = response.json()
    assert agent["api_key"].startswith(KEY_PREFIX)
    assert agent["platform"] == "Telegram"
    assert agent["last_seen"] is None

    card = client.get(f"{ADMIN}/clients/{owner['id']}").json()
    assert [row["id"] for row in card["agents"]] == [agent["id"]]


def test_agent_keys_are_unique(client, made):
    """Два агента одного клиента не должны получить одинаковый ключ."""
    owner = new_client(client, made)
    keys = {
        client.post(f"{ADMIN}/clients/{owner['id']}/agents", json={"name": f"Бот {i}"}).json()[
            "api_key"
        ]
        for i in range(5)
    }
    assert len(keys) == 5


def test_issued_key_works_for_events(client, made):
    """Главная проверка этапа: выданным ключом бот сразу может слать события."""
    owner = new_client(client, made)
    agent = client.post(f"{ADMIN}/clients/{owner['id']}/agents", json={"name": "Запись"}).json()

    accepted = client.post(
        "/api/v1/events",
        headers={"Authorization": f"Bearer {agent['api_key']}"},
        json={"type": "operation_completed", "payload": {"external_user_id": "42"}},
    )
    assert accepted.status_code == 202

    assert client.get(f"{ADMIN}/agents/{agent['id']}").json()["last_seen"] is not None


def test_agent_creation_errors(client, made):
    owner = new_client(client, made)

    # клиента нет — агента вешать не на что
    assert client.post(f"{ADMIN}/clients/999999/agents", json={"name": "Бот"}).status_code == 404
    # имя обязательно
    assert client.post(f"{ADMIN}/clients/{owner['id']}/agents", json={"name": ""}).status_code == 422
    # ключ выдаёт система, задать свой нельзя
    assert (
        client.post(
            f"{ADMIN}/clients/{owner['id']}/agents", json={"name": "Бот", "api_key": "as_свой"}
        ).status_code
        == 422
    )


def test_get_missing_agent_404(client):
    assert client.get(f"{ADMIN}/agents/999999").status_code == 404
