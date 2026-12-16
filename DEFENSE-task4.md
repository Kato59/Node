\# DEFENSE — Завдання 4: Блокуючий CI, автоматичний CD на Fly.io та міграції



\*\*1. Що і навіщо:\*\*

Налаштовано блокуючий CI у GitHub Actions (`lint`, `test`, `build`, `commits`) із захистом гілки `main` через ruleset `protect-main`, автоматичний CD-деплой у staging на Fly.io (`https://fintrack-staging.fly.dev`) після мерджу в `main`, публічний ендпоінт `GET /version` із SHA коміту та нумеровані ідемпотентні DDL-міграції БД при старті (`src/fintrack/migrations/`). Слід промптів: `ai/12-task4-spec.md`, `ai/13-task4-impl.md`.



\*\*2. Топ-3 розбіжності / зрізані кути (`spec.md` ↔ реалізація) та ручна перевірка:\*\*



| # | Що було не так або потребувало уточнення | Як виявлено та виправлено | Коміт |

|---|---|---|---|

| 1 | У початковій специфікації передбачався `enforce\_admins` у захисті гілки, що не працювало б на тарифі Free без адмін-байпасу в ruleset. | Уточнено в `spec.md` (`ai/12-task4-spec.md`): замінено на GitHub Ruleset `protect-main` із порожнім Bypass list та 4 обов'язковими статус-перевірками. | `<SHA-spec>` |

| 2 | Конфігурація `fly.toml` спочатку мала інший регіон замість `fra`, де створено persistent volume для SQLite. | Виявлено під час підготовки staging-інфраструктури на Fly.io; регіон у `fly.toml` узгоджено з томом (`fra`). | `010e30f` |

| 3 | Потрібно було довести на живій системі, що ruleset реально блокує невалідні коміти в обхід локального pre-commit хука (`--no-verify`). | Перевірено власноруч у PR #5: пустий коміт `57a9e9a` (`wip test`) завалив job `commits` у CI (`CI #2`) і заблокував мердж; після відкату (`CI #3`) PR успішно змерджено. | `fd43ced` |



\*\*3. Ключові рішення (`adr/0006-cicd-and-staging-hosting.md`):\*\*

\- \*\*CI/CD та хостинг:\*\* обрано GitHub Actions + Fly.io (контейнер із Docker, persistent volume у регіоні `fra` для SQLite, деплой через `flyctl deploy` із передачею `GIT\_SHA` у build-arg та smoke-перевіркою `/health` і `/version`). Відхилено Render/Railway (немає зручного безкоштовного/дешевого persistent volume під SQLite без переходу на зовнішню БД) та ручний деплой.

\- \*\*Міграції:\*\* власний версіонований мігратор (`0001\_initial\_schema.sql`, таблиця `schema\_migrations`, backup БД перед стартом через `src/fintrack/ops.py`) замість Alembic — без зайвих залежностей і з повним контролем над SQLite `BEGIN IMMEDIATE`.



\*\*4. Перевірка та відтворення:\*\*

\- Локально: `python scripts/check.py check` (та `python scripts/check.py build`) → лінтинг, типізація, тести (включно з міграціями, CI-скриптами та smoke) і збірка — OK.

\- Живий staging-стенд (`CD #1`, 1m 25s):

&#x20; - `GET https://fintrack-staging.fly.dev/health` → `{"status":"ok"}`

&#x20; - `GET https://fintrack-staging.fly.dev/version` → `{"sha":"fd43cedef9f746d7d6abb749fcb95b68464585f4","version":"0.1.0"}`

