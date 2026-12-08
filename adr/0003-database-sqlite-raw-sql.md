# 0003. SQLite через `sqlite3` і сирий SQL з Unit of Work у `storage`

- **Status:** accepted
- **Date:** 2026-12-08

## Context and Problem Statement
Етап Б ітерації 2 замінює in-memory сховище реальною БД без змін у `api/` і `domain/`. Потрібні транзакції (транзакція + `idempotency_key` атомарно), fail-fast на старті, ретраї при блокуваннях і перетворення збоїв БД на `503`. Яку СУБД і який спосіб доступу обрати?

## Decision Drivers
- Нуль інфраструктури: запуск і тести без Docker/сервера БД.
- Увесь SQL і межі транзакцій — лише в `storage` (ADR-0002); домен бачить тільки порти `UnitOfWork`/репозиторії.
- Гроші — `Decimal` без втрат.
- Прозорість: видно кожен запит, його результат і `bp_id` у логах.

## Considered Options
1. **SQLite + стандартний `sqlite3`, сирий SQL**, одне з'єднання на unit of work.
2. **SQLite/PostgreSQL + SQLAlchemy ORM.**
3. **PostgreSQL + `psycopg` і пул з'єднань.**

## Decision Outcome
Обрано **варіант 1**. `SqliteDatabase.open()` на старті вмикає WAL, створює схему і робить `SELECT 1`; збій → `StorageStartupError`, процес не стартує. `SqliteUnitOfWork` відкриває з'єднання (`foreign_keys = ON`), `BEGIN IMMEDIATE` → `COMMIT`/`ROLLBACK`. `database is locked/busy` ретраїться 3 рази (50/100/200 мс) на рівні оператора (на практиці — `BEGIN IMMEDIATE`, де береться блокування запису), далі `StorageUnavailableError` → `503` + `Retry-After`. `IntegrityError`: `UNIQUE` → `ConflictError` (`409`), інше → `ValidationError` (`422`). Суми — `TEXT`, підсумовуються в Python як `Decimal`.

### Consequences
- Good: тести проганяють усі API-сценарії проти справжньої БД у `tmp_path` за секунди; блокування відтворюються реальним другим з'єднанням.
- Good: SQL видно і логуються всі запити з результатом і `bp_id`.
- Bad: один записувач на всю БД; `BEGIN IMMEDIATE` серіалізує навіть читання через UoW — під навантаженням це вузьке місце.
- Bad: ретраїться оператор, а не вся бізнес-операція (повтор блоку домену з `storage` порушив би межі шарів). Для SQLite з `BEGIN IMMEDIATE` цього достатньо, для PostgreSQL (serialization failures посеред транзакції) — ні.
- Bad: міграцій немає (`CREATE TABLE IF NOT EXISTS`); `fintrack.db` з ітерації 1 треба видалити вручну.

## Pros and Cons of the Options
### 1. SQLite + `sqlite3`, сирий SQL
- Good: без залежностей; повний контроль над транзакціями й `RETURNING`/`ON CONFLICT`.
- Bad: ручний мапінг рядків; немає пулу та міграцій.

### 2. SQLAlchemy ORM
- Good: міграції (Alembic), переносимість між СУБД.
- Bad: важка залежність; ORM-сесія розмиває межу «SQL лише в storage» і ховає запити з логів.

### 3. PostgreSQL + пул
- Good: справжня конкурентність, пул, продакшн-готовність.
- Bad: потребує сервера/Docker для запуску й тестів; надмірно для навчального обсягу ітерації.
