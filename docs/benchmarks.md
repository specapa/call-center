# Бенчмарки очереди и журнала звонков

Набор: 112000 строк в `calls`, 174998 строк в `call_steps`. Каждый запрос прогрет одним `EXPLAIN (ANALYZE, BUFFERS)`, в таблицу попал второй прогон.
Буферы — первая строка `Buffers` корневого узла (shared hit / read).
Время записи измерено на транзакции, которая откатывается: 2 000 `INSERT` в `calls` и `UPDATE` приоритета у 3 000 назначений.
Пользовательские триггеры `calls` на время вставки отключены, ограничения `CHECK` и `EXCLUDE` остаются.

| Запрос | Скан до | Скан после | Execution до, мс | Execution после, мс | Hit/Read до | Hit/Read после |
| --- | --- | --- | ---: | ---: | --- | --- |
| Следующий лид очереди | Nested Loop | Nested Loop | 4.09 | 0.18 | 702/0 | 95/0 |
| Звонки оператора за период | Bitmap Heap Scan | Bitmap Heap Scan | 0.93 | 0.09 | 770/0 | 32/0 |
| Поиск контакта по подстроке | Nested Loop | Nested Loop | 16.64 | 9.20 | 384/0 | 272/0 |
| Индустрия и статус + звонки | Nested Loop | Nested Loop | 8.14 | 8.46 | 6416/0 | 6327/0 |
| Глубина воронки скрипта | Seq Scan | Bitmap Heap Scan | 124.90 | 17.40 | 16728/0 | 7109/0 |

| Операция | До индексов, мс | После индексов, мс |
| --- | ---: | ---: |
| INSERT 2000 звонков | 162.7 | 192.3 |
| UPDATE 3000 назначений | 29.6 | 48.3 |

Индексы из `sql/performance_indexes.sql`:

- `ix_opt_assignments_queue` — частичный B-tree очереди `status IN ('new', 'callback')` с сортировкой по приоритету.
- `ix_opt_calls_operator_started_outcome` — журнал оператора за интервал и фильтр исхода.
- `ix_opt_calls_started_brin` — дешёвый BRIN по времени звонка для больших диапазонов.
- `ix_opt_calls_contact_started` — соединение компании с её звонками.
- `ix_opt_contacts_name_trgm` и `ix_opt_contacts_phone_trgm` — GIN `pg_trgm` для `ILIKE`.
- `ix_opt_companies_industry_status` — отбор компаний по индустрии и статусу.
- `ix_script_nodes_script_parent` — рекурсивный обход дерева скрипта от родителя.
- `ix_call_steps_node_call` — соединение узла с шагами звонков, которые через него прошли.

Частичный индекс очереди хранит только `new` и `callback` и уже отсортирован по `priority DESC`, поэтому захват лида не сортирует всю кампанию. Узкий интервал звонков оператора читается составным индексом `(operator_id, started_at, outcome)`, а не всеми звонками оператора через индекс внешнего ключа. `pg_trgm` нужен для `ILIKE '%фрагмент%'`: B-tree такой предикат не обслуживает. Отбор компаний по индустрии и статусу уходит с полного скана `companies` на bitmap-индекс. Плата видна на `UPDATE` назначений: частичный индекс очереди приходится поддерживать. Глубина воронки ищет шаги каждого узла отдельно: `OFFSET 0` не даёт слить это в хеш по всей `call_steps`, иначе индекс не выбирается из-за завышенной оценки рекурсивной CTE. Без `ix_call_steps_node_call` каждый из девяти узлов читает таблицу шагов последовательно, с индексом план переходит на bitmap по `node_id`. `script_nodes` на этом наборе — 144 строки, поэтому `ix_script_nodes_script_parent` план не меняет.

## Планы

### Следующий лид очереди

До:

