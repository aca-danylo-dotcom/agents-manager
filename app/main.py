"""FastAPI-приложение: отдаёт страницы дашборда и статику, принимает события от ботов.

Цифры на страницах пока считает `mock-data.js` в браузере: реальные данные из БД
подключаются на этапе 6, вход по логину — на этапе 9. Уже работают по-настоящему:
приём событий (`/api/v1/events`, ключ агента) и управление клиентами и агентами
(`/api/v1/admin/...`, пока без проверки прав — сервер не должен смотреть наружу).

Про адреса. Вёрстка этапа 2 остаётся самодостаточной: те же файлы лежат на GitHub Pages
и открываются двойным кликом, поэтому ссылки внутри них — относительные имена файлов, а
пути к статике идут через «../static/...». Чтобы ничего в разметке не править, приложение
повторяет файловую структуру репозитория, а короткие адреса из плана («/dashboard»,
«/admin/overview») работают как переадресация на неё. На этапе 6, когда шаблоны станут
настоящими Jinja-шаблонами с общим base.html, короткие адреса станут основными.
"""

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.requests import Request

from app.config import BASE_DIR, DEBUG, STATIC_DIR, TEMPLATES_DIR
from app.routers import admin, events

app = FastAPI(title="Agent Stats", debug=DEBUG)

# приём событий от ботов
app.include_router(events.router)
# управление клиентами и агентами
app.include_router(admin.router)

# статика лежит там же, где её ищет вёрстка
app.mount("/web/static", StaticFiles(directory=STATIC_DIR), name="static")

templates = Jinja2Templates(directory=TEMPLATES_DIR)

# страница дашборда -> короткий адрес из плана
PAGES = {
    "dashboard.html": "/dashboard",
    "admin_overview.html": "/admin/overview",
    "admin_clients.html": "/admin/clients",
    "admin_client.html": "/admin/client",
    "admin_agent.html": "/admin/agent",
}


@app.get("/", include_in_schema=False)
def landing():
    """Выбор роли — лендинг из корня репозитория."""
    return FileResponse(BASE_DIR / "index.html")


@app.get("/index.html", include_in_schema=False)
def landing_file():
    """Тот же лендинг: на него ссылается логотип внутри страниц."""
    return FileResponse(BASE_DIR / "index.html")


@app.get("/health")
def health():
    """Проверка, что приложение поднялось."""
    return {"status": "ok"}


def _add_page_route(filename: str, short_url: str) -> None:
    """Завести пару адресов для одной страницы: файловый (основной) и короткий."""

    @app.get(f"/web/templates/{filename}", include_in_schema=False, name=f"page_{filename}")
    def render(request: Request, _name: str = filename):
        return templates.TemplateResponse(request, _name)

    @app.get(short_url, include_in_schema=False, name=f"short_{filename}")
    def redirect(request: Request, _name: str = filename):
        # параметры адреса (?c=vympel, ?a=consultant&from=overview) должны доехать
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(f"/web/templates/{_name}{query}")


for _filename, _short_url in PAGES.items():
    _add_page_route(_filename, _short_url)
