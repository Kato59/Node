Збережи цей промпт дослівно у `ai/11-task3-review-fixes.md`.

Виправ зауваження з рев'ю Завдання 3 (НЕ чіпай `DEFENSE-task3.md` — його я оновлю й закомічу власноруч):

1. Кросплатформний `mypy --strict` для Linux (`tests/test_e2e.py:71`):
   - Зараз на Linux падає `Module has no attribute "CREATE_NEW_PROCESS_GROUP"`.
   - Винеси `creationflags` під `if sys.platform == "win32":` (або через `getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)`), щоб `mypy --strict` проходив і на Windows, і на Linux.
2. Поріг покриття (`--cov-fail-under=80`):
   - Прибери жорсткий `--cov-fail-under=80` із `scripts/check.py` / `pyproject.toml` (залиш вивід звіту покриття `--cov=fintrack --cov-branch` і 100% branch coverage для `domain/models.py`).
   - Онови `spec.md`: заміни жорсткий поріг 80% на підхід ratchet («покриття не нижче за попередній прогін»).
3. Мутації для `src/fintrack/domain/services.py`:
   - Додай `src/fintrack/domain/services.py` у `cosmic-ray` (`make mutation` / `scripts/check.py mutation`).
   - Допиши тести на ізоляцію власника з `X-Actor-Id`, лексикографічно меншим за `"alice"` (напр. `"aaron"`), для `_owned_account`, `_owned_category` та видалення транзакції — щоб вбити мутантів `!=` → `<`.
   - Прожени `python scripts/check.py mutation` і онови `docs/mutation-report.md`: додай результати по `services.py` та класифікуй усіх вижилих мутантів (реальна прогалина / еквівалентний / прийнятний).
4. `README.md`:
   - Додай інформацію про E2E-тести, перевірку покриття та команду `make mutation` / `python scripts/check.py mutation`.

Запусти `python scripts/check.py check` і `python scripts/check.py mutation`, зроби логічні коміти з `Co-Authored-By: Claude <noreply@anthropic.com>`.
Виведи максимально стисло: результат `check`, кількість тестів, результати мутацій по `models.py` і `services.py` (вбито/вижило) та `git rev-parse --short HEAD`.
