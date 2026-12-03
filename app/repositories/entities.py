"""CRUD-запросы. Сортировка только по белому списку колонок."""

from __future__ import annotations

from typing import Any

from psycopg import AsyncConnection

from app.core.errors import NotFoundError
from app.domain.regions import assert_timezone, federal_district, timezone_for_region
from app.repositories.common import execute, fetch_all, fetch_one, order_sql

OPERATOR_SORT = {
    "id": "o.id",
    "full_name": "o.full_name",
    "email": "o.email",
    "role": "o.role",
    "hired_at": "o.hired_at",
    "created_at": "o.created_at",
    "daily_call_quota": "o.daily_call_quota",
}
COMPANY_SORT = {
    "id": "id",
    "name": "name",
    "industry": "industry",
    "region": "region",
    "status": "status",
    "lead_score": "lead_score",
    "created_at": "created_at",
}
CONTACT_SORT = {
    "id": "id",
    "full_name": "full_name",
    "phone": "phone",
    "created_at": "created_at",
    "company_id": "company_id",
}
CAMPAIGN_SORT = {
    "id": "id",
    "name": "name",
    "status": "status",
    "start_date": "start_date",
    "created_at": "created_at",
}
SCRIPT_SORT = {"id": "id", "version": "version", "created_at": "created_at", "title": "title"}
TAG_SORT = {"id": "id", "name": "name", "category": "category"}
DEAL_SORT = {
    "id": "id",
    "amount": "amount",
    "stage": "stage",
    "created_at": "created_at",
}
CALL_SORT = {
    "id": "cl.id",
    "started_at": "cl.started_at",
    "duration_sec": "cl.duration_sec",
    "outcome": "cl.outcome",
}


def _where(parts: list[str]) -> str:
    return (" WHERE " + " AND ".join(parts)) if parts else ""


async def create_operator(conn: AsyncConnection, data: dict[str, Any]) -> dict[str, Any]:
    assert_timezone(data["timezone"])
    row = await fetch_one(
        conn,
        """
        INSERT INTO operators (full_name, email, role, daily_call_quota, is_active, hired_at)
        VALUES (%(full_name)s, %(email)s, %(role)s, %(daily_call_quota)s, %(is_active)s, %(hired_at)s)
        RETURNING id
        """,
        data,
    )
    assert row is not None
    data = {**data, "operator_id": row["id"]}
    await execute(
        conn,
        """
        INSERT INTO operator_profiles (
            operator_id, sip_extension, work_shift, timezone, max_concurrent_locks, notes
        )
        VALUES (
            %(operator_id)s, %(sip_extension)s, %(work_shift)s, %(timezone)s,
            %(max_concurrent_locks)s, %(notes)s
        )
        """,
        data,
    )
    return await get_operator(conn, row["id"])


async def get_operator(conn: AsyncConnection, operator_id: int) -> dict[str, Any]:
    row = await fetch_one(
        conn,
        """
        SELECT o.id, o.full_name, o.email, o.role::text AS role, o.daily_call_quota,
               o.is_active, o.hired_at, o.created_at,
               p.sip_extension, p.work_shift::text AS work_shift, p.timezone,
               p.max_concurrent_locks, p.notes
        FROM operators o
        LEFT JOIN operator_profiles p ON p.operator_id = o.id
        WHERE o.id = %(id)s
        """,
        {"id": operator_id},
    )
    if row is None:
        raise NotFoundError(f"Оператор {operator_id} не найден")
    return row


