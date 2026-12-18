Спочатку збережи цей промпт дослівно у файл `ai/14-task5-spec.md`.

Працюємо над 5-м завданням курсу для FinTrack: пошук боттлнеків на реально запущеній системі, винесення найвразливішого модуля в окрему бібліотеку з DI, аудит і підготовка до захисту. Ознайомся з `spec.md`, `Makefile`, `scripts/check.py`, `src/fintrack/` та `adr/`.

Мій намір (власноруч):
Хочу зафіксувати типові сценарії навантаження, зняти реальну базову лінію (профайлер, навантажувальний тест із p50/p95/p99, повтори/розкид, CPU vs очікування, RAM, запити БД з планом виконання/індексами/кількістю рядків, а також перевірку фронту через Lighthouse/PageSpeed/web-vitals — або явно зафіксувати відсутність фронту в Out of Scope), за фактами винести найвразливіший модуль у бібліотеку з чистим DI та типізованим контрактом, провести аудит «цифри vs висновки» і додати `make load`, `make profile` та підтримку `/version`.

Твоє завдання зараз (НЕ пиши код і НЕ змінюй `spec.md` до моїх відповідей):
1. Проаналізуй репозиторій і постав 4–5 конкретних уточнювальних питань щодо:
   - типових сценаріїв навантаження та цільових метрик (p50/p95/p99, конкурентність, обсяг даних у БД);
   - фронтенду (чи є UI для Lighthouse/PageSpeed/web-vitals, чи це Out of Scope);
   - кандидата на винесення (який модуль/порт перевіряємо першим) та формату контракту (Python-бібліотека з `py.typed`/DI vs JS/TS-контракт);
   - формату артефактів для `make load`, `make profile` і перевірки `/version` на локальному/staging прогоні.
2. Після моїх відповідей допиши їх у `ai/14-task5-spec.md`, онови `spec.md` і зроби коміт `docs: update spec.md for task 5` з `Co-Authored-By: Claude <noreply@anthropic.com>`.

---

## Уточнювальні питання (Claude)

Знахідки в репо: один процес uvicorn (Fly `shared-cpu-1x`, 256 MB); SQLite WAL, `busy_timeout=0.5s` + ретраї; `SqliteUnitOfWork.__enter__` бере write-lock одразу — навіть для read-only операцій (головна гіпотеза боттлнека); `POST /transactions` — 5–6 SQL в одній транзакції, `total_spent` тягне всі рядки категорії×місяць і сумує в Python (O(n)); `GET /transactions` без пагінації, патерн `(? IS NULL OR …)` у `list_by_owner` може ламати використання індексів, індекси (`account_owner`, `transaction_category_date`) — окремий крок `ops indexes`; фронтенду немає (лише Swagger `/docs`, «фронтенд» уже в Out of Scope); `/version` уже є з Завдання 4.

