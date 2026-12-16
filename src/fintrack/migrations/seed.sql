-- Demo data for actor `demo`: `python -m fintrack.ops seed`, never automatically.
-- Idempotent: every INSERT is guarded by WHERE NOT EXISTS, so re-running adds nothing.
INSERT INTO account (owner_id, name, currency)
SELECT 'demo', 'Demo card', 'UAH'
WHERE NOT EXISTS (SELECT 1 FROM account WHERE owner_id = 'demo' AND name = 'Demo card');

INSERT INTO category (owner_id, name)
SELECT 'demo', 'Groceries'
WHERE NOT EXISTS (SELECT 1 FROM category WHERE owner_id = 'demo' AND name = 'Groceries');

INSERT INTO budget (category_id, month, limit_amount, currency)
SELECT c.id, '2026-12', '5000.00', 'UAH'
FROM category AS c
WHERE c.owner_id = 'demo' AND c.name = 'Groceries'
  AND NOT EXISTS (SELECT 1 FROM budget AS b WHERE b.category_id = c.id AND b.month = '2026-12');

INSERT INTO "transaction" (account_id, category_id, amount, date, note)
SELECT a.id, c.id, '420.50', '2026-12-01', 'seed: weekly groceries'
FROM account AS a, category AS c
WHERE a.owner_id = 'demo' AND a.name = 'Demo card'
  AND c.owner_id = 'demo' AND c.name = 'Groceries'
  AND NOT EXISTS (
      SELECT 1 FROM "transaction" AS t
      WHERE t.account_id = a.id AND t.note = 'seed: weekly groceries'
  );