async def list_operators(conn: AsyncConnection, **filters: Any) -> tuple[list[dict], int]:
    parts: list[str] = []
    params: dict[str, Any] = {"limit": filters["limit"], "offset": filters["offset"]}
    if filters.get("role"):
        parts.append("o.role = %(role)s")
        params["role"] = filters["role"]
    if filters.get("is_active") is not None:
        parts.append("o.is_active = %(is_active)s")
        params["is_active"] = filters["is_active"]
    if filters.get("q"):
        parts.append("(o.full_name ILIKE %(q)s OR o.email ILIKE %(q)s)")
        params["q"] = f"%{filters['q']}%"
    where = _where(parts)
    total = await fetch_one(conn, f"SELECT COUNT(*) AS total FROM operators o{where}", params)
    order = order_sql(filters.get("sort_by"), filters.get("sort_dir"), OPERATOR_SORT, "o.id")
    rows = await fetch_all(
        conn,
        f"""
        SELECT o.id, o.full_name, o.email, o.role::text AS role, o.daily_call_quota,
               o.is_active, o.hired_at, o.created_at,
               p.sip_extension, p.work_shift::text AS work_shift, p.timezone,
               p.max_concurrent_locks, p.notes
        FROM operators o
        LEFT JOIN operator_profiles p ON p.operator_id = o.id
        {where}
        ORDER BY {order}, o.id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    )
    return rows, int(total["total"] if total else 0)


async def update_operator(conn: AsyncConnection, operator_id: int, data: dict[str, Any]) -> dict[str, Any]:
    await get_operator(conn, operator_id)
    operator_fields = {
        key: data[key]
        for key in ("full_name", "email", "role", "daily_call_quota", "is_active", "hired_at")
        if key in data
    }
    profile_fields = {
        key: data[key]
        for key in ("sip_extension", "work_shift", "timezone", "max_concurrent_locks", "notes")
        if key in data
    }
    if "timezone" in profile_fields and profile_fields["timezone"] is not None:
        assert_timezone(profile_fields["timezone"])
    if operator_fields:
        assignments = ", ".join(f"{key} = %({key})s" for key in operator_fields)
        await execute(
            conn,
            f"UPDATE operators SET {assignments} WHERE id = %(id)s",
            {**operator_fields, "id": operator_id},
        )
    if profile_fields:
        assignments = ", ".join(f"{key} = %({key})s" for key in profile_fields)
        await execute(
            conn,
            f"UPDATE operator_profiles SET {assignments} WHERE operator_id = %(id)s",
            {**profile_fields, "id": operator_id},
        )
    return await get_operator(conn, operator_id)


async def delete_operator(conn: AsyncConnection, operator_id: int) -> None:
    await get_operator(conn, operator_id)
    await execute(conn, "DELETE FROM operators WHERE id = %(id)s", {"id": operator_id})


async def create_company(conn: AsyncConnection, data: dict[str, Any]) -> dict[str, Any]:
    timezone = data.get("timezone") or timezone_for_region(data["region"])
    assert_timezone(timezone)
    row = await fetch_one(
        conn,
        """
        INSERT INTO companies (inn, name, industry, region, federal_district, timezone, website, status)
        VALUES (%(inn)s, %(name)s, %(industry)s, %(region)s, %(federal_district)s, %(timezone)s, %(website)s, %(status)s)
        RETURNING id
        """,
        {**data, "timezone": timezone, "federal_district": federal_district(data["region"])},
    )
    assert row is not None
    return await get_company(conn, row["id"])


async def get_company(conn: AsyncConnection, company_id: int) -> dict[str, Any]:
    row = await fetch_one(
        conn,
        """
        SELECT id, inn, name, industry, region, federal_district, timezone, website,
               status::text AS status, lead_score, created_at
        FROM companies WHERE id = %(id)s
        """,
        {"id": company_id},
    )
    if row is None:
        raise NotFoundError(f"Компания {company_id} не найдена")
    return row


async def list_companies(conn: AsyncConnection, **filters: Any) -> tuple[list[dict], int]:
    parts: list[str] = []
    params: dict[str, Any] = {"limit": filters["limit"], "offset": filters["offset"]}
    for key in ("industry", "region", "status"):
        if filters.get(key):
            parts.append(f"{key} = %({key})s")
            params[key] = filters[key]
    if filters.get("q"):
        parts.append("name ILIKE %(q)s")
        params["q"] = f"%{filters['q']}%"
    where = _where(parts)
    total = await fetch_one(conn, f"SELECT COUNT(*) AS total FROM companies{where}", params)
    order = order_sql(filters.get("sort_by"), filters.get("sort_dir"), COMPANY_SORT, "id")
    rows = await fetch_all(
        conn,
        f"""
        SELECT id, inn, name, industry, region, federal_district, timezone, website,
               status::text AS status, lead_score, created_at
        FROM companies
        {where}
        ORDER BY {order}, id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    )
    return rows, int(total["total"] if total else 0)


