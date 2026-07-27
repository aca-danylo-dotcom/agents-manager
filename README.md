# Agent Stats

Сайт статистики для ИИ-агентов агентства: клиент видит пользу от своего агента, агентство — то же самое по всем клиентам плюс внутренние метрики (токены, себестоимость, ошибки, маржа).

План MVP: `C:\Users\User\.claude\plans\fancy-gathering-stroustrup.md`

## Как посмотреть

Онлайн-демо: **https://aca-danylo-dotcom.github.io/agents-manager/**

Демо — чистая статика: страницы открываются и просто двойным кликом, без сервера.

```
index.html                          — выбор роли
web/templates/dashboard.html        — кабинет клиента
web/templates/admin_overview.html   — обзор агентства
```

Внизу каждой страницы есть переключатель «Демо-режим» между ролью клиента и админкой.

Все цифры — тестовые, генерируются в браузере детерминированно (одинаковые при каждом открытии). Что уже работает по-настоящему:

- переключение периода 7 / 30 / 90 дней — пересчитывает все метрики и перерисовывает графики;
- выбор агента в кабинете клиента;
- переходы: клиенты → карточка клиента → статистика агента (кнопка «назад» ведёт туда, откуда пришли);
- показать/скрыть `api_key` агента;
- правка параметров экономии клиента (ставка, время на обращение, абонплата) — цифры пересчитываются сразу;
- «Скачать отчёт» / «Выгрузить в CSV» — реальный файл.

Кнопки создания клиента и агента пока показывают подсказку: это этап «Админка: управление».

## Запуск локально

Нужен Python 3.11+ (проверено на 3.14). Из папки проекта:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env          # необязательно: без .env берутся значения по умолчанию
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Дальше — http://127.0.0.1:8000/

Адреса:

| Адрес | Что отдаёт |
|---|---|
| `/` | лендинг, выбор роли |
| `/dashboard` | кабинет клиента |
| `/admin/overview`, `/admin/clients`, `/admin/client`, `/admin/agent` | админские страницы |
| `/health` | проверка, что приложение поднялось |
| `/docs` | автодокументация FastAPI |

Короткие адреса переадресуют на файловые (`/web/templates/dashboard.html`) — так одни и те же файлы работают и на сервере, и на GitHub Pages, и двойным кликом. На этапе 6, когда появится общий `base.html`, короткие адреса станут основными.

Данные страницы по-прежнему берут из `mock-data.js` в браузере — БД подключается на этапе 6. Аутентификации нет, доступ открыт: это этап 9.

## Структура

```
app/
  config.py              — настройки из .env, пути к шаблонам и статике
  db.py                  — engine, сессии, Base
  models.py              — clients, users, agents, events, daily_stats
  main.py                — FastAPI: страницы, статика, /health
alembic/
  env.py                 — берёт адрес базы и метаданные из app/
  versions/0001_init.py  — первая миграция, пять таблиц
web/
  static/
    css/app.css          — все стили и дизайн-токены
    js/mock-data.js      — тестовые данные: 90 дней по каждому агенту
    js/app.js            — расчёт метрик, графики на canvas, поведение страниц
  templates/
    dashboard.html       — /dashboard          (клиент)
    admin_overview.html  — /admin/overview
    admin_clients.html   — /admin/clients
    admin_client.html    — /admin/client?c={id}
    admin_agent.html     — /admin/agent?a={id}
```

Детальные страницы берут объект из адреса: `admin_client.html?c=vympel`, `admin_agent.html?a=consultant&from=overview`.

## База данных

SQLite, файл `agent_stats.db` в корне проекта (в `.gitignore`). Адрес меняется через `DB_PATH` или `DATABASE_URL` в `.env`.

```powershell
.\.venv\Scripts\alembic.exe upgrade head                      # применить миграции
.\.venv\Scripts\alembic.exe downgrade base                    # откатить всё
.\.venv\Scripts\alembic.exe revision --autogenerate -m "..."  # новая миграция по models.py
```

Таблицы: `clients` (клиент + параметры экономии), `users` (вход, роль), `agents` (бот клиента, `api_key`, `last_seen`), `events` (сырые события от ботов), `daily_stats` (суточные агрегаты для дашбордов). Удаление клиента каскадом убирает его агентов, события и статистику.

## GitHub Pages

Pages отдаёт содержимое ветки `main` из корня репозитория, точка входа — `index.html`. Файл `.nojekyll` отключает обработку Jekyll, чтобы статика уезжала как есть.

Файлы в `web/templates/` намеренно остаются самодостаточным HTML без `{% %}`: бэкенд отдаёт их как есть, поэтому демо на Pages продолжает работать. Разделение на `base.html` и `url_for` — этап 6, тогда же демо для Pages отделяется в `docs/` или в ветку `gh-pages`.

## Что дальше

Этап 4 — Ingestion API: `POST /api/v1/events` на три типа событий, генерация `api_key` при создании агента, тонкий `report_event` для ботов.
