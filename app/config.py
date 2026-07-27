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
DATABASE_URL = os.getenv("DATABASE_URL") or f"sqlite:///{DB_PATH}"

# сколько минут без событий считаем «нет связи» с агентом
OFFLINE_AFTER_MIN = int(os.getenv("OFFLINE_AFTER_MIN") or 120)

# режим разработки: подробные ошибки и автоперезагрузка
DEBUG = (os.getenv("DEBUG") or "1").strip().lower() in {"1", "true", "yes"}