async def update_company(conn: AsyncConnection, company_id: int, data: dict[str, Any]) -> dict[str, Any]:
    current = await get_company(conn, company_id)
    if "timezone" in data and data["timezone"] is not None:
        assert_timezone(data["timezone"])
    if "region" in data and data["region"] is not None and "federal_district" not in data:
        data = {**data, "federal_district": federal_district(data["region"])}
    fields = {
        key: data[key]
        for key in (
            "name",
            "industry",
            "region",
            "federal_district",
            "timezone",
            "website",
            "status",
            "lead_score",
        )
        if key in data and data[key] is not None or key == "website" and "website" in data
    }
    # website можно явно очистить
    cleaned = {}
    for key, value in data.items():
        if key in {
            "name",
            "industry",
            "region",
            "federal_district",
            "timezone",
            "website",
            "status",
            "lead_score",
        }:
            cleaned[key] = value
    if not cleaned:
        return current
    assignments = ", ".join(f"{key} = %({key})s" for key in cleaned)
    await execute(
        conn,
        f"UPDATE companies SET {assignments} WHERE id = %(id)s",
        {**cleaned, "id": company_id},
    )
    return await get_company(conn, company_id)


async def delete_company(conn: AsyncConnection, company_id: int) -> None:
    await get_company(conn, company_id)
    await execute(conn, "DELETE FROM companies WHERE id = %(id)s", {"id": company_id})


async def create_contact(conn: AsyncConnection, data: dict[str, Any]) -> dict[str, Any]:
    is_dnc = bool(data.get("is_dnc"))
    row = await fetch_one(
        conn,
        """
        INSERT INTO contacts (
            company_id, full_name, position, phone, email, is_dnc, dnc_reason, dnc_at
        )
        VALUES (
            %(company_id)s, %(full_name)s, %(position)s, %(phone)s, %(email)s,
            %(is_dnc)s, %(dnc_reason)s, CASE WHEN %(is_dnc)s THEN now() ELSE NULL END
        )
        RETURNING id
        """,
        {
            "company_id": data["company_id"],
            "full_name": data["full_name"],
            "position": data.get("position"),
            "phone": data["phone"],
            "email": data.get("email"),
            "is_dnc": is_dnc,
            "dnc_reason": data.get("dnc_reason") if is_dnc else None,
        },
    )
    assert row is not None
    return await get_contact(conn, row["id"])


async def get_contact(conn: AsyncConnection, contact_id: int) -> dict[str, Any]:
    row = await fetch_one(
        conn,
        """
        SELECT id, company_id, full_name, position, phone, email, is_dnc, dnc_reason, dnc_at, created_at
        FROM contacts WHERE id = %(id)s
        """,
        {"id": contact_id},
    )
    if row is None:
        raise NotFoundError(f"Контакт {contact_id} не найден")
    return row


