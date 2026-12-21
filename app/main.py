"""Точка входа FastAPI."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1.router import router
from app.core.config import get_settings
from app.core.db import create_pool
from app.core.error_handlers import register_error_handlers


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_settings()
    pool = create_pool()
    await pool.open()
    app.state.pool = pool
    try:
        yield
    finally:
        await pool.close()


app = FastAPI(
    title="ColdCall CRM",
    version="1.0.0",
    summary="Управление холодными обзвонами, лидами и конверсиями",
    description=(
        "Информационная система колл-центра. Бизнес-инварианты (DNC, лимит попыток, "
        "сделка только после интереса, захват лида) исполняются в PostgreSQL. "
        "Приложение подключается ролью coldcall_app.\n\n"
        "Коды ошибок: 23505 и 23P01 → 409, 23503 → 404/409, 23514 → 422, "
        "P0001 → 400/409, 40001 → 409."
    ),
    lifespan=lifespan,
)
register_error_handlers(app)
app.include_router(router)


@app.get("/health", tags=["meta"])
async def health() -> dict[str, str]:
    pool = app.state.pool
    async with pool.connection() as conn:
        await conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/", tags=["meta"])
async def root() -> dict[str, str]:
    return {"service": "coldcall-crm", "docs": "/docs"}
