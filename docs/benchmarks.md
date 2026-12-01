# Бенчмарки очереди и журнала звонков

Набор: 112000 строк в `calls`. Каждый запрос прогрет одним `EXPLAIN (ANALYZE, BUFFERS)`, в таблицу попал второй прогон.
Буферы — первая строка `Buffers` корневого узла (shared hit / read).
Время записи измерено на транзакции, которая откатывается: 2 000 `INSERT` в `calls` и `UPDATE` приоритета у 3 000 назначений.
Пользовательские триггеры `calls` на время вставки отключены, ограничения `CHECK` и `EXCLUDE` остаются.

| Запрос | Скан до | Скан после | Execution до, мс | Execution после, мс | Hit/Read до | Hit/Read после |
| --- | --- | --- | ---: | ---: | --- | --- |
| Следующий лид очереди | Nested Loop | Nested Loop | 4.88 | 0.10 | 703/0 | 96/0 |
| Звонки оператора за период | Bitmap Heap Scan | Bitmap Heap Scan | 0.90 | 0.08 | 770/0 | 32/0 |
| Поиск контакта по подстроке | Nested Loop | Nested Loop | 17.17 | 9.08 | 384/0 | 272/0 |
| Индустрия и статус + звонки | Nested Loop | Nested Loop | 8.78 | 8.58 | 6416/0 | 6327/0 |

| Операция | До индексов, мс | После индексов, мс |
| --- | ---: | ---: |
| INSERT 2000 звонков | 176.8 | 182.4 |
| UPDATE 3000 назначений | 28.1 | 44.1 |

Индексы из `sql/performance_indexes.sql`:

- `ix_opt_assignments_queue` — частичный B-tree очереди `status IN ('new', 'callback')` с сортировкой по приоритету.
- `ix_opt_calls_operator_started_outcome` — журнал оператора за интервал и фильтр исхода.
- `ix_opt_calls_started_brin` — дешёвый BRIN по времени звонка для больших диапазонов.
- `ix_opt_calls_contact_started` — соединение компании с её звонками.
- `ix_opt_contacts_name_trgm` и `ix_opt_contacts_phone_trgm` — GIN `pg_trgm` для `ILIKE`.
- `ix_opt_companies_industry_status` — отбор компаний по индустрии и статусу.

Частичный индекс очереди хранит только `new` и `callback` и уже отсортирован по `priority DESC`, поэтому захват лида не сортирует всю кампанию. Узкий интервал звонков оператора читается составным индексом `(operator_id, started_at, outcome)`, а не всеми звонками оператора через индекс внешнего ключа. `pg_trgm` нужен для `ILIKE '%фрагмент%'`: B-tree такой предикат не обслуживает. Отбор компаний по индустрии и статусу уходит с полного скана `companies` на bitmap-индекс. Плата видна на `UPDATE` назначений: частичный индекс очереди приходится поддерживать.

## Планы

### Следующий лид очереди

До:

```
Limit  (cost=1557.63..1557.63 rows=1 width=18) (actual time=4.860..4.862 rows=1 loops=1)
  Buffers: shared hit=703
  ->  Sort  (cost=1557.63..1559.09 rows=584 width=18) (actual time=4.859..4.861 rows=1 loops=1)
        Sort Key: ca.priority DESC, ca.next_call_at NULLS FIRST, ca.id
        Sort Method: top-N heapsort  Memory: 25kB
        Buffers: shared hit=703
        ->  Nested Loop  (cost=928.89..1554.71 rows=584 width=18) (actual time=1.327..4.698 rows=2332 loops=1)
              Join Filter: (ca.attempts_count < c.max_attempts_per_contact)
              Buffers: shared hit=703
              ->  Index Scan using campaigns_pkey on campaigns c  (cost=0.15..8.17 rows=1 width=12) (actual time=0.003..0.005 rows=1 loops=1)
                    Index Cond: (id = '2'::smallint)
                    Buffers: shared hit=2
              ->  Hash Join  (cost=928.74..1524.64 rows=1752 width=30) (actual time=1.323..4.531 rows=2332 loops=1)
                    Hash Cond: (ct.id = ca.contact_id)
                    Buffers: shared hit=701
                    ->  Seq Scan on contacts ct  (cost=0.00..551.00 rows=17100 width=8) (actual time=0.002..2.014 rows=17100 loops=1)
                          Filter: (NOT is_dnc)
                          Rows Removed by Filter: 2900
                          Buffers: shared hit=351
                    ->  Hash  (cost=903.13..903.13 rows=2049 width=38) (actual time=1.311..1.312 rows=2332 loops=1)
                          Buckets: 4096  Batches: 1  Memory Usage: 192kB
                          Buffers: shared hit=350
                          ->  Bitmap Heap Scan on campaign_assignments ca  (cost=68.95..903.13 rows=2049 width=38) (actual time=0.088..1.086 rows=2332 loops=1)
                                Recheck Cond: (campaign_id = '2'::smallint)
                                Filter: ((status = ANY ('{new,callback}'::assignment_status[])) AND ((locked_until IS NULL) OR (locked_until <= now())) AND ((next_call_at IS NULL) OR (next_call_at <= now())))
...
```

