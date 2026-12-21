"""Изменение сделки в SERIALIZABLE с повтором при 40001."""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg.connection import IsolationLevel
from psycopg_pool import AsyncConnectionPool

from app.repositories.entities import update_deal_in_current_tx


async def update_deal_serializable(
    pool: AsyncConnectionPool,
    deal_id: int,
    data: dict[str, Any],
    actor: str,
    attempts: int = 3,
) -> dict[str, Any]:
    last_error: psycopg.Error | None = None
    for _ in range(attempts):
        async with pool.connection() as conn:
            await conn.set_isolation_level(IsolationLevel.SERIALIZABLE)
            try:
                async with conn.transaction():
                    await conn.execute(
                        "SELECT set_config('TimeZone', 'UTC', true), set_config('app.user', %s, true)",
                        (actor,),
                    )
                    return await update_deal_in_current_tx(conn, deal_id, data)
            except psycopg.errors.SerializationFailure as exc:
                last_error = exc
            finally:
                await conn.set_isolation_level(IsolationLevel.READ_COMMITTED)
    assert last_error is not None
    raise last_error
