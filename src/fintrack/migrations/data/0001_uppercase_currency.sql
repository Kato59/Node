-- Data 0001: normalize currency codes to upper case. The domain only accepts ^[A-Z]{3}$, so a
-- row written past it (manual import, old script) would make reads fail; this repairs it.
UPDATE account SET currency = upper(currency) WHERE currency <> upper(currency);
UPDATE budget SET currency = upper(currency) WHERE currency <> upper(currency);
