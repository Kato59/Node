# 0004. Контекст запиту через `contextvars`, ресурси через `create_app` + `Depends`

- **Status:** accepted
- **Date:** 2026-12-08

## Context and Problem Statement
Кожна бізнес-операція потребує ініціалізованих ресурсів (сховище), користувача-ініціатора (`actor_id`) і `business-process ID` (`bp_id`), а кожен рядок логу з будь-якого шару має містити `bp_id`. Як доставити це в `api`, `domain` і `storage`, не протягуючи 10–15 параметрів крізь усі виклики?

## Decision Drivers
- Жодних «наскрізних» параметрів `bp_id`/`logger` у сигнатурах.
- `domain` не залежить від FastAPI (ADR-0002) і тестується без HTTP.
- `bp_id` гарантовано в кожному рядку логу, включно з операціями БД.
- Явність там, де вона впливає на бізнес-логіку (хто діє — `actor_id`).

## Considered Options
1. **`contextvars` + ASGI middleware + `logging.Filter`; ресурси — у `create_app`, сервіси — через `Depends`.**
2. **Явний об'єкт `RequestContext(bp_id, actor_id, logger)`**, що передається в кожен сервіс і репозиторій.
3. **DI-контейнер** (`dependency-injector` тощо) зі scope «запит».

## Decision Outcome
Обрано **варіант 1**. `ContextMiddleware` кладе `bp_id` (`X-Business-Process-Id` або UUID4) і `actor_id` (`X-Actor-Id`) у `contextvars` (`fintrack/context.py`); `ContextFilter` на JSON-обробнику додає їх у кожен запис усіх логерів `fintrack.*`, тому шари просто використовують `logging.getLogger(__name__)`. Ресурси (`SqliteDatabase`/`InMemoryStore`) створюються один раз у `fintrack/main.py`; `Depends` будує сервіс на запит як `Service(uow_factory, actor_id)` — `actor_id` у домені явний, `bp_id` — ні.

### Consequences
- Good: сигнатури сервісів і репозиторіїв чисті; заміна сховища (етап А → Б) змінила лише `main.py`.
- Good: `bp_id` з'являється навіть у логах ретраїв БД без жодного коду в `storage`.
- Bad: неявність — `bp_id` «з'являється» в логах магічно; код поза запитом (старт, фонові задачі) логує `bp_id: null`, якщо не обгорнути його в `request_context`.
- Bad: `contextvars` копіюються в потоки threadpool FastAPI, але не в потоки, створені вручну.

## Pros and Cons of the Options
### 1. `contextvars` + middleware + Filter
- Good: стандартна бібліотека; працює для sync і async коду.
- Bad: неявний стан; потрібна дисципліна з `request_context` поза HTTP.

### 2. Явний `RequestContext`
- Good: повністю явно, легко простежити.
- Bad: той самий параметр у кожній сигнатурі всіх шарів — саме те, чого уникаємо; логер усе одно треба обгортати.

### 3. DI-контейнер
- Good: декларативне керування життєвим циклом ресурсів.
- Bad: зайва залежність і «магія» контейнера; FastAPI `Depends` уже покриває потреби.
