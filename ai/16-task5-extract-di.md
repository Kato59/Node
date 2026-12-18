Спочатку збережи цей промпт дослівно у файл `ai/16-task5-extract-di.md`.

На основі реальних цифр базової лінії з Кроку 2 винеси найвразливіший модуль FinTrack (`unit of work` / SQLite-сховище) в окрему типізовану бібліотеку з чистим DI:
1. Створи окремий підпакет `packages/fintrack-store/` зі своїм `pyproject.toml`, `py.typed` і публічним типізованим контрактом (`mypy --strict`).
2. Залежності (connection factory, `RetryPolicy`, годинник `clock`, логер `logger`, ресурси) передавай виключно через DI (конструктор) — жодних глобалів. Базовий модуль `fintrack` не повинен імпортувати внутрішні деталі реалізації `fintrack_store`; збирання виконуй лише в composition root (`main.py`).
3. Винеси туди `unit of work`, логіку транзакцій/повторів і роботу зі SQLite. Оптимізацію `GET /transactions?month` (або винесення читання з write-lock, якщо доречно за даними Кроку 2) оформи окремим чітким комітом.
4. Створи ADR у `adr/` (формат MADR, з реальними альтернативами й наслідками) на межу модуля `fintrack-store` і дизайн DI.
5. Повторно прожени `python scripts/check.py check`, а також `load` і `profile` (звіт `after`) тією ж командою, що й `baseline`, і покажи стисле порівняння «до / після» (p50/p95/p99, RPS, очікування lock, CPU/RAM).
6. Зроби логічні коміти з трейлером `Co-Authored-By: Claude <noreply@anthropic.com>`.
