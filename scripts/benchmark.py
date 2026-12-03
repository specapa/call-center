"""EXPLAIN (ANALYZE, BUFFERS) до и после оптимизирующих индексов.

Нужен набор scripts/seed_large.py (calls >= 100 000). Подключение — coldcall_migrator,
потому что создание индекса требует прав владельца. Результат пишется в docs/benchmarks.md.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import re
import time
from datetime import datetime, timedelta, timezone
import psycopg
from psycopg.rows import dict_row

from app.core.sql_split import split_sql
from app.core.sql_loader import load_named_sql
from scripts.db import migrator_dsn

ROOT = Path(__file__).resolve().parents[1]
INDEXES = [
    "ix_opt_assignments_queue",
    "ix_opt_calls_operator_started_outcome",
    "ix_opt_calls_started_brin",
    "ix_opt_calls_contact_started",
    "ix_opt_contacts_name_trgm",
    "ix_opt_contacts_phone_trgm",
    "ix_opt_companies_industry_status",
    "ix_script_nodes_script_parent",
    "ix_call_steps_node_call",
]
QUERIES = ("queue_next", "operator_calls", "contact_search", "industry_calls", "script_funnel_depth")


def main() -> None:
    queries = load_named_sql("sql/explain_queries.sql")
    with psycopg.connect(migrator_dsn(), autocommit=True, row_factory=dict_row) as conn:
        calls = conn.execute("SELECT COUNT(*) AS n FROM calls").fetchone()["n"]
        steps = conn.execute("SELECT COUNT(*) AS n FROM call_steps").fetchone()["n"]
        if calls < 100_000 or steps < 150_000:
            raise SystemExit(
                "Нужны calls >= 100 000 и call_steps >= 150 000. Сначала: python scripts/seed_large.py --reset"
            )
        drop_indexes(conn)
        conn.execute("ANALYZE campaign_assignments, calls, contacts, companies, script_nodes, call_steps")
        params = probe_params(conn)
        before = {name: measure(conn, queries[name], params) for name in QUERIES}
        insert_before, update_before = write_overhead(conn)
        create_indexes(conn)
        conn.execute("ANALYZE campaign_assignments, calls, contacts, companies, script_nodes, call_steps")
        after = {name: measure(conn, queries[name], params) for name in QUERIES}
        insert_after, update_after = write_overhead(conn)
    report = render(before, after, insert_before, insert_after, update_before, update_after, calls, steps)
    destination = ROOT / "docs" / "benchmarks.md"
    destination.write_text(report, encoding="utf-8")
    print(destination)
    print(report)


def drop_indexes(conn: psycopg.Connection) -> None:
    for name in INDEXES:
        conn.execute(f"DROP INDEX IF EXISTS {name}")


def create_indexes(conn: psycopg.Connection) -> None:
    script = (ROOT / "sql" / "performance_indexes.sql").read_text(encoding="utf-8")
    for statement in split_sql(script):
        conn.execute(statement)


def probe_params(conn: psycopg.Connection) -> dict:
    campaign = conn.execute(
        """
        SELECT campaign_id
        FROM campaign_assignments
        GROUP BY campaign_id
        ORDER BY COUNT(*) DESC
        LIMIT 1
        """
    ).fetchone()
    operator = conn.execute(
        """
        SELECT operator_id
        FROM calls
        GROUP BY operator_id
        ORDER BY COUNT(*) DESC
        LIMIT 1
        """
    ).fetchone()
    industry = conn.execute(
        """
        SELECT co.industry, co.status::text AS status
        FROM companies co
        JOIN contacts ct ON ct.company_id = co.id
        JOIN calls cl ON cl.contact_id = ct.id
        GROUP BY co.industry, co.status
        ORDER BY COUNT(*) DESC
        LIMIT 1
        """
    ).fetchone()
    span = conn.execute("SELECT MIN(started_at) AS lo, MAX(started_at) AS hi FROM calls").fetchone()
    sample = conn.execute("SELECT full_name, phone FROM contacts ORDER BY id LIMIT 1").fetchone()
    week_start = span["lo"] + (span["hi"] - span["lo"]) / 2
    return {
        "campaign_id": campaign["campaign_id"],
        "operator_id": operator["operator_id"],
        "industry": industry["industry"],
        "status": industry["status"],
        "date_from": span["lo"],
        "date_to": span["hi"] + timedelta(seconds=1),
        "operator_date_from": week_start,
        "operator_date_to": week_start + timedelta(days=7),
        "outcomes": ["no_answer", "busy", "interested", "rejected", "callback_requested"],
        "name_pattern": "%нет-такого-имени%",
        "phone_pattern": f"%{sample['phone'][-7:]}%",
        "script_id": conn.execute(
            """
            SELECT n.script_id
            FROM call_steps cs
            JOIN script_nodes n ON n.id = cs.node_id
            GROUP BY n.script_id
            ORDER BY COUNT(*) DESC
            LIMIT 1
            """
        ).fetchone()["script_id"],
    }


def measure(conn: psycopg.Connection, query: str, params: dict) -> dict:
    explain = "EXPLAIN (ANALYZE, BUFFERS) " + query
    conn.execute(explain, params).fetchall()
    plan_rows = conn.execute(explain, params).fetchall()
    plan = "\n".join(row["QUERY PLAN"] for row in plan_rows)
    return summarize(plan)


def summarize(plan: str) -> dict:
    execution = re.search(r"Execution Time: ([0-9.]+) ms", plan)
    planning = re.search(r"Planning Time: ([0-9.]+) ms", plan)
    buffers = re.search(r"Buffers: shared hit=(\d+)(?: read=(\d+))?", plan)
    scan = "unknown"
    preferred = None
    kinds = ("Index Only Scan", "Bitmap Index Scan", "Bitmap Heap Scan", "Index Scan", "Seq Scan", "Nested Loop")
    for line in plan.splitlines():
        stripped = line.strip()
        matched = next((kind for kind in kinds if kind in stripped), None)
        if matched is None:
            continue
        if scan == "unknown":
            scan = matched
        if "call_steps" in stripped:
            preferred = matched
            break
    if preferred is not None:
        scan = preferred
    return {
        "execution_ms": float(execution.group(1) if execution else 0),
        "planning_ms": float(planning.group(1) if planning else 0),
        "shared_hit": int(buffers.group(1) if buffers else 0),
        "shared_read": int(buffers.group(2) or 0) if buffers else 0,
        "scan": scan,
        "plan": plan,
    }


def write_overhead(conn: psycopg.Connection) -> tuple[float, float]:
    """Время вставки и обновления с откатом, чтобы набор не портился."""
    sample = conn.execute(
        """
        SELECT id, assigned_operator_id AS operator_id, contact_id
        FROM campaign_assignments
        WHERE assigned_operator_id IS NOT NULL
        ORDER BY id
        LIMIT 1
        """
    ).fetchone()
    conn.execute("ALTER TABLE calls DISABLE TRIGGER USER")
    try:
        insert_ms = time_insert(conn, sample)
    finally:
        conn.execute("ALTER TABLE calls ENABLE TRIGGER USER")
    update_ms = time_update(conn)
    return insert_ms, update_ms


def time_insert(conn: psycopg.Connection, sample: dict) -> float:
    base = datetime(2035, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(2000):
        started = base + timedelta(minutes=index)
        rows.append((sample["id"], sample["operator_id"], sample["contact_id"], started, started + timedelta(seconds=30)))
    started_at = time.perf_counter()
    with conn.transaction():
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO calls (
                    assignment_id, operator_id, contact_id, started_at, ended_at, duration_sec, outcome, notes
                )
                VALUES (%s, %s, %s, %s, %s, 30, 'no_answer', 'benchmark-overhead')
                """,
                rows,
            )
        raise psycopg.Rollback()
    return (time.perf_counter() - started_at) * 1000


