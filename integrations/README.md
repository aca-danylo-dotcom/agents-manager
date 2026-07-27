# Отчёт событий из бота

`report_event.py` — единственный файл, который нужен боту. Копируется в проект бота как есть,
зависимость одна — `httpx`.

## Подключение

1. Завести агента в Agent Stats и получить ключ (пока — `scripts/create_agent.py`, с этапа 5 — админка).
2. В `.env` бота:

```
AGENT_STATS_URL=https://stats.example.com
AGENT_STATS_KEY=as_xxxxxxxx
```

3. В коде бота:

```python
from report_event import report_operation, report_error, report_tokens

# после ответа пользователю
report_operation(external_user_id=message.from_user.id,
                 started_at=t0, responded_at=datetime.now(timezone.utc))

# в except
report_error("openai_timeout", str(error))

# после вызова модели
report_tokens(tokens_in=usage.input_tokens, tokens_out=usage.output_tokens,
              cost=0.0012, provider="openai")
```

Вызовы ничего не ждут и ничего не роняют: сайт статистики недоступен — в логе бота появится
предупреждение, и всё. Без `AGENT_STATS_KEY` функции молча ничего не делают, поэтому файл
можно добавить в бота заранее.

## Где это уже стоит

**gym-bot** (этап 8) — файл лежит как `services/agent_stats.py`, вызовы расставлены так:

| Где | Что шлётся |
|---|---|
| `handlers/client.py`, `_run_and_reply` | `operation_completed` после ответа ИИ (`automated`); при падении агента — `error` + операция с `escalated` |
| `handlers/subscriptions.py` | «Цены», заморозка, разморозка — `automated`; «Я оплатил» (подтверждает тренер) — `escalated` |
| `services/ai.py` | `tokens_used` после каждого запроса к модели; `error` на сорванном инструменте и превышении лимита шагов |

Два решения, которые стоит повторять в других ботах:

- **Спам и слишком длинные сообщения операциями не считаются.** Клиент упёрся в
  антиспам — бот отвечает отбойником, но обращением это не было; иначе один
  спамер поднимает «обработано ботом» на ровном месте.
- **`started_at` для нажатия inline-кнопки берётся в начале хендлера**, а не из
  `callback.message.date`: там лежит время сообщения бота, и клиент мог думать
  над ним полчаса — это ушло бы в «время ответа».

В `sales-agent` вызовы пока не расставлены.