```
Limit  (cost=1550.56..1550.56 rows=1 width=18) (actual time=4.061..4.063 rows=1 loops=1)
  Buffers: shared hit=702
  ->  Sort  (cost=1550.56..1552.02 rows=584 width=18) (actual time=4.060..4.062 rows=1 loops=1)
        Sort Key: ca.priority DESC, ca.next_call_at NULLS FIRST, ca.id
        Sort Method: top-N heapsort  Memory: 25kB
        Buffers: shared hit=702
        ->  Nested Loop  (cost=928.74..1547.64 rows=584 width=18) (actual time=1.143..3.892 rows=2332 loops=1)
              Join Filter: (ca.attempts_count < c.max_attempts_per_contact)
              Buffers: shared hit=702
              ->  Seq Scan on campaigns c  (cost=0.00..1.10 rows=1 width=12) (actual time=0.003..0.005 rows=1 loops=1)
                    Filter: (id = '2'::smallint)
                    Rows Removed by Filter: 7
                    Buffers: shared hit=1
              ->  Hash Join  (cost=928.74..1524.64 rows=1752 width=30) (actual time=1.138..3.729 rows=2332 loops=1)
                    Hash Cond: (ct.id = ca.contact_id)
                    Buffers: shared hit=701
                    ->  Seq Scan on contacts ct  (cost=0.00..551.00 rows=17100 width=8) (actual time=0.002..1.309 rows=17100 loops=1)
                          Filter: (NOT is_dnc)
                          Rows Removed by Filter: 2900
                          Buffers: shared hit=351
                    ->  Hash  (cost=903.13..903.13 rows=2049 width=38) (actual time=1.125..1.126 rows=2332 loops=1)
                          Buckets: 4096  Batches: 1  Memory Usage: 192kB
                          Buffers: shared hit=350
                          ->  Bitmap Heap Scan on campaign_assignments ca  (cost=68.95..903.13 rows=2049 width=38) (actual time=0.093..0.889 rows=2332 loops=1)
                                Recheck Cond: (campaign_id = '2'::smallint)
...
```

После:

```
Limit  (cost=37.94..44.35 rows=1 width=18) (actual time=0.160..0.162 rows=1 loops=1)
  Buffers: shared hit=95
  ->  Incremental Sort  (cost=37.94..3783.97 rows=584 width=18) (actual time=0.160..0.161 rows=1 loops=1)
        Sort Key: ca.priority DESC, ca.next_call_at NULLS FIRST, ca.id
        Presorted Key: ca.priority
        Full-sort Groups: 1  Sort Method: top-N heapsort  Average Memory: 25kB  Peak Memory: 25kB
        Buffers: shared hit=95
        ->  Nested Loop  (cost=0.57..3771.73 rows=584 width=18) (actual time=0.017..0.153 rows=23 loops=1)
              Buffers: shared hit=95
              ->  Nested Loop  (cost=0.29..3019.42 rows=683 width=26) (actual time=0.014..0.035 rows=23 loops=1)
                    Join Filter: (ca.attempts_count < c.max_attempts_per_contact)
                    Buffers: shared hit=26
                    ->  Index Scan using ix_opt_assignments_queue on campaign_assignments ca  (cost=0.29..2987.58 rows=2049 width=38) (actual time=0.008..0.025 rows=23 loops=1)
                          Index Cond: (campaign_id = '2'::smallint)
                          Filter: (((locked_until IS NULL) OR (locked_until <= now())) AND ((next_call_at IS NULL) OR (next_call_at <= now())))
                          Buffers: shared hit=25
                    ->  Materialize  (cost=0.00..1.10 rows=1 width=12) (actual time=0.000..0.000 rows=1 loops=23)
                          Buffers: shared hit=1
                          ->  Seq Scan on campaigns c  (cost=0.00..1.10 rows=1 width=12) (actual time=0.004..0.004 rows=1 loops=1)
                                Filter: (id = '2'::smallint)
                                Rows Removed by Filter: 1
                                Buffers: shared hit=1
              ->  Index Scan using contacts_pkey on contacts ct  (cost=0.29..1.10 rows=1 width=8) (actual time=0.005..0.005 rows=1 loops=23)
                    Index Cond: (id = ca.contact_id)
                    Filter: (NOT is_dnc)
...
```

### Звонки оператора за период

До:

