"""Реалистичный датасет на полгода. Запускать после alembic upgrade head.

    python scripts/seed.py --reset
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
import random
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from app.domain.regions import FEDERAL_DISTRICTS, federal_district, timezone_for_region
from scripts.db import app_dsn, migrator_dsn
from scripts.script_tree import insert_tree, plan, write_steps

UTC = timezone.utc
RNG = random.Random(7)

FIRST = [
    "Анна", "Борис", "Вера", "Григорий", "Дарья", "Егор", "Жанна", "Илья",
    "Кира", "Леонид", "Мария", "Никита", "Ольга", "Павел", "Регина", "Сергей",
]
LAST = [
    "Иванова", "Петров", "Сидорова", "Кузнецов", "Смирнова", "Волков", "Морозова",
    "Новиков", "Федорова", "Соколов", "Лебедева", "Козлов", "Орлова", "Макаров",
]
POSITIONS = ["Генеральный директор", "Коммерческий директор", "Руководитель закупок", "Менеджер", "Бухгалтер"]
INDUSTRIES = ["IT", "Финансы", "Ритейл", "Производство", "Логистика", "Медицина"]
REGIONS = list(FEDERAL_DISTRICTS)
STATUSES = ["prospect", "active_lead", "customer", "churned"]
LAST_OUTCOMES = [
    ("no_answer", 25),
    ("busy", 10),
    ("voicemail", 10),
    ("rejected", 15),
    ("callback_requested", 15),
    ("interested", 13),
    ("wrong_number", 6),
    ("dnc_request", 6),
]
DEAL_STAGES = ["qualified", "proposal", "won", "lost"]


def weighted(rng: random.Random, pairs: list[tuple[str, int]]) -> str:
    total = sum(weight for _, weight in pairs)
    mark = rng.randrange(total)
    cursor = 0
    for value, weight in pairs:
        cursor += weight
        if mark < cursor:
            return value
    return pairs[-1][0]


def reset_database() -> None:
    with psycopg.connect(migrator_dsn(), autocommit=True) as conn:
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Наполнить ColdCall CRM демонстрационными данными")
    parser.add_argument("--reset", action="store_true", help="Очистить таблицы перед загрузкой")
    args = parser.parse_args()
    if args.reset:
        reset_database()

    with psycopg.connect(app_dsn(), row_factory=dict_row) as conn:
        existing = conn.execute("SELECT COUNT(*) AS n FROM operators").fetchone()
        if existing and existing["n"]:
            print("База уже содержит операторов. Повторите с --reset, если нужно пересоздать набор.")
            return
        load(conn)
        conn.commit()
        total = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM operators)
                + (SELECT COUNT(*) FROM operator_profiles)
                + (SELECT COUNT(*) FROM companies)
                + (SELECT COUNT(*) FROM contacts)
                + (SELECT COUNT(*) FROM campaigns)
                + (SELECT COUNT(*) FROM scripts)
                + (SELECT COUNT(*) FROM tags)
                + (SELECT COUNT(*) FROM contact_tags)
                + (SELECT COUNT(*) FROM campaign_assignments)
                + (SELECT COUNT(*) FROM calls)
                + (SELECT COUNT(*) FROM deals)
                + (SELECT COUNT(*) FROM script_nodes)
                + (SELECT COUNT(*) FROM call_steps)
                AS total
            """
        ).fetchone()["total"]
        print(f"Операционных строк: {total}")
        if total < 1500:
            raise SystemExit(f"Ожидалось не меньше 1500 строк, получено {total}")
        for table in (
            "operators",
            "companies",
            "contacts",
            "campaigns",
            "scripts",
            "tags",
            "contact_tags",
            "campaign_assignments",
            "calls",
            "deals",
            "script_nodes",
            "call_steps",
            "audit_log",
        ):
            count = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
            print(f"  {table:24} {count}")


def load(conn: psycopg.Connection) -> None:
    conn.execute("SET TIME ZONE 'UTC'")
    conn.execute("SELECT set_config('app.user', 'seed', true)")
    operators = insert_operators(conn)
    companies = insert_companies(conn)
    contacts = insert_contacts(conn, companies)
    tags = insert_tags(conn)
    insert_contact_tags(conn, contacts, tags)
    campaigns = insert_campaigns(conn)
    scripts = insert_scripts(conn, campaigns)
    node_index = {
        script["id"]: insert_tree(conn, script["id"])
        for versions in scripts.values()
        for script in versions
    }
    assignments = insert_assignments(conn, campaigns, contacts, operators)
    insert_calls_and_deals(conn, assignments, campaigns, scripts, node_index)
    finalize_campaigns(conn, campaigns)
    touch_audit_samples(conn)
    conn.execute("SELECT fn_recalculate_lead_scores()")
    conn.execute("SELECT fn_refresh_campaign_performance()")