async def list_contacts(conn: AsyncConnection, **filters: Any) -> tuple[list[dict], int]:
    parts: list[str] = []
    params: dict[str, Any] = {"limit": filters["limit"], "offset": filters["offset"]}
    if filters.get("company_id"):
        parts.append("company_id = %(company_id)s")
        params["company_id"] = filters["company_id"]
    if filters.get("is_dnc") is not None:
        parts.append("is_dnc = %(is_dnc)s")
        params["is_dnc"] = filters["is_dnc"]
    if filters.get("q"):
        parts.append("(full_name ILIKE %(q)s OR phone ILIKE %(q)s)")
        params["q"] = f"%{filters['q']}%"
    where = _where(parts)
    total = await fetch_one(conn, f"SELECT COUNT(*) AS total FROM contacts{where}", params)
    order = order_sql(filters.get("sort_by"), filters.get("sort_dir"), CONTACT_SORT, "id")
    rows = await fetch_all(
        conn,
        f"""
        SELECT id, company_id, full_name, position, phone, email, is_dnc, dnc_reason, dnc_at, created_at
        FROM contacts
        {where}
        ORDER BY {order}, id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    )
    return rows, int(total["total"] if total else 0)


async def update_contact(conn: AsyncConnection, contact_id: int, data: dict[str, Any]) -> dict[str, Any]:
    current = await get_contact(conn, contact_id)
    sets: list[str] = []
    params: dict[str, Any] = {"id": contact_id}
    for key in ("full_name", "position", "phone", "email"):
        if key in data:
            sets.append(f"{key} = %({key})s")
            params[key] = data[key]
    if "is_dnc" in data:
        sets.append("is_dnc = %(is_dnc)s")
        params["is_dnc"] = data["is_dnc"]
        if data["is_dnc"]:
            sets.append("dnc_at = COALESCE(dnc_at, now())")
            sets.append("dnc_reason = %(dnc_reason)s")
            params["dnc_reason"] = data.get("dnc_reason") or current["dnc_reason"] or "Установлено через API"
        else:
            sets.append("dnc_at = NULL")
            sets.append("dnc_reason = NULL")
    elif "dnc_reason" in data and current["is_dnc"]:
        sets.append("dnc_reason = %(dnc_reason)s")
        params["dnc_reason"] = data["dnc_reason"]
    if not sets:
        return current
    await execute(conn, f"UPDATE contacts SET {', '.join(sets)} WHERE id = %(id)s", params)
    return await get_contact(conn, contact_id)


async def delete_contact(conn: AsyncConnection, contact_id: int) -> None:
    await get_contact(conn, contact_id)
    await execute(conn, "DELETE FROM contacts WHERE id = %(id)s", {"id": contact_id})


async def add_contact_tag(conn: AsyncConnection, contact_id: int, tag_id: int) -> None:
    await get_contact(conn, contact_id)
    await get_tag(conn, tag_id)
    await execute(
        conn,
        """
        INSERT INTO contact_tags (contact_id, tag_id)
        VALUES (%(contact_id)s, %(tag_id)s)
        ON CONFLICT DO NOTHING
        """,
        {"contact_id": contact_id, "tag_id": tag_id},
    )


async def remove_contact_tag(conn: AsyncConnection, contact_id: int, tag_id: int) -> None:
    await execute(
        conn,
        "DELETE FROM contact_tags WHERE contact_id = %(contact_id)s AND tag_id = %(tag_id)s",
        {"contact_id": contact_id, "tag_id": tag_id},
    )


async def create_campaign(conn: AsyncConnection, data: dict[str, Any]) -> dict[str, Any]:
    row = await fetch_one(
        conn,
        """
        INSERT INTO campaigns (
            name, description, start_date, end_date, status, max_attempts_per_contact, target_conversions
        )
        VALUES (
            %(name)s, %(description)s, %(start_date)s, %(end_date)s, %(status)s,
            %(max_attempts_per_contact)s, %(target_conversions)s
        )
        RETURNING id
        """,
        data,
    )
    assert row is not None
    return await get_campaign(conn, row["id"])


async def get_campaign(conn: AsyncConnection, campaign_id: int) -> dict[str, Any]:
    row = await fetch_one(
        conn,
        """
        SELECT id, name, description, start_date, end_date, status::text AS status,
               max_attempts_per_contact, target_conversions, created_at
        FROM campaigns WHERE id = %(id)s
        """,
        {"id": campaign_id},
    )
    if row is None:
        raise NotFoundError(f"Кампания {campaign_id} не найдена")
    return row


async def list_campaigns(conn: AsyncConnection, **filters: Any) -> tuple[list[dict], int]:
    parts: list[str] = []
    params: dict[str, Any] = {"limit": filters["limit"], "offset": filters["offset"]}
    if filters.get("status"):
        parts.append("status = %(status)s")
        params["status"] = filters["status"]
    if filters.get("q"):
        parts.append("name ILIKE %(q)s")
        params["q"] = f"%{filters['q']}%"
    where = _where(parts)
    total = await fetch_one(conn, f"SELECT COUNT(*) AS total FROM campaigns{where}", params)
    order = order_sql(filters.get("sort_by"), filters.get("sort_dir"), CAMPAIGN_SORT, "id")
    rows = await fetch_all(
        conn,
        f"""
        SELECT id, name, description, start_date, end_date, status::text AS status,
               max_attempts_per_contact, target_conversions, created_at
        FROM campaigns
        {where}
        ORDER BY {order}, id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    )
    return rows, int(total["total"] if total else 0)


