"""Пул соединений psycopg. Каждое соединение — роль coldcall_app."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Request
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import get_settings


def create_pool() -> AsyncConnectionPool:
    settings = get_settings()
    return AsyncConnectionPool(
        settings.database_url,
        min_size=1,
        max_size=10,
        open=False,
        kwargs={"row_factory": dict_row},
    )


async def get_conn(request: Request) -> AsyncIterator:
    """Одна транзакция на HTTP-запрос. Откат при любом исключении."""
    pool: AsyncConnectionPool = request.app.state.pool
    actor = request.headers.get("x-actor", "api")[:120] or "api"
    async with pool.connection() as conn:
        await conn.execute(
            "SELECT set_config('TimeZone', 'UTC', true), set_config('app.user', %s, true)",
            (actor,),
        )
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
