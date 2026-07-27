"""FastAPI-приложение: отдаёт страницы дашборда и статику, принимает события от ботов.

Цифры на страницах берутся из базы: страница запрашивает `/api/v1/stats/snapshot` и
рисует по нему. Вход по логину — этап 9, пока адреса открыты и сервер не должен смотреть
наружу. Работают: приём событий (`/api/v1/events`, ключ агента), управление клиентами и
агентами (`/api/v1/admin/...`) и снимок данных для дашбордов (`/api/v1/stats/...`).
Вместе с приложением поднимается ночная агрегация событий (`app/scheduler.py`).

Про адреса. Вёрстка этапа 2 остаётся самодостаточной: те же файлы лежат на GitHub Pages
и открываются двойным кликом, поэтому ссылки внутри них — относительные имена файлов, а
пути к статике идут через «../static/...». Чтобы ничего в разметке не править, приложение
повторяет файловую структуру репозитория, а короткие адреса из плана («/dashboard»,
«/admin/overview») работают как переадресация на неё. Данные страница берёт запросом, а
не подстановкой в шаблон, — поэтому один и тот же файл работает и с сервером, и без него:
не достучавшись до API, он показывает демо-данные из `mock-data.js`.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.requests import Request

from app import scheduler
from app.config import BASE_DIR, DEBUG, STATIC_DIR, TEMPLATES_DIR
from app.routers import admin, events, stats


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Пока приложение живо — живёт и ночная агрегация (`app/scheduler.py`)."""
    scheduler.start()
    yield
    scheduler.shutdown()


app = FastAPI(title="Agent Stats", debug=DEBUG, lifespan=lifespan)

# приём событий от ботов
app.include_router(events.router)
# управление клиентами и агентами
app.include_router(admin.router)
# данные для дашбордов
app.include_router(stats.router)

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
