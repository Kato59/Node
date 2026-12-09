# Звіт мутаційного тестування — `src/fintrack/domain/models.py`

Інструмент — `cosmic-ray` (ADR-0005), конфіг — `cosmic-ray.toml`. Тести, що вбивають мутантів:
`tests/test_models.py` + `tests/test_domain.py` (`pytest -x`, зупинка на першому падінні).

## Відтворення

```bash
make mutation
# або без make (Windows/PowerShell):
python scripts/check.py mutation
```

Команда виконує `baseline → init → exec → cr-report --surviving-only --show-diff → cr-rate --fail-over 10`
на свіжій сесії `cosmic-ray.sqlite` (git-ignored) і завершується ненульовим кодом, якщо частка
вижилих мутантів > 10% (тобто mutation score < 90%, spec.md «Критерії прийняття (Завдання 3)»).
Перевірити збережену сесію без повторного прогону:

```bash
.venv/Scripts/python -m cosmic_ray.tools.report --surviving-only --show-diff cosmic-ray.sqlite
.venv/Scripts/python -m cosmic_ray.tools.survival_rate cosmic-ray.sqlite   # 0.00
```

## Підсумок

| Показник | Значення |
|---|---|
| Мутантів згенеровано | 68 |
| Вбито (`KILLED`) | **68** |
| Вижило (`SURVIVED`) | **0** |
| Incompetent (мутант не імпортується/таймаут) | 0 |
| Mutation score | **100%** (поріг ≥ 90%) |
| Survival rate (`cr-rate`) | 0.00% |

## Розбивка за операторами мутацій

| Оператор `cosmic-ray` | Що змінює | Де в `models.py` | Мутантів | Вбито |
|---|---|---|---:|---:|
| `ReplaceTrueWithFalse` | `frozen=True`/`slots=True` → `False` | `@dataclass` усіх 7 сутностей | 14 | 14 |
| `RemoveDecorator` | прибирає `@dataclass` / `@property` | 7 сутностей + `month`, `remaining`, `over_budget` | 10 | 10 |
| `ReplaceUnaryOperator_Delete_Not` | `not x` → `x` | `validate_*`, `is_finite()` у `Transaction`/`Budget` | 5 | 5 |
| `AddNot` | `x` → `not x` в умовах | ті самі умови | 5 | 5 |
| `NumberReplacer` | `0` → `1` / `-1` | межі `amount <= 0`, `limit_amount < 0` | 4 | 4 |
| `ReplaceOrWithAnd` | `or` → `and` | `not finite or <= 0`, `not finite or < 0` | 2 | 2 |
| `ReplaceComparisonOperator_LtE_*` | `<=` → `==`,`!=`,`<`,`>`,`>=` | `Transaction.amount <= 0` | 5 | 5 |
| `ReplaceComparisonOperator_Lt_*` | `<` → `==`,`!=`,`<=`,`>`,`>=` | `Budget.limit_amount < 0` | 5 | 5 |
| `ReplaceComparisonOperator_Gt_*` | `>` → `==`,`!=`,`<`,`<=`,`>=`,`is`,`is not` | `BudgetStatus.over_budget` (`spent > limit`) | 7 | 7 |
| `ReplaceBinaryOperator_Sub_*` | `-` → `+`,`*`,`/`,`//`,`%`,`**`,`<<`,`>>`,`\|`,`&`,`^` | `BudgetStatus.remaining` | 11 | 11 |
| **Разом** | | | **68** | **68** |

## Шкала класифікації вижилих мутантів

Кожен вижилий мутант (якщо з'явиться) класифікується так:

| Клас | Визначення | Дія |
|---|---|---|
| **Реальна прогалина** | Мутант змінює спостережувану поведінку (результат, виняток, інваріант), а тести цього не помічають. | Додати/підсилити тест, що червоний на мутанті; повторити `make mutation`. |
| **Еквівалентний** | Мутований код поводиться ідентично для всіх допустимих входів (напр., зміна, яку неможливо відрізнити через API типу). | Задокументувати тут з доказом еквівалентності; тест не додається. |
| **Прийнятний** | Поведінка змінюється, але лише в недосяжних/неважливих сценаріях (напр., службова оптимізація без функціонального ефекту), і ціна тесту вища за ризик. | Задокументувати тут з обґрунтуванням ризику. |

## Чому вижилих 0

- **Граничні значення перевірені з обох боків.** `test_models.py` параметризує межі `amount` (`0.01` допустимий;
  `0`, `-0`, `-0.01` ні), `limit_amount` (`0` допустимий, `-0.01` ні) і `BudgetStatus` на `spent < limit`,
  `spent == limit` (`over_budget = False`) та `spent > limit` — тому кожна заміна `<`/`<=`/`>`
  на сусідній оператор і кожен `NumberReplacer` змінює хоча б один асерт.
- **Нескінченні значення.** `NaN`, `Infinity`, `-Infinity` окремо перевіряють гілку `is_finite()`,
  тож `AddNot`/`Delete_Not`/`or → and` у тих самих умовах ламають тест.
- **`remaining` перевіряється точним значенням** (у т.ч. від'ємним і нульовим) — жодна арифметична
  заміна `-` не дає того самого `Decimal`; бітові оператори на `Decimal` кидають `TypeError`.
- **Структурні мутанти вбиває `test_models_are_frozen_and_slotted`**: прибраний `@dataclass` ламає
  конструктор, `frozen=False` — перевірку `FrozenInstanceError`, `slots=False` — перевірку
  відсутності `__dict__`; прибраний `@property` перетворює `month`/`remaining`/`over_budget` на метод.
- **Еквівалентних мутантів у цьому модулі немає**: оператори `cosmic-ray` не генерують, напр.,
  `0 → -0` для `Decimal`, а регулярні вирази (`_ISO_4217`, `_MONTH`) не мутуються.

Отже 0 вижилих — результат точних асертів на граничних значеннях, а не відсутності асертів:
`baseline` перед прогоном підтверджує, що вбивство не спричинене вже червоними тестами.

## Межі звіту

Мутаційне тестування обмежене `domain/models.py` (spec.md, «Out of Scope»). Прогалини тестів у
`storage`/`api`, які мутації `models.py` не бачать, знайдено ручним аудитом — див. spec.md,
«Аудит тестів (Завдання 3)».
