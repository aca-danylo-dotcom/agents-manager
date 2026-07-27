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

Кнопки создания клиента и агента пока показывают подсказку: сами операции уже работают на сервере (`/api/v1/admin`), а кнопки к ним подключатся на этапе «Подключение реальных данных».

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
| `/api/v1/events` | приём событий от ботов (POST, ключ агента) |
| `/api/v1/admin/...` | управление клиентами и агентами |
| `/health` | проверка, что приложение поднялось |
| `/docs` | автодокументация FastAPI |

Короткие адреса переадресуют на файловые (`/web/templates/dashboard.html`) — так одни и те же файлы работают и на сервере, и на GitHub Pages, и двойным кликом. На этапе 6, когда появится общий `base.html`, короткие адреса станут основными.

Данные страницы по-прежнему берут из `mock-data.js` в браузере — БД подключается на этапе 6. Аутентификации нет, доступ открыт: это этап 9.

## Приём событий от ботов

Бот шлёт три типа событий на `POST /api/v1/events`, подписывая их своим ключом.

| Тип | Payload | Зачем |
|---|---|---|
| `operation_completed` | `external_user_id`, `started_at`, `responded_at`, `result` (`automated`/`escalated`) | операции, уникальные и повторные клиенты, % автоматизации, время ответа |
| `error` | `kind`, `message` | error rate, лог ошибок в админке |
| `tokens_used` | `tokens_in`, `tokens_out`, `cost`, `provider` | расход и себестоимость (только для агентства) |

Незнакомые поля в `payload` не отбрасываются и не ломают запрос — протокол расширяется
без миграций и без одновременного обновления всех ботов. Ответ — `202` с `event_id`;
без ключа или с чужим ключом — `401`, кривой payload — `422`. Каждое событие обновляет
`last_seen` агента, по нему страницы показывают «активен / нет связи».

```bash
curl -X POST http://127.0.0.1:8000/api/v1/events \
  -H "Authorization: Bearer as_xxxxxxxx" \
  -H "Content-Type: application/json" \
  -d '{"type":"operation_completed",
       "payload":{"external_user_id":"12345","result":"automated"}}'
```

Ключ агента выдаётся при его создании — см. следующий раздел.

Со стороны бота всё это закрывает `integrations/report_event.py` — см. [integrations/README.md](integrations/README.md).

## Управление клиентами и агентами

Подключение клиента — ручная операция агентства: завести клиента, задать параметры экономии, создать агента и вписать его ключ в `.env` бота. Всё это делается через `/api/v1/admin`, удобнее всего прямо из `/docs`.

| Метод | Адрес | Что делает |
|---|---|---|
| `POST` | `/api/v1/admin/clients` | завести клиента: `name`, `contact`, `hourly_rate`, `manual_min`, `fee` |
| `GET` | `/api/v1/admin/clients` | все клиенты со своими агентами и ключами |
| `GET` | `/api/v1/admin/clients/{id}` | карточка клиента |
| `PATCH` | `/api/v1/admin/clients/{id}` | правка клиента и параметров экономии |
| `POST` | `/api/v1/admin/clients/{id}/agents` | завести агента, в ответе — `api_key` |
| `GET` | `/api/v1/admin/agents/{id}` | агент: ключ и `last_seen` |

`PATCH` меняет только присланные поля — форма параметров экономии может слать одну ставку, не зная про контакт и абонплату. Неизвестное поле в запросе даёт `422`, а не тихо игнорируется: опечатка в названии параметра не должна выглядеть как успешное сохранение. `api_key` задать снаружи нельзя, его всегда выдаёт система.

```bash
curl -X POST http://127.0.0.1:8000/api/v1/admin/clients \
  -H "Content-Type: application/json" \
  -d '{"name":"Вымпел","contact":"@vympel","hourly_rate":320,"manual_min":12,"fee":15000}'

curl -X POST http://127.0.0.1:8000/api/v1/admin/clients/1/agents \
  -H "Content-Type: application/json" \
  -d '{"name":"Консультант","platform":"Telegram"}'
```

То же самое одной командой, без запущенного сервера:

```powershell
.\.venv\Scripts\python.exe scripts\create_agent.py --client "Вымпел" --agent "Консультант"
.\.venv\Scripts\python.exe scripts\create_agent.py --list
```

Проверки прав пока нет: адреса `/api/v1/admin` открыты, поэтому сервер не должен смотреть наружу. Роли и вход — этап 9. Кнопки в вёрстке («Новый клиент», «Создать и выдать ключ») к этому API подключатся на этапе 6, когда страницы целиком перейдут с `mock-data.js` на реальные данные.

## Структура

```
app/
  config.py              — настройки из .env, пути к шаблонам и статике
  db.py                  — engine, сессии, Base
  models.py              — clients, users, agents, events, daily_stats
  schemas.py             — схемы трёх типов событий
  schemas_admin.py       — схемы клиентов и агентов
  security.py            — проверка ключа агента
  main.py                — FastAPI: страницы, статика, /health
  routers/events.py      — POST /api/v1/events
  routers/admin.py       — /api/v1/admin: клиенты, параметры экономии, агенты
integrations/
  report_event.py        — helper для ботов: асинхронный, ничего не роняет
scripts/
  create_agent.py        — завести клиента с агентом и получить ключ
tests/                   — pytest: события, доступ по ключу, админка, страницы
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

Этап 6 — подключение реальных данных: страницы перестают считать по `mock-data.js` и берут клиентов, агентов и метрики из БД; тогда же к `/api/v1/admin` подключаются кнопки создания клиента и агента.
