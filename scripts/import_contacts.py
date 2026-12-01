"""CLI пакетной загрузки контактов. Те же правила, что у POST /api/v1/imports/contacts."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
import asyncio
import json

import psycopg
from psycopg.rows import dict_row

from app.services.imports import import_contact_rows, parse_upload
from scripts.db import app_dsn


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    raw = args.path.read_bytes()
    rows = parse_upload(args.path.name, raw)
    report = asyncio.run(load(rows, args.path.name))
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    if report["error_rows"] and report["inserted_rows"] == 0:
        sys.exit(1)


async def load(rows: list[dict], source_name: str) -> dict:
    async with await psycopg.AsyncConnection.connect(app_dsn(), row_factory=dict_row) as conn:
        await conn.execute("SELECT set_config('app.user', 'import-cli', true)")
        report = await import_contact_rows(conn, rows, source_name)
        await conn.commit()
        return report


if __name__ == "__main__":
    main()
