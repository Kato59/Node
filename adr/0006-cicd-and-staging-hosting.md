# 0006. CI/CD у GitHub Actions, staging на Fly.io

- **Status:** accepted
- **Date:** 2026-12-16

## Context and Problem Statement
Завдання 4 (spec.md, «CI/CD») вимагає CI, що блокує мердж у `main` без зелених перевірок, і CD, що на кожен push у `main` викладає FinTrack на **публічний** staging і перевіряє його живими запитами (`/health`, `/version`). Код уже на GitHub (`origin`), сховище — SQLite-файл (ADR-0003), тож staging потребує диска, що переживає деплой. Межі доступу: раннер CI не бачить БД staging/prod, а деплой іде через API платформи без SSH на сервер. Потрібно обрати, де виконується CI/CD і де хоститься staging.

## Decision Drivers
- Блокування мерджа штатними засобами (Branch Protection + required status checks) там, де вже живе репозиторій.
- Безкоштовний тариф, достатній для навчального staging.
- **Постійний диск** для файлу SQLite: дані не мають зникати при кожному деплої.
- Деплой контейнера через API/токен (без SSH з CI), health-check платформи на `/health` перед перемиканням трафіку.
- Мінімум нових облікових записів і секретів; секрети БД ніколи не потрапляють у CI.

## Considered Options
**CI/CD:**
1. **GitHub Actions**
2. **GitLab CI** (дзеркало репозиторію в GitLab)
3. **Локальний/ручний деплой** (розробник збирає і викладає образ сам; CI лише локальний pre-commit)

**Хостинг staging:**
1. **Fly.io** — Firecracker-машини з Docker-образу, volumes, `flyctl deploy --remote-only` по `FLY_API_TOKEN`
2. **Render** — Web Service з Docker-образу, deploy hook
3. **Railway** — сервіс з Docker-образу, volumes

## Decision Outcome
Обрано **GitHub Actions + Fly.io**.

GitHub Actions — бо репозиторій уже на GitHub, і лише тут required status checks напряму блокують кнопку мерджа PR (Branch Protection на `main`: 4 required jobs `lint`, `test`, `build`, `commits`, заборона прямого push, up-to-date before merge). Fly.io — бо з трьох платформ лише він на безкоштовному рівні дає **volume**, що переживає деплой (файл `/data/fintrack.db`), деплоїть через API-токен без SSH (`flyctl deploy --remote-only` збирає образ на builder-і Fly, раннер не потребує доступу до машини) і перемикає трафік лише на машину з зеленим `[[http_service.checks]]` на `GET /health`.

### Consequences
- Good: блокування мерджа — штатна функція GitHub, без зовнішніх інтеграцій; статуси jobs видно прямо в PR.
- Good: дані staging переживають деплої; DDL-міграції на старті (spec.md) застосовуються до того ж файлу, що й у попередньої версії.
- Good: єдиний секрет у CI — `FLY_API_TOKEN` (deploy-токен застосунку); БД доступна лише всередині машини Fly.
- Bad: volume Fly прив'язаний до **однієї** машини — справжній blue-green (дві машини з однією БД) неможливий; staging працює як rolling-деплой однієї машини з коротким вікном перезапуску (секунди), поки нова машина не пройде `/health`. Blue-green лишається цільовою моделлю для prod з мережевою СУБД.
- Bad: Fly.io вимагає прив'язати платіжну картку навіть для безкоштовного обсягу; free allowance може змінитися.
- Bad: vendor lock-in на формат `fly.toml` і `flyctl`; перехід на іншу платформу — переписування `cd.yml` і конфігу (Dockerfile переноситься як є).
- Bad: CD-кроки з `flyctl` неможливо прогнати локально без облікового запису; без секрету `FLY_API_TOKEN` (напр., у форку) деплой пропускається, а не падає.

## Pros and Cons of the Options
### CI/CD: GitHub Actions
- Good: репозиторій уже тут; required checks + Branch Protection блокують мердж; безкоштовні хвилини для публічних репозиторіїв; готові actions (`setup-python`, `setup-flyctl`); Docker доступний на `ubuntu-latest` раннерах.
- Bad: YAML-workflow не запускається локально без сторонніх інструментів (`act`); прив'язка до GitHub.

### CI/CD: GitLab CI
- Good: потужні пайплайни, вбудований Container Registry, environments з історією деплоїв.
- Bad: репозиторій на GitHub — потрібне дзеркалювання, а блокування мерджа діяло б лише в GitLab, не в PR на GitHub; ще один обліковий запис і набір секретів.

### CI/CD: локальний/ручний деплой
- Good: нуль інфраструктури; pre-commit хук уже запускає ті самі перевірки.
- Bad: хук обходиться `--no-verify`, мердж нічим не блокується; деплой залежить від машини розробника і не відтворюваний — не відповідає Завданню 4.

### Staging: Fly.io
- Good: persistent volume для SQLite; rolling-деплой з health-check `/health`; деплой по API-токену без SSH, збірка образу на remote builder; публічний HTTPS-домен `*.fly.dev`.
- Bad: volume = одна машина (немає blue-green на SQLite); потрібна картка; lock-in на `fly.toml`.

### Staging: Render
- Good: найпростіше налаштування; deploy hook (URL) викликається з CI одним `curl`; вбудований health-check.
- Bad: безкоштовний Web Service **не має persistent disk** — файл SQLite стирається при кожному деплої й перезапуску, тож staging завжди порожній і DDL-міграції ніколи не перевіряються на наявних даних; free-інстанс засинає після простою (перший запит — десятки секунд, CD-перевірка нестабільна).

### Staging: Railway
- Good: volumes підтримуються; деплой через CLI/API-токен; зручний UI.
- Bad: безкоштовний рівень — обмежений trial-кредит, після вичерпання staging зупиняється; для постійного staging потрібна платна підписка.