async def update_campaign(conn: AsyncConnection, campaign_id: int, data: dict[str, Any]) -> dict[str, Any]:
    await get_campaign(conn, campaign_id)
    fields = {
        key: data[key]
        for key in (
            "name",
            "description",
            "start_date",
            "end_date",
            "status",
            "max_attempts_per_contact",
            "target_conversions",
        )
        if key in data
    }
    if not fields:
        return await get_campaign(conn, campaign_id)
    assignments = ", ".join(f"{key} = %({key})s" for key in fields)
    await execute(
        conn,
        f"UPDATE campaigns SET {assignments} WHERE id = %(id)s",
        {**fields, "id": campaign_id},
    )
    return await get_campaign(conn, campaign_id)


async def delete_campaign(conn: AsyncConnection, campaign_id: int) -> None:
    await get_campaign(conn, campaign_id)
    await execute(conn, "DELETE FROM campaigns WHERE id = %(id)s", {"id": campaign_id})


async def create_script(conn: AsyncConnection, data: dict[str, Any]) -> dict[str, Any]:
    await get_campaign(conn, data["campaign_id"])
    version = data.get("version")
    if version is None:
        current = await fetch_one(
            conn,
            "SELECT COALESCE(MAX(version), 0) AS version FROM scripts WHERE campaign_id = %(id)s",
            {"id": data["campaign_id"]},
        )
        version = int(current["version"] if current else 0) + 1
    row = await fetch_one(
        conn,
        """
        INSERT INTO scripts (campaign_id, version, title, body, is_active)
        VALUES (%(campaign_id)s, %(version)s, %(title)s, %(body)s, %(is_active)s)
        RETURNING id
        """,
        {**data, "version": version},
    )
    assert row is not None
    return await get_script(conn, row["id"])


NODE_TREE_SQL = """
WITH RECURSIVE tree AS (
    SELECT
        id,
        script_id,
        parent_node_id,
        step_type,
        title,
        prompt_text,
        sort_order,
        is_terminal,
        created_at,
        1 AS depth,
        title::text AS path
    FROM script_nodes
    WHERE script_id = %(script_id)s
      AND parent_node_id IS NULL
    UNION ALL
    SELECT
        n.id,
        n.script_id,
        n.parent_node_id,
        n.step_type,
        n.title,
        n.prompt_text,
        n.sort_order,
        n.is_terminal,
        n.created_at,
        t.depth + 1,
        t.path || ' > ' || n.title
    FROM script_nodes n
    JOIN tree t ON n.parent_node_id = t.id
)
SELECT *
FROM tree
ORDER BY depth, sort_order, id
"""


async def create_script_node(conn: AsyncConnection, script_id: int, data: dict[str, Any]) -> dict[str, Any]:
    await get_script(conn, script_id)
    row = await fetch_one(
        conn,
        """
        INSERT INTO script_nodes (
            script_id, parent_node_id, step_type, title, prompt_text, sort_order, is_terminal
        )
        VALUES (
            %(script_id)s, %(parent_node_id)s, %(step_type)s, %(title)s,
            %(prompt_text)s, %(sort_order)s, %(is_terminal)s
        )
        RETURNING
            id, script_id, parent_node_id, step_type, title, prompt_text,
            sort_order, is_terminal, created_at
        """,
        {**data, "script_id": script_id},
    )
    assert row is not None
    return row


async def list_script_nodes(conn: AsyncConnection, script_id: int) -> list[dict[str, Any]]:
    await get_script(conn, script_id)
    return await fetch_all(conn, NODE_TREE_SQL, {"script_id": script_id})


async def get_script(conn: AsyncConnection, script_id: int) -> dict[str, Any]:
    row = await fetch_one(
        conn,
        """
        SELECT id, campaign_id, version, title, body, is_active, created_at
        FROM scripts WHERE id = %(id)s
        """,
        {"id": script_id},
    )
    if row is None:
        raise NotFoundError(f"Скрипт {script_id} не найден")
    return row


