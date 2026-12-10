# FinTrack

Сервіс обліку особистих витрат і контролю місячних бюджетів за категоріями. Транзакція ніколи не блокується бюджетом: при перевищенні ліміту сервіс лише сигналізує `over_budget`.

**Поточна ітерація (2), Етап А:** повний HTTP API (рахунки, категорії, транзакції з `Idempotency-Key`, місячні бюджети) на in-memory сховищі; Етап Б замінить його на SQLite. Обсяг і Out of Scope — у [`spec.md`](spec.md).

## Стек
Python 3.12+ · FastAPI · Pydantic v2 · SQLite · Uvicorn
Якість: Ruff (format + lint) · Mypy (strict) · Pytest + httpx

## Структура
```
src/fintrack/
├── api/        # FastAPI-роутери, Pydantic DTO, залежності (не імпортує storage)
├── domain/     # сутності, бізнес-правила, порти-Protocol (без FastAPI/Pydantic/SQLite)
├── storage/    # реалізації портів: memory.py (Етап А), sqlite.py (Етап Б)
├── context.py  # bp_id / actor_id у contextvars
├── logs.py     # JSON-логер із фільтром контексту
└── main.py     # composition root: звʼязує storage з api; ASGI-застосунок `app`
tests/          # unit (models), інтеграційні (API + SQLite), E2E (uvicorn), архітектурні межі
scripts/check.py  # кросплатформний раннер: setup | lint | test | check | mutation
.githooks/      # pre-commit хук
standards/      # інженерні стандарти (spec, ADR, DoD, перевірки/коміти)
adr/            # архітектурні рішення (MADR)
ai/             # промпти, з якими створювався проєкт
```
Правило залежностей: `api → domain ← storage` ([ADR-0002](adr/0002-modular-structure.md)).

## Швидкий старт
Потрібен Python 3.12+ та Git. Працює в PowerShell, cmd і Git Bash.

```bash
python scripts/check.py setup   # .venv + pip install -e .[dev] + git config core.hooksPath .githooks
python scripts/check.py check   # усі перевірки однією командою
```
Якщо встановлено `make`: `make setup`, `make lint`, `make test`, `make check`, `make mutation`.

## Запуск
```powershell
.venv\Scripts\python -m uvicorn fintrack.main:app --reload    # Windows
.venv/bin/python -m uvicorn fintrack.main:app --reload        # Linux / macOS
```
`GET http://127.0.0.1:8000/health` → `200 {"status": "ok"}`. Документація API: `/docs`.
Етап А зберігає дані в пам'яті процесу (зникають після перезапуску).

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
| `python scripts/check.py mutation` | мутаційне тестування `cosmic-ray` для `domain/models.py` і `domain/services.py`; падає, якщо mutation score < 90% (не входить у `check`) |

**E2E-тести** (`tests/test_e2e.py`, маркер `e2e`) піднімають окремий процес `uvicorn fintrack.main:app` на вільному порту з тимчасовим SQLite, чекають `GET /health = 200` і проганяють ключові сценарії через `httpx`; без Docker, працюють на Windows і Linux. Лише E2E: `.venv/Scripts/python -m pytest -m e2e`.

**Покриття:** `test` друкує звіт `--cov=fintrack --cov-branch` (рядки, яких бракує). Жорсткий поріг — лише 100% для `domain/models.py`; загальне покриття — ratchet: не нижче за попередній прогін (spec.md, «Тестування»).

**Мутації:** `make mutation` / `python scripts/check.py mutation` (кілька хвилин; тимчасово змінює файли під мутантом — не редагуйте код під час прогону). Результати й класифікація вижилих мутантів — [`docs/mutation-report.md`](docs/mutation-report.md).

Деталі та правила Conventional Commits — у [`standards/checks.md`](standards/checks.md).

## Відомі обмеження
- Starlette рекомендує `httpx2` замість `httpx` для `TestClient`. За вимогою ітерації лишаємо `httpx`; попередження придушене точковим фільтром у `pyproject.toml` (решта попереджень у тестах — помилки).
