"""Общие операции чтения и безопасная сортировка."""

from __future__ import annotations

from typing import Any

from psycopg import AsyncConnection


def order_sql(
    sort_by: str | None,
    sort_dir: str | None,
    allowed: dict[str, str],
    default: str,
) -> str:
    column = allowed.get(sort_by or "", default)
    direction = "DESC" if (sort_dir or "").lower() == "desc" else "ASC"
    return f"{column} {direction}"


async def fetch_all(
    conn: AsyncConnection,
    query: str,
    params: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    async with conn.cursor() as cur:
        await cur.execute(query, params or {})
        rows = await cur.fetchall()
    return list(rows)


async def fetch_one(
    conn: AsyncConnection,
    query: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    rows = await fetch_all(conn, query, params)
    return rows[0] if rows else None


async def execute(conn: AsyncConnection, query: str, params: dict[str, Any] | None = None) -> int:
    async with conn.cursor() as cur:
        await cur.execute(query, params or {})
        return cur.rowcount