async def list_scripts(conn: AsyncConnection, **filters: Any) -> tuple[list[dict], int]:
    parts: list[str] = []
    params: dict[str, Any] = {"limit": filters["limit"], "offset": filters["offset"]}
    if filters.get("campaign_id"):
        parts.append("campaign_id = %(campaign_id)s")
        params["campaign_id"] = filters["campaign_id"]
    if filters.get("is_active") is not None:
        parts.append("is_active = %(is_active)s")
        params["is_active"] = filters["is_active"]
    where = _where(parts)
    total = await fetch_one(conn, f"SELECT COUNT(*) AS total FROM scripts{where}", params)
    order = order_sql(filters.get("sort_by"), filters.get("sort_dir"), SCRIPT_SORT, "id")
    rows = await fetch_all(
        conn,
        f"""
        SELECT id, campaign_id, version, title, body, is_active, created_at
        FROM scripts
        {where}
        ORDER BY {order}, id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    )
    return rows, int(total["total"] if total else 0)


async def update_script(conn: AsyncConnection, script_id: int, data: dict[str, Any]) -> dict[str, Any]:
    await get_script(conn, script_id)
    fields = {key: data[key] for key in ("title", "body", "is_active") if key in data}
    if fields:
        assignments = ", ".join(f"{key} = %({key})s" for key in fields)
        await execute(
            conn,
            f"UPDATE scripts SET {assignments} WHERE id = %(id)s",
            {**fields, "id": script_id},
        )
    return await get_script(conn, script_id)


async def delete_script(conn: AsyncConnection, script_id: int) -> None:
    await get_script(conn, script_id)
    await execute(conn, "DELETE FROM scripts WHERE id = %(id)s", {"id": script_id})


async def create_tag(conn: AsyncConnection, data: dict[str, Any]) -> dict[str, Any]:
    row = await fetch_one(
        conn,
        "INSERT INTO tags (name, category) VALUES (%(name)s, %(category)s) RETURNING id, name, category",
        data,
    )
    assert row is not None
    return row


async def get_tag(conn: AsyncConnection, tag_id: int) -> dict[str, Any]:
    row = await fetch_one(
        conn,
        "SELECT id, name, category FROM tags WHERE id = %(id)s",
        {"id": tag_id},
    )
    if row is None:
        raise NotFoundError(f"Тег {tag_id} не найден")
    return row


async def list_tags(conn: AsyncConnection, **filters: Any) -> tuple[list[dict], int]:
    parts: list[str] = []
    params: dict[str, Any] = {"limit": filters["limit"], "offset": filters["offset"]}
    if filters.get("category"):
        parts.append("category = %(category)s")
        params["category"] = filters["category"]
    if filters.get("q"):
        parts.append("name ILIKE %(q)s")
        params["q"] = f"%{filters['q']}%"
    where = _where(parts)
    total = await fetch_one(conn, f"SELECT COUNT(*) AS total FROM tags{where}", params)
    order = order_sql(filters.get("sort_by"), filters.get("sort_dir"), TAG_SORT, "id")
    rows = await fetch_all(
        conn,
        f"SELECT id, name, category FROM tags {where} ORDER BY {order}, id LIMIT %(limit)s OFFSET %(offset)s",
        params,
    )
    return rows, int(total["total"] if total else 0)


async def delete_tag(conn: AsyncConnection, tag_id: int) -> None:
    await get_tag(conn, tag_id)
    await execute(conn, "DELETE FROM tags WHERE id = %(id)s", {"id": tag_id})


async def create_deal(conn: AsyncConnection, data: dict[str, Any]) -> dict[str, Any]:
    row = await fetch_one(
        conn,
        """
        INSERT INTO deals (call_id, company_id, contact_id, operator_id, amount, stage)
        VALUES (%(call_id)s, %(company_id)s, %(contact_id)s, %(operator_id)s, %(amount)s, %(stage)s)
        RETURNING id
        """,
        data,
    )
    assert row is not None
    return await get_deal(conn, row["id"])


async def get_deal(conn: AsyncConnection, deal_id: int) -> dict[str, Any]:
    row = await fetch_one(
        conn,
        """
        SELECT id, call_id, company_id, contact_id, operator_id, amount, stage::text AS stage, created_at
        FROM deals WHERE id = %(id)s
        """,
        {"id": deal_id},
    )
    if row is None:
        raise NotFoundError(f"Сделка {deal_id} не найдена")
    return row


async def list_deals(conn: AsyncConnection, **filters: Any) -> tuple[list[dict], int]:
    parts: list[str] = []
    params: dict[str, Any] = {"limit": filters["limit"], "offset": filters["offset"]}
    for key in ("stage", "operator_id", "company_id", "contact_id"):
        if filters.get(key):
            parts.append(f"{key} = %({key})s")
            params[key] = filters[key]
    where = _where(parts)
    total = await fetch_one(conn, f"SELECT COUNT(*) AS total FROM deals{where}", params)
    order = order_sql(filters.get("sort_by"), filters.get("sort_dir"), DEAL_SORT, "id")
    rows = await fetch_all(
        conn,
        f"""
        SELECT id, call_id, company_id, contact_id, operator_id, amount, stage::text AS stage, created_at
        FROM deals
        {where}
        ORDER BY {order}, id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    )
    return rows, int(total["total"] if total else 0)


