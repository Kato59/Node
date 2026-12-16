# Стандарт: обовʼязкові перевірки та правила комітів

## Обовʼязкові перевірки
Усі запускаються однією командою (Windows / Linux / macOS):

```bash
python scripts/check.py check      # або: make check
```

| # | Перевірка | Команда | Що гарантує |
|---|-----------|---------|-------------|
| 1 | Форматування | `ruff format --check .` | єдиний стиль, без діфів через пробіли |
| 2 | Лінтинг | `ruff check .` | помилки, імпорти (isort), bugbear, pyupgrade, naming |
| 3 | Типи | `mypy` (strict, `src tests scripts`) | повні анотації, без неявного `Any` |
| 4 | Імпорт пакета | `python -c "import fintrack, fintrack.main"` | пакет встановлено, composition root збирається |
| 5 | Тести | `pytest` | smoke, доменні правила, архітектурні межі шарів |

`scripts/check.py` виконує **всі** кроки без зупинки на першій помилці й наприкінці друкує список невдалих.
Конфігурація всіх інструментів — лише в `pyproject.toml`.
`ruff format` перевіряє також Python-блоки (```` ```python ````) у Markdown: навмисно «поганий» код у документації позначайте як ```` ```text ````.

## Pre-commit хук
- Файл `.githooks/pre-commit`, вмикається `git config core.hooksPath .githooks` (робить `python scripts/check.py setup`).
- Запускає повний `check`; при будь-якій помилці коміт блокується.
- Хук перевіряє **робоче дерево**, а не лише staged-зміни: перед комітом не залишайте незакомічене «сміття», яке не проходить перевірки.
- `git commit --no-verify` заборонено (див. [`dod.md`](dod.md)).

## Conventional Commits
Формат: `<type>(<scope>)?: <опис у наказовому способі, ≤ 72 символи, без крапки>`

| type | Коли |
|------|------|
| `feat` | нова поведінка застосунку |
| `fix` | виправлення дефекту |
| `docs` | лише документація (`spec.md`, `standards/`, `adr/`, README) |
| `test` | лише тести |
| `refactor` | зміна коду без зміни поведінки |
| `chore` | інфраструктура: залежності, конфіги, хуки, скрипти |
| `build` | збірка: `Dockerfile`, пакування, `fly.toml` |
| `ci` | GitHub Actions workflows (`.github/workflows/`) |
| `style` | лише форматування, без зміни коду |
| `perf` | оптимізація продуктивності |
| `revert` | відкат попереднього коміту (`revert: <заголовок відкоченого>`) |

Правила:
- Один коміт — одна логічна зміна; кожен коміт проходить усі перевірки.
- Scope (необовʼязковий, `[a-z0-9._/-]+`): `api`, `domain`, `storage`, `spec`, `adr`, `hooks`, `scripts`, `ci`.
- Перевіряється в CI (job `commits`, `scripts/commit_lint.py`) для кожного не-merge коміту PR; локально: `git log --format=%s main..HEAD | python scripts/commit_lint.py`.
- Breaking change: `feat!: ...` + футер `BREAKING CHANGE: ...`.
- Коміти, створені за участю AI-асистента, мають трейлер `Co-Authored-By: Claude <noreply@anthropic.com>`.
