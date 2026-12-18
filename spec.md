# FinTrack — Specification (Iteration 2: API + DB; Iteration 4: CI/CD; Iteration 5: Performance + DI)

**Мета:** сервіс обліку особистих витрат і контролю місячних бюджетів за категоріями.
**Стек:** Python 3.12+, FastAPI, Pydantic v2, SQLite (`sqlite3`, сирий SQL). **Ітерація 2:** повний HTTP API — **Етап А** на in-memory сховищі, **Етап Б** — заміна на SQLite за тими самими портами. **Ітерація 3 (Завдання 3):** піраміда тестів (unit → інтеграційні → E2E) + мутаційне тестування. **Ітерація 4 (Завдання 4):** CI, що блокує мердж, CD на staging (Fly.io), міграції без простою. **Ітерація 5 (Завдання 5):** базова лінія продуктивності на запущеній системі, винесення найвразливішого модуля в бібліотеку з DI, аудит «цифри vs висновки».

## Компоненти та правила залежностей

```mermaid
flowchart LR
    MW["api/middleware<br/>bp_id, actor_id → contextvars"] --> API["api<br/>routers, DTO, error handlers"]
    API --> DOMAIN["domain<br/>services, access, exceptions, ports"]
    MEM["storage/memory<br/>Етап А"] -. implements .-> DOMAIN
    SQL["storage/sqlite<br/>Етап Б: SQL, транзакції, ретраї"] -. implements .-> DOMAIN
```

