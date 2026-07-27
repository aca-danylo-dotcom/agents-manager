"""Страницы и статика: то, что раньше проверялось руками, теперь в тестах."""

import pytest

from app.main import PAGES


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_landing(client):
    assert client.get("/").status_code == 200


@pytest.mark.parametrize("filename", list(PAGES))
def test_page_renders(client, filename):
    r = client.get(f"/web/templates/{filename}")
    assert r.status_code == 200
    assert "<html" in r.text.lower()


@pytest.mark.parametrize("filename,short", list(PAGES.items()))
def test_short_url_keeps_query(client, filename, short):
    r = client.get(f"{short}?c=vympel&a=consultant", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == f"/web/templates/{filename}?c=vympel&a=consultant"


@pytest.mark.parametrize("path", ["css/app.css", "js/app.js", "js/api.js", "js/mock-data.js"])
def test_static(client, path):
    assert client.get(f"/web/static/{path}").status_code == 200


@pytest.mark.parametrize("filename", list(PAGES))
def test_page_loads_api_script(client, filename):
    """Без api.js страница осталась бы на тестовых данных даже с работающим сервером."""
    text = client.get(f"/web/templates/{filename}").text
    assert "js/api.js" in text
    assert text.index("js/api.js") < text.index("js/app.js")
