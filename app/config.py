"""Настройки приложения. Читаются из .env, у каждой есть рабочее значение по умолчанию."""

import os
from pathlib import Path

from dotenv import load_dotenv

# корень проекта: agent-stats/
BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")

# где лежат шаблоны и статика — вёрстка этапа 2, пути не меняем
TEMPLATES_DIR = BASE_DIR / "web" / "templates"
STATIC_DIR = BASE_DIR / "web" / "static"

# файл базы; по умолчанию рядом с проектом, в .gitignore
DB_PATH = Path(os.getenv("DB_PATH") or (BASE_DIR / "agent_stats.db"))


def normalize_db_url(url: str) -> str:
    """Привести адрес базы к виду, который понимает SQLAlchemy 2.

    Хостинги (Neon, Railway, Heroku) выдают строку `postgres://…` или
    `postgresql://…`. Без явного драйвера SQLAlchemy ищет psycopg2, которого у нас
    нет, — подставляем psycopg 3. Адреса SQLite не трогаем.
    """
    if url.startswith("postgres://"):
        url = "postgresql://" + url.removeprefix("postgres://")
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


DATABASE_URL = normalize_db_url(os.getenv("DATABASE_URL") or f"sqlite:///{DB_PATH}")

# сколько минут без событий считаем «нет связи» с агентом
OFFLINE_AFTER_MIN = int(os.getenv("OFFLINE_AFTER_MIN") or 120)

# события хранятся в UTC, а «день» и «час пик» на дашборде должны быть местными:
# смещение в минутах (180 = Киев летом). Меняется одной строкой в .env при переезде.
TZ_OFFSET_MIN = int(os.getenv("TZ_OFFSET_MIN") or 180)

# пауза, после которой сообщения того же клиента считаются новым обращением.
# Бот шлёт событие на каждое сообщение, но разговор из шести реплик — это одно
# обращение, а не шесть: иначе и «обработано ботом», и «сэкономлено часов»
# раздуваются во столько раз, во сколько клиент разговорчивее.
SESSION_GAP_MIN = int(os.getenv("SESSION_GAP_MIN") or 60)

# ---- ночная агрегация (app/rollup.py) ----

# выключается на время тестов и когда сервер поднимают только чтобы посмотреть страницы
ROLLUP_ENABLED = (os.getenv("ROLLUP_ENABLED") or "1").strip().lower() in {"1", "true", "yes"}

# во сколько по местному времени сворачивать вчерашний день. Не ровно в полночь:
# события с меткой «вчера, 23:59» доезжают с задержкой, пусть дойдут
ROLLUP_AT = (os.getenv("ROLLUP_AT") or "00:20").strip()

# сколько последних дней пересчитывать за один прогон. Два — вчера и позавчера:
# опоздавшее событие переписывает уже свёрнутые сутки
ROLLUP_CATCHUP_DAYS = int(os.getenv("ROLLUP_CATCHUP_DAYS") or 2)

# режим разработки: подробные ошибки и автоперезагрузка
DEBUG = (os.getenv("DEBUG") or "1").strip().lower() in {"1", "true", "yes"}