def insert_operators(conn: psycopg.Connection) -> list[dict]:
    rows = []
    roles = ["junior", "junior", "senior", "supervisor"]
    shifts = ["morning", "day", "evening", "night"]
    for index in range(1, 31):
        hired = date(2023, 1, 1) + timedelta(days=index * 17)
        row = conn.execute(
            """
            INSERT INTO operators (full_name, email, role, daily_call_quota, is_active, hired_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id, full_name
            """,
            (
                f"{RNG.choice(LAST)} {RNG.choice(FIRST)}",
                f"operator{index}@coldcall.example",
                roles[index % len(roles)],
                60 + (index % 5) * 10,
                index % 17 != 0,
                hired,
            ),
        ).fetchone()
        conn.execute(
            """
            INSERT INTO operator_profiles (operator_id, sip_extension, work_shift, timezone, max_concurrent_locks, notes)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                row["id"],
                f"{1000 + index:04d}",
                shifts[index % len(shifts)],
                "Europe/Moscow",
                1 + (index % 3),
                "Линия холодного обзвона",
            ),
        )
        rows.append(row)
    return rows


def insert_companies(conn: psycopg.Connection) -> list[dict]:
    rows = []
    for index in range(1, 121):
        region = REGIONS[(index - 1) % len(REGIONS)]
        row = conn.execute(
            """
            INSERT INTO companies (inn, name, industry, region, federal_district, timezone, website, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id, industry
            """,
            (
                f"{1000000000 + index:010d}",
                f"{RNG.choice(['Север', 'Вектор', 'Альфа', 'Мост', 'Поле', 'Квант'])}-{index}",
                INDUSTRIES[(index - 1) % len(INDUSTRIES)],
                region,
                federal_district(region),
                timezone_for_region(region),
                f"https://lead-{index}.example",
                STATUSES[index % len(STATUSES)],
            ),
        ).fetchone()
        rows.append(row)
    return rows


def insert_contacts(conn: psycopg.Connection, companies: list[dict]) -> list[dict]:
    rows = []
    for index in range(1, 401):
        company = companies[(index - 1) % len(companies)]
        is_dnc = index % 10 == 0
        dnc_at = datetime(2026, 3, 1, tzinfo=UTC) + timedelta(days=index % 40) if is_dnc else None
        row = conn.execute(
            """
            INSERT INTO contacts (
                company_id, full_name, position, phone, email, is_dnc, dnc_reason, dnc_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id, company_id, is_dnc
            """,
            (
                company["id"],
                f"{RNG.choice(LAST)} {RNG.choice(FIRST)}",
                POSITIONS[index % len(POSITIONS)],
                f"+7{9000000000 + index:010d}",
                f"contact{index}@client.example",
                is_dnc,
                "Отказ от коммуникаций до старта кампании" if is_dnc else None,
                dnc_at,
            ),
        ).fetchone()
        rows.append(row)
    return rows


def insert_tags(conn: psycopg.Connection) -> list[int]:
    specs = [
        ("vip", "segment"),
        ("smb", "segment"),
        ("enterprise", "segment"),
        ("website", "source"),
        ("exhibition", "source"),
        ("partner", "source"),
        ("inbound", "source"),
        ("it-stack", "interest"),
        ("logistics", "interest"),
        ("finance", "interest"),
        ("retail", "interest"),
        ("hot", "priority"),
        ("warm", "priority"),
        ("cold", "priority"),
        ("decision-maker", "role"),
        ("influencer", "role"),
        ("budget-confirmed", "qualification"),
        ("needs-discovery", "qualification"),
    ]
    ids = []
    for name, category in specs:
        row = conn.execute(
            "INSERT INTO tags (name, category) VALUES (%s, %s) RETURNING id",
            (name, category),
        ).fetchone()
        ids.append(row["id"])
    return ids


def insert_contact_tags(conn: psycopg.Connection, contacts: list[dict], tags: list[int]) -> None:
    pairs: set[tuple[int, int]] = set()
    while len(pairs) < 500:
        pairs.add((RNG.choice(contacts)["id"], RNG.choice(tags)))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO contact_tags (contact_id, tag_id) VALUES (%s, %s)",
            list(pairs),
        )


def insert_campaigns(conn: psycopg.Connection) -> list[dict]:
    specs = [
        ("ИТ-лиды, весна", "active", 5, date(2026, 5, 1), date(2026, 8, 31)),
        ("Финансы, удержание", "active", 4, date(2026, 4, 1), None),
        ("Ритейл перед сезоном", "active", 5, date(2026, 6, 1), date(2026, 11, 30)),
        ("Производство, пауза", "active", 3, date(2026, 3, 1), date(2026, 9, 30)),
        ("Логистика, закрыта", "active", 3, date(2026, 2, 1), date(2026, 7, 31)),
        ("Медицина, квоты", "active", 5, date(2026, 5, 15), None),
        ("Повторный обзвон SMB", "active", 4, date(2026, 6, 1), date(2026, 12, 31)),
        ("Черновик осени", "draft", 5, date(2026, 11, 1), None),
    ]
    rows = []
    for name, status, attempts, start, end in specs:
        row = conn.execute(
            """
            INSERT INTO campaigns (name, description, start_date, end_date, status, max_attempts_per_contact, target_conversions)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id, status, max_attempts_per_contact
            """,
            (name, f"Кампания «{name}» по базе холодных контактов.", start, end, status, attempts, 40),
        ).fetchone()
        rows.append(row)
    return rows


def insert_scripts(conn: psycopg.Connection, campaigns: list[dict]) -> dict[int, list[dict]]:
    by_campaign: dict[int, list[dict]] = {}
    extra = 0
    for campaign in campaigns:
        versions = [1] if campaign["status"] == "draft" else [1, 2]
        if campaign["status"] != "draft" and extra < 5:
            versions.append(3)
            extra += 1
        stored = []
        for version in versions:
            active = version == versions[-1] and campaign["status"] != "draft"
            row = conn.execute(
                """
                INSERT INTO scripts (campaign_id, version, title, body, is_active)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, campaign_id, is_active
                """,
                (
                    campaign["id"],
                    version,
                    f"Скрипт v{version}",
                    "Добрый день. Мы коротко расскажем о сервисе и уточним, актуален ли вопрос для вашей компании.",
                    active,
                ),
            ).fetchone()
            stored.append(row)
        by_campaign[campaign["id"]] = stored
    return by_campaign


def insert_assignments(conn, campaigns, contacts, operators) -> list[dict]:
    active_ops = [row["id"] for row in operators]
    callable_campaigns = [row for row in campaigns if row["status"] != "draft"]
    draft = next(row for row in campaigns if row["status"] == "draft")
    assignments = []
    seen: set[tuple[int, int]] = set()

    def add(campaign: dict, contact: dict, priority: int) -> None:
        key = (campaign["id"], contact["id"])
        if key in seen:
            return
        seen.add(key)
        blocked = contact["is_dnc"]
        row = conn.execute(
            """
            INSERT INTO campaign_assignments (
                campaign_id, contact_id, assigned_operator_id, status, priority
            )
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, campaign_id, contact_id, assigned_operator_id, status
            """,
            (
                campaign["id"],
                contact["id"],
                None if blocked else active_ops[len(assignments) % len(active_ops)],
                "dnc_blocked" if blocked else "new",
                priority,
            ),
        ).fetchone()
        company = conn.execute(
            "SELECT company_id FROM contacts WHERE id = %s",
            (contact["id"],),
        ).fetchone()
        assignments.append(
            {
                **row,
                "company_id": company["company_id"],
                "is_dnc": blocked,
                "callable": campaign["status"] != "draft",
                "max_attempts": campaign["max_attempts_per_contact"],
            }
        )

    for contact in contacts:
        primary = callable_campaigns[contact["id"] % len(callable_campaigns)]
        add(primary, contact, priority=(contact["id"] * 3) % 101)
        if contact["id"] % 4 == 0:
            secondary = callable_campaigns[(contact["id"] + 3) % len(callable_campaigns)]
            add(secondary, contact, priority=20 + contact["id"] % 50)
        if contact["id"] % 25 == 0:
            add(draft, contact, priority=10)
    return assignments


def insert_calls_and_deals(conn, assignments, campaigns, scripts, node_index) -> None:
    clocks = {
        row["assigned_operator_id"]: datetime(2026, 5, 2, 8, 0, tzinfo=UTC) + timedelta(hours=index)
        for index, row in enumerate(assignments)
        if row["assigned_operator_id"]
    }
    exhaust_left = 25
    low_max_campaigns = {row["id"] for row in campaigns if row["max_attempts_per_contact"] <= 3 and row["status"] != "draft"}

    for assignment in assignments:
        if assignment["is_dnc"] or assignment["status"] == "dnc_blocked" or not assignment["callable"]:
            continue
        if assignment["campaign_id"] not in scripts:
            continue
        outcomes = plan_outcomes(assignment, exhaust_left, low_max_campaigns)
        if len(outcomes) == assignment["max_attempts"] and outcomes[0] == "no_answer" and assignment["campaign_id"] in low_max_campaigns:
            exhaust_left -= 1
        script_rows = scripts[assignment["campaign_id"]]
        for outcome in outcomes:
            script = script_rows[-1] if RNG.random() < 0.7 else RNG.choice(script_rows)
            started, ended, duration = take_slot(clocks, assignment["assigned_operator_id"])
            call = conn.execute(
                """
                INSERT INTO calls (
                    assignment_id, operator_id, contact_id, script_id,
                    started_at, ended_at, duration_sec, outcome, notes
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    assignment["id"],
                    assignment["assigned_operator_id"],
                    assignment["contact_id"],
                    script["id"],
                    started,
                    ended,
                    duration,
                    outcome,
                    f"Итог {outcome}",
                ),
            ).fetchone()
            keys, reaction = plan(outcome, assignment["id"])
            if keys:
                write_steps(
                    conn,
                    call["id"],
                    node_index[script["id"]],
                    keys,
                    reaction,
                    started,
                    duration,
                )
            if outcome == "interested":
                conn.execute(
                    """
                    INSERT INTO deals (call_id, company_id, contact_id, operator_id, amount, stage)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        call["id"],
                        assignment["company_id"],
                        assignment["contact_id"],
                        assignment["assigned_operator_id"],
                        Decimal(15000 + (call["id"] % 40) * 2500),
                        DEAL_STAGES[call["id"] % len(DEAL_STAGES)],
                    ),
                )
                break
            if outcome == "dnc_request":
                conn.execute(
                    """
                    UPDATE contacts
                    SET is_dnc = TRUE, dnc_reason = %s, dnc_at = %s
                    WHERE id = %s
                    """,
                    ("Отказ во время разговора", ended, assignment["contact_id"]),
                )
                conn.execute(
                    """
                    UPDATE campaign_assignments
                    SET status = 'dnc_blocked', locked_until = NULL, next_call_at = NULL, updated_at = now()
                    WHERE contact_id = %s AND status IN ('new', 'in_progress', 'callback')
                    """,
                    (assignment["contact_id"],),
                )
                for other in assignments:
                    if other["contact_id"] == assignment["contact_id"]:
                        other["is_dnc"] = True
                        other["status"] = "dnc_blocked"
                break


def plan_outcomes(assignment: dict, exhaust_left: int, low_max_campaigns: set[int]) -> list[str]:
    if exhaust_left > 0 and assignment["campaign_id"] in low_max_campaigns and assignment["id"] % 7 == 0:
        return ["no_answer"] * assignment["max_attempts"]
    if RNG.random() < 0.22:
        return [weighted(RNG, LAST_OUTCOMES)]
    first = RNG.choice(["no_answer", "busy", "voicemail"])
    if assignment["max_attempts"] < 2:
        return [first]
    return [first, weighted(RNG, LAST_OUTCOMES)]


def take_slot(clocks: dict[int, datetime], operator_id: int) -> tuple[datetime, datetime, int]:
    started = clocks[operator_id]
    duration = RNG.randint(20, 240)
    ended = started + timedelta(seconds=duration)
    clocks[operator_id] = started + timedelta(days=5, hours=1)
    return started, ended, duration


def finalize_campaigns(conn, campaigns: list[dict]) -> None:
    finals = ["active", "active", "active", "paused", "completed", "active", "paused", "draft"]
    for campaign, status in zip(campaigns, finals, strict=True):
        conn.execute("UPDATE campaigns SET status = %s WHERE id = %s", (status, campaign["id"]))


def touch_audit_samples(conn) -> None:
    contacts = conn.execute(
        "SELECT id, phone FROM contacts WHERE is_dnc = FALSE ORDER BY id LIMIT 3"
    ).fetchall()
    for index, contact in enumerate(contacts, start=1):
        conn.execute(
            "UPDATE contacts SET phone = %s WHERE id = %s",
            (f"+7800{index:07d}", contact["id"]),
        )
    deals = conn.execute("SELECT id, stage FROM deals ORDER BY id LIMIT 3").fetchall()
    cycle = {"qualified": "proposal", "proposal": "won", "won": "lost", "lost": "qualified"}
    for deal in deals:
        conn.execute(
            "UPDATE deals SET stage = %s WHERE id = %s",
            (cycle[deal["stage"]], deal["id"]),
        )


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error as exc:
        print(exc.diag.message_primary or exc, file=sys.stderr)
        raise
