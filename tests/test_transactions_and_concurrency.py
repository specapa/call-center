"""Атомарность complete_call и два независимых соединения на захват лида."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from app.repositories.common import fetch_one
from app.services.concurrency_lab import (
    complete_call_and_expect_rollback,
    naive_double_claim,
    serializable_amount_conflict,
    skip_locked_claim,
)
from tests.factories import (
    insert_call,
    make_assignment,
    make_campaign,
    make_company,
    make_contact,
    make_operator,
    make_script,
    stamp,
)

UTC = timezone.utc


async def test_complete_call_rolls_back_call_and_assignment(conn):
    operator = await make_operator(conn, 1)
    company = await make_company(conn, 1)
    contact = await make_contact(conn, company["id"], 1)
    campaign = await make_campaign(conn, 1)
    script = await make_script(conn, campaign["id"])
    assignment = await make_assignment(conn, campaign["id"], contact["id"], operator["id"])
    await conn.commit()

    started = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)
    state = await complete_call_and_expect_rollback(
        os.environ["DATABASE_URL"],
        (
            assignment["id"],
            operator["id"],
            script["id"],
            started,
            started + timedelta(seconds=40),
            "interested",
            "отрицательная сумма",
            -100,
            "qualified",
        ),
    )
    assert state == "23514"
    calls = await fetch_one(
        conn,
        "SELECT COUNT(*) AS n FROM calls WHERE assignment_id = %(id)s",
        {"id": assignment["id"]},
    )
    fresh = await fetch_one(
        conn,
        "SELECT attempts_count, status::text AS status FROM campaign_assignments WHERE id = %(id)s",
        {"id": assignment["id"]},
    )
    assert calls["n"] == 0
    assert fresh["attempts_count"] == 0
    assert fresh["status"] == "new"


async def test_skip_locked_gives_distinct_leads_and_naive_claim_collides(conn):
    first = await make_operator(conn, 1)
    second = await make_operator(conn, 2)
    company = await make_company(conn, 1)
    left = await make_contact(conn, company["id"], 1)
    right = await make_contact(conn, company["id"], 2)
    protected = await make_campaign(conn, 1, name="Защищённая")
    await make_script(conn, protected["id"])
    await make_assignment(conn, protected["id"], left["id"], None, priority=50)
    await make_assignment(conn, protected["id"], right["id"], None, priority=40)

    naive_contact = await make_contact(conn, company["id"], 3)
    naive_campaign = await make_campaign(conn, 2, name="Наивная")
    await make_assignment(conn, naive_campaign["id"], naive_contact["id"], None, priority=90)
    await conn.commit()

    dsn = os.environ["DATABASE_URL"]
    claimed = await skip_locked_claim(dsn, protected["id"], first["id"], second["id"])
    assert claimed[0] is not None and claimed[1] is not None
    assert claimed[0] != claimed[1]

    collided = await naive_double_claim(dsn, naive_campaign["id"], first["id"], second["id"])
    assert collided[0] == collided[1]


async def test_serializable_update_of_one_deal_conflicts(conn):
    operator = await make_operator(conn, 1)
    company = await make_company(conn, 1)
    contact = await make_contact(conn, company["id"], 1)
    campaign = await make_campaign(conn, 1)
    script = await make_script(conn, campaign["id"])
    assignment = await make_assignment(conn, campaign["id"], contact["id"], operator["id"])
    call = await insert_call(
        conn,
        assignment_id=assignment["id"],
        operator_id=operator["id"],
        contact_id=contact["id"],
        script_id=script["id"],
        started_at=stamp(20, 15),
        duration_sec=80,
        outcome="interested",
    )
    deal = await fetch_one(
        conn,
        """
        INSERT INTO deals (call_id, company_id, contact_id, operator_id, amount, stage)
        VALUES (%s, %s, %s, %s, 1000, 'qualified')
        RETURNING id
        """,
        (call["id"], company["id"], contact["id"], operator["id"]),
    )
    await conn.commit()

    results = await serializable_amount_conflict(os.environ["DATABASE_URL"], deal["id"])
    assert sorted(results) == ["ok", "serialization_failure"]
    stored = await fetch_one(conn, "SELECT amount FROM deals WHERE id = %(id)s", {"id": deal["id"]})
    assert stored["amount"] in (1000 + 10, 1000 + 25) or int(stored["amount"]) in (1010, 1025)
