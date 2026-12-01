"""Миграция 002 дописывает score и оценку, не уничтожая уже загруженные строки."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg
import pytest
from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[1]
UTC = timezone.utc


def _upgrade(url: str, revision: str) -> None:
    previous = os.environ.get("MIGRATION_DATABASE_URL")
    os.environ["MIGRATION_DATABASE_URL"] = url
    try:
        command.upgrade(Config(str(ROOT / "alembic.ini")), revision)
    finally:
        if previous is None:
            os.environ.pop("MIGRATION_DATABASE_URL", None)
        else:
            os.environ["MIGRATION_DATABASE_URL"] = previous


def _downgrade(url: str, revision: str) -> None:
    previous = os.environ.get("MIGRATION_DATABASE_URL")
    os.environ["MIGRATION_DATABASE_URL"] = url
    try:
        command.downgrade(Config(str(ROOT / "alembic.ini")), revision)
    finally:
        if previous is None:
            os.environ.pop("MIGRATION_DATABASE_URL", None)
        else:
            os.environ["MIGRATION_DATABASE_URL"] = previous


def _admin_url(url: str) -> str:
    parsed = urlsplit(url)
    user = quote(os.environ.get("POSTGRES_USER", "postgres"))
    password = quote(os.environ["POSTGRES_PASSWORD"])
    netloc = f"{user}:{password}@{parsed.hostname}:{parsed.port or 5432}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))


async def test_lead_score_backfill_survives_downgrade():
    url = os.environ.get("MIGTEST_DATABASE_URL")
    if not url:
        pytest.skip("MIGTEST_DATABASE_URL не задан")

    # Расширения принадлежат суперпользователю и живут в public.
    # После DROP SCHEMA их создаёт только postgres, затем схема снова у migrator.
    with psycopg.connect(_admin_url(url), autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
        conn.execute("CREATE SCHEMA public AUTHORIZATION coldcall_migrator")
        conn.execute("GRANT USAGE ON SCHEMA public TO coldcall_app")
        conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        conn.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
        conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    _upgrade(url, "001_initial")
    started = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    ended = started + timedelta(seconds=60)
    with psycopg.connect(url) as conn:
        company_id = conn.execute(
            """
            INSERT INTO companies (inn, name, industry, region, timezone, status)
            VALUES ('7701234567', 'Ромашка', 'IT', 'Москва', 'Europe/Moscow', 'customer')
            RETURNING id
            """
        ).fetchone()[0]
        operator_id = conn.execute(
            """
            INSERT INTO operators (full_name, email, hired_at)
            VALUES ('Мария Операторова', 'maria.roundtrip@coldcall.test', DATE '2024-01-01')
            RETURNING id
            """
        ).fetchone()[0]
        contact_id = conn.execute(
            """
            INSERT INTO contacts (company_id, full_name, phone)
            VALUES (%s, 'Пётр Клиентов', '+74957654321')
            RETURNING id
            """,
            (company_id,),
        ).fetchone()[0]
        campaign_id = conn.execute(
            """
            INSERT INTO campaigns (name, start_date, status, max_attempts_per_contact)
            VALUES ('Сохранение данных', DATE '2026-03-01', 'active', 3)
            RETURNING id
            """
        ).fetchone()[0]
        script_id = conn.execute(
            """
            INSERT INTO scripts (campaign_id, version, title, body, is_active)
            VALUES (%s, 1, 'v1', 'Скрипт для проверки обратимой миграции данных.', TRUE)
            RETURNING id
            """,
            (campaign_id,),
        ).fetchone()[0]
        assignment_id = conn.execute(
            """
            INSERT INTO campaign_assignments (campaign_id, contact_id, assigned_operator_id)
            VALUES (%s, %s, %s)
            RETURNING id
            """,
            (campaign_id, contact_id, operator_id),
        ).fetchone()[0]
        call_id = conn.execute(
            """
            INSERT INTO calls (
                assignment_id, operator_id, contact_id, script_id,
                started_at, ended_at, duration_sec, outcome
            )
            VALUES (%s, %s, %s, %s, %s, %s, 60, 'interested')
            RETURNING id
            """,
            (assignment_id, operator_id, contact_id, script_id, started, ended),
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO deals (call_id, company_id, contact_id, operator_id, amount, stage)
            VALUES (%s, %s, %s, %s, 100, 'won')
            """,
            (call_id, company_id, contact_id, operator_id),
        )
        conn.commit()

    try:
        _upgrade(url, "head")
        with psycopg.connect(url) as conn:
            company = conn.execute(
                "SELECT name, lead_score, federal_district FROM companies WHERE inn = '7701234567'"
            ).fetchone()
            rating = conn.execute("SELECT quality_rating FROM calls WHERE id = %s", (call_id,)).fetchone()[0]
        # 10 + 20 (customer) + 10 (один interested) + 30 (won) = 70
        assert company[0] == "Ромашка"
        assert company[1] == 70
        assert company[2] == "ЦФО"
        assert rating == 5

        _downgrade(url, "001_initial")
        with psycopg.connect(url) as conn:
            name = conn.execute("SELECT name FROM companies WHERE inn = '7701234567'").fetchone()[0]
            lead_column = conn.execute(
                """
                SELECT COUNT(*)
                FROM information_schema.columns
                WHERE table_name = 'companies' AND column_name = 'lead_score'
                """
            ).fetchone()[0]
            call_still_there = conn.execute("SELECT COUNT(*) FROM calls WHERE id = %s", (call_id,)).fetchone()[0]
        assert name == "Ромашка"
        assert lead_column == 0
        assert call_still_there == 1

        _upgrade(url, "head")
        with psycopg.connect(url) as conn:
            score = conn.execute(
                "SELECT lead_score FROM companies WHERE inn = '7701234567'"
            ).fetchone()[0]
        assert score == 70
    finally:
        _upgrade(url, "head")