1. **Сценарії навантаження й цілі.** Пропоную мікс ~70% читань (`GET /transactions?month=…`, `GET /budgets/{id}/{month}/status`), ~25% `POST /transactions` з унікальним `Idempotency-Key`, ~5% ідемпотентних повторів. Цілі: 10 конкурентних користувачів × 60 с, p95 < 200 мс, p99 < 500 мс, error rate < 1%; БД ~10 акторів, ~50k транзакцій, 12 місяців; 3–5 повторів, медіана + розкид. Ок, чи свої цифри?
2. **Де міряємо.** Лише локально (uvicorn + тимчасова БД) чи й на staging Fly.io (холодний старт, шумний shared CPU)? Пропоную локальний прогін як основну базову лінію, staging — як smoke + короткий load.
3. **Фронтенд.** Фіксуємо в `spec.md`, що Lighthouse/PageSpeed/web-vitals не застосовні (API-only, `/docs` — сторонній Swagger), чи прогнати Lighthouse на `/docs` для формальності?
4. **Кандидат на винесення й формат.** Гіпотеза (підтвердимо профайлером і планами запитів): шар сховища — SQLite unit-of-work + політика транзакцій/ретраїв + агрегація `total_spent`. Окрема Python-бібліотека (`fintrack_store`) з `py.typed`, контракт — `Protocol`-порти з `domain/ports.py`, DI через конструктор (фабрика з'єднань, `RetryPolicy`, clock, logger — без глобалів), `fintrack` залежить від неї через composition root `main.py`. Чи інший кандидат (ідемпотентність, розрахунок бюджету)? Окремий підпакет у цьому ж репо (`packages/…` зі своїм `pyproject.toml`) чи просто окремий top-level пакет у `src/`? JS/TS-контракт тут не має сенсу.
5. **Інструменти й артефакти.** `make load`: `locust` headless (+dev-залежність) → `reports/load/<timestamp>.json` + `.md` (p50/p95/p99, RPS, помилки, CPU, RSS), чи власний скрипт на `httpx` + `asyncio` без залежностей? `make profile`: `py-spy` (CPU vs очікування, flamegraph SVG) чи стандартний `cProfile`? БД: `EXPLAIN QUERY PLAN` + кількість рядків у `reports/db/`. Комітимо звіти в git як докази для захисту? `/version`: `make load`/`make profile` спершу читають `/version` і пишуть SHA в заголовок звіту — чи потрібно щось ще в самому ендпоінті (час збірки, версія Python)?

## Відповіді (власноруч)

1–3. Сценарії навантаження та цільові метрики:
- Типовий сценарій: суміш читання й запису (GET /accounts, GET /categories, GET /transactions?month=..., GET /budgets, POST /transactions з Idempotency-Key, DELETE /transactions) на БД з реалістичним обсягом (напр., 10–20 тис. транзакцій, кілька категорій/бюджетів) і помірною конкурентністю (10–25 воркерів).
- Повторюваність: 3 прогони поспіль для вимірювання розкиду; фіксуємо p50/p95/p99, RPS, error rate, CPU vs очікування (I/O / SQLite lock), RSS RAM.
- Фронтенд: у проєкті немає UI — Lighthouse / PageSpeed / web-vitals явно фіксуємо в `spec.md` як Out of Scope (і згадуємо в звіті).

4. Кандидат на винесення і контракт:
- Так, `fintrack_store` із `py.typed`, `Protocol`-портами з `domain/ports.py` та ін'єкцією через конструктор (connection factory, `RetryPolicy`, clock, logger — без глобалів) — підходить. Остаточно підтвердимо вибір після реальних замірів базової лінії.
- Розміщення: окремий підпакет у цьому ж репо (`packages/fintrack-store/` зі своїм `pyproject.toml`), щоб зберегти чисту межу залежностей і `fintrack` залежав від нього через composition root у `main.py`.
- JS/TS-контракт: Out of Scope, оскільки весь стек проєкту — Python (`mypy --strict`).

5. Інструменти та артефакти:
- Навантажувальний тест (`make load`): власний скрипт на `httpx + asyncio` без зайвих важких залежностей (відтворювано працює на Windows/Linux). Результати в `reports/load/<timestamp>.json` + `.md` (p50/p95/p99, RPS, помилки, CPU, RSS, повтори/розкид).
- Профайлер (`make profile`): `cProfile` (нативний, без проблем із правами на Windows) + збереження звіту в `reports/profile/`. Якщо `py-spy` доступний у системі — можна додати як опцію для flamegraph SVG.
- Аналіз БД: `EXPLAIN QUERY PLAN` + кількість рядків і індекси, збереження в `reports/db/`.
- Звіти в git: так, комітимо фінальні зведені звіти (`baseline` і `after`) як докази для захисту (без тимчасових дампів).
- `/version`: так, `make load` і `make profile` спершу читають `GET /version` і записують SHA коміту в заголовок звіту, щоб кожна цифра була прив'язана до конкретної версії коду. Окремо розширювати сам `/version` не потрібно — достатньо наявних `sha` і `version`.

Допиши ці відповіді в `ai/14-task5-spec.md`, онови `spec.md` і зроби коміт `docs: update spec.md for task 5` з `Co-Authored-By: Claude <noreply@anthropic.com>`.
