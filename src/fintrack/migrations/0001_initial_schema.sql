-- 0001: initial schema (tables only; indexes are a separate step: `python -m fintrack.ops indexes`).
-- IF NOT EXISTS: databases created before numbered migrations (the old SCHEMA script) already
-- have these tables; for them this migration is a no-op that only records version 0001.
CREATE TABLE IF NOT EXISTS account (
    id       INTEGER PRIMARY KEY,
    owner_id TEXT NOT NULL,
    name     TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (length(currency) = 3)
);
CREATE TABLE IF NOT EXISTS category (
    id       INTEGER PRIMARY KEY,
    owner_id TEXT NOT NULL,
    name     TEXT NOT NULL,
    UNIQUE (owner_id, name)
);
CREATE TABLE IF NOT EXISTS "transaction" (
    id          INTEGER PRIMARY KEY,
    account_id  INTEGER NOT NULL REFERENCES account (id),
    category_id INTEGER NOT NULL REFERENCES category (id),
    amount      TEXT    NOT NULL,  -- Decimal stored as text to avoid float rounding
    date        TEXT    NOT NULL,  -- ISO 8601 date
    note        TEXT    NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS budget (
    id           INTEGER PRIMARY KEY,
    category_id  INTEGER NOT NULL REFERENCES category (id),
    month        TEXT    NOT NULL,  -- YYYY-MM
    limit_amount TEXT    NOT NULL,
    currency     TEXT    NOT NULL CHECK (length(currency) = 3),
    UNIQUE (category_id, month)
);
CREATE TABLE IF NOT EXISTS idempotency_key (
    actor_id      TEXT NOT NULL,
    key           TEXT NOT NULL,
    request_hash  TEXT NOT NULL,
    response_body TEXT NOT NULL,  -- JSON snapshot of the TransactionResult
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (actor_id, key)
);