async def update_deal_in_current_tx(
    conn: AsyncConnection, deal_id: int, data: dict[str, Any]
) -> dict[str, Any]:
    """Читает текущую сделку и пишет новые сумму/стадию в уже открытой транзакции."""
    current = await get_deal(conn, deal_id)
    amount = data.get("amount", current["amount"])
    stage = data.get("stage", current["stage"])
    updated = await fetch_one(
        conn,
        """
        UPDATE deals
        SET amount = %(amount)s, stage = %(stage)s
        WHERE id = %(id)s
        RETURNING id, call_id, company_id, contact_id, operator_id, amount, stage::text AS stage, created_at
        """,
        {"id": deal_id, "amount": amount, "stage": stage},
    )
    if updated is None:
        raise NotFoundError(f"Сделка {deal_id} не найдена")
    return updated


async def list_calls(conn: AsyncConnection, **filters: Any) -> tuple[list[dict], int]:
    parts: list[str] = []
    params: dict[str, Any] = {"limit": filters["limit"], "offset": filters["offset"]}
    if filters.get("operator_id"):
        parts.append("cl.operator_id = %(operator_id)s")
        params["operator_id"] = filters["operator_id"]
    if filters.get("contact_id"):
        parts.append("cl.contact_id = %(contact_id)s")
        params["contact_id"] = filters["contact_id"]
    if filters.get("outcome"):
        parts.append("cl.outcome = %(outcome)s")
        params["outcome"] = filters["outcome"]
    if filters.get("campaign_id"):
        parts.append("ca.campaign_id = %(campaign_id)s")
        params["campaign_id"] = filters["campaign_id"]
    if filters.get("date_from"):
        parts.append("cl.started_at >= %(date_from)s")
        params["date_from"] = filters["date_from"]
    if filters.get("date_to"):
        parts.append("cl.started_at < %(date_to)s")
        params["date_to"] = filters["date_to"]
    where = _where(parts)
    join = "JOIN campaign_assignments ca ON ca.id = cl.assignment_id"
    total = await fetch_one(
        conn,
        f"SELECT COUNT(*) AS total FROM calls cl {join}{where}",
        params,
    )
    order = order_sql(filters.get("sort_by"), filters.get("sort_dir"), CALL_SORT, "cl.id")
    rows = await fetch_all(
        conn,
        f"""
        SELECT cl.id, cl.assignment_id, cl.operator_id, cl.contact_id, cl.script_id,
               cl.started_at, cl.ended_at, cl.duration_sec, cl.outcome::text AS outcome,
               cl.notes, cl.quality_rating
        FROM calls cl
        {join}
        {where}
        ORDER BY {order}, cl.id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    )
    return rows, int(total["total"] if total else 0)
