Збережи цей промпт дослівно у `ai/09-task3-impl.md`.

Реалізуй Завдання 3 суворо за `spec.md`:
1. Залежності (`pyproject.toml`): додай `pytest-cov` та `cosmic-ray` у dev-залежності та встанови їх у `.venv`.
2. Unit-тести (`tests/test_models.py`): покрий `src/fintrack/domain/models.py` на 100% branch coverage (усі валідатори, граничні значення `spent <= limit`, `remaining`, `over_budget`, `month_of`, помилки).
3. E2E-тести (`tests/test_e2e.py`, маркер `@pytest.mark.e2e` у `pyproject.toml`):
   - session-фікстура створює тимчасовий SQLite (`FINTRACK_DB_PATH`), запускає реальний процес `uvicorn fintrack.main:app` на вільному порту, чекає `GET /health` == 200 і коректно зупиняє процес після тестів;
   - реальні HTTP-запити через `httpx` на повний бізнес-сценарій (account → category → budget → transaction з `Idempotency-Key` → перевірка перевищення бюджету → ізоляція `X-Actor-Id` → `X-Business-Process-Id`).
4. Єдині команди (`scripts/check.py` і `Makefile`):
   - `make test` / `python scripts/check.py test`: запускає всі тести (unit + інтеграційні + E2E) з `--cov=fintrack --cov-branch`, перевіряє загальне покриття ≥ 80% і 100% branch coverage для `domain/models.py`.
   - `make mutation` / `python scripts/check.py mutation`: конфіг `cosmic-ray.toml` для `src/fintrack/domain/models.py`, запуск мутацій і вивід підсумкового звіту (усі тимчасові `.sqlite` файли `cosmic-ray` додай у `.gitignore`).
5. `adr/0005-mutation-testing-cosmic-ray.md` за `standards/adr-madr.md` (`cosmic-ray` vs `mutmut` на Windows).

Запусти `python scripts/check.py check` і `python scripts/check.py mutation`, зроби логічні коміти з `Co-Authored-By: Claude <noreply@anthropic.com>`.
У відповіді максимально стисло виведи: результат `check`, покриття (загальне і branch для `models.py`), mutation score та список усіх вижилих мутантів (якщо є).
