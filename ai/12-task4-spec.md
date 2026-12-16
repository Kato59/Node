Збережи цей промпт дослівно у файл `ai/12-task4-spec.md`.

Працюємо над 4-м завданням курсу для FinTrack: CI, що блокує мердж, і CD на стейдж (ознайомся з поточним `spec.md`, `scripts/check.py`, `src/fintrack/main.py` та `src/fintrack/storage/sqlite.py`).

Мій намір (власноруч):
Хочу налаштувати повноцінний CI/CD конвеєр у GitHub Actions та викласти FinTrack на публічний staging-сервер (доступний з інтернету), дотримуючись усіх інженерних обмежень завдання:
1. CI на кожен PR і push у `main`: перевірка форматування (`ruff format --check`), лінтера (`ruff check`), типів (`mypy --strict`), збірки (wheel + Docker-образ), тестів (`pytest`) та формату комітів у PR (`Conventional Commits`). Мердж у `main` блокується через Branch Protection без зеленого CI.
2. Межі доступу CI/CD:
   - раннер CI не має доступу до БД staging/prod;
   - деплой на стейдж при пуші в `main` працює через API/deploy-hook платформи або Docker-реєстр — без SSH з GitHub Actions на сервер для перезапуску;
   - після деплою CD перевіряє живий стейдж запитами до `/health` та нового ендпоінта `GET /version` (повертає SHA задеплоєного коміта).
3. Міграції без простою та розділення кроків:
   - міграції структури (DDL) запускаються під час старту контейнера в самому образі (однаковий механізм для staging і prod) до прийому трафіку (zero-downtime / blue-green readiness через `/health`);
   - оновлення даних, створення індексів та seed винесено в окремі кроки (seed ніколи не запускається автоматично разом зі схемою).
4. Аудит: у PR буде окремий коміт, який навмисно ламає CI (стиль або commit message), щоб зафіксувати реальне блокування мерджа, після чого виправляється.

Твоє завдання зараз (НЕ пиши код і НЕ змінюй `spec.md` до моїх відповідей):
1. Проаналізуй кодову базу та постав 4–5 коротких уточнювальних питань щодо:
   - вибору платформи для публічного staging-сервера (напр., Render, Railway або Fly.io — безкоштовний тариф, деплой контейнера через webhook/API без SSH, health-check);
   - деталей ендпоінта `GET /version` (чи потребує він заголовка `X-Actor-Id`, чи має бути публічним як `/health`, і який формат відповіді);
   - організації міграцій структури на старті контейнера vs окремих скриптів для даних/індексів/seed (особливо з урахуванням SQLite на стейджі);
   - переліку обов'язкових перевірок у CI workflow та політики мерджа в `spec.md`.
2. Після моїх відповідей допиши їх у `ai/12-task4-spec.md`, онови `spec.md` (секція Завдання 4: перевірки CI, політика мерджа, ціль CD, міграції без простою, `/version`, критерії прийняття) і зроби коміт `docs: update spec.md for task 4` з трейлером `Co-Authored-By: Claude <noreply@anthropic.com>`.

Відповідай максимально стисло.

---

## Уточнювальні питання (Claude)

1. **Платформа + диск для SQLite.** Render free без persistent disk (БД зникає при деплої). Пропоную Fly.io: volume для SQLite, `flyctl deploy` через API-токен з GitHub Actions (без SSH), health-check на `/health`. Альтернативи: Render, Railway. Що обираєш?
2. **`GET /version`.** Пропоную: публічний (як `/health`, у `PUBLIC_PATHS`, без `X-Actor-Id`), відповідь `{"sha": "<40 hex>", "version": "<fintrack.__version__>"}`; SHA вшивається в образ через `--build-arg GIT_SHA` → env; локально `"unknown"`. CD чекає, поки `sha` == `github.sha`. Ок?
3. **Міграції.** Пропоную замінити `SCHEMA` на нумеровані DDL-міграції (`migrations/0001_*.sql`) + таблицю `schema_migrations`, які `open()` застосовує на старті контейнера до того, як `/health` стане 200. Індекси / data-оновлення / seed — окремі CLI-команди, запуск вручну або окремим job. Прибрати 2 існуючі індекси з `SCHEMA` в окремий крок? SQLite + один volume не дає справжнього blue-green — пропоную rolling з чеком `/health`. Згода?
4. **CI checks.** Jobs: `lint` (format, ruff, mypy), `test` (pytest + 100% `models.py`), `build` (wheel + `docker build`), `commits` (Conventional Commits, лише PR). Required у Branch Protection — усі 4. Мутації — поза CI (повільно). Чи вмикати також «require up-to-date before merge», заборону прямого push у `main` і «enforce for admins»?
5. **Аудит-коміт.** Що ламаємо: стиль (`ruff format`) чи commit message без Conventional-префікса? Чи фіксувати скрін/посилання на заблокований PR в `ai/` (напр. `DEFENSE-task4.md`)?

## Відповіді (власноруч)

1 Fly.io (volume для SQLite, flyctl deploy через FLY_API_TOKEN без SSH; Render і Railway зафіксуємо як відхилені альтернативи в ADR)
2 ок (публічний без X-Actor-Id, повертає {"sha": "<GIT_SHA>", "version": "<fintrack.__version__>"}, локально "unknown")
3 ок, індекси окремо (нумеровані DDL-міграції migrations/0001_*.sql на старті контейнера до прийому трафіку; індекси, оновлення даних і seed — в окремі CLI-команди; у spec.md зафіксуємо blue-green як цільову модель і rolling із readiness-чеком /health для single-volume SQLite)
4 ок + усі три (усі 4 jobs required, заборона прямого push у main і require up-to-date before merge)
5 commit message без Conventional-префікса (напр. "wip test") для перевірки блокування мерджа, фіксуємо для DEFENSE-task4.md

Допиши ці відповіді та твої 5 питань у `ai/12-task4-spec.md`, онови `spec.md` (секція Завдання 4) і зроби коміт `docs: update spec.md for task 4` з трейлером `Co-Authored-By: Claude <noreply@anthropic.com>`. Відповідай максимально стисло.
