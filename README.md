# FinTrack

Сервіс обліку особистих витрат і контролю місячних бюджетів за категоріями. Транзакція ніколи не блокується бюджетом: при перевищенні ліміту сервіс лише сигналізує `over_budget`.

**Поточна ітерація (4):** HTTP API (рахунки, категорії, транзакції з `Idempotency-Key`, місячні бюджети) на SQLite з нумерованими DDL-міграціями; CI, що блокує мердж, і CD на публічний staging (Fly.io). Обсяг і Out of Scope — у [`spec.md`](spec.md).

## Стек
Python 3.12+ · FastAPI · Pydantic v2 · SQLite · Uvicorn
Якість: Ruff (format + lint) · Mypy (strict) · Pytest + httpx

## Структура
```
src/fintrack/
├── api/        # FastAPI-роутери, Pydantic DTO, залежності (не імпортує storage)
├── domain/     # сутності, бізнес-правила, порти-Protocol (без FastAPI/Pydantic/SQLite)
├── storage/    # реалізації портів: memory.py, sqlite.py (SQL і репозиторії поверх fintrack_store), maintenance.py
├── migrations/ # NNNN_*.sql — DDL на старті; indexes.sql, data/NNNN_*.sql, seed.sql — окремі кроки
├── ops.py      # CLI `python -m fintrack.ops {indexes|data|seed}`
├── context.py  # bp_id / actor_id у contextvars
├── logs.py     # JSON-логер із фільтром контексту
└── main.py     # composition root: збирає fintrack_store.Store і storage, звʼязує з api; ASGI-застосунок `app`
packages/fintrack-store/  # бібліотека SQLite unit of work: транзакції, ретраї, з'єднання, міграції (py.typed, DI через конструктор)
tests/          # unit (models), інтеграційні (API + SQLite), E2E (uvicorn), архітектурні межі
scripts/check.py  # кросплатформний раннер: setup | lint | test | check | mutation | build | docker-build
scripts/commit_lint.py, scripts/smoke_stage.py  # те, що запускають CI (`commits`) і CD (smoke)
.github/workflows/  # ci.yml (lint, test, build, commits), cd.yml (деплой на Fly.io staging)
Dockerfile, fly.toml  # образ і конфіг staging (ADR-0006)
.githooks/      # pre-commit хук
standards/      # інженерні стандарти (spec, ADR, DoD, перевірки/коміти)
adr/            # архітектурні рішення (MADR)
ai/             # промпти, з якими створювався проєкт
```
Правило залежностей: `api → domain ← storage → fintrack_store` ([ADR-0002](adr/0002-modular-structure.md)); `fintrack_store` не імпортує `fintrack`, а `fintrack` — лише її публічний `__all__`, і лише `main.py` створює `Store`/`SqliteConnector`/`RetryPolicy` ([ADR-0007](adr/0007-fintrack-store-boundary-and-di.md); перевіряє `tests/test_architecture.py`).

## Швидкий старт
Потрібен Python 3.12+ та Git. Працює в PowerShell, cmd і Git Bash.

```bash
python scripts/check.py setup   # .venv + pip install -e packages/fintrack-store -e .[dev] + git config core.hooksPath .githooks
python scripts/check.py check   # усі перевірки однією командою
```
Якщо встановлено `make`: `make setup`, `make lint`, `make test`, `make check`, `make mutation`, `make build`, `make docker-build`.

## Запуск
```powershell
.venv\Scripts\python -m uvicorn fintrack.main:app --reload    # Windows
.venv/bin/python -m uvicorn fintrack.main:app --reload        # Linux / macOS
```
`GET http://127.0.0.1:8000/health` → `200 {"status": "ok"}`; `GET /version` → `{"sha": "<GIT_SHA або unknown>", "version": "0.1.0"}` (обидва без `X-Actor-Id`). Документація API: `/docs`.
Дані — у SQLite-файлі `FINTRACK_DB_PATH` (за замовчуванням `fintrack.db`); на старті застосовуються лише DDL-міграції.

**Окремі кроки БД** (ніколи не запускаються на старті; ідемпотентні; `--db` або `$FINTRACK_DB_PATH`):
```bash
python -m fintrack.ops indexes   # CREATE INDEX IF NOT EXISTS (застосунок працює й без них, лише повільніше)
python -m fintrack.ops data      # нумеровані міграції даних (облік у data_migrations)
python -m fintrack.ops seed      # демо-дані для X-Actor-Id: demo
```

Бізнес-ендпоінти вимагають заголовок `X-Actor-Id` (інакше `401`); `POST /transactions` — ще й `Idempotency-Key`.
`X-Business-Process-Id` (або згенерований UUID4) повертається у відповіді й присутній у кожному JSON-рядку логу.

