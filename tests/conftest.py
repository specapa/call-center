"""Изолированная база coldcall_test. Схема накатывается alembic один раз на сессию."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
from urllib.parse import urlsplit

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from httpx import ASGITransport, AsyncClient

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

test_database_url = os.environ.get("TEST_DATABASE_URL", "")
test_migration_url = os.environ.get("TEST_MIGRATION_DATABASE_URL", "")
if urlsplit(test_database_url).path.strip("/") != "coldcall_test":
    raise RuntimeError("TEST_DATABASE_URL должен указывать на базу coldcall_test")
if urlsplit(test_migration_url).path.strip("/") != "coldcall_test":
    raise RuntimeError("TEST_MIGRATION_DATABASE_URL должен указывать на базу coldcall_test")

os.environ["DATABASE_URL"] = test_database_url
os.environ["MIGRATION_DATABASE_URL"] = test_migration_url

from app.main import app  # noqa: E402

TRUNCATE_SQL = """
TRUNCATE TABLE
    audit_log,
    batch_import_errors,
    batch_import_jobs,
    call_steps,
    deals,
    calls,
    script_nodes,
    campaign_assignments,
    contact_tags,
    scripts,
    campaigns,
    contacts,
    companies,
    tags,
    operator_profiles,
    operators
RESTART IDENTITY CASCADE
"""


@pytest.fixture(scope="session")
async def started_app():
    config = Config(str(ROOT / "alembic.ini"))
    command.upgrade(config, "head")
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture(autouse=True)
async def clean_database(started_app):
    async with await psycopg.AsyncConnection.connect(test_migration_url, autocommit=True) as conn:
        await conn.execute(TRUNCATE_SQL)
    yield


@pytest.fixture
async def conn(started_app):
    async with started_app.state.pool.connection() as connection:
        await connection.execute(
            "SELECT set_config('TimeZone', 'UTC', true), set_config('app.user', 'pytest', true)"
        )
        yield connection
        await connection.rollback()


@pytest.fixture
async def client(started_app):
    transport = ASGITransport(app=started_app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
