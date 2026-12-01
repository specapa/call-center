"""Минимальные фикстуры предметной области для тестов ограничений и сценариев."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from app.repositories.entities import (
    create_campaign,
    create_company,
    create_contact,
    create_operator,
    create_script,
)
from app.repositories.common import fetch_one

UTC = timezone.utc


async def make_operator(conn, n: int = 1, **overrides):
    payload = {
        "full_name": f"Оператор {n}",
        "email": f"op{n}@coldcall.test",
        "role": "senior",
        "daily_call_quota": 10,
        "is_active": True,
        "hired_at": date(2024, 2, 1),
        "sip_extension": f"{3000 + n:04d}",
        "work_shift": "day",
        "timezone": "UTC",
        "max_concurrent_locks": 2,
        "notes": None,
    }
    payload.update(overrides)
    return await create_operator(conn, payload)


async def make_company(conn, n: int = 1, **overrides):
    payload = {
        "inn": f"{5000000000 + n:010d}",
        "name": f"Компания {n}",
        "industry": "IT",
        "region": "Москва",
        "timezone": "Europe/Moscow",
        "website": None,
        "status": "prospect",
    }
    payload.update(overrides)
    return await create_company(conn, payload)


async def make_contact(conn, company_id: int, n: int = 1, **overrides):
    payload = {
        "company_id": company_id,
        "full_name": f"Контакт {n}",
        "position": "Директор",
        "phone": f"+7495{n:07d}",
        "email": None,
        "is_dnc": False,
        "dnc_reason": None,
    }
    payload.update(overrides)
    return await create_contact(conn, payload)


async def make_campaign(conn, n: int = 1, **overrides):
    payload = {
        "name": f"Кампания {n}",
        "description": "Тестовая кампания обзвона",
        "start_date": date(2026, 1, 1),
        "end_date": date(2026, 12, 31),
        "status": "active",
        "max_attempts_per_contact": 3,
        "target_conversions": 5,
    }
    payload.update(overrides)
    return await create_campaign(conn, payload)


async def make_script(conn, campaign_id: int, *, version: int = 1, active: bool = True):
    return await create_script(
        conn,
        {
            "campaign_id": campaign_id,
            "version": version,
            "title": f"Скрипт {version}",
            "body": "Добрый день, это тестовый скрипт разговора с клиентом.",
            "is_active": active,
        },
    )


async def make_assignment(conn, campaign_id: int, contact_id: int, operator_id: int | None, priority: int = 10):
    return await fetch_one(
        conn,
        """
        INSERT INTO campaign_assignments (campaign_id, contact_id, assigned_operator_id, priority, status)
        VALUES (%(campaign_id)s, %(contact_id)s, %(operator_id)s, %(priority)s, 'new')
        RETURNING id, campaign_id, contact_id, assigned_operator_id, status, attempts_count
        """,
        {
            "campaign_id": campaign_id,
            "contact_id": contact_id,
            "operator_id": operator_id,
            "priority": priority,
        },
    )


async def insert_call(
    conn,
    *,
    assignment_id: int,
    operator_id: int,
    contact_id: int,
    script_id: int | None,
    started_at: datetime,
    duration_sec: int,
    outcome: str,
    duration_override: int | None = None,
):
    ended_at = started_at + timedelta(seconds=duration_sec)
    return await fetch_one(
        conn,
        """
        INSERT INTO calls (
            assignment_id, operator_id, contact_id, script_id,
            started_at, ended_at, duration_sec, outcome
        )
        VALUES (
            %(assignment_id)s, %(operator_id)s, %(contact_id)s, %(script_id)s,
            %(started_at)s, %(ended_at)s, %(duration_sec)s, %(outcome)s
        )
        RETURNING id, outcome
        """,
        {
            "assignment_id": assignment_id,
            "operator_id": operator_id,
            "contact_id": contact_id,
            "script_id": script_id,
            "started_at": started_at,
            "ended_at": ended_at,
            "duration_sec": duration_override if duration_override is not None else duration_sec,
            "outcome": outcome,
        },
    )


async def base_graph(conn, n: int = 1, **campaign_overrides):
    operator = await make_operator(conn, n)
    company = await make_company(conn, n)
    contact = await make_contact(conn, company["id"], n)
    campaign = await make_campaign(conn, n, **campaign_overrides)
    script = await make_script(conn, campaign["id"])
    assignment = await make_assignment(conn, campaign["id"], contact["id"], operator["id"])
    return SimpleNamespace(
        operator=operator,
        company=company,
        contact=contact,
        campaign=campaign,
        script=script,
        assignment=assignment,
    )


def stamp(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 1, day, hour, minute, tzinfo=UTC)
