"""Пакетная загрузка контактов: битая строка не откатывает весь файл."""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

import psycopg
from psycopg import AsyncConnection

from app.core.errors import ImportFileError
from app.domain.regions import assert_timezone, federal_district, timezone_for_region
from app.repositories.common import fetch_all, fetch_one

PHONE_RE = re.compile(r"^\+[1-9]\d{7,14}$")
INN_RE = re.compile(r"^\d{10}(\d{2})?$")
REQUIRED_COLUMNS = {"inn", "contact_name", "phone"}


class ImportRowError(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def parse_upload(filename: str, raw: bytes) -> list[dict[str, str]]:
    name = (filename or "").lower()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ImportFileError("Файл должен быть в кодировке UTF-8") from exc
    if name.endswith(".json"):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ImportFileError("JSON повреждён") from exc
        if not isinstance(payload, list):
            raise ImportFileError("JSON должен быть массивом объектов")
        rows = []
        for item in payload:
            if not isinstance(item, dict):
                raise ImportFileError("Каждый элемент JSON должен быть объектом")
            rows.append({str(key): "" if value is None else str(value) for key, value in item.items()})
        return rows
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ImportFileError("В CSV нет заголовка")
    missing = REQUIRED_COLUMNS - {field.strip() for field in reader.fieldnames if field}
    if missing:
        raise ImportFileError(f"В файле нет колонок: {', '.join(sorted(missing))}")
    return list(reader)


def _cell(row: dict[str, Any], *names: str) -> str:
    for name in names:
        if name in row and row[name] is not None:
            return str(row[name]).strip()
    lowered = {str(key).strip().lower(): value for key, value in row.items()}
    for name in names:
        value = lowered.get(name.lower())
        if value is not None:
            return str(value).strip()
    return ""


async def _insert_company(conn: AsyncConnection, row: dict[str, Any]) -> int:
    inn = _cell(row, "inn")
    name = _cell(row, "company_name", "name")
    industry = _cell(row, "industry")
    region = _cell(row, "region")
    if not name or not industry or not region:
        raise ImportRowError("несуществующий ИНН")
    timezone = _cell(row, "timezone") or timezone_for_region(region)
    try:
        assert_timezone(timezone)
    except ValueError as exc:
        raise ImportRowError(str(exc)) from exc
    created = await fetch_one(
        conn,
        """
        INSERT INTO companies (inn, name, industry, region, federal_district, timezone, website, status)
        VALUES (%(inn)s, %(name)s, %(industry)s, %(region)s, %(federal_district)s, %(timezone)s, %(website)s, 'prospect')
        RETURNING id
        """,
        {
            "inn": inn,
            "name": name,
            "industry": industry,
            "region": region,
            "federal_district": federal_district(region),
            "timezone": timezone,
            "website": _cell(row, "website") or None,
        },
    )
    assert created is not None
    return int(created["id"])


async def _import_one(conn: AsyncConnection, row: dict[str, Any], seen_phones: set[str]) -> None:
    phone = _cell(row, "phone")
    name = _cell(row, "contact_name", "full_name")
    inn = _cell(row, "inn")
    if not name:
        raise ImportRowError("пустое имя")
    if not PHONE_RE.fullmatch(phone):
        raise ImportRowError("битый телефон")
    if not INN_RE.fullmatch(inn):
        raise ImportRowError("некорректный ИНН")
    if phone in seen_phones:
        raise ImportRowError("дубликат телефона")

    company = await fetch_one(conn, "SELECT id FROM companies WHERE inn = %(inn)s", {"inn": inn})
    company_id = int(company["id"]) if company else await _insert_company(conn, row)
    email = _cell(row, "email") or None
    position = _cell(row, "position") or None
    await fetch_one(
        conn,
        """
        INSERT INTO contacts (company_id, full_name, position, phone, email)
        VALUES (%(company_id)s, %(full_name)s, %(position)s, %(phone)s, %(email)s)
        RETURNING id
        """,
        {
            "company_id": company_id,
            "full_name": name,
            "position": position,
            "phone": phone,
            "email": email,
        },
    )
    tag_field = _cell(row, "tags")
    if tag_field:
        contact = await fetch_one(conn, "SELECT id FROM contacts WHERE phone = %(phone)s", {"phone": phone})
        assert contact is not None
        for tag_name in [part.strip() for part in tag_field.split("|") if part.strip()]:
            tag = await fetch_one(
                conn,
                """
                INSERT INTO tags (name, category)
                VALUES (%(name)s, 'import')
                ON CONFLICT (name) DO UPDATE SET category = tags.category
                RETURNING id
                """,
                {"name": tag_name},
            )
            assert tag is not None
            await fetch_one(
                conn,
                """
                INSERT INTO contact_tags (contact_id, tag_id)
                VALUES (%(contact_id)s, %(tag_id)s)
                ON CONFLICT DO NOTHING
                RETURNING contact_id
                """,
                {"contact_id": contact["id"], "tag_id": tag["id"]},
            )
    seen_phones.add(phone)


def _reason_from_db(exc: psycopg.Error) -> str:
    constraint = exc.diag.constraint_name or ""
    detail = exc.diag.message_detail or ""
    if isinstance(exc, psycopg.errors.UniqueViolation):
        if "phone" in constraint or "phone" in detail:
            return "дубликат телефона"
        if "inn" in constraint or "inn" in detail:
            return "дубликат ИНН"
        return "дубликат"
    if isinstance(exc, psycopg.errors.CheckViolation):
        return exc.diag.message_primary or "строка не прошла ограничение"
    return exc.diag.message_primary or "ошибка записи"


async def import_contact_rows(
    conn: AsyncConnection,
    rows: list[dict[str, Any]],
    source_name: str,
) -> dict[str, Any]:
    job = await fetch_one(
        conn,
        """
        INSERT INTO batch_import_jobs (source_name, status, total_rows)
        VALUES (%(source_name)s, 'running', %(total)s)
        RETURNING id
        """,
        {"source_name": source_name, "total": len(rows)},
    )
    assert job is not None
    job_id = int(job["id"])
    inserted = 0
    seen_phones: set[str] = set()
    for index, row in enumerate(rows, start=1):
        try:
            async with conn.transaction():
                await _import_one(conn, row, seen_phones)
        except ImportRowError as exc:
            await _store_error(conn, job_id, index, row, exc.reason)
            continue
        except psycopg.Error as exc:
            await _store_error(conn, job_id, index, row, _reason_from_db(exc))
            continue
        inserted += 1

    errors = await fetch_all(
        conn,
        """
        SELECT row_number, error_reason, raw_payload
        FROM batch_import_errors
        WHERE job_id = %(job_id)s
        ORDER BY row_number
        """,
        {"job_id": job_id},
    )
    finished = await fetch_one(
        conn,
        """
        UPDATE batch_import_jobs
        SET status = 'completed',
            inserted_rows = %(inserted)s,
            error_rows = %(errors)s,
            finished_at = now()
        WHERE id = %(job_id)s
        RETURNING id, source_name, status::text AS status, total_rows, inserted_rows, error_rows
        """,
        {"job_id": job_id, "inserted": inserted, "errors": len(errors)},
    )
    assert finished is not None
    finished["job_id"] = finished.pop("id")
    finished["errors"] = errors
    return finished


async def _store_error(
    conn: AsyncConnection,
    job_id: int,
    row_number: int,
    row: dict[str, Any],
    reason: str,
) -> None:
    payload = {str(key): None if value is None else str(value) for key, value in row.items()}
    async with conn.transaction():
        await fetch_one(
            conn,
            """
            INSERT INTO batch_import_errors (job_id, row_number, raw_payload, error_reason)
            VALUES (%(job_id)s, %(row_number)s, %(payload)s::jsonb, %(reason)s)
            RETURNING id
            """,
            {
                "job_id": job_id,
                "row_number": row_number,
                "payload": json.dumps(payload, ensure_ascii=False),
                "reason": reason,
            },
        )


async def get_import_job(conn: AsyncConnection, job_id: int) -> dict[str, Any] | None:
    job = await fetch_one(
        conn,
        """
        SELECT id, source_name, status::text AS status, total_rows, inserted_rows, error_rows
        FROM batch_import_jobs
        WHERE id = %(id)s
        """,
        {"id": job_id},
    )
    if job is None:
        return None
    errors = await fetch_all(
        conn,
        """
        SELECT row_number, error_reason, raw_payload
        FROM batch_import_errors
        WHERE job_id = %(id)s
        ORDER BY row_number
        """,
        {"id": job_id},
    )
    job["job_id"] = job.pop("id")
    job["errors"] = errors
    return job
