"""Чтение именованных SQL-запросов из sql/*.sql."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_NAME = re.compile(r"(?m)^-- name: (\w+)\s*$")


@lru_cache
def load_named_sql(relative_path: str) -> dict[str, str]:
    text = (ROOT / relative_path).read_text(encoding="utf-8")
    parts = _NAME.split(text)
    queries: dict[str, str] = {}
    index = 1
    while index + 1 < len(parts):
        name = parts[index]
        body = parts[index + 1].strip()
        if body.endswith(";"):
            body = body[:-1].strip()
        queries[name] = body
        index += 2
    return queries


def analytics_sql(name: str) -> str:
    queries = load_named_sql("sql/analytics.sql")
    try:
        return queries[name]
    except KeyError as exc:
        raise KeyError(f"В sql/analytics.sql нет запроса {name}") from exc
