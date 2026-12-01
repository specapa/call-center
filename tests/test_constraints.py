"""Ограничения, частичный уникальный индекс и триггеры."""

from __future__ import annotations

from datetime import date, timedelta

import psycopg
import pytest

from tests.factories import base_graph, insert_call, make_script, stamp


async def _fails(conn, sqlstate: str, callback) -> None:
    with pytest.raises(psycopg.Error) as caught:
        async with conn.transaction():
            await callback()
    assert caught.value.sqlstate == sqlstate


async def test_dnc_contact_rejects_call(conn):
    graph = await base_graph(conn)
    await conn.execute(
        """
        UPDATE contacts
        SET is_dnc = TRUE, dnc_reason = 'отказ', dnc_at = now()
        WHERE id = %s
        """,
        (graph.contact["id"],),
    )

    async def insert():
        await insert_call(
            conn,
            assignment_id=graph.assignment["id"],
            operator_id=graph.operator["id"],
            contact_id=graph.contact["id"],
            script_id=graph.script["id"],
            started_at=stamp(10, 9),
            duration_sec=30,
            outcome="no_answer",
        )

    await _fails(conn, "P0001", insert)


async def test_attempt_limit_and_inactive_campaign(conn):
    graph = await base_graph(conn, max_attempts_per_contact=1)
    await insert_call(
        conn,
        assignment_id=graph.assignment["id"],
        operator_id=graph.operator["id"],
        contact_id=graph.contact["id"],
        script_id=graph.script["id"],
        started_at=stamp(10, 9),
        duration_sec=20,
        outcome="no_answer",
    )

    async def second():
        await insert_call(
            conn,
            assignment_id=graph.assignment["id"],
            operator_id=graph.operator["id"],
            contact_id=graph.contact["id"],
            script_id=graph.script["id"],
            started_at=stamp(11, 9),
            duration_sec=20,
            outcome="busy",
        )

    await _fails(conn, "P0001", second)

    paused = await base_graph(conn, n=2, status="paused")

    async def paused_call():
        await insert_call(
            conn,
            assignment_id=paused.assignment["id"],
            operator_id=paused.operator["id"],
            contact_id=paused.contact["id"],
            script_id=paused.script["id"],
            started_at=stamp(12, 9),
            duration_sec=15,
            outcome="no_answer",
        )

    await _fails(conn, "P0001", paused_call)


async def test_deal_requires_interested_outcome_and_positive_amount(conn):
    graph = await base_graph(conn)
    call = await insert_call(
        conn,
        assignment_id=graph.assignment["id"],
        operator_id=graph.operator["id"],
        contact_id=graph.contact["id"],
        script_id=graph.script["id"],
        started_at=stamp(10, 11),
        duration_sec=40,
        outcome="no_answer",
    )

    async def bad_outcome():
        await conn.execute(
            """
            INSERT INTO deals (call_id, company_id, contact_id, operator_id, amount, stage)
            VALUES (%s, %s, %s, %s, 100, 'qualified')
            """,
            (call["id"], graph.company["id"], graph.contact["id"], graph.operator["id"]),
        )

    await _fails(conn, "P0001", bad_outcome)

    interested = await insert_call(
        conn,
        assignment_id=graph.assignment["id"],
        operator_id=graph.operator["id"],
        contact_id=graph.contact["id"],
        script_id=graph.script["id"],
        started_at=stamp(10, 12),
        duration_sec=50,
        outcome="interested",
    )

    async def bad_amount():
        await conn.execute(
            """
            INSERT INTO deals (call_id, company_id, contact_id, operator_id, amount)
            VALUES (%s, %s, %s, %s, -100)
            """,
            (interested["id"], graph.company["id"], graph.contact["id"], graph.operator["id"]),
        )

    await _fails(conn, "23514", bad_amount)


async def test_duration_dates_and_overlap(conn):
    graph = await base_graph(conn)

    async def bad_duration():
        await insert_call(
            conn,
            assignment_id=graph.assignment["id"],
            operator_id=graph.operator["id"],
            contact_id=graph.contact["id"],
            script_id=graph.script["id"],
            started_at=stamp(10, 9),
            duration_sec=30,
            outcome="busy",
            duration_override=5,
        )

    await _fails(conn, "23514", bad_duration)

    async def bad_dates():
        await conn.execute(
            """
            INSERT INTO campaigns (name, start_date, end_date, status, max_attempts_per_contact)
            VALUES ('Кривые даты', %s, %s, 'draft', 3)
            """,
            (date(2026, 5, 10), date(2026, 5, 1)),
        )

    await _fails(conn, "23514", bad_dates)

    await insert_call(
        conn,
        assignment_id=graph.assignment["id"],
        operator_id=graph.operator["id"],
        contact_id=graph.contact["id"],
        script_id=graph.script["id"],
        started_at=stamp(13, 9),
        duration_sec=60,
        outcome="no_answer",
    )

    async def overlap():
        await insert_call(
            conn,
            assignment_id=graph.assignment["id"],
            operator_id=graph.operator["id"],
            contact_id=graph.contact["id"],
            script_id=graph.script["id"],
            started_at=stamp(13, 9) + timedelta(seconds=10),
            duration_sec=60,
            outcome="busy",
        )

    await _fails(conn, "23P01", overlap)


async def test_only_one_active_script_and_protected_attempts(conn):
    graph = await base_graph(conn)

    async def second_active():
        await make_script(conn, graph.campaign["id"], version=2, active=True)

    await _fails(conn, "23505", second_active)

    async def rewrite_attempts():
        await conn.execute(
            "UPDATE campaign_assignments SET attempts_count = 4 WHERE id = %s",
            (graph.assignment["id"],),
        )

    await _fails(conn, "P0001", rewrite_attempts)


async def test_app_role_cannot_create_tables(conn):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        async with conn.transaction():
            await conn.execute("CREATE TABLE privilege_probe (id INT)")
