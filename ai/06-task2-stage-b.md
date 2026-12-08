Збережи цей промпт в `ai/06-task2-stage-b.md`.

Реалізуй Етап Б за `spec.md` (заміна in-memory на SQLite без змін у `api/` та `domain/`):
1. `src/fintrack/storage/sqlite.py`:
   - Старт: WAL, `PRAGMA foreign_keys = ON`, перевірка `SELECT 1` (fail-fast при збої), шлях з `FINTRACK_DB_PATH`.
   - Порти + `UnitOfWork` (`BEGIN IMMEDIATE`, commit/rollback), атомарна транзакція + `idempotency_key`.
   - Ретраї `OperationalError` (locked/busy): 3 спроби (50/100/200ms) з логуванням `bp_id`, далі `StorageUnavailableError` (503 + `Retry-After`). `IntegrityError` -> `ConflictError`/`ValidationError`.
   - Логуй операції БД через стандартний логер (автоматично з `bp_id`).
2. `main.py`: підключи SQLite замість `InMemoryStore`.
3. Тести (`tmp_path`): усі сценарії API проти SQLite + тести на fail-fast, rollback, ретраї/503 і `bp_id` у логах БД.
4. Короткі ADR за `standards/adr-madr.md`:
   - `adr/0003-database-sqlite-raw-sql.md`
   - `adr/0004-dependency-management-contextvars.md`

Запусти `python scripts/check.py check`, зроби коміти з `Co-Authored-By: Claude <noreply@anthropic.com>`. Відповідай максимально стисло.