```bash
curl -X POST localhost:8000/accounts -H "X-Actor-Id: alice" -H "Content-Type: application/json"      -d '{"name": "Main", "currency": "UAH"}'
```

## Перевірки
| Команда | Що робить |
|---------|-----------|
| `python scripts/check.py lint` | `ruff format --check`, `ruff check`, `mypy --strict` |
| `python scripts/check.py test` | імпорт пакета, `pytest` (unit + інтеграційні + E2E) зі звітом покриття, 100% line + branch для `domain/models.py` |
| `python scripts/check.py check` | усе разом; те саме запускає pre-commit хук |
| `python scripts/check.py build` | wheels `fintrack` і `fintrack-store` у `dist/` + перевірка, що в них є міграції та `py.typed` |
| `python scripts/check.py docker-build` | `docker build --build-arg GIT_SHA=<HEAD>` → `fintrack:local` (потрібен Docker; не входить у `check`) |
| `python scripts/check.py mutation` | мутаційне тестування `cosmic-ray` для `domain/models.py` і `domain/services.py`; падає, якщо mutation score < 90% (не входить у `check`) |

**E2E-тести** (`tests/test_e2e.py`, маркер `e2e`) піднімають окремий процес `uvicorn fintrack.main:app` на вільному порту з тимчасовим SQLite, чекають `GET /health = 200` і проганяють ключові сценарії через `httpx`; без Docker, працюють на Windows і Linux. Лише E2E: `.venv/Scripts/python -m pytest -m e2e`.

**Покриття:** `test` друкує звіт `--cov=fintrack --cov-branch` (рядки, яких бракує). Жорсткий поріг — лише 100% для `domain/models.py`; загальне покриття — ratchet: не нижче за попередній прогін (spec.md, «Тестування»).

**Мутації:** `make mutation` / `python scripts/check.py mutation` (кілька хвилин; тимчасово змінює файли під мутантом — не редагуйте код під час прогону). Результати й класифікація вижилих мутантів — [`docs/mutation-report.md`](docs/mutation-report.md).

Деталі та правила Conventional Commits — у [`standards/checks.md`](standards/checks.md).

## CI/CD (Завдання 4)
- **CI** (`.github/workflows/ci.yml`, на PR і push у `main`): `lint` (ruff format/check, `mypy --strict`), `test` (`check.py test`), `build` (wheel + Docker-образ, запуск контейнера і smoke `/health` + `/version`), `commits` (Conventional Commits кожного коміту PR). Секретів і доступу до БД staging/prod немає.
- **Branch Protection** (Settings → Branches → `main`, вмикає власник репозиторію): Require a pull request before merging; Require status checks: `lint`, `test`, `build`, `commits`; Require branches to be up to date before merging.
- **CD** (`.github/workflows/cd.yml`): після зеленого CI на push у `main` — `flyctl deploy --remote-only --build-arg GIT_SHA=<sha>` (без SSH), далі `scripts/smoke_stage.py` перевіряє живий стейдж: `/health = 200`, `/version.sha` = задеплоєний SHA. Без секрету `FLY_API_TOKEN` деплой пропускається з попередженням.
- **Одноразове налаштування staging** (локально, власник): `fly apps create fintrack-staging`, `fly volumes create fintrack_data --region fra --size 1 -a fintrack-staging`, `fly tokens create deploy -x 999999h -a fintrack-staging` → GitHub secret `FLY_API_TOKEN`; за іншої назви застосунку змінити `app` у `fly.toml` і задати repository variable `STAGE_URL`.
- Вибір платформи і компроміси (rolling замість blue-green для SQLite на одному volume) — [ADR-0006](adr/0006-cicd-and-staging-hosting.md).

## Продуктивність (Завдання 5)
```bash
python scripts/check.py load --label after-w25 --workers 25   # або: make load ARGS="..."; 3 прогони × 30 с → reports/load/
python scripts/check.py profile --label after --workers 25    # cProfile → reports/profile/, EXPLAIN QUERY PLAN → reports/db/
```
Висновки базової лінії — [`reports/baseline-summary.md`](reports/baseline-summary.md), порівняння до/після — [`reports/after-summary.md`](reports/after-summary.md). Заміри чутливі до стану машини (інші процеси, план живлення): для порівняння версій чергуйте прогони A/B. Вибір інструментів — [ADR-0008](adr/0008-performance-measurement-tooling.md).

## Відомі обмеження
- Starlette рекомендує `httpx2` замість `httpx` для `TestClient`. За вимогою ітерації лишаємо `httpx`; попередження придушене точковим фільтром у `pyproject.toml` (решта попереджень у тестах — помилки).
