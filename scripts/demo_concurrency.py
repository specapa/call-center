"""Показывает гонку за лид, SKIP LOCKED, конфликт SERIALIZABLE и откат complete_call.

Скрипт создаёт собственную кампанию и удаляет её в конце. Нужна уже мигрированная база.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import asyncio
from datetime import datetime, timedelta, timezone

import psycopg

from app.services.concurrency_lab import (
    complete_call_and_expect_rollback,
    naive_double_claim,
    serializable_amount_conflict,
    skip_locked_claim,
)
from scripts.db import app_dsn

UTC = timezone.utc


def main() -> None:
    asyncio.run(run())


async def run() -> None:
    dsn = app_dsn()
    async with await psycopg.AsyncConnection.connect(dsn) as conn:
        fixture = await prepare(conn)
        await conn.commit()
    try:
        await show_rollback(dsn, fixture)
        await show_serializable(dsn, fixture)
        await show_naive(dsn, fixture)
        await show_skip_locked(dsn, fixture)
    finally:
        async with await psycopg.AsyncConnection.connect(dsn) as conn:
            await cleanup(conn, fixture)
            await conn.commit()


async def prepare(conn) -> dict:
    async with conn.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO operators (full_name, email, role, daily_call_quota, hired_at)
            VALUES
                ('Демо А', 'demo-a@coldcall.example', 'senior', 20, DATE '2024-01-10'),
                ('Демо Б', 'demo-b@coldcall.example', 'senior', 20, DATE '2024-01-10')
            RETURNING id
            """
        )
        operators = [row[0] for row in await cur.fetchall()]
        for index, operator_id in enumerate(operators, start=1):
            await cur.execute(
                """
                INSERT INTO operator_profiles (operator_id, sip_extension, work_shift, timezone, max_concurrent_locks)
                VALUES (%s, %s, 'day', 'UTC', 2)
                """,
                (operator_id, f"9{index:03d}"),
            )
        await cur.execute(
            """
            INSERT INTO companies (inn, name, industry, region, federal_district, timezone)
            VALUES ('7700000099', 'Демо Компания', 'IT', 'Москва', 'ЦФО', 'Europe/Moscow')
            RETURNING id
            """
        )
        company_id = (await cur.fetchone())[0]
        contact_ids = []
        for index in range(1, 5):
            await cur.execute(
                """
                INSERT INTO contacts (company_id, full_name, phone)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                (company_id, f"Демо контакт {index}", f"+7999000000{index}"),
            )
            contact_ids.append((await cur.fetchone())[0])
        await cur.execute(
            """
            INSERT INTO campaigns (name, start_date, status, max_attempts_per_contact, target_conversions)
            VALUES ('Демо конкуренции', DATE '2026-05-01', 'active', 3, 1)
            RETURNING id
            """
        )
        campaign_id = (await cur.fetchone())[0]
        await cur.execute(
            """
            INSERT INTO scripts (campaign_id, version, title, body, is_active)
            VALUES (%s, 1, 'Демо', 'Короткий скрипт демонстрации конкурентного захвата лида.', TRUE)
            RETURNING id
            """,
            (campaign_id,),
        )
        script_id = (await cur.fetchone())[0]
        assignment_ids = []
        for index, contact_id in enumerate(contact_ids):
            await cur.execute(
                """
                INSERT INTO campaign_assignments (campaign_id, contact_id, priority, status)
                VALUES (%s, %s, %s, 'new')
                RETURNING id
                """,
                (campaign_id, contact_id, 100 - index),
            )
            assignment_ids.append((await cur.fetchone())[0])
    return {
        "operators": operators,
        "company_id": company_id,
        "contacts": contact_ids,
        "campaign_id": campaign_id,
        "script_id": script_id,
        "assignments": assignment_ids,
    }


async def show_rollback(dsn: str, fixture: dict) -> None:
    print("\n== Откат complete_call при сумме сделки -100 ==")
    started = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    ended = started + timedelta(seconds=45)
    state = await complete_call_and_expect_rollback(
        dsn,
        (
            fixture["assignments"][3],
            fixture["operators"][0],
            fixture["script_id"],
            started,
            ended,
            "interested",
            "проверка отката",
            -100,
            "qualified",
        ),
    )
    async with await psycopg.AsyncConnection.connect(dsn) as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT COUNT(*) FROM calls WHERE assignment_id = %s", (fixture["assignments"][3],))
            calls = (await cur.fetchone())[0]
            await cur.execute(
                "SELECT attempts_count, status FROM campaign_assignments WHERE id = %s",
                (fixture["assignments"][3],),
            )
            attempts, status = await cur.fetchone()
    print(f"SQLSTATE: {state}; звонков по назначению: {calls}; попыток: {attempts}; статус: {status}")


async def show_naive(dsn: str, fixture: dict) -> None:
    print("\n== Наивный захват без блокировки ==")
    first, second = await naive_double_claim(
        dsn, fixture["campaign_id"], fixture["operators"][0], fixture["operators"][1]
    )
    print(f"Оба оператора прочитали назначение {first} и {second}")
    async with await psycopg.AsyncConnection.connect(dsn) as conn:
        await conn.execute(
            """
            UPDATE campaign_assignments
            SET assigned_operator_id = NULL, status = 'new', locked_until = NULL
            WHERE campaign_id = %s AND id = %s
            """,
            (fixture["campaign_id"], first),
        )
        await conn.commit()


async def show_skip_locked(dsn: str, fixture: dict) -> None:
    print("\n== SKIP LOCKED ==")
    # После наивного сценария одно назначение снова new, второе и третье ещё new.
    # Четвёртое не трогаем: оно осталось new, потому что откат не создал звонок.
    first, second = await skip_locked_claim(
        dsn, fixture["campaign_id"], fixture["operators"][0], fixture["operators"][1]
    )
    print(f"Операторы получили назначения {first} и {second}")


async def show_serializable(dsn: str, fixture: dict) -> None:
    print("\n== SERIALIZABLE, одна сделка ==")
    started = datetime(2026, 6, 2, 11, 0, tzinfo=UTC)
    ended = started + timedelta(seconds=80)
    async with await psycopg.AsyncConnection.connect(dsn) as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT call_id FROM fn_complete_call(%s, %s, %s, %s, %s, 'interested', 'демо', 1000, 'qualified')
                """,
                (
                    fixture["assignments"][2],
                    fixture["operators"][0],
                    fixture["script_id"],
                    started,
                    ended,
                ),
            )
            call_id = (await cur.fetchone())[0]
            await cur.execute("SELECT id FROM deals WHERE call_id = %s", (call_id,))
            deal_id = (await cur.fetchone())[0]
        await conn.commit()
    results = await serializable_amount_conflict(dsn, deal_id)
    async with await psycopg.AsyncConnection.connect(dsn) as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT amount FROM deals WHERE id = %s", (deal_id,))
            amount = (await cur.fetchone())[0]
    print(f"Итоги транзакций: {results}; сумма сделки: {amount}")


async def cleanup(conn, fixture: dict) -> None:
    operators = fixture["operators"]
    async with conn.cursor() as cur:
        await cur.execute("DELETE FROM deals WHERE operator_id = ANY(%s)", (operators,))
        await cur.execute("DELETE FROM calls WHERE operator_id = ANY(%s)", (operators,))
        await cur.execute("DELETE FROM campaigns WHERE id = %s", (fixture["campaign_id"],))
        await cur.execute("DELETE FROM contacts WHERE company_id = %s", (fixture["company_id"],))
        await cur.execute("DELETE FROM companies WHERE id = %s", (fixture["company_id"],))
        await cur.execute("DELETE FROM operators WHERE id = ANY(%s)", (operators,))


if __name__ == "__main__":
    main()
