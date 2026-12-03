"""Набор для EXPLAIN: контакты >= 20 000, назначения >= 30 000, звонки >= 100 000, шаги >= 150 000.

У звонков no_answer и busy шаги пишутся только на каждом третьем, иначе ранние
попытки без разговора не добирают 150 000 строк. Остальные исходы получают
2–5 шагов по дереву скрипта.

Триггеры на время COPY отключаются (это может сделать только владелец таблиц,
роль coldcall_migrator), затем attempts_count и статусы пересчитываются пакетом.

    python scripts/seed_large.py --reset
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from itertools import islice

import psycopg

from app.domain.regions import FEDERAL_DISTRICTS, federal_district, timezone_for_region
from scripts.db import migrator_dsn
from scripts.script_tree import insert_tree, path_keys, step_times

UTC = timezone.utc
RNG = random.Random(42)
REGIONS = list(FEDERAL_DISTRICTS)
INDUSTRIES = ["IT", "Финансы", "Ритейл", "Производство", "Логистика", "Медицина"]
EARLY = ("no_answer", "busy", "voicemail")


def reset(conn: psycopg.Connection) -> None:
    conn.execute(
        """
        TRUNCATE TABLE
            audit_log, batch_import_errors, batch_import_jobs,
            call_steps, deals, calls, script_nodes, campaign_assignments, contact_tags,
            scripts, campaigns, contacts, companies, tags,
            operator_profiles, operators
        RESTART IDENTITY CASCADE
        """
    )


def copy_rows(conn: psycopg.Connection, sql: str, rows) -> None:
    with conn.cursor() as cur:
        with cur.copy(sql) as copy:
            for row in rows:
                copy.write_row(row)


def disable_triggers(conn: psycopg.Connection) -> None:
    for table in ("calls", "campaign_assignments", "contacts", "deals"):
        conn.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")


def enable_triggers(conn: psycopg.Connection) -> None:
    for table in ("calls", "campaign_assignments", "contacts", "deals"):
        conn.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    started = time.perf_counter()
    with psycopg.connect(migrator_dsn()) as conn:
        if args.reset:
            reset(conn)
        else:
            count = conn.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
            if count:
                print("В calls уже есть строки. Запустите с --reset.")
                return
        disable_triggers(conn)
        build(conn)
        reconcile(conn)
        enable_triggers(conn)
        conn.execute(
            """
            INSERT INTO deals (call_id, company_id, contact_id, operator_id, amount, stage)
            SELECT
                cl.id,
                ct.company_id,
                cl.contact_id,
                cl.operator_id,
                (12000 + (cl.id % 70) * 900)::numeric(12, 2),
                (ARRAY['qualified', 'proposal', 'won', 'lost'])[1 + (cl.id % 4)]::deal_stage
            FROM calls cl
            JOIN contacts ct ON ct.id = cl.contact_id
            WHERE cl.outcome = 'interested'
            """
        )
        conn.execute("SELECT fn_recalculate_lead_scores()")
        conn.execute("SELECT fn_refresh_campaign_performance()")
        conn.execute(
            "ANALYZE operators, companies, contacts, campaign_assignments, calls, deals, script_nodes, call_steps"
        )
        conn.commit()
        counts = dict(
            conn.execute(
                """
                SELECT 'operators' AS t, COUNT(*) FROM operators
                UNION ALL SELECT 'companies', COUNT(*) FROM companies
                UNION ALL SELECT 'contacts', COUNT(*) FROM contacts
                UNION ALL SELECT 'campaign_assignments', COUNT(*) FROM campaign_assignments
                UNION ALL SELECT 'calls', COUNT(*) FROM calls
                UNION ALL SELECT 'deals', COUNT(*) FROM deals
                UNION ALL SELECT 'call_steps', COUNT(*) FROM call_steps
                """
            ).fetchall()
        )
    elapsed = time.perf_counter() - started
    for name, value in counts.items():
        print(f"{name:24} {value}")
    total = sum(counts.values())
    print(f"ключевых строк {total}, {elapsed:.1f} с")
    if (
        counts["contacts"] < 20000
        or counts["campaign_assignments"] < 30000
        or counts["calls"] < 100000
        or counts["call_steps"] < 150000
    ):
        raise SystemExit("Набор меньше требуемого объёма")


def build(conn: psycopg.Connection) -> None:
    hired = datetime(2024, 1, 15, tzinfo=UTC).date()
    copy_rows(
        conn,
        "COPY operators (full_name, email, role, daily_call_quota, is_active, hired_at) FROM STDIN",
        (
            (
                f"Оператор {index}",
                f"load{index}@coldcall.example",
                ("junior", "senior", "supervisor")[index % 3],
                80,
                True,
                hired,
            )
            for index in range(1, 41)
        ),
    )
    copy_rows(
        conn,
        """
        COPY operator_profiles (operator_id, sip_extension, work_shift, timezone, max_concurrent_locks)
        FROM STDIN
        """,
        (
            (index, f"{2000 + index:04d}", "day", "Europe/Moscow", 2)
            for index in range(1, 41)
        ),
    )
    copy_rows(
        conn,
        """
        COPY companies (inn, name, industry, region, federal_district, timezone, status)
        FROM STDIN
        """,
        company_rows(),
    )
    copy_rows(
        conn,
        """
        COPY contacts (company_id, full_name, position, phone, is_dnc, dnc_reason, dnc_at)
        FROM STDIN
        """,
        contact_rows(),
    )
    copy_rows(
        conn,
        "COPY tags (name, category) FROM STDIN",
        ((f"segment-{index}", "segment") for index in range(1, 21)),
    )
    copy_rows(
        conn,
        "COPY contact_tags (contact_id, tag_id) FROM STDIN",
        ((index, (index % 20) + 1) for index in range(1, 20001)),
    )
    campaign_started = datetime(2026, 5, 1, tzinfo=UTC).date()
    copy_rows(
        conn,
        """
        COPY campaigns (name, description, start_date, status, max_attempts_per_contact, target_conversions)
        FROM STDIN
        """,
        (
            (
                f"Нагрузка {index}",
                "Кампания для нагрузочного разбора планов.",
                campaign_started,
                "active" if index < 8 else "draft",
                5,
                100,
            )
            for index in range(1, 9)
        ),
    )
    scripts = []
    for campaign_id in range(1, 9):
        scripts.append((campaign_id, 1, "Базовый", "Короткое представление компании и вопрос о текущем поставщике.", False))
        scripts.append(
            (
                campaign_id,
                2,
                "Активный",
                "Уточняем интерес и предлагаем следующий шаг, если собеседник не против.",
                campaign_id < 8,
            )
        )
    copy_rows(
        conn,
        "COPY scripts (campaign_id, version, title, body, is_active) FROM STDIN",
        scripts,
    )
    node_index = {
        row[0]: insert_tree(conn, row[0])
        for row in conn.execute("SELECT id FROM scripts ORDER BY id").fetchall()
    }
    copy_rows(
        conn,
        """
        COPY campaign_assignments (campaign_id, contact_id, assigned_operator_id, status, priority, attempts_count)
        FROM STDIN
        """,
        assignment_rows(),
    )
    pending_calls = conn.execute(
        """
        SELECT id, campaign_id, contact_id, assigned_operator_id
        FROM campaign_assignments
        WHERE status = 'new'
        ORDER BY id
        """
    ).fetchall()
    copy_rows(
        conn,
        """
        COPY calls (
            assignment_id, operator_id, contact_id, script_id,
            started_at, ended_at, duration_sec, outcome, notes
        )
        FROM STDIN
        """,
        call_rows(pending_calls),
    )
    copy_call_steps(conn, node_index)


def company_rows():
    for index in range(1, 2501):
        region = REGIONS[(index - 1) % len(REGIONS)]
        yield (
            f"{2000000000 + index:010d}",
            f"Нагрузка {index}",
            INDUSTRIES[(index - 1) % len(INDUSTRIES)],
            region,
            federal_district(region),
            timezone_for_region(region),
            ("prospect", "active_lead", "customer", "churned")[index % 4],
        )


def contact_rows():
    dnc_at = datetime(2026, 4, 1, tzinfo=UTC)
    for index in range(1, 20001):
        is_dnc = index % 20 == 0
        yield (
            ((index - 1) % 2500) + 1,
            f"Контакт {index}",
            "Менеджер",
            f"+7{9100000000 + index:010d}",
            is_dnc,
            "Отказ до обзвона" if is_dnc else None,
            dnc_at if is_dnc else None,
        )


def assignment_rows():
    """30 000 назначений: 1 000 DNC, 29 000 доступных для обзвона."""
    produced = 0
    for contact_id in range(1, 20001):
        is_dnc = contact_id % 20 == 0
        campaign_id = (contact_id % 7) + 1
        operator_id = None if is_dnc else ((contact_id - 1) % 40) + 1
        yield (
            campaign_id,
            contact_id,
            operator_id,
            "dnc_blocked" if is_dnc else "new",
            contact_id % 101,
            0,
        )
        produced += 1
    # Второе назначение для первых 10 000 не-DNC контактов, другая кампания.
    for contact_id in range(1, 10527):
        if contact_id % 20 == 0:
            continue
        campaign_id = ((contact_id + 3) % 7) + 1
        if campaign_id == (contact_id % 7) + 1:
            campaign_id = 7 if campaign_id != 7 else 6
        yield (
            campaign_id,
            contact_id,
            ((contact_id + 5) % 40) + 1,
            "new",
            (contact_id * 2) % 101,
            0,
        )
        produced += 1
        if produced >= 30000:
            break


def call_rows(rows):
    # 1 000 назначений оставляем нетронутыми, чтобы в очереди был статус new.
    chosen = list(islice(rows, 28000))
    clocks = {
        operator_id: datetime(2026, 5, 1, 8, 0, tzinfo=UTC) + timedelta(minutes=30 * operator_id)
        for operator_id in range(1, 41)
    }
    # Активный скрипт кампании — version 2. id скриптов: на кампанию два, v2 = campaign_id * 2.
    for index, (assignment_id, campaign_id, contact_id, operator_id) in enumerate(chosen):
        script_id = campaign_id * 2 if index % 5 else campaign_id * 2 - 1
        bucket = index % 100
        if bucket < 35:
            last = "interested"
        elif bucket < 45:
            last = "dnc_request"
        elif bucket < 60:
            last = "callback_requested"
        else:
            last = "no_answer"
        outcomes = [EARLY[step % 3] for step in range(3)] + [last]
        for step, outcome in enumerate(outcomes):
            started = clocks[operator_id]
            duration = 30 + ((index + step) % 120)
            ended = started + timedelta(seconds=duration)
            clocks[operator_id] = started + timedelta(minutes=90)
            yield (
                assignment_id,
                operator_id,
                contact_id,
                script_id,
                started,
                ended,
                duration,
                outcome,
                "load",
            )


def bulk_step_count(outcome: str, index: int) -> int:
    """no_answer и busy получают два шага только на каждом третьем звонке.

    Иначе ранние попытки без разговора оставляют около 100 000 шагов.
    """
    if outcome in ("no_answer", "busy"):
        return 2 if index % 3 == 0 else 0
    if outcome == "voicemail":
        return 2
    if outcome == "interested":
        return 5
    if outcome == "callback_requested":
        return 4
    return 3


def copy_call_steps(conn: psycopg.Connection, node_index: dict[int, dict[str, int]]) -> None:
    calls = conn.execute(
        """
        SELECT id, script_id, started_at, duration_sec, outcome::text
        FROM calls
        ORDER BY id
        """
    ).fetchall()

    def rows():
        for index, (call_id, script_id, started, duration, outcome) in enumerate(calls, start=1):
            count = bulk_step_count(outcome, index)
            if count == 0 or script_id not in node_index:
                continue
            nodes = node_index[script_id]
            reaction = "positive" if outcome == "interested" else "hangup"
            for step, key in enumerate(path_keys(outcome, count), start=1):
                reached, step_duration = step_times(started, duration, count)[step - 1]
                yield (
                    call_id,
                    nodes[key],
                    step,
                    reached,
                    step_duration,
                    reaction if step == count else "neutral",
                )

    copy_rows(
        conn,
        """
        COPY call_steps (call_id, node_id, step_order, reached_at, duration_sec, client_reaction)
        FROM STDIN
        """,
        rows(),
    )


def reconcile(conn: psycopg.Connection) -> None:
    conn.execute(
        """
        UPDATE contacts ct
        SET is_dnc = TRUE,
            dnc_reason = 'Запрос во время обзвона',
            dnc_at = src.ended_at
        FROM (
            SELECT contact_id, MAX(ended_at) AS ended_at
            FROM calls
            WHERE outcome = 'dnc_request'
            GROUP BY contact_id
        ) src
        WHERE ct.id = src.contact_id
          AND ct.is_dnc = FALSE
        """
    )
    conn.execute(
        """
        WITH stats AS (
            SELECT
                assignment_id,
                COUNT(*) AS cnt,
                BOOL_OR(outcome = 'interested') AS has_interested,
                BOOL_OR(outcome = 'dnc_request') AS has_dnc,
                BOOL_OR(outcome = 'callback_requested') AS has_callback,
                MAX(ended_at) FILTER (WHERE outcome = 'callback_requested') AS last_callback
            FROM calls
            GROUP BY assignment_id
        ),
        planned AS (
            SELECT
                ca.id,
                COALESCE(stats.cnt, 0) AS cnt,
                CASE
                    WHEN ct.is_dnc OR COALESCE(stats.has_dnc, FALSE) THEN 'dnc_blocked'::assignment_status
                    WHEN COALESCE(stats.has_interested, FALSE) THEN 'converted'::assignment_status
                    WHEN COALESCE(stats.has_callback, FALSE) THEN 'callback'::assignment_status
                    WHEN COALESCE(stats.cnt, 0) >= c.max_attempts_per_contact THEN 'exhausted'::assignment_status
                    ELSE 'new'::assignment_status
                END AS status,
                CASE
                    WHEN COALESCE(stats.has_callback, FALSE) THEN stats.last_callback + INTERVAL '24 hours'
                    ELSE NULL
                END AS next_call_at
            FROM campaign_assignments ca
            JOIN campaigns c ON c.id = ca.campaign_id
            JOIN contacts ct ON ct.id = ca.contact_id
            LEFT JOIN stats ON stats.assignment_id = ca.id
        )
        UPDATE campaign_assignments ca
        SET
            attempts_count = planned.cnt,
            status = planned.status,
            next_call_at = planned.next_call_at,
            locked_until = NULL,
            updated_at = now()
        FROM planned
        WHERE ca.id = planned.id
        """
    )
    conn.execute("UPDATE campaigns SET status = 'paused' WHERE id IN (3, 4)")
    conn.execute("UPDATE campaigns SET status = 'completed' WHERE id = 5")


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error as exc:
        print(exc.diag.message_primary or exc, file=sys.stderr)
        if exc.diag.message_detail:
            print(exc.diag.message_detail, file=sys.stderr)
        raise