```
GroupAggregate  (cost=1632.93..1632.98 rows=2 width=44) (actual time=0.904..0.909 rows=4 loops=1)
  Group Key: outcome
  Buffers: shared hit=770
  ->  Sort  (cost=1632.93..1632.93 rows=3 width=8) (actual time=0.896..0.899 rows=81 loops=1)
        Sort Key: outcome
        Sort Method: quicksort  Memory: 27kB
        Buffers: shared hit=770
        ->  Bitmap Heap Scan on calls cl  (cost=33.02..1632.90 rows=3 width=8) (actual time=0.576..0.888 rows=81 loops=1)
              Recheck Cond: (operator_id = '7'::smallint)
              Filter: ((started_at >= '2026-08-01 20:15:00+00'::timestamp with time zone) AND (started_at < '2026-08-08 20:15:00+00'::timestamp with time zone) AND ((outcome)::text = ANY ('{no_answer,busy,interested,rejected,callback_requested}'::text[])))
              Rows Removed by Filter: 2867
              Heap Blocks: exact=766
              Buffers: shared hit=770
              ->  Bitmap Index Scan on ix_calls_operator_id  (cost=0.00..33.01 rows=2763 width=0) (actual time=0.086..0.086 rows=2948 loops=1)
                    Index Cond: (operator_id = '7'::smallint)
                    Buffers: shared hit=4
Planning Time: 0.056 ms
Execution Time: 0.925 ms
```

После:

```
GroupAggregate  (cost=357.59..357.65 rows=2 width=44) (actual time=0.064..0.069 rows=4 loops=1)
  Group Key: outcome
  Buffers: shared hit=32
  ->  Sort  (cost=357.59..357.60 rows=3 width=8) (actual time=0.057..0.060 rows=81 loops=1)
        Sort Key: outcome
        Sort Method: quicksort  Memory: 27kB
        Buffers: shared hit=32
        ->  Bitmap Heap Scan on calls cl  (cost=5.83..357.57 rows=3 width=8) (actual time=0.015..0.049 rows=81 loops=1)
              Recheck Cond: ((operator_id = '7'::smallint) AND (started_at >= '2026-08-01 20:15:00+00'::timestamp with time zone) AND (started_at < '2026-08-08 20:15:00+00'::timestamp with time zone))
              Filter: ((outcome)::text = ANY ('{no_answer,busy,interested,rejected,callback_requested}'::text[]))
              Rows Removed by Filter: 31
              Heap Blocks: exact=29
              Buffers: shared hit=32
              ->  Bitmap Index Scan on ix_opt_calls_operator_started_outcome  (cost=0.00..5.83 rows=113 width=0) (actual time=0.009..0.010 rows=112 loops=1)
                    Index Cond: ((operator_id = '7'::smallint) AND (started_at >= '2026-08-01 20:15:00+00'::timestamp with time zone) AND (started_at < '2026-08-08 20:15:00+00'::timestamp with time zone))
                    Buffers: shared hit=3
Planning:
  Buffers: shared hit=1
Planning Time: 0.068 ms
Execution Time: 0.085 ms
```

### Поиск контакта по подстроке

До:

```
Nested Loop  (cost=0.28..684.20 rows=4 width=62) (actual time=0.011..16.615 rows=11 loops=1)
  Buffers: shared hit=384
  ->  Seq Scan on contacts ct  (cost=0.00..651.00 rows=4 width=49) (actual time=0.006..16.600 rows=11 loops=1)
        Filter: ((full_name ~~* '%нет-такого-имени%'::text) OR (phone ~~* '%0000001%'::text))
        Rows Removed by Filter: 19989
        Buffers: shared hit=351
  ->  Index Scan using companies_pkey on companies co  (cost=0.28..8.30 rows=1 width=29) (actual time=0.001..0.001 rows=1 loops=11)
        Index Cond: (id = ct.company_id)
        Buffers: shared hit=33
Planning:
  Buffers: shared hit=12
Planning Time: 0.261 ms
Execution Time: 16.636 ms
```

После:

