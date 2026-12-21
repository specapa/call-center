"""REFRESH MATERIALIZED VIEW CONCURRENTLY от имени владельца витрины.

Внутри функции PostgreSQL запрещает CONCURRENTLY, поэтому API вызывает
обычный REFRESH через SECURITY DEFINER, а этот скрипт — параллельный вариант.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg

from scripts.db import migrator_dsn


def main() -> None:
    with psycopg.connect(migrator_dsn(), autocommit=True) as conn:
        conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_campaign_performance_summary")
    print("Витрина обновлена конкурентно")


if __name__ == "__main__":
    main()
