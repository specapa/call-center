"""Сценарии очереди, завершения звонка и пакетного импорта."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.core.sql_loader import analytics_sql
from app.repositories.common import execute, fetch_all, fetch_one
from app.repositories.entities import NODE_TREE_SQL


async def populate_campaign(conn: AsyncConnection, campaign_id: int, data: dict[str, Any]) -> int:
    tag_ids = data.get("tag_ids") or None
    row = await fetch_one(
        conn,
        """
        WITH inserted AS (
            INSERT INTO campaign_assignments (campaign_id, contact_id, priority, status)
            SELECT %(campaign_id)s, ct.id, %(priority)s, 'new'
            FROM contacts ct
            JOIN companies co ON co.id = ct.company_id
            WHERE ct.is_dnc = FALSE
              AND (%(industry)s::text IS NULL OR co.industry = %(industry)s::text)
              AND (%(region)s::text IS NULL OR co.region = %(region)s::text)
              AND (
                    %(tag_ids)s::bigint[] IS NULL
                    OR EXISTS (
                        SELECT 1
                        FROM contact_tags ctt
                        WHERE ctt.contact_id = ct.id
                          AND ctt.tag_id = ANY(%(tag_ids)s::bigint[])
                    )
              )
              AND NOT EXISTS (
                    SELECT 1
                    FROM campaign_assignments ca
                    WHERE ca.campaign_id = %(campaign_id)s
                      AND ca.contact_id = ct.id
              )
            RETURNING id
        )
        SELECT COUNT(*)::INTEGER AS inserted FROM inserted
        """,
        {
            "campaign_id": campaign_id,
            "priority": data.get("priority", 50),
            "industry": data.get("industry"),
            "region": data.get("region"),
            "tag_ids": tag_ids,
        },
    )
    return int(row["inserted"] if row else 0)


async def claim_next_lead(
    conn: AsyncConnection,
    campaign_id: int,
    operator_id: int,
    lock_minutes: int,
) -> int | None:
    row = await fetch_one(
        conn,
        """
        SELECT fn_claim_next_lead(%(campaign_id)s, %(operator_id)s, %(lock_minutes)s) AS assignment_id
        """,
        {
            "campaign_id": campaign_id,
            "operator_id": operator_id,
            "lock_minutes": lock_minutes,
        },
    )
    if row is None:
        return None
    return row["assignment_id"]


async def load_claimed_lead(conn: AsyncConnection, assignment_id: int) -> dict[str, Any]:
    lead = await fetch_one(
        conn,
        """
        SELECT
            ca.id AS assignment_id,
            ca.campaign_id,
            ca.status::text AS status,
            ca.priority,
            ca.attempts_count,
            ca.locked_until,
            ct.id AS contact_id,
            ct.full_name AS contact_name,
            ct.phone,
            co.id AS company_id,
            co.name AS company_name,
            s.id AS script_id,
            s.title AS script_title,
            s.body AS script_body
        FROM campaign_assignments ca
        JOIN contacts ct ON ct.id = ca.contact_id
        JOIN companies co ON co.id = ct.company_id
        LEFT JOIN scripts s ON s.campaign_id = ca.campaign_id AND s.is_active = TRUE
        WHERE ca.id = %(id)s
        """,
        {"id": assignment_id},
    )
    assert lead is not None
    calls = await fetch_all(
        conn,
        """
        SELECT id, assignment_id, operator_id, contact_id, script_id,
               started_at, ended_at, duration_sec, outcome::text AS outcome,
               notes, quality_rating
        FROM calls
        WHERE contact_id = %(contact_id)s
        ORDER BY started_at DESC
        LIMIT 10
        """,
        {"contact_id": lead["contact_id"]},
    )
    lead["recent_calls"] = calls
    if lead["script_id"] is None:
        lead["nodes"] = []
    else:
        lead["nodes"] = await fetch_all(conn, NODE_TREE_SQL, {"script_id": lead["script_id"]})
    return lead


def _steps_param(steps: list[dict[str, Any]] | None):
    if not steps:
        return None
    payload = []
    for step in steps:
        reached = step["reached_at"]
        if isinstance(reached, datetime):
            reached = reached.isoformat()
        payload.append(
            {
                "node_id": step["node_id"],
                "step_order": step["step_order"],
                "reached_at": reached,
                "duration_sec": step.get("duration_sec", 0),
                "client_reaction": step.get("client_reaction", "neutral"),
            }
        )
    return Jsonb(payload)


async def complete_call(conn: AsyncConnection, data: dict[str, Any]) -> dict[str, Any]:
    payload = dict(data)
    payload["steps"] = _steps_param(payload.get("steps"))
    row = await fetch_one(
        conn,
        """
        SELECT call_id, deal_id, assignment_status::text AS assignment_status
        FROM fn_complete_call(
            %(assignment_id)s,
            %(operator_id)s,
            %(script_id)s,
            %(started_at)s,
            %(ended_at)s,
            %(outcome)s::call_outcome,
            %(notes)s,
            %(deal_amount)s,
            %(deal_stage)s::deal_stage,
            %(steps)s::jsonb
        )
        """,
        payload,
    )
    assert row is not None
    if payload.get("quality_rating") is not None:
        await execute(
            conn,
            "UPDATE calls SET quality_rating = %(quality_rating)s WHERE id = %(call_id)s",
            {"quality_rating": payload["quality_rating"], "call_id": row["call_id"]},
        )
    row["quality_rating"] = payload.get("quality_rating")
    return row


async def run_analytics(conn: AsyncConnection, name: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    return await fetch_all(conn, analytics_sql(name), params)


async def refresh_campaign_summary(conn: AsyncConnection) -> None:
    await execute(conn, "SELECT fn_refresh_campaign_performance()")