```
Nested Loop  (cost=147.47..195.17 rows=4 width=62) (actual time=0.777..9.173 rows=11 loops=1)
  Buffers: shared hit=272
  ->  Bitmap Heap Scan on contacts ct  (cost=147.19..161.97 rows=4 width=49) (actual time=0.773..9.158 rows=11 loops=1)
        Recheck Cond: ((full_name ~~* '%нет-такого-имени%'::text) OR (phone ~~* '%0000001%'::text))
        Rows Removed by Index Recheck: 11108
        Heap Blocks: exact=195
        Buffers: shared hit=239
        ->  BitmapOr  (cost=147.19..147.19 rows=4 width=0) (actual time=0.755..0.755 rows=0 loops=1)
              Buffers: shared hit=44
              ->  Bitmap Index Scan on ix_opt_contacts_name_trgm  (cost=0.00..125.69 rows=2 width=0) (actual time=0.036..0.036 rows=0 loops=1)
                    Index Cond: (full_name ~~* '%нет-такого-имени%'::text)
                    Buffers: shared hit=31
              ->  Bitmap Index Scan on ix_opt_contacts_phone_trgm  (cost=0.00..21.50 rows=2 width=0) (actual time=0.719..0.719 rows=11119 loops=1)
                    Index Cond: (phone ~~* '%0000001%'::text)
                    Buffers: shared hit=13
  ->  Index Scan using companies_pkey on companies co  (cost=0.28..8.30 rows=1 width=29) (actual time=0.001..0.001 rows=1 loops=11)
        Index Cond: (id = ct.company_id)
        Buffers: shared hit=33
Planning:
  Buffers: shared hit=14
Planning Time: 0.241 ms
Execution Time: 9.196 ms
```

### Индустрия и статус + звонки

До:

```
GroupAggregate  (cost=197.09..1507.18 rows=1 width=59) (actual time=8.111..8.113 rows=1 loops=1)
  Buffers: shared hit=6416
  ->  Nested Loop  (cost=197.09..1483.88 rows=4658 width=31) (actual time=0.353..7.669 rows=9856 loops=1)
        Buffers: shared hit=6416
        ->  Hash Join  (cost=196.80..800.39 rows=832 width=27) (actual time=0.348..2.626 rows=1672 loops=1)
              Hash Cond: (ct.company_id = co.id)
              Buffers: shared hit=509
              ->  Seq Scan on contacts ct  (cost=0.00..551.00 rows=20000 width=16) (actual time=0.004..0.910 rows=20000 loops=1)
                    Buffers: shared hit=351
              ->  Hash  (cost=195.50..195.50 rows=104 width=27) (actual time=0.340..0.340 rows=209 loops=1)
                    Buckets: 1024  Batches: 1  Memory Usage: 18kB
                    Buffers: shared hit=158
                    ->  Seq Scan on companies co  (cost=0.00..195.50 rows=104 width=27) (actual time=0.005..0.319 rows=209 loops=1)
                          Filter: ((industry = 'IT'::text) AND (status = 'active_lead'::company_status))
                          Rows Removed by Filter: 2291
                          Buffers: shared hit=158
        ->  Index Scan using ix_calls_contact_id on calls cl  (cost=0.29..0.76 rows=6 width=20) (actual time=0.001..0.003 rows=6 loops=1672)
              Index Cond: (contact_id = ct.id)
              Filter: ((started_at >= '2026-05-01 08:30:00+00'::timestamp with time zone) AND (started_at < '2026-11-02 08:00:01+00'::timestamp with time zone))
              Buffers: shared hit=5907
Planning:
  Buffers: shared hit=28
Planning Time: 0.347 ms
Execution Time: 8.141 ms
```

После:

