# Звіт: перевірка pre-commit хука (ітерація 1)

**Дата:** 2026-12-07 · **Середовище:** Windows 11, Git for Windows (sh), Python 3.12.10, `.venv`
**Хук:** `.githooks/pre-commit` → `python scripts/check.py check`, увімкнено через `git config core.hooksPath .githooks`.

## Чисті коміти
Усі коміти ітерації (`chore`/`feat`/`docs`) пройшли через хук: `ruff format --check` ✔, `ruff check` ✔, `mypy --strict` ✔, `import fintrack` ✔, `pytest` 20 passed ✔.

## Сценарій 1 — брудний код (стиль, лінт, типи)
`src/fintrack/domain/dirty.py` (блок позначено `text`, інакше Ruff форматує його в цьому `.md` — див. нижче):
```text
import os
def total(x:int)->int:
    return  "not an int"
```
Результат `git commit` (вивід скорочено):
```
==> ruff format --check
    FAILED: ruff format --check
==> ruff check
F401 [*] `os` imported but unused
    FAILED: ruff check
==> mypy --strict
src\fintrack\domain\dirty.py:3: error: Incompatible return value type (got "str", expected "int")  [return-value]
    FAILED: mypy --strict
==> import fintrack      OK
==> pytest               OK
FAILED: ruff format --check, ruff check, mypy --strict
pre-commit: checks failed, commit aborted.
exit=1
```

## Сценарій 2 — порушення меж шарів (стиль і типи чисті)
`src/fintrack/domain/leak.py` імпортує `sqlite3`:
```
==> ruff format --check  OK
==> ruff check           OK
==> mypy --strict        OK
==> import fintrack      OK
==> pytest
E       AssertionError: ['domain\leak.py imports sqlite3']
FAILED tests/test_architecture.py::test_layer_dependencies[domain]
1 failed, 19 passed
FAILED: pytest
pre-commit: checks failed, commit aborted.
exit=1
```

## Висновок
В обох сценаріях коміт заблоковано (exit 1, `HEAD` не змінився: `88b01a2` до і після). Тестові файли видалено з індексу й диска.
Обмеження: хук перевіряє робоче дерево, а не лише staged-зміни (див. `standards/checks.md`).

## Сценарій 3 — незапланований (реальний)
Перша спроба закомітити біт виконання хука заблокувалась: у робочому дереві лежав цей звіт (ще untracked), а `ruff format --check` перевіряє Python-блоки в Markdown і знайшов неформатований приклад зі сценарію 1:
```
unformatted: File would be reformatted
  --> ai-hook-report.md:13:1
FAILED: ruff format --check
pre-commit: checks failed, commit aborted.
```
Це підтверджує обидві особливості: (1) перевіряється все робоче дерево; (2) Ruff форматує код у `.md`. Виправлено позначенням блоку як `text`.
