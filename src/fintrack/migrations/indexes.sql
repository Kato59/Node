-- Indexes: `python -m fintrack.ops indexes`, never at container startup (building an index on a
-- big table would delay readiness). Idempotent; the app is correct without them, only slower.
CREATE INDEX IF NOT EXISTS account_owner ON account (owner_id);
CREATE INDEX IF NOT EXISTS transaction_category_date ON "transaction" (category_id, date);
