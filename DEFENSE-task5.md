# DEFENSE — Завдання 5: Боттлнеки, винесення fintrack-store (DI) та аудит

## 1. Що я зробив
Зняв базову лінію навантаження й профілювання для FinTrack, виніс найвразливіший модуль роботи зі SQLite (`unit of work`) в окрему типізовану бібліотеку `fintrack-store` із DI та ADR (`ADR-0007`, `ADR-0008`), провів аудит «цифри vs висновки» і зафіксував звіт «після». Фронтенд (Lighthouse/PageSpeed/web-vitals) та JS/TS-контракт у `spec.md` лишаються в Out of Scope.

## 2. Топ-3 розбіжності / ризики
- `reports/after-summary.md:39` — перевірено таблицю всіх 6 пар A/B, частки CPU та статус `503` (`e186256`).
- `tests/test_architecture.py:47` — підсилено перевірки меж `fintrack-store` проти аліасів і підмодулів (`ac51eac`).
- `spec.md:193` — додано `ADR-0008` та прибрано неперевірені твердження (`5369831`).

## 3. Ключові рішення
- Винесення `unit of work` у `packages/fintrack-store/` (`py.typed`, `mypy --strict`) із DI у composition root (`main.py`), описано в `adr/0007-fintrack-store-boundary-and-di.md`.
- Фіксація інструментів замірів і правил A/B-порівняння в `adr/0008-performance-measurement-tooling.md`.

## 4. Перевірка та версії
- `python scripts/check.py check`: 303 passed, покриття 97% (`domain/models.py` — 100%).
- Заміри «після»: `/version` `5a72a05` (staging до пушу — `fd43ced`).
- Поточний `HEAD` (з AI-заметками): `74d2f8c`.
- Останній коміт із кодом і тестами: `5369831`.

