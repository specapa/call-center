"""Демонстрация гонки без блокировок и двух защищённых протоколов.

Функции открывают независимые соединения, чтобы аномалия была настоящей,
а не следствием одного клиентского курсора.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

import psycopg
from psycopg.connection import IsolationLevel


async def naive_double_claim(dsn: str, campaign_id: int, operator_a: int, operator_b: int) -> tuple[int, int]:
    """Два оператора читают одну и ту же строку очереди и оба её записывают на себя."""
    barrier = asyncio.Barrier(2)

    async def once(operator_id: int) -> int:
        async with await psycopg.AsyncConnection.connect(dsn) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT id
                    FROM campaign_assignments
                    WHERE campaign_id = %s AND status = 'new'
                    ORDER BY priority DESC, id
                    LIMIT 1
                    """,
                    (campaign_id,),
                )
                row = await cur.fetchone()
                if row is None:
                    raise RuntimeError("Наивный захват не нашёл назначение")
                assignment_id = int(row[0])
                await asyncio.wait_for(barrier.wait(), timeout=10)
                await cur.execute(
                    """
                    UPDATE campaign_assignments
                    SET assigned_operator_id = %s,
                        status = 'in_progress',
                        locked_until = now() + INTERVAL '15 minutes',
                        updated_at = now()
                    WHERE id = %s
                    """,
                    (operator_id, assignment_id),
                )
            await conn.commit()
            return assignment_id

    first, second = await asyncio.gather(once(operator_a), once(operator_b))
    return first, second


async def skip_locked_claim(dsn: str, campaign_id: int, operator_a: int, operator_b: int) -> tuple[int | None, int | None]:
    """Защита очереди: fn_claim_next_lead берёт разные строки через SKIP LOCKED."""

    async def once(operator_id: int) -> int | None:
        async with await psycopg.AsyncConnection.connect(dsn) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT fn_claim_next_lead(%s, %s, 15)",
                    (campaign_id, operator_id),
                )
                row = await cur.fetchone()
            await conn.commit()
            if row is None or row[0] is None:
                return None
            return int(row[0])

    return tuple(await asyncio.gather(once(operator_a), once(operator_b)))  # type: ignore[return-value]


async def serializable_amount_conflict(dsn: str, deal_id: int) -> list[str]:
    """Два чтения одной суммы и две записи. SERIALIZABLE отклоняет одну транзакцию кодом 40001."""
    barrier = asyncio.Barrier(2)

    async def once(delta: Decimal) -> str:
        try:
            async with await psycopg.AsyncConnection.connect(dsn) as conn:
                await conn.set_isolation_level(IsolationLevel.SERIALIZABLE)
                async with conn.transaction():
                    async with conn.cursor() as cur:
                        await cur.execute("SELECT amount FROM deals WHERE id = %s", (deal_id,))
                        row = await cur.fetchone()
                        if row is None:
                            raise RuntimeError("Сделка для конфликта не найдена")
                        current = row[0]
                        await asyncio.wait_for(barrier.wait(), timeout=10)
                        await cur.execute(
                            "UPDATE deals SET amount = %s WHERE id = %s",
                            (current + delta, deal_id),
                        )
            return "ok"
        except psycopg.errors.SerializationFailure:
            return "serialization_failure"

    results = await asyncio.gather(once(Decimal("10.00")), once(Decimal("25.00")))
    return list(results)


async def complete_call_and_expect_rollback(dsn: str, params: tuple) -> str:
    """Невалидная сумма сделки должна откатить и звонок, и изменение назначения."""
    async with await psycopg.AsyncConnection.connect(dsn) as conn:
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT call_id, deal_id, assignment_status
                    FROM fn_complete_call(
                        %s, %s, %s, %s, %s, %s::call_outcome, %s, %s, %s::deal_stage
                    )
                    """,
                    params,
                )
                await cur.fetchone()
            await conn.commit()
            return "committed"
        except psycopg.Error as exc:
            await conn.rollback()
            return exc.sqlstate or "error"
