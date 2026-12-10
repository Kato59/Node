# Звіт мутаційного тестування — `domain/models.py` і `domain/services.py`

Інструмент — `cosmic-ray` (ADR-0005), конфіг — `cosmic-ray.toml` (`module-path` — обидва модулі).
Тести, що вбивають мутантів: `tests/test_models.py` + `tests/test_domain.py` + `tests/test_api.py`
(API-тести на `memory` і `sqlite` проганяють `services.py`; `pytest -x`, зупинка на першому падінні).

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
.venv/Scripts/python -m cosmic_ray.tools.survival_rate cosmic-ray.sqlite   # 1.01
```

## Підсумок

| Показник | `models.py` | `services.py` | Разом |
|---|---:|---:|---:|
| Мутантів згенеровано | 68 | 130 | 198 |
| Вбито (`KILLED`) | **68** | **128** | **196** |
| Вижило (`SURVIVED`) | **0** | **2** | **2** |
| Incompetent (мутант не імпортується/таймаут) | 0 | 0 | 0 |
| Mutation score | **100%** | **98.5%** | **99.0%** (поріг ≥ 90%) |
| Survival rate (`cr-rate`) | | | 1.01% |

## `models.py`: розбивка за операторами мутацій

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

## `services.py`: розбивка за операторами мутацій

| Оператор `cosmic-ray` | Де в `services.py` | Мутантів |
|---|---|---:|
| `ReplaceBinaryOperator_BitOr_*` | `X \| None` в анотаціях (`int \| None`, `str \| None`, `BudgetStatus \| None`): `\|` → `&`, `+`, … падає з `TypeError` під час імпорту модуля | 66 |
| `ReplaceComparisonOperator_NotEq_*` | перевірки власника в `_owned_account`, `_owned_category`, `TransactionService.delete`; `request_hash != …` (ідемпотентність) | 28 |
| `AddNot` | умови `is None`, `if stored`, `if month`, `HealthService.check` | 15 |
| `ReplaceComparisonOperator_Is_*` / `IsNot_*` | `x is None` / `x is not None` | 13 |
| `ReplaceOrWithAnd` | `is None or owner != actor` (3 перевірки власника) | 3 |
| `ReplaceTrueWithFalse` | `@dataclass(frozen=True, slots=True)` у `NewTransaction` | 2 |
| `NumberReplacer` | `Budget(0, …)` у `BudgetService.set` | 2 |
| `RemoveDecorator` | `@dataclass` у `NewTransaction` | 1 |
| **Разом** | | **130** |

## `services.py`: вижилі мутанти та їх класифікація

Перший прогін (тести до цього рев'ю + `test_owner_check_is_inequality_not_ordering` з актором `"aaron"`)
дав **125 / 130 вбито, 5 вижило**; ще один мутант (№3 нижче) тоді «вбився» лише таймаутом
(`timeout = 60` у перевантаженій системі), тобто хибно — у наступному прогоні він вижив. Тому `timeout`
піднято до 120 с: на справжніх вбивствах (`pytest -x`) це не позначається. Мутантів `!=` → `<` у перевірках власника вбиває тест з `"aaron"`
(`"alice" < "aaron"` хибне → мутант пропустив би чужий ресурс); `!=` → `>` вбиває вже наявний тест з `"bob"`.

| # | Мутант (рядок) | Клас | Обґрунтування | Дія |
|---|---|---|---|---|
| 1 | `stored.request_hash != request_hash` → `>` (`TransactionService.create`) | **Реальна прогалина** | Наявний тест перевіряв повтор ключа лише з одним порядком тіл; SHA-256 хеш другого тіла випадково виявився «меншим», тому `>` поводився як `!=`. З іншим тілом 422 зник би, і повтор повернув би чужий збережений результат. | Додано `tests/test_api.py::test_idempotency_mismatch_is_inequality_not_ordering` (обидва порядки тих самих тіл) — вбиває і `>`, і `<`. |
| 2 | `@dataclass(frozen=True)` → `frozen=False` у `NewTransaction` | **Реальна прогалина** | Незмінність команди — інваріант: `fingerprint()` має описувати запит саме таким, яким його отримали. Жоден тест цього не перевіряв. | Додано `tests/test_domain.py::test_new_transaction_is_frozen_and_slotted`. |
| 3 | `@dataclass(slots=True)` → `slots=False` у `NewTransaction` | **Реальна прогалина** (дрібна) | Без `slots` з'являється `__dict__`; для доменних сутностей це вже перевіряє `test_models_are_frozen_and_slotted`, для команди — ні. | Той самий тест: `assert not hasattr(command, "__dict__")`. |
| 4 | `HealthService.check`: `if self._probe.ping()` → `if not …` | **Реальна прогалина** (у наборі для мутацій) | Поведінку `/health` перевіряють `test_smoke.py` / `test_storage.py`, але вони не входять у `test-command` cosmic-ray. Сервіс не мав власного unit-тесту. | Додано `tests/test_domain.py::test_health_state_follows_probe` (`ok` / `unavailable`). |
| 5 | `Budget(0, …)` → `Budget(1, …)` у `BudgetService.set` | **Еквівалентний** | Об'єкт `Budget` створюється лише для перевірки інваріантів (`limit_amount ≥ 0`, скінченний) і одразу відкидається; `id` не валідується й ніде не читається. Для будь-якого входу поведінка ідентична. | Тест не додається. |
| 6 | `Budget(0, …)` → `Budget(-1, …)` у `BudgetService.set` | **Еквівалентний** | Те саме: значення `id` не впливає ні на валідацію, ні на результат. | Тест не додається. |

Фінальний прогін після тестів для №1–4: **128 / 130 вбито, 2 вижило** (лише еквівалентні №5–6).

## Шкала класифікації вижилих мутантів

Кожен вижилий мутант (якщо з'явиться) класифікується так:

| Клас | Визначення | Дія |
|---|---|---|
| **Реальна прогалина** | Мутант змінює спостережувану поведінку (результат, виняток, інваріант), а тести цього не помічають. | Додати/підсилити тест, що червоний на мутанті; повторити `make mutation`. |
| **Еквівалентний** | Мутований код поводиться ідентично для всіх допустимих входів (напр., зміна, яку неможливо відрізнити через API типу). | Задокументувати тут з доказом еквівалентності; тест не додається. |
| **Прийнятний** | Поведінка змінюється, але лише в недосяжних/неважливих сценаріях (напр., службова оптимізація без функціонального ефекту), і ціна тесту вища за ризик. | Задокументувати тут з обґрунтуванням ризику. |

## `models.py`: чому вижилих 0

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

Мутаційне тестування обмежене `domain/models.py` і `domain/services.py` (spec.md, «Out of Scope»).
Прогалини тестів у `storage`/`api`, які ці мутації не бачать, знайдено ручним аудитом — див. spec.md,
«Аудит тестів (Завдання 3)».