После:

```
Limit  (cost=38.16..44.58 rows=1 width=18) (actual time=0.087..0.088 rows=1 loops=1)
  Buffers: shared hit=96
  ->  Incremental Sort  (cost=38.16..3791.04 rows=584 width=18) (actual time=0.087..0.088 rows=1 loops=1)
        Sort Key: ca.priority DESC, ca.next_call_at NULLS FIRST, ca.id
        Presorted Key: ca.priority
        Full-sort Groups: 1  Sort Method: top-N heapsort  Average Memory: 25kB  Peak Memory: 25kB
        Buffers: shared hit=96
        ->  Nested Loop  (cost=0.72..3778.80 rows=584 width=18) (actual time=0.014..0.082 rows=23 loops=1)
              Buffers: shared hit=96
              ->  Nested Loop  (cost=0.44..3026.49 rows=683 width=26) (actual time=0.011..0.032 rows=23 loops=1)
                    Join Filter: (ca.attempts_count < c.max_attempts_per_contact)
                    Buffers: shared hit=27
                    ->  Index Scan using ix_opt_assignments_queue on campaign_assignments ca  (cost=0.29..2987.58 rows=2049 width=38) (actual time=0.007..0.024 rows=23 loops=1)
                          Index Cond: (campaign_id = '2'::smallint)
                          Filter: (((locked_until IS NULL) OR (locked_until <= now())) AND ((next_call_at IS NULL) OR (next_call_at <= now())))
                          Buffers: shared hit=25
                    ->  Materialize  (cost=0.15..8.17 rows=1 width=12) (actual time=0.000..0.000 rows=1 loops=23)
                          Buffers: shared hit=2
                          ->  Index Scan using campaigns_pkey on campaigns c  (cost=0.15..8.17 rows=1 width=12) (actual time=0.003..0.003 rows=1 loops=1)
                                Index Cond: (id = '2'::smallint)
                                Buffers: shared hit=2
              ->  Index Scan using contacts_pkey on contacts ct  (cost=0.29..1.10 rows=1 width=8) (actual time=0.002..0.002 rows=1 loops=23)
                    Index Cond: (id = ca.contact_id)
                    Filter: (NOT is_dnc)
                    Buffers: shared hit=69
...
```

### Звонки оператора за период

До:

```
GroupAggregate  (cost=1623.75..1623.81 rows=2 width=44) (actual time=0.871..0.877 rows=4 loops=1)
  Group Key: outcome
  Buffers: shared hit=770
  ->  Sort  (cost=1623.75..1623.76 rows=3 width=8) (actual time=0.863..0.866 rows=81 loops=1)
        Sort Key: outcome
        Sort Method: quicksort  Memory: 27kB
        Buffers: shared hit=770
        ->  Bitmap Heap Scan on calls cl  (cost=38.25..1623.73 rows=3 width=8) (actual time=0.527..0.854 rows=81 loops=1)
              Recheck Cond: (operator_id = '7'::smallint)
              Filter: ((started_at >= '2026-08-01 20:15:00+00'::timestamp with time zone) AND (started_at < '2026-08-08 20:15:00+00'::timestamp with time zone) AND ((outcome)::text = ANY ('{no_answer,busy,interested,rejected,callback_requested}'::text[])))
              Rows Removed by Filter: 2867
              Heap Blocks: exact=766
              Buffers: shared hit=770
              ->  Bitmap Index Scan on ix_calls_operator_id  (cost=0.00..38.24 rows=2927 width=0) (actual time=0.094..0.094 rows=2948 loops=1)
                    Index Cond: (operator_id = '7'::smallint)
                    Buffers: shared hit=4
Planning Time: 0.097 ms
Execution Time: 0.901 ms
```

