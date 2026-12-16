Збережи цей промпт дослівно у файл `ai/13-task4-impl.md`.

Тепер реалізуй усі вимоги Завдання 4 суворо за `spec.md`:

1. **Уточнення в `spec.md` та `adr/0006-cicd-and-staging-hosting.md`:**
   - Прибери з `spec.md` пункт про «Правила для адміністраторів» (`enforce_admins`), залишивши 4 required status checks (`lint`, `test`, `build`, `commits`), заборону прямого push у `main` і вимогу up-to-date гілки перед мерджем.
   - Створи `adr/0006-cicd-and-staging-hosting.md` за форматом MADR (`standards/adr-madr.md`), де чесно зважено:
     - **CI/CD:** GitHub Actions vs GitLab CI / локальний деплой.
     - **Хостинг staging:** Fly.io (постійний volume для SQLite, rolling-деплой із readiness-чеком `/health`, деплой через `flyctl deploy --remote-only` по `FLY_API_TOKEN` без SSH) vs Render (безкоштовний тариф без persistent disk — БД стирається при деплої) vs Railway (обмежений триал).

2. **Ендпоінт `GET /version`:**
   - Додай публічний ендпоінт `GET /version` (без заголовка `X-Actor-Id`, як `/health`), що повертає JSON `{"sha": "<GIT_SHA>", "version": "<fintrack.__version__>"}` (читає `GIT_SHA` зі змінної оточення `GIT_SHA`, за замовчуванням `"unknown"`).
   - Покрий `GET /version` тестами (дефолт `"unknown"` і значення зі змінної оточення `GIT_SHA`).

3. **Нумеровані міграції без простою та розділення кроків (`migrations/` + `fintrack.ops`):**
   - Заміни монолітний `SCHEMA` у `src/fintrack/storage/sqlite.py` на нумеровані DDL-міграції у `migrations/` (наприклад, `migrations/0001_initial_schema.sql` — лише `CREATE TABLE` без індексів) і таблицю обліку `schema_migrations(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)`.
   - Під час старту (`SqliteStorage.open()`) виконуються лише DDL-міграції до готовності `/health` (однаковий механізм для локального запуску, staging і prod).
   - Винеси створення індексів, міграції оновлення даних і seed у окремий CLI-модуль `python -m fintrack.ops` (`indexes`, `data`, `seed`), щоб індекси та seed ніколи не блокували запуск контейнера.
   - Покрий тестами порядок застосування міграцій, ідемпотентність повторного старту, роботу без індексів і окремий запуск `fintrack.ops indexes`, `data`, `seed`.

4. **Контейнер та конфігурація Fly.io (`Dockerfile`, `.dockerignore`, `fly.toml`):**
   - Створи `Dockerfile` (multi-stage або slim Python 3.12, `ARG GIT_SHA=unknown`, `ENV GIT_SHA=$GIT_SHA`, запуск `uvicorn fintrack.main:app --host 0.0.0.0 --port 8080`).
   - Створи `.dockerignore` (виключи `.venv`, `.git`, `ai`, `tests`, `*.db`, кеші).
   - Створи `fly.toml` із монтуванням volume `/data` (`FINTRACK_DB_PATH=/data/fintrack.db`), HTTP-сервісом на порту `8080`, `[[http_service.checks]]` на `GET /health` і rolling-стратегією деплою.

5. **GitHub Actions (`.github/workflows/ci.yml` та `.github/workflows/cd.yml`) та `scripts/check.py` / `Makefile`:**
   - `.github/workflows/ci.yml` (на `pull_request` і `push` у `main`):
     - `lint`: `ruff format --check .`, `ruff check .`, `mypy --strict src tests scripts`
     - `test`: `pytest` (включно з 100% branch coverage для `domain/models.py`)
     - `build`: збірка wheel (`python -m build` або `pip wheel`) та `docker build --build-arg GIT_SHA=${{ github.sha }} .`
     - `commits` (на `pull_request`): перевірка всіх комітів PR на Conventional Commits (`feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert` + опційний scope + `: `).
   - `.github/workflows/cd.yml` (на `push` у `main`, без жодного SSH і без доступу до БД):
     - якщо заданий секрет `FLY_API_TOKEN`, виконує `flyctl deploy --remote-only --build-arg GIT_SHA=${{ github.sha }}` та перевіряє живий стейдж (`$STAGE_URL/health` == 200 і `$STAGE_URL/version` повертає `sha == ${{ github.sha }}`).
   - Онови `scripts/check.py` та `Makefile` (додай ціль `docker-build` або інтегруй у `check`, збережи всі існуючі цілі).

6. **Правила Git:**
   - Роби логічні атомарні коміти (Conventional Commits) із трейлером `Co-Authored-By: Claude <noreply@anthropic.com>`.
   - Запусти `python scripts/check.py check` і виведи стислий підсумок.
