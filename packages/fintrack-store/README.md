# fintrack-store

SQLite unit of work extracted from FinTrack (Task 5, ADR-0007): one connection per
transaction, `BEGIN IMMEDIATE` … `COMMIT`/`ROLLBACK`, retries of transient
`database is locked/busy` errors, numbered SQL migrations. Standard library only, typed
(`py.typed`, `mypy --strict`).

Every dependency comes through a constructor — no module-level state:

```python
store = Store(
    SqliteConnector("app.db", busy_timeout=0.5),  # connection factory (the resource)
    retry=RetryPolicy(delays=(0.05, 0.1, 0.2)),  # backoff + injectable sleep
    clock=time.perf_counter,  # durations in "db op" logs
    logger=logging.getLogger("app.storage"),  # where retries/rollbacks are logged
)
with store.transaction() as tx:
    rows = tx.run("accounts.list", "SELECT * FROM account WHERE owner_id = ?", ("alice",))
```

Errors are the library's own (`StoreUnavailableError`, `IntegrityViolationError`,
`StoreStartupError`); the application maps them to its domain errors. Only names exported
by `fintrack_store` are public; `fintrack_store._*` modules are implementation details.
