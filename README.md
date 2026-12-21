# ColdCall CRM

Информационная система холодных звонков на PostgreSQL 16 и FastAPI. Очередь обзвона, лимит попыток, режим Do Not Call, сделки и аудит держатся ограничениями, триггерами и функциями базы. Приложение подключается только ролью `coldcall_app`. Миграции выполняет `coldcall_migrator`.

## Что внутри

- 11 доменных таблиц и служебные `audit_log`, `batch_import_jobs`, `batch_import_errors`.
- Захват лида `fn_claim_next_lead` (`FOR UPDATE SKIP LOCKED`) и атомарное завершение звонка `fn_complete_call`.
- Восемь аналитических запросов, `v_active_call_queue`, `v_operator_daily_kpi`, витрина `mv_campaign_performance_summary`.
- Обратимая миграция `002`, которая дописывает `lead_score`, `federal_district` и `quality_rating` в уже заполненную базу.
- Набор pytest на отдельной базе `coldcall_test`.

Схема, внешние ключи и граница между базой и приложением описаны в [docs/schema_design.md](docs/schema_design.md). Диаграмма: [docs/er_diagram.mmd](docs/er_diagram.mmd).

## Запуск

Нужны Docker и Python 3.12.

```bash
cp .env.example .env
docker compose up --build
```

На Windows, если `cp` недоступен: `copy .env.example .env`.

Сервисы `migrate` и `seed` отрабатывают один раз и завершаются. API поднимается после сида. Swagger: http://localhost:8000/docs. Проверка: http://localhost:8000/health.

Если порт 5432 на машине уже занят другим PostgreSQL, задайте в `.env` другой `POSTGRES_PORT` и тот же порт в URL (`localhost:5433`).

Повторная инициализация ролей выполняется только на пустом томе. После смены паролей:

```bash
docker compose down -v
docker compose up --build
```

`seed` каждый раз пересоздаёт демонстрационный набор (не меньше 1500 строк за шесть месяцев).

## Проверка

Тесты ходят в `coldcall_test` и не трогают демонстрационную базу `coldcall`.

```bash
docker compose --profile test run --rm test
```

API на хосте Windows:

```bash
python scripts/run_api.py
```

Скрипт переключает цикл событий до старта uvicorn: psycopg не работает с `ProactorEventLoop`. В Linux-контейнере это не нужно, там команда остаётся `uvicorn`.

С хоста, когда Postgres уже слушает `localhost:5432` и зависимости установлены:

```bash
pip install -r requirements.txt
pytest -q
```

Сценарии вручную:

```bash
python scripts/demo_concurrency.py
python scripts/import_contacts.py samples/contacts_import.csv
python scripts/seed_large.py --reset
python scripts/benchmark.py
python scripts/refresh_campaign_summary.py
```

`seed_large` пишет не меньше 20 000 контактов, 30 000 назначений, 100 000 звонков и 150 000 шагов через `COPY`. `benchmark.py` снимает `EXPLAIN (ANALYZE, BUFFERS)` до и после индексов и перезаписывает [docs/benchmarks.md](docs/benchmarks.md). Индексы `ix_opt_*` не входят в миграции: их создаёт бенчмарк, чтобы сравнение «до/после» было честным. Индексы дерева и шагов создаёт миграция 003; бенчмарк снимает их на время замера и возвращает тем же файлом.

Откат и повторное применение второй миграции на отдельной базе делает `tests/test_migration_roundtrip.py`. Вручную на базе, где допустимо сменить схему:

```bash
alembic downgrade 001_initial
alembic upgrade head
alembic downgrade -1
alembic upgrade head
```

`downgrade -1` снимает дерево скрипта и возвращает прежнюю `fn_complete_call`. Повторный `upgrade head` ставит ревизию 003 обратно.

## API

Префикс `/api/v1`. Списки принимают `limit`, `offset`, `sort_by`, `sort_dir` и фильтры сущности.

| Метод | Путь | Смысл |
| --- | --- | --- |
| POST | `/campaigns/{id}/populate` | Очередь по отрасли, региону и тегам, DNC не попадает |
| POST | `/campaigns/{id}/claim-next` | Следующий лид, активный скрипт, его узлы и последние звонки |
| POST | `/scripts/{id}/nodes` | Узел дерева. Второй корень — 409, чужой родитель или цикл — 400 |
| GET | `/scripts/{id}/tree` | Узлы с глубиной и путём от корня |
| POST | `/calls/complete` | Звонок, необязательные шаги, статус назначения, DNC или сделка |
| POST | `/imports/contacts` | CSV/JSON, битые строки остаются в `batch_import_errors` |
| GET | `/analytics/script-funnel-depth` | Дошедшие до глубины, удержание, интерес и сделки |
| GET | `/analytics/script-dropoff` | Узлы, где неуспешный звонок закончился сбросом или возражением |
| GET | `/analytics/...` | Остальные отчёты, очередь, дневная квота, витрина |
| POST | `/analytics/campaign-summary/refresh` | Обновление витрины |

Коды PostgreSQL: `23505` и `23P01` → 409, `23503` → 404 или 409, `23514` → 422, `P0001` → 400 или 409, `40001` → 409. Заголовок `X-Actor` попадает в `audit_log.changed_by`.

Конкурентное обновление витрины (`REFRESH MATERIALIZED VIEW CONCURRENTLY`) нельзя вызвать из функции. Эндпоинт обновляет витрину обычным `REFRESH`. Скрипт `scripts/refresh_campaign_summary.py` делает это конкурентно под `coldcall_migrator`.
