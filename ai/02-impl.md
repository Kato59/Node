Спочатку збережи текст цього промпту дослівно у файл `ai/02-impl.md`.

Тепер реалізуй інфраструктуру, стандарти та каркас проєкту суворо за закоміченим `spec.md`.

Вимоги до реалізації:
1. `README.md`: короткий опис ідеї FinTrack, стеку, структури та команд запуску/перевірки.
2. Пакети та якість коду: `pyproject.toml` (використовуй `pip` + `.venv` або `uv`, якщо встановлено в системі), налаштуй `ruff` (форматтер + лінтер), `mypy` (strict), `pytest`, `fastapi`, `pydantic`, `uvicorn`, `httpx` (для тестів FastAPI).
3. `standards/`: створи власні лаконічні інженерні стандарти:
   - `standards/spec-format.md`
   - `standards/adr-madr.md`
   - `standards/dod.md`
   - `standards/checks.md` (перелік обов'язкових перевірок і правил Conventional Commits)
4. Каркас застосунку (`src/fintrack/`): створи модулі точно за `spec.md` (`api/`, `domain/`, `storage/`) з мінімальним робочим кодом (`GET /health`, базові моделі/протоколи), щоб проходив smoke-тест `pytest`.
5. Git-hooks: налаштуй реальний pre-commit хук (через `.githooks/pre-commit` + налаштування `git config core.hooksPath .githooks`, щоб працювало на Windows без зайвих проблем), який запускає: `ruff format --check`, `ruff check`, `mypy`, `pytest` (smoke-тест) і перевірку імпорту пакета. Перевір на практиці, що хук реально блокує брудний коміт (і збережи короткий звіт перевірки або покажи вивід у відповіді).
6. Скрипт/команда відтворення: додай `Makefile` (або кросплатформний `scripts/check.py` + `Makefile` з цілями `setup`, `lint`, `test`, `check`), щоб усі перевірки запускалися однією командою на Windows.
7. `adr/`: створи 2 чесних ADR за форматом MADR (Status, Context, Decision, Considered Options з плюсами/мінусами кожного, Decision Drivers, Consequences):
   - `adr/0001-tooling-ruff-mypy.md` (вибір Ruff + Mypy замість Flake8/Black/Pylint)
   - `adr/0002-modular-structure.md` (вибір шарової структури `api -> domain <- storage` з `spec.md`)

Правила Git:
- Додай `.gitignore` (`.venv/`, `__pycache__/`, `.mypy_cache/`, `.ruff_cache/`, `.pytest_cache/`, `*.egg-info/`).
- Роби логічні атомарні коміти (conventional commits: `chore:`, `docs:`, `feat:`), НЕ одним великим дампом.
- У кожен коміт додавай трейлер: `Co-Authored-By: Claude <noreply@anthropic.com>`.
