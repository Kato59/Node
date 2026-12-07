# DEFENSE — Завдання 1: Ініціалізація проєкту FinTrack та інженерні стандарти

**1. Що я просив у AI:**
Спроєктувати та закласти каркас Python-застосунку FinTrack (облік особистих витрат і бюджетів на FastAPI + SQLite), інженерні стандарти (`standards/`), архітектурні рішення (`adr/`), pre-commit хук і специфікацію `spec.md`, після чого провести аудит коду проти специфікації. Промпти: `ai/01-spec.md`, `ai/02-impl.md`, `ai/03-audit.md` (звіт перевірки хука: `ai/02-hook-report.md`).

**2. Топ-3 розбіжності, які я знайшов і виправив** (`spec.md` ↔ вихід AI):

| # | Що було не так (проти якого пункту `spec.md`) | Мій слід (промпт / фідбек / дод. spec) | Виправлення (коміт) |
|---|---|---|---|
| 1 | `/health` у `src/fintrack/api/health.py:21` повертає `503 {"status":"unavailable"}` при недоступній БД, але сценарій 3 (`spec.md:58`) і DoD (`spec.md:63`) описували лише `200`. | `ai/03-audit.md`; уточнено `spec.md:58,63` (зафіксовано обидві відповіді, перевірено тестом `tests/test_smoke.py:36`). | `f71aec2` |
| 2 | Критерій DoD у `spec.md:65` вимагав `pre-commit run --all-files`, хоча фреймворк `pre-commit` не використовується — реальний хук у `.githooks/pre-commit`. | `ai/03-audit.md`, `ai/02-hook-report.md`; переписано критерій у `spec.md:65` під `core.hooksPath` та `python scripts/check.py check`. | `af1b575` |
| 3 | `src/fintrack/storage/sqlite.py:69-74` підсумовував транзакції категорії без фільтрації за валютою, а порт `src/fintrack/domain/ports.py:16` не приймав валюту (стан до виправлення, `c7f469b^`) — бюджет у UAH враховував витрати в USD (суперечило `spec.md:52` і Out of Scope `spec.md:71`). | `ai/03-audit.md`; дописано правило валюти в `spec.md:52`, додано `currency` у порт (тепер `src/fintrack/domain/ports.py:21`), `JOIN account` у SQL та 2 регресійні тести. | `c7f469b` |

**3. Ключове рішення:**
Шарова структура `api -> domain <- storage` із портами в `domain/` (`adr/0002-modular-structure.md`): `domain` не залежить від FastAPI, Pydantic чи SQLite, `api` не імпортує `storage`, зв'язування відбувається лише в `main.py`, а межі шарів автоматично контролює `tests/test_architecture.py`. Альтернативи (шари без інверсії залежностей, плоска структура з доступом до БД у роутерах, вертикальні модулі за фічами) відхилено: домен залежав би від SQLite, а межі шарів неможливо було б автоматично перевіряти. Додатково зафіксовано вибір `ruff` + `mypy --strict` (`adr/0001-tooling-ruff-mypy.md`).

**4. Перевірка:**
- Команда відтворення: `python scripts/check.py check` (`Makefile` з ціллю `check` делегує до `scripts/check.py`; на машині без `make` не запускався).
- Результат: `ruff format --check` (31 files OK), `ruff check` (All checks passed!), `mypy --strict` (0 issues in 19 files), `import fintrack` (`0.1.0` OK), `pytest` (`22 passed in 0.39s`).
- Перевірка блокування брудного коміту git-хуком: зафіксовано в `ai/02-hook-report.md` (`5dbde3f`).
- Версія коду: коміт `c7f469b` (гілка `feat/task1-init`), версія пакета `0.1.0`.
