# FinTrack — Specification (Iteration 1: Project Init)

**Мета:** сервіс обліку особистих витрат і контролю місячних бюджетів за категоріями.
**Стек:** Python 3.12+, FastAPI, Pydantic v2, SQLite. **Ітерація 1:** лише каркас проєкту та інженерні стандарти.

## Компоненти та правила залежностей

```mermaid
flowchart LR
    API["api<br/>FastAPI routers, DTO"] --> DOMAIN["domain<br/>entities, services, ports (Protocol)"]
    DOMAIN --> PORTS(["repository ports"])
    STORAGE["storage<br/>SQLite repositories"] -. implements .-> PORTS
```

- Потік викликів суворо однонаправлений: `api → domain → storage`.
- `domain` не імпортує FastAPI чи SQLite; зі `storage` працює лише через протоколи, оголошені в `domain`.
- `storage` не імпортує `api`; `api` не звертається до `storage` напряму (реалізації інʼєктуються через `Depends`).

## Модель даних

```mermaid
erDiagram
    ACCOUNT  ||--o{ TRANSACTION : has
    CATEGORY ||--o{ TRANSACTION : classifies
    CATEGORY ||--o{ BUDGET : limits
    ACCOUNT {
        int id PK
        string name
        string currency "ISO 4217"
    }
    CATEGORY {
        int id PK
        string name UK
    }
    TRANSACTION {
        int id PK
        int account_id FK
        int category_id FK
        decimal amount
        date date
        string note
    }
    BUDGET {
        int id PK
        int category_id FK
        string month "YYYY-MM"
        decimal limit_amount
        string currency "ISO 4217"
    }
```

Усі зв'язки 1:N; суми — `Decimal`, валюта — ISO-код; `BUDGET` унікальний за `(category_id, month)`. Валюта транзакції = валюта її `ACCOUNT`; у `spent` бюджету входять лише транзакції в `BUDGET.currency` (без конвертації).

## Ключові сценарії

1. **Додавання транзакції** → фактичні витрати бюджету `(category, YYYY-MM дати)` перераховуються; якщо `spent > limit_amount`, відповідь містить сигнал `over_budget: true`. Транзакція **не блокується**.
2. **Видалення транзакції** → витрати відповідного бюджету перераховуються; сигнал перевищення знімається, якщо `spent ≤ limit_amount`.
3. **Health-check (ця ітерація)** → `GET /health` пінгує SQLite (`SELECT 1`): доступна → `200 {"status": "ok"}`, недоступна → `503 {"status": "unavailable"}`.

## Критерії прийняття (DoD ітерації 1)

- [ ] `pyproject.toml`; пакет `src/fintrack/{api,domain,storage}`; середовище `pip` + `.venv` (або `uv`).
- [ ] `GET /health` відповідає `200` (і `503`, якщо БД недоступна); застосунок стартує через `uvicorn`.
- [ ] `ruff` (lint + format) і `mypy --strict` проходять без помилок.
- [ ] git-хук `.githooks/pre-commit` увімкнено (`core.hooksPath`) і блокує брудний коміт; `python scripts/check.py check` зелений.
- [ ] smoke-тест `pytest` зелений (поріг покриття не вимагається).
- [ ] Conventional Commits описані в `standards/`.

## Out of Scope

Авторизація; фронтенд; інтеграція з банками; повний CRUD Account/Category/Transaction/Budget (наступні ітерації); конвертація валют; CI (GitHub Actions); поріг покриття 80%; `CONTRIBUTING.md`.