- `api → domain → ports`; `domain` не імпортує FastAPI/`sqlite3`; SQL і БД-транзакції — **лише** в `storage`; `api` не звертається до `storage` (репозиторії збираються один раз у `create_app`, видаються через `Depends`).
- Контекст запиту: middleware бере `bp_id` з `X-Business-Process-Id` (або UUID4) і `actor_id` з `X-Actor-Id` (обов'язковий, інакше `401`; виняток — `/health`, `/version` і `/docs`), кладе в `contextvars`, повертає `X-Business-Process-Id`. `logging.Filter` додає `bp_id`/`actor_id` у кожен JSON-рядок логу з будь-якого шару, включно з SQL-операціями та їхнім результатом.
- Один глобальний обробник помилок (`exception_handler`) мапить доменні винятки на HTTP; `try/except` у роутерах/сервісах заборонені (крім ретраїв у `storage`).

## Модель даних (Етап Б)

```mermaid
erDiagram
    ACCOUNT  ||--o{ TRANSACTION : has
    CATEGORY ||--o{ TRANSACTION : classifies
    CATEGORY ||--o{ BUDGET : limits
    ACCOUNT {
        int id PK
        string owner_id "= actor_id"
        string name
        string currency "ISO 4217"
    }
    CATEGORY {
        int id PK
        string owner_id
        string name UK "unique per owner_id"
    }
    TRANSACTION {
        int id PK
        int account_id FK
        int category_id FK
        decimal amount "> 0"
        date date
        string note
    }
    BUDGET {
        int id PK
        int category_id FK
        string month "YYYY-MM; UK with category_id"
        decimal limit_amount ">= 0"
        string currency "ISO 4217"
    }
    IDEMPOTENCY_KEY {
        string actor_id PK
        string key PK
        string request_hash
        string response_body "JSON snapshot of TransactionResult"
        datetime created_at
    }
```

`owner_id` = `actor_id`: чужий ресурс поводиться як неіснуючий (`404`). `amount` — витрата (TEXT/`Decimal`), валюта транзакції = валюта рахунку; `spent` бюджету = сума транзакцій категорії за місяць лише у валюті бюджету.

**Ключові запити:** `spent` — `SELECT amount FROM "transaction" t JOIN account a ON a.id=t.account_id WHERE t.category_id=? AND t.date>=? AND t.date<? AND a.currency=?` — місяць як напіввідкритий діапазон дат `[YYYY-MM-01, перше число наступного місяця)`, щоб працював індекс `(category_id, date)` (не `substr(date,1,7)`, який сканує всю історію категорії); сума в `Decimal`; бюджет — `INSERT … ON CONFLICT(category_id, month) DO UPDATE`; `POST /transactions` — `BEGIN IMMEDIATE` → перевірка `idempotency_key` → `INSERT transaction` → `INSERT idempotency_key` → `COMMIT`.

## Ключові сценарії (HTTP API)

1. `POST/GET /accounts`, `GET /accounts/{id}`; `POST/GET /categories` (дубль назви → `409`).
2. `POST /transactions` (заголовок `Idempotency-Key` обов'язковий, інакше `400`) → `201` + транзакція + `budget_status` (`spent`, `remaining`, `over_budget` або `null`, якщо бюджету немає). Перевищення — сигнал, **не блокування**. Повтор із тим самим ключем і тілом → та сама відповідь без нового запису; той самий ключ з іншим тілом → `422`.
3. `GET /transactions?account_id=&category_id=&month=`; `DELETE /transactions/{id}` → `200` + перерахований `budget_status` (`over_budget` знімається, якщо `spent ≤ limit`).
4. `PUT /budgets/{category_id}/{month}` (upsert) → `200`; `GET /budgets?month=`; `GET /budgets/{category_id}/{month}/status`.
5. `GET /health` → `200 {"status":"ok"}` / `503 {"status":"unavailable"}`.

## Сценарії помилок

Тіло: `{"error": {"code", "message", "bp_id"}}`. `NotFoundError → 404`, `ConflictError → 409`, `ValidationError`/`IdempotencyKeyReusedError`/невалідний DTO → `422`, немає `Idempotency-Key` → `400`, немає `X-Actor-Id` → `401`, `StorageUnavailableError → 503` + `Retry-After: 1`, інше → `500` без stack trace (stack trace — лише в лог з `bp_id`).
**Збої БД (Етап Б):** на старті (перший доступ до `fintrack.main:app`, тобто запуск uvicorn) `SELECT 1`; збій → процес завершується з ненульовим кодом (fail-fast). Сам `import fintrack.main` не має побічних ефектів (не створює файл БД, не налаштовує логування). `database is locked/busy` → 3 ретраї оператора (на практиці `BEGIN IMMEDIATE`; 50/100/200 мс, кожен логується), далі `503`. `IntegrityError` не ретраїться → `409`/`422`. Збій БД під час роботи → `503`, процес живий. Файл БД створюється лише на старті; робочі з'єднання відкриваються з `mode=rw`, тож зникнення файлу під час роботи дає `503` (і `/health` → `503`), а не тихо створену порожню БД.

## Критерії прийняття

**Етап А (статика):**
- [ ] Усі ендпоінти зі сценаріїв 1–5 працюють на in-memory репозиторіях без БД; `pytest` через `TestClient` покриває сценарії 1–4 і помилки `401/404/409/422`.
- [ ] Повтор `POST /transactions` з тим самим `Idempotency-Key` не створює дубль (тест).
- [ ] Кожна відповідь має `X-Business-Process-Id`; кожен JSON-рядок логу запиту (api, domain, storage) містить той самий `bp_id` (тест).

**Етап Б (SQLite):**
- [ ] SQLite-репозиторії реалізують ті самі порти; ті самі API-тести зелені на SQLite; SQL присутній лише в `src/fintrack/storage/`.
- [ ] Старт з недоступною БД завершується помилкою (тест); симульований `database is locked` → 3 ретраї, далі `503` + `Retry-After` (тест).
- [ ] Створення транзакції і запис ключа ідемпотентності атомарні (тест відкату).
- [ ] Без N+1: кожен список (`GET /accounts|/categories|/transactions|/budgets`) — один `SELECT`; кількість SQL-операторів не залежить від кількості рядків (тест).
- [ ] ADR-0003 (SQLite + сирий SQL), ADR-0004 (контекст через `contextvars`); `python scripts/check.py check` (ruff, `mypy --strict`, pytest) зелений.

## Тестування (Завдання 3)

| Рівень | Що | Як |
|---|---|---|
| Unit | `src/fintrack/domain/models.py` (валідатори, `month_of`, інваріанти сутностей, `BudgetStatus.remaining`/`over_budget` із межею `spent ≤ limit`) | чисті функції, без I/O і моків |
| Інтеграційні | API + доменні сервіси + SQLite-репозиторії | `TestClient` + ізольований тимчасовий файл SQLite на тест; схема — нумеровані DDL-міграції (`src/fintrack/migrations/NNNN_*.sql`) при `SqliteDatabase.open` |
| E2E (`@pytest.mark.e2e`) | ключові сценарії 1–5 через реальний HTTP | session-фікстура: тимчасовий SQLite → окремий процес `uvicorn fintrack.main:app` на вільному порту → очікування `GET /health = 200` → `httpx` → зупинка процесу; без Docker, працює на Windows |
| Мутаційне | `domain/models.py`, `domain/services.py` | `cosmic-ray` (нативно на Windows; `mutmut` 3.x потребує `fork`) — ADR-0005 |

**Команди:** `make test` / `python scripts/check.py test` — усі рівні (unit + інтеграційні + E2E) + coverage; `make mutation` / `python scripts/check.py mutation` — мутаційне тестування окремо (не входить у `check`).

**Критерії прийняття (Завдання 3):**
- [ ] `domain/models.py` — 100% line + branch coverage (unit-тести).
- [ ] Загальне покриття `src/fintrack` (branch-режим, `--cov=fintrack --cov-branch`) — **ratchet**: не нижче за попередній прогін. Жорсткого абсолютного порогу (`--cov-fail-under`) немає: звіт друкується в кожному `check`, падіння покриття відносно попереднього прогону — блокер рев'ю.
- [ ] Інтеграційні тести працюють на реальному SQLite (ізольований файл, схема на старті), E2E — на реальному процесі `uvicorn`; усе запускається однією командою `make test` / `python scripts/check.py test`.
- [ ] Mutation score для `domain/models.py` і `domain/services.py` ≥ 90%; кожен вижилий мутант описаний у `docs/mutation-report.md` з класифікацією: реальна прогалина / еквівалентний / прийнятний (з обґрунтуванням).
- [ ] Аудит: топ-3 місця, де «зелені» тести не ловили реальні баги, задокументовані; для кожного — тест, що червоний на зламаному коді та зелений після виправлення.
- [ ] ADR-0005 (вибір `cosmic-ray`); `python scripts/check.py check` зелений, тривалість ≤ ~60 с (без мутацій).

**Аудит тестів (Завдання 3):** місця, де до аудиту всі тести були зелені на зламаному коді; кожен тест нижче працює на обох сховищах (`memory` і `sqlite`) і червоний на відповідній регресії.

| # | Регресія, яку тести пропускали | Тест |
|---|---|---|
| 1 | `spent` бюджету рахує транзакції **інших категорій** (зник фільтр `t.category_id = ?`): усі сценарії мали транзакції лише в категорії з бюджетом | `tests/test_api.py::test_spent_counts_only_budget_category` |
| 2 | Місяць перестає бути напіввідкритим (`t.date < ?` → `<=` у `spent` і `GET /transactions?month=`): транзакція за **1-ше число наступного місяця** потрапляє в бюджет; тести мали дати лише всередині місяця | `tests/test_api.py::test_month_is_half_open_at_both_edges` |
| 3 | `PUT /budgets/{category_id}/{month}` (upsert) не оновлює `currency` існуючого бюджету: відповідь, `GET /budgets` і `spent` лишаються в старій валюті; тести міняли лише `limit_amount` у тій самій валюті | `tests/test_api.py::test_budget_upsert_replaces_currency` |

## CI/CD (Завдання 4)

**CI (GitHub Actions, `.github/workflows/ci.yml`):** запускається на кожен PR і push у `main`. Jobs (усі — required status checks):

| Job | Що перевіряє |
|---|---|
| `lint` | `ruff format --check`, `ruff check`, `mypy --strict` |
| `test` | `pytest` (unit + інтеграційні + E2E) + 100% line/branch coverage `domain/models.py` |
| `build` | збірка wheel (`python -m build`) + `docker build` (образ із `GIT_SHA`) |
| `commits` | лише для PR: кожен коміт PR відповідає Conventional Commits (`type(scope)?: subject`) |

Мутаційне тестування — поза CI (повільне; `make mutation` локально).

**Політика мерджа (Branch Protection на `main`):** заборона прямого push у `main` (лише через PR); усі 4 jobs required; require branches up-to-date before merge.

**Межі доступу:** раннер CI не має доступу до БД staging/prod (жодних секретів БД у CI; тести — на тимчасовому SQLite). Деплой — лише через API платформи (`flyctl deploy` з `FLY_API_TOKEN` у GitHub Secrets), **без SSH** з GitHub Actions на сервер.

**CD (`.github/workflows/cd.yml`):** після зеленого CI на push у `main` → `flyctl deploy` на публічний staging (Fly.io, volume для файлу SQLite, `FINTRACK_DB_PATH` на volume). Після деплою smoke-перевірка живого стейджу: `GET /health = 200` і `GET /version` повертає `sha == github.sha` (з ретраями до таймауту); невідповідність → CD червоний. Render (немає persistent disk на free tier) і Railway — відхилені альтернативи, фіксуються в ADR-0006.

**`GET /version`:** публічний (у `PUBLIC_PATHS`, без `X-Actor-Id`, як `/health`). Відповідь `200`: `{"sha": "<GIT_SHA>", "version": "<fintrack.__version__>"}`. SHA вшивається в образ на збірці (`--build-arg GIT_SHA` → env); без env (локально) — `"unknown"`.

**Міграції без простою:**
- **DDL (структура):** нумеровані файли `src/fintrack/migrations/NNNN_*.sql` (усередині пакета, щоб потрапити у wheel і образ) + таблиця `schema_migrations(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)`; застосовуються на старті контейнера в самому образі (`SqliteDatabase.open`, однаковий механізм для staging і prod), кожна — у транзакції, лише ще не застосовані, **до** прийому трафіку: `/health = 200` лише після успішних міграцій; збій міграції → fail-fast, старий інстанс продовжує обслуговувати. Міграції — expand/contract (зворотно сумісні з попередньою версією коду).
- **Окремі кроки (не на старті):** створення індексів, оновлення даних і seed — окремі CLI-команди (`python -m fintrack.ops indexes|data|seed`), запуск вручну/окремим job. Індекси — `CREATE INDEX IF NOT EXISTS` з `migrations/indexes.sql`; оновлення даних — нумеровані `migrations/data/NNNN_*.sql`, облік у `data_migrations`; seed — `migrations/seed.sql`, ідемпотентний (`INSERT … WHERE NOT EXISTS`). Застосунок коректно працює і без індексів (лише повільніше). Seed **ніколи** не запускається автоматично разом зі схемою. Існуючі індекси (`account_owner`, `transaction_category_date`) виносяться з DDL у крок `indexes`.
- **Модель розгортання:** цільова — blue-green із readiness через `/health`; для single-volume SQLite на стейджі — rolling-деплой (Fly.io health-check `/health`), трафік перемикається лише на інстанс із зеленим `/health`.

**Критерії прийняття (Завдання 4):**
- [ ] CI-workflow з 4 jobs (`lint`, `test`, `build`, `commits`) запускається на PR і push у `main`; Branch Protection вимагає всі 4 зеленими + up-to-date, прямий push у `main` заборонено.
- [ ] Аудит: у PR є коміт із повідомленням без Conventional-префікса (напр. `wip test`) → `commits` червоний, мердж заблоковано (зафіксовано в `ai/DEFENSE-task4.md`); після виправлення — зелений.
- [ ] CD на push у `main` деплоїть на публічний staging Fly.io через `flyctl` (без SSH); smoke: `/health = 200`, `/version.sha == github.sha`.
- [ ] `GET /version` публічний, повертає `sha` і `version`; локально `sha = "unknown"` (тест).
- [ ] DDL-міграції застосовуються на старті ідемпотентно (повторний старт нічого не змінює; тест), `/health` недоступний до їх завершення; індекси/дані/seed — окремі команди, seed не запускається на старті (тест).
- [ ] CI не має секретів/доступу до БД staging/prod; ADR-0006 (Fly.io, відхилені Render/Railway); `python scripts/check.py check` зелений.

## Продуктивність і DI (Завдання 5)

**Принцип:** спершу цифри з реально запущеної системи, потім висновки й зміни. Кожна цифра у звіті прив'язана до версії коду: `make load` і `make profile` спершу читають `GET /version` і пишуть `sha` + `version` у заголовок звіту (сам `/version` не розширюється).

**Типовий сценарій навантаження:** суміш читання й запису від кількох акторів — `GET /accounts`, `GET /categories`, `GET /transactions?month=…`, `GET /budgets`, `POST /transactions` (з унікальним `Idempotency-Key`), `DELETE /transactions/{id}`. Ваги мікса задаються в конфігурації навантажувального скрипта і записуються в заголовок звіту.

| Параметр | Значення |
|---|---|
| Обсяг БД | 10–20 тис. транзакцій, кілька рахунків/категорій/бюджетів на актора (генерується перед прогоном) |
| Конкурентність | 10–25 воркерів |
| Повтори | 3 прогони поспіль; у звіті — кожен прогін + розкид (min/медіана/max) |
| Метрики | p50/p95/p99 латентності (загалом і по ендпоінтах), RPS, error rate (зокрема `503` від `database is locked`), CPU-час процесу vs wall-time (очікування I/O / SQLite lock), RSS RAM |
| Де | основна базова лінія — локальний процес `uvicorn` із файлом SQLite; staging Fly.io — перевірка `/version` і короткий контрольний прогін (cold start і shared CPU дають шум, тому не базова лінія) |

**Інструменти та артефакти:**
- `make load` / `python scripts/check.py load` — власний скрипт на `httpx` + `asyncio` (без важких залежностей, Windows/Linux) → `reports/load/<timestamp>.json` + `.md`.
- `make profile` / `python scripts/check.py profile` — `cProfile` під тим самим сценарієм → `reports/profile/`; `py-spy` (flamegraph SVG) — опційно, якщо доступний у системі.
- БД: для кожного «гарячого» запиту — `EXPLAIN QUERY PLAN`, використані/відсутні індекси, кількість рядків у таблицях і прочитаних рядків → `reports/db/`.
- У git комітяться лише фінальні зведені звіти `baseline` і `after` (докази для захисту); тимчасові дампи, `.prof` і БД — у `.gitignore`.

**Гіпотези боттлнеків (перевіряються замірами, не приймаються на віру):**
1. `SqliteUnitOfWork` бере write-lock на старті кожної операції, зокрема read-only → читання серіалізуються за записами, `busy_timeout=0.5s` + ретраї → зростання p99 і `503` під конкурентністю.
2. `total_spent` читає всі транзакції категорії за місяць і сумує в Python — O(n) на кожен `POST /transactions` і статус бюджету.
3. `list_by_owner` з `(? IS NULL OR …)` може не використовувати індекси; індекси створюються окремим кроком `ops indexes` і можуть бути відсутні; `GET /transactions` без пагінації.

**Винесення модуля в бібліотеку з DI:**
- Кандидат за замовчуванням — шар сховища SQLite (unit of work, політика транзакцій/ретраїв, агрегація витрат); остаточний вибір фіксується за цифрами базової лінії (ADR).
- Бібліотека `fintrack_store` — окремий підпакет у цьому репо: `packages/fintrack-store/` зі своїм `pyproject.toml` і `py.typed`; проходить `ruff` і `mypy --strict`.
- Контракт — `Protocol`-порти з `domain/ports.py`; бібліотека не імпортує `fintrack.api`/`fintrack.domain.services`.
- DI лише через конструктор: фабрика з'єднань, `RetryPolicy`, clock, logger; без глобалів і без читання env усередині бібліотеки.
- `fintrack` залежить від бібліотеки лише через composition root (`main.py`); `api` і `domain` її не імпортують (архітектурний тест).
- Рішення (ADR-0007): у бібліотеці — загальний SQLite unit of work (з'єднання, транзакції, ретраї, міграції), SQL і репозиторії лишаються в `fintrack.storage.sqlite`; порт `UnitOfWorkFactory` приймає `read_only`, і такі unit of work ідуть як `BEGIN DEFERRED` без write-lock. Порівняння до/після — `reports/after-summary.md`.

**Аудит «цифри vs висновки»:** кожен висновок у звіті посилається на конкретну цифру (прогін, ендпоінт, метрика, SHA); порівняння `baseline` → `after` на тому самому сценарії, обсязі даних і конкурентності; гіпотези, які цифри не підтвердили, явно позначаються як спростовані.

**Критерії прийняття (Завдання 5):**
- [ ] `make load` і `make profile` (та відповідні цілі `scripts/check.py`) працюють локально; звіти містять `sha`/`version` з `GET /version`.
- [ ] Базова лінія: 3 прогони з p50/p95/p99, RPS, error rate, CPU vs очікування, RSS і розкидом; профіль `cProfile`; `EXPLAIN QUERY PLAN` + індекси + кількість рядків для гарячих запитів.
- [ ] Обраний модуль винесено в `packages/fintrack-store/` (`py.typed`, `Protocol`-контракт, DI через конструктор, без глобалів); `fintrack` під'єднує його лише в `main.py`; усі наявні тести зелені на винесеній реалізації.
- [ ] Звіт `after` на тому самому сценарії; аудит «цифри vs висновки» з посиланням на цифри; ADR на вибір модуля та інструментів. (ADR-0007 — модуль і DI, ADR-0008 — інструменти й методика A/B; `reports/after-summary.md`.)
- [ ] Відсутність фронтенду зафіксована (Out of Scope) і згадана у звіті; `python scripts/check.py check` і CI зелені.

## Out of Scope

Справжня автентифікація (`X-Actor-Id` довіряється як є); доходи; PATCH/DELETE для рахунків, категорій і бюджетів; `Idempotency-Key` для інших ендпоінтів; TTL/очищення ключів ідемпотентності; конвертація валют; пагінація; PostgreSQL і пул з'єднань; фронтенд і його метрики (Lighthouse / PageSpeed / web-vitals — у проєкті немає UI, `/docs` — сторонній Swagger); JS/TS-контракт для бібліотеки (увесь стек — Python); Docker для тестового оточення (тести — без Docker); prod-деплой (лише staging); мутаційне тестування модулів поза `domain/models.py` і `domain/services.py`.
