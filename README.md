# FinTrack

Сервіс обліку особистих витрат і контролю місячних бюджетів за категоріями. Транзакція ніколи не блокується бюджетом: при перевищенні ліміту сервіс лише сигналізує `over_budget`.

**Поточна ітерація (1):** каркас проєкту, інженерні стандарти, pre-commit хук. Повний CRUD, авторизація, фронтенд і банківські інтеграції не входять в обсяг (див. [`spec.md`](spec.md)).

## Стек
Python 3.12+ · FastAPI · Pydantic v2 · SQLite · Uvicorn
Якість: Ruff (format + lint) · Mypy (strict) · Pytest + httpx

## Структура
```
src/fintrack/
├── api/        # FastAPI-роутери, Pydantic DTO, залежності (не імпортує storage)
├── domain/     # сутності, бізнес-правила, порти-Protocol (без FastAPI/Pydantic/SQLite)
├── storage/    # SQLite: схема і реалізації портів домену
└── main.py     # composition root: звʼязує storage з api; ASGI-застосунок `app`
tests/          # smoke, доменні правила, storage, архітектурні межі шарів
scripts/check.py  # кросплатформний раннер: setup | lint | test | check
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
Якщо встановлено `make`: `make setup`, `make lint`, `make test`, `make check`.

## Запуск
```powershell
.venv\Scripts\python -m uvicorn fintrack.main:app --reload    # Windows
.venv/bin/python -m uvicorn fintrack.main:app --reload        # Linux / macOS
```
`GET http://127.0.0.1:8000/health` → `200 {"status": "ok"}` (або `503 {"status": "unavailable"}`, якщо БД недоступна).
Шлях до БД — змінна `FINTRACK_DB_PATH` (за замовчуванням `fintrack.db`). Документація API: `/docs`.

## Перевірки
| Команда | Що робить |
|---------|-----------|
| `python scripts/check.py lint` | `ruff format --check`, `ruff check`, `mypy --strict` |
| `python scripts/check.py test` | імпорт пакета, `pytest` |
| `python scripts/check.py check` | усе разом; те саме запускає pre-commit хук |

Деталі та правила Conventional Commits — у [`standards/checks.md`](standards/checks.md).

## Відомі обмеження
- Starlette рекомендує `httpx2` замість `httpx` для `TestClient`. За вимогою ітерації лишаємо `httpx`; попередження придушене точковим фільтром у `pyproject.toml` (решта попереджень у тестах — помилки).
