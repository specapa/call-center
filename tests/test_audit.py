"""Журнал аудита фиксирует телефон/DNC контакта и сумму/стадию сделки."""

from __future__ import annotations

from decimal import Decimal

from app.repositories.common import fetch_all, fetch_one
from tests.factories import base_graph, insert_call, stamp


async def test_contact_phone_and_dnc_are_audited_but_position_is_not(conn):
    graph = await base_graph(conn)
    before = await fetch_one(
        conn,
        "SELECT COUNT(*) AS n FROM audit_log WHERE table_name = 'contacts' AND record_id = %(id)s",
        {"id": graph.contact["id"]},
    )
    await conn.execute(
        "UPDATE contacts SET position = 'Аналитик' WHERE id = %s",
        (graph.contact["id"],),
    )
    after_position = await fetch_one(
        conn,
        "SELECT COUNT(*) AS n FROM audit_log WHERE table_name = 'contacts' AND record_id = %(id)s",
        {"id": graph.contact["id"]},
    )
    assert after_position["n"] == before["n"]

    await conn.execute(
        "UPDATE contacts SET phone = '+74951230000' WHERE id = %s",
        (graph.contact["id"],),
    )
    phone_rows = await fetch_all(
        conn,
        """
        SELECT operation::text AS operation, changed_by, old_data, new_data
        FROM audit_log
        WHERE table_name = 'contacts' AND record_id = %(id)s AND operation = 'UPDATE'
        ORDER BY id
        """,
        {"id": graph.contact["id"]},
    )
    assert phone_rows[-1]["changed_by"] == "pytest"
    assert phone_rows[-1]["old_data"]["phone"] == graph.contact["phone"]
    assert phone_rows[-1]["new_data"]["phone"] == "+74951230000"

    await conn.execute(
        """
        UPDATE contacts
        SET is_dnc = TRUE, dnc_reason = 'больше не звонить', dnc_at = now()
        WHERE id = %s
        """,
        (graph.contact["id"],),
    )
    dnc = await fetch_one(
        conn,
        """
        SELECT new_data
        FROM audit_log
        WHERE table_name = 'contacts' AND record_id = %(id)s
        ORDER BY id DESC
        LIMIT 1
        """,
        {"id": graph.contact["id"]},
    )
    assert dnc["new_data"]["is_dnc"] is True


async def test_deal_amount_and_stage_are_audited(conn):
    graph = await base_graph(conn)
    call = await insert_call(
        conn,
        assignment_id=graph.assignment["id"],
        operator_id=graph.operator["id"],
        contact_id=graph.contact["id"],
        script_id=graph.script["id"],
        started_at=stamp(15, 10),
        duration_sec=70,
        outcome="interested",
    )
    deal = await fetch_one(
        conn,
        """
        INSERT INTO deals (call_id, company_id, contact_id, operator_id, amount, stage)
        VALUES (%s, %s, %s, %s, %s, 'qualified')
        RETURNING id
        """,
        (call["id"], graph.company["id"], graph.contact["id"], graph.operator["id"], Decimal("2500.00")),
    )
    await conn.execute(
        "UPDATE deals SET amount = 4000, stage = 'won' WHERE id = %s",
        (deal["id"],),
    )
    row = await fetch_one(
        conn,
        """
        SELECT old_data, new_data, changed_by
        FROM audit_log
        WHERE table_name = 'deals' AND record_id = %(id)s AND operation = 'UPDATE'
        """,
        {"id": deal["id"]},
    )
    assert row["changed_by"] == "pytest"
    assert Decimal(row["old_data"]["amount"]) == Decimal("2500.00")
    assert Decimal(row["new_data"]["amount"]) == Decimal("4000")
    assert row["old_data"]["stage"] == "qualified"
    assert row["new_data"]["stage"] == "won"