После:

```
GroupAggregate  (cost=351.87..351.92 rows=2 width=44) (actual time=0.065..0.070 rows=4 loops=1)
  Group Key: outcome
  Buffers: shared hit=32
  ->  Sort  (cost=351.87..351.88 rows=3 width=8) (actual time=0.059..0.062 rows=81 loops=1)
        Sort Key: outcome
        Sort Method: quicksort  Memory: 27kB
        Buffers: shared hit=32
        ->  Bitmap Heap Scan on calls cl  (cost=5.79..351.84 rows=3 width=8) (actual time=0.017..0.051 rows=81 loops=1)
              Recheck Cond: ((operator_id = '7'::smallint) AND (started_at >= '2026-08-01 20:15:00+00'::timestamp with time zone) AND (started_at < '2026-08-08 20:15:00+00'::timestamp with time zone))
              Filter: ((outcome)::text = ANY ('{no_answer,busy,interested,rejected,callback_requested}'::text[]))
              Rows Removed by Filter: 31
              Heap Blocks: exact=29
              Buffers: shared hit=32
              ->  Bitmap Index Scan on ix_opt_calls_operator_started_outcome  (cost=0.00..5.79 rows=110 width=0) (actual time=0.010..0.011 rows=112 loops=1)
                    Index Cond: ((operator_id = '7'::smallint) AND (started_at >= '2026-08-01 20:15:00+00'::timestamp with time zone) AND (started_at < '2026-08-08 20:15:00+00'::timestamp with time zone))
                    Buffers: shared hit=3
Planning:
  Buffers: shared hit=1
Planning Time: 0.062 ms
Execution Time: 0.083 ms
```

### Поиск контакта по подстроке

До:

```
Nested Loop  (cost=0.28..684.20 rows=4 width=62) (actual time=0.009..17.154 rows=11 loops=1)
  Buffers: shared hit=384
  ->  Seq Scan on contacts ct  (cost=0.00..651.00 rows=4 width=49) (actual time=0.005..17.140 rows=11 loops=1)
        Filter: ((full_name ~~* '%нет-такого-имени%'::text) OR (phone ~~* '%0000001%'::text))
        Rows Removed by Filter: 19989
        Buffers: shared hit=351
  ->  Index Scan using companies_pkey on companies co  (cost=0.28..8.30 rows=1 width=29) (actual time=0.001..0.001 rows=1 loops=11)
        Index Cond: (id = ct.company_id)
        Buffers: shared hit=33
Planning:
  Buffers: shared hit=12
Planning Time: 0.195 ms
Execution Time: 17.170 ms
```

После:

```
Nested Loop  (cost=147.47..195.17 rows=4 width=62) (actual time=0.771..9.057 rows=11 loops=1)
  Buffers: shared hit=272
  ->  Bitmap Heap Scan on contacts ct  (cost=147.19..161.97 rows=4 width=49) (actual time=0.766..9.041 rows=11 loops=1)
        Recheck Cond: ((full_name ~~* '%нет-такого-имени%'::text) OR (phone ~~* '%0000001%'::text))
        Rows Removed by Index Recheck: 11108
        Heap Blocks: exact=195
        Buffers: shared hit=239
        ->  BitmapOr  (cost=147.19..147.19 rows=4 width=0) (actual time=0.748..0.749 rows=0 loops=1)
              Buffers: shared hit=44
              ->  Bitmap Index Scan on ix_opt_contacts_name_trgm  (cost=0.00..125.69 rows=2 width=0) (actual time=0.032..0.032 rows=0 loops=1)
                    Index Cond: (full_name ~~* '%нет-такого-имени%'::text)
                    Buffers: shared hit=31
              ->  Bitmap Index Scan on ix_opt_contacts_phone_trgm  (cost=0.00..21.50 rows=2 width=0) (actual time=0.715..0.715 rows=11119 loops=1)
                    Index Cond: (phone ~~* '%0000001%'::text)
                    Buffers: shared hit=13
  ->  Index Scan using companies_pkey on companies co  (cost=0.28..8.30 rows=1 width=29) (actual time=0.001..0.001 rows=1 loops=11)
        Index Cond: (id = ct.company_id)
        Buffers: shared hit=33
Planning:
  Buffers: shared hit=14
Planning Time: 0.245 ms
Execution Time: 9.083 ms
```