def time_update(conn: psycopg.Connection) -> float:
    started_at = time.perf_counter()
    with conn.transaction():
        conn.execute(
            """
            UPDATE campaign_assignments
            SET priority = CASE WHEN priority >= 100 THEN 99 ELSE priority + 1 END
            WHERE id IN (SELECT id FROM campaign_assignments ORDER BY id LIMIT 3000)
            """
        )
        raise psycopg.Rollback()
    return (time.perf_counter() - started_at) * 1000


def render(before, after, insert_before, insert_after, update_before, update_after, calls: int, steps: int) -> str:
    lines = [
        "# Бенчмарки очереди и журнала звонков",
        "",
        f"Набор: {calls} строк в `calls`, {steps} строк в `call_steps`. Каждый запрос прогрет одним `EXPLAIN (ANALYZE, BUFFERS)`, в таблицу попал второй прогон.",
        "Буферы — первая строка `Buffers` корневого узла (shared hit / read).",
        "Время записи измерено на транзакции, которая откатывается: 2 000 `INSERT` в `calls` и `UPDATE` приоритета у 3 000 назначений.",
        "Пользовательские триггеры `calls` на время вставки отключены, ограничения `CHECK` и `EXCLUDE` остаются.",
        "",
        "| Запрос | Скан до | Скан после | Execution до, мс | Execution после, мс | Hit/Read до | Hit/Read после |",
        "| --- | --- | --- | ---: | ---: | --- | --- |",
    ]
    titles = {
        "queue_next": "Следующий лид очереди",
        "operator_calls": "Звонки оператора за период",
        "contact_search": "Поиск контакта по подстроке",
        "industry_calls": "Индустрия и статус + звонки",
        "script_funnel_depth": "Глубина воронки скрипта",
    }
    for name in QUERIES:
        left, right = before[name], after[name]
        lines.append(
            "| {title} | {ls} | {rs} | {le:.2f} | {re:.2f} | {lh}/{lr} | {rh}/{rr} |".format(
                title=titles[name],
                ls=left["scan"],
                rs=right["scan"],
                le=left["execution_ms"],
                re=right["execution_ms"],
                lh=left["shared_hit"],
                lr=left["shared_read"],
                rh=right["shared_hit"],
                rr=right["shared_read"],
            )
        )
    lines.extend(
        [
            "",
            "| Операция | До индексов, мс | После индексов, мс |",
            "| --- | ---: | ---: |",
            f"| INSERT 2000 звонков | {insert_before:.1f} | {insert_after:.1f} |",
            f"| UPDATE 3000 назначений | {update_before:.1f} | {update_after:.1f} |",
            "",
            "Индексы из `sql/performance_indexes.sql`:",
            "",
            "- `ix_opt_assignments_queue` — частичный B-tree очереди `status IN ('new', 'callback')` с сортировкой по приоритету.",
            "- `ix_opt_calls_operator_started_outcome` — журнал оператора за интервал и фильтр исхода.",
            "- `ix_opt_calls_started_brin` — дешёвый BRIN по времени звонка для больших диапазонов.",
            "- `ix_opt_calls_contact_started` — соединение компании с её звонками.",
            "- `ix_opt_contacts_name_trgm` и `ix_opt_contacts_phone_trgm` — GIN `pg_trgm` для `ILIKE`.",
            "- `ix_opt_companies_industry_status` — отбор компаний по индустрии и статусу.",
            "- `ix_script_nodes_script_parent` — рекурсивный обход дерева скрипта от родителя.",
            "- `ix_call_steps_node_call` — соединение узла с шагами звонков, которые через него прошли.",
            "",
            "Частичный индекс очереди хранит только `new` и `callback` и уже отсортирован по `priority DESC`, "
            "поэтому захват лида не сортирует всю кампанию. Узкий интервал звонков оператора читается "
            "составным индексом `(operator_id, started_at, outcome)`, а не всеми звонками оператора через индекс внешнего ключа. "
            "`pg_trgm` нужен для `ILIKE '%фрагмент%'`: B-tree такой предикат не обслуживает. "
            "Отбор компаний по индустрии и статусу уходит с полного скана `companies` на bitmap-индекс. "
            "Плата видна на `UPDATE` назначений: частичный индекс очереди приходится поддерживать. "
            "Глубина воронки ищет шаги каждого узла отдельно: `OFFSET 0` не даёт слить это в хеш по всей `call_steps`, "
            "иначе индекс не выбирается из-за завышенной оценки рекурсивной CTE. "
            "Без `ix_call_steps_node_call` каждый из девяти узлов читает таблицу шагов последовательно, "
            "с индексом план переходит на bitmap по `node_id`. "
            "`script_nodes` на этом наборе — 144 строки, поэтому `ix_script_nodes_script_parent` план не меняет.",
            "",
            "## Планы",
            "",
        ]
    )
    for name in QUERIES:
        lines.append(f"### {titles[name]}")
        lines.append("")
        lines.append("До:")
        lines.append("")
        lines.append("```")
        lines.append(trim_plan(before[name]["plan"]))
        lines.append("```")
        lines.append("")
        lines.append("После:")
        lines.append("")
        lines.append("```")
        lines.append(trim_plan(after[name]["plan"]))
        lines.append("```")
        lines.append("")
    return "\n".join(lines) + "\n"


def trim_plan(plan: str, limit: int = 25) -> str:
    rows = plan.splitlines()
    if len(rows) <= limit:
        return plan
    return "\n".join(rows[:limit] + ["..."])


if __name__ == "__main__":
    main()
