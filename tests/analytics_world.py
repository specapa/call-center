"""Детерминированный набор для проверки аналитики.

Кампания одна, max_attempts = 3. Звонки января 2026 плюс один свежий перезвон.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.repositories.common import fetch_one
from app.repositories.operations import refresh_campaign_summary
from tests.factories import make_assignment, make_campaign, make_company, make_contact, make_operator, make_script

UTC = timezone.utc
DATE_FROM = datetime(2026, 1, 1, tzinfo=UTC)
DATE_TO = datetime(2026, 2, 1, tzinfo=UTC)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 1, day, hour, minute, tzinfo=UTC)


async def _call(conn, **kwargs):
    ended = kwargs["started"] + timedelta(seconds=kwargs["duration"])
    return await fetch_one(
        conn,
        """
        INSERT INTO calls (
            assignment_id, operator_id, contact_id, script_id,
            started_at, ended_at, duration_sec, outcome
        )
        VALUES (%(assignment_id)s, %(operator_id)s, %(contact_id)s, %(script_id)s,
                %(started)s, %(ended)s, %(duration)s, %(outcome)s)
        RETURNING id
        """,
        {**kwargs, "ended": ended},
    )


async def _deal(conn, call_id: int, company_id: int, contact_id: int, operator_id: int, amount: str):
    await fetch_one(
        conn,
        """
        INSERT INTO deals (call_id, company_id, contact_id, operator_id, amount, stage)
        VALUES (%s, %s, %s, %s, %s, 'won')
        RETURNING id
        """,
        (call_id, company_id, contact_id, operator_id, Decimal(amount)),
    )


async def build_analytics_world(conn) -> dict:
    operators = [
        await make_operator(conn, 1, full_name="Анна Смирнова"),
        await make_operator(conn, 2, full_name="Борис Орлов"),
        await make_operator(conn, 3, full_name="Вера Кузнецова"),
    ]
    it = await make_company(conn, 1, name="ИТ Холдинг", industry="IT", status="customer")
    finance = await make_company(conn, 2, name="Финанс Групп", industry="Finance", status="prospect")
    contacts = {
        "ivan": await make_contact(conn, it["id"], 1, full_name="Иван Петров", phone="+79000000001"),
        "maria": await make_contact(conn, finance["id"], 2, full_name="Мария Соколова", phone="+79000000002"),
        "petr": await make_contact(conn, finance["id"], 3, full_name="Пётр Лебедев", phone="+79000000003"),
        "olga": await make_contact(conn, finance["id"], 4, full_name="Ольга Новикова", phone="+79000000004"),
        "nina": await make_contact(conn, finance["id"], 6, full_name="Нина Волкова", phone="+79000000006"),
        "sergey": await make_contact(conn, it["id"], 7, full_name="Сергей Морозов", phone="+79000000007"),
    }
    campaign = await make_campaign(conn, 1, name="Контрольная", max_attempts_per_contact=3)
    script_v1 = await make_script(conn, campaign["id"], version=1, active=False)
    script_v2 = await make_script(conn, campaign["id"], version=2, active=True)
    assignments = {}
    for key, priority in (
        ("ivan", 10),
        ("maria", 20),
        ("petr", 5),
        ("olga", 5),
        ("nina", 5),
        ("sergey", 5),
    ):
        contact = contacts[key]
        assignments[key] = await make_assignment(
            conn, campaign["id"], contact["id"], operators[0]["id"], priority=priority
        )

    async def call(key, operator_index, script, started, duration, outcome):
        return await _call(
            conn,
            assignment_id=assignments[key]["id"],
            operator_id=operators[operator_index]["id"],
            contact_id=contacts[key]["id"],
            script_id=script["id"],
            started=started,
            duration=duration,
            outcome=outcome,
        )

    # Назначения операторов в звонках должны совпадать с assigned_operator_id.
    # Для контрольных звонков переназначаем оператора перед вставкой.
    async def assign(key, operator_index):
        await conn.execute(
            "UPDATE campaign_assignments SET assigned_operator_id = %s WHERE id = %s",
            (operators[operator_index]["id"], assignments[key]["id"]),
        )

    await assign("ivan", 0)
    await call("ivan", 0, script_v1, at(5, 6, 0), 30, "no_answer")
    interested_ivan = await call("ivan", 0, script_v2, at(5, 8, 0), 120, "interested")
    await _deal(conn, interested_ivan["id"], it["id"], contacts["ivan"]["id"], operators[0]["id"], "1000.00")

    await assign("maria", 1)
    await call("maria", 1, script_v2, at(6, 7, 0), 60, "callback_requested")

    await assign("petr", 1)
    await call("petr", 1, script_v1, at(12, 6, 30), 45, "rejected")

    await assign("olga", 2)
    await call("olga", 2, script_v2, at(12, 9, 0), 20, "no_answer")
    interested_olga = await call("olga", 2, script_v2, at(13, 9, 0), 90, "interested")
    await _deal(conn, interested_olga["id"], finance["id"], contacts["olga"]["id"], operators[2]["id"], "500.00")

    await assign("sergey", 0)
    await call("sergey", 0, script_v2, at(20, 10, 0), 40, "callback_requested")
    await conn.execute(
        """
        UPDATE contacts
        SET is_dnc = TRUE, dnc_reason = 'отказ после обещания перезвонить', dnc_at = %s
        WHERE id = %s
        """,
        (at(21, 10, 0), contacts["sergey"]["id"]),
    )

    await assign("nina", 1)
    recent = datetime.now(UTC) - timedelta(minutes=90)
    await call("nina", 1, script_v2, recent, 25, "callback_requested")

    await refresh_campaign_summary(conn)
    await conn.commit()
    return {
        "operators": operators,
        "campaign": campaign,
        "contacts": contacts,
        "assignments": assignments,
        "scripts": (script_v1, script_v2),
    }