### Индустрия и статус + звонки

До:

```
GroupAggregate  (cost=197.09..1507.18 rows=1 width=59) (actual time=8.759..8.761 rows=1 loops=1)
  Buffers: shared hit=6416
  ->  Nested Loop  (cost=197.09..1483.88 rows=4658 width=31) (actual time=0.461..8.310 rows=9856 loops=1)
        Buffers: shared hit=6416
        ->  Hash Join  (cost=196.80..800.39 rows=832 width=27) (actual time=0.455..3.297 rows=1672 loops=1)
              Hash Cond: (ct.company_id = co.id)
              Buffers: shared hit=509
              ->  Seq Scan on contacts ct  (cost=0.00..551.00 rows=20000 width=16) (actual time=0.003..1.188 rows=20000 loops=1)
                    Buffers: shared hit=351
              ->  Hash  (cost=195.50..195.50 rows=104 width=27) (actual time=0.448..0.449 rows=209 loops=1)
                    Buckets: 1024  Batches: 1  Memory Usage: 18kB
                    Buffers: shared hit=158
                    ->  Seq Scan on companies co  (cost=0.00..195.50 rows=104 width=27) (actual time=0.004..0.426 rows=209 loops=1)
                          Filter: ((industry = 'IT'::text) AND (status = 'active_lead'::company_status))
                          Rows Removed by Filter: 2291
                          Buffers: shared hit=158
        ->  Index Scan using ix_calls_contact_id on calls cl  (cost=0.29..0.76 rows=6 width=20) (actual time=0.001..0.002 rows=6 loops=1672)
              Index Cond: (contact_id = ct.id)
              Filter: ((started_at >= '2026-05-01 08:30:00+00'::timestamp with time zone) AND (started_at < '2026-11-02 08:00:01+00'::timestamp with time zone))
              Buffers: shared hit=5907
Planning:
  Buffers: shared hit=28
Planning Time: 0.222 ms
Execution Time: 8.784 ms
```

После:

```
GroupAggregate  (cost=156.91..1471.99 rows=1 width=59) (actual time=8.551..8.553 rows=1 loops=1)
  Buffers: shared hit=6327
  ->  Nested Loop  (cost=156.91..1448.69 rows=4658 width=31) (actual time=0.105..8.099 rows=9856 loops=1)
        Buffers: shared hit=6327
        ->  Hash Join  (cost=156.62..760.21 rows=832 width=27) (actual time=0.101..2.756 rows=1672 loops=1)
              Hash Cond: (ct.company_id = co.id)
              Buffers: shared hit=413
              ->  Seq Scan on contacts ct  (cost=0.00..551.00 rows=20000 width=16) (actual time=0.002..1.258 rows=20000 loops=1)
                    Buffers: shared hit=351
              ->  Hash  (cost=155.32..155.32 rows=104 width=27) (actual time=0.095..0.096 rows=209 loops=1)
                    Buckets: 1024  Batches: 1  Memory Usage: 18kB
                    Buffers: shared hit=62
                    ->  Bitmap Heap Scan on companies co  (cost=5.35..155.32 rows=104 width=27) (actual time=0.018..0.077 rows=209 loops=1)
                          Recheck Cond: ((industry = 'IT'::text) AND (status = 'active_lead'::company_status))
                          Heap Blocks: exact=60
                          Buffers: shared hit=62
                          ->  Bitmap Index Scan on ix_opt_companies_industry_status  (cost=0.00..5.32 rows=104 width=0) (actual time=0.011..0.011 rows=209 loops=1)
                                Index Cond: ((industry = 'IT'::text) AND (status = 'active_lead'::company_status))
                                Buffers: shared hit=2
        ->  Index Scan using ix_calls_contact_id on calls cl  (cost=0.29..0.77 rows=6 width=20) (actual time=0.001..0.003 rows=6 loops=1672)
              Index Cond: (contact_id = ct.id)
              Filter: ((started_at >= '2026-05-01 08:30:00+00'::timestamp with time zone) AND (started_at < '2026-11-02 08:00:01+00'::timestamp with time zone))
              Buffers: shared hit=5914
Planning:
  Buffers: shared hit=31
...
```