```
GroupAggregate  (cost=156.91..1471.99 rows=1 width=59) (actual time=8.427..8.429 rows=1 loops=1)
  Buffers: shared hit=6327
  ->  Nested Loop  (cost=156.91..1448.69 rows=4658 width=31) (actual time=0.105..7.873 rows=9856 loops=1)
        Buffers: shared hit=6327
        ->  Hash Join  (cost=156.62..760.21 rows=832 width=27) (actual time=0.101..2.617 rows=1672 loops=1)
              Hash Cond: (ct.company_id = co.id)
              Buffers: shared hit=413
              ->  Seq Scan on contacts ct  (cost=0.00..551.00 rows=20000 width=16) (actual time=0.002..0.916 rows=20000 loops=1)
                    Buffers: shared hit=351
              ->  Hash  (cost=155.32..155.32 rows=104 width=27) (actual time=0.097..0.098 rows=209 loops=1)
                    Buckets: 1024  Batches: 1  Memory Usage: 18kB
                    Buffers: shared hit=62
                    ->  Bitmap Heap Scan on companies co  (cost=5.35..155.32 rows=104 width=27) (actual time=0.016..0.079 rows=209 loops=1)
                          Recheck Cond: ((industry = 'IT'::text) AND (status = 'active_lead'::company_status))
                          Heap Blocks: exact=60
                          Buffers: shared hit=62
                          ->  Bitmap Index Scan on ix_opt_companies_industry_status  (cost=0.00..5.32 rows=104 width=0) (actual time=0.010..0.010 rows=209 loops=1)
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

### Глубина воронки скрипта

До:

```
Sort  (cost=656113.11..656113.51 rows=161 width=12) (actual time=124.205..124.208 rows=5 loops=1)
  Sort Key: tree.depth
  Sort Method: quicksort  Memory: 25kB
  Buffers: shared hit=16728
  CTE tree
    ->  Recursive Union  (cost=0.00..72.46 rows=161 width=12) (actual time=69.606..75.739 rows=9 loops=1)
          Buffers: shared hit=24
          ->  Seq Scan on script_nodes  (cost=0.00..5.80 rows=1 width=12) (actual time=69.603..69.609 rows=1 loops=1)
                Filter: ((parent_node_id IS NULL) AND (script_id = '12'::smallint))
                Rows Removed by Filter: 143
                Buffers: shared hit=4
          ->  Hash Join  (cost=0.33..6.50 rows=16 width=12) (actual time=1.202..1.214 rows=2 loops=5)
                Hash Cond: (n.parent_node_id = tree_1.id)
                Buffers: shared hit=20
                ->  Seq Scan on script_nodes n  (cost=0.00..5.44 rows=144 width=16) (actual time=0.003..0.015 rows=144 loops=5)
                      Buffers: shared hit=20
                ->  Hash  (cost=0.20..0.20 rows=10 width=12) (actual time=1.175..1.175 rows=2 loops=5)
                      Buckets: 1024  Batches: 1  Memory Usage: 9kB
                      ->  WorkTable Scan on tree tree_1  (cost=0.00..0.20 rows=10 width=12) (actual time=1.171..1.172 rows=2 loops=5)
  ->  HashAggregate  (cost=656033.14..656034.75 rows=161 width=12) (actual time=124.197..124.199 rows=5 loops=1)
        Group Key: tree.depth
        Batches: 1  Memory Usage: 40kB
        Buffers: shared hit=16728
        ->  Nested Loop  (cost=0.00..654356.32 rows=335363 width=12) (actual time=69.626..122.760 rows=20066 loops=1)
              Buffers: shared hit=16728
...
```

После:

```
Sort  (cost=330643.46..330643.87 rows=161 width=12) (actual time=16.857..16.860 rows=5 loops=1)
  Sort Key: tree.depth
  Sort Method: quicksort  Memory: 25kB
  Buffers: shared hit=7109
  CTE tree
    ->  Recursive Union  (cost=0.00..72.46 rows=161 width=12) (actual time=5.648..6.581 rows=9 loops=1)
          Buffers: shared hit=24
          ->  Seq Scan on script_nodes  (cost=0.00..5.80 rows=1 width=12) (actual time=5.646..5.651 rows=1 loops=1)
                Filter: ((parent_node_id IS NULL) AND (script_id = '12'::smallint))
                Rows Removed by Filter: 143
                Buffers: shared hit=4
          ->  Hash Join  (cost=0.33..6.50 rows=16 width=12) (actual time=0.175..0.182 rows=2 loops=5)
                Hash Cond: (n.parent_node_id = tree_1.id)
                Buffers: shared hit=20
                ->  Seq Scan on script_nodes n  (cost=0.00..5.44 rows=144 width=16) (actual time=0.001..0.010 rows=144 loops=5)
                      Buffers: shared hit=20
                ->  Hash  (cost=0.20..0.20 rows=10 width=12) (actual time=0.158..0.158 rows=2 loops=5)
                      Buckets: 1024  Batches: 1  Memory Usage: 9kB
                      ->  WorkTable Scan on tree tree_1  (cost=0.00..0.20 rows=10 width=12) (actual time=0.156..0.156 rows=2 loops=5)
  ->  HashAggregate  (cost=330563.49..330565.10 rows=161 width=12) (actual time=16.852..16.853 rows=5 loops=1)
        Group Key: tree.depth
        Batches: 1  Memory Usage: 40kB
        Buffers: shared hit=7109
        ->  Nested Loop  (cost=52.56..328886.68 rows=335363 width=12) (actual time=6.050..15.086 rows=20066 loops=1)
              Buffers: shared hit=7109
...
```

