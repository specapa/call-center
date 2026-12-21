"""Начальная схема ColdCall CRM: таблицы, ограничения, триггеры, функции, представления."""

from __future__ import annotations

from pathlib import Path

from alembic import op

from app.core.sql_split import split_sql

revision = "001_initial"
down_revision = None
branch_labels = None
depends_on = None

ROOT = Path(__file__).resolve().parents[2]


def _execute(path: Path) -> None:
    script = path.read_text(encoding="utf-8")
    bind = op.get_bind()
    for statement in split_sql(script):
        # psycopg считает одиночный % плейсхолдером даже внутри dollar-quote.
        # Удвоение возвращает в функцию исходный формат RAISE '... % ...'.
        bind.exec_driver_sql(statement.replace("%", "%%"))


def upgrade() -> None:
    _execute(ROOT / "sql" / "schema.sql")


def downgrade() -> None:
    _execute(ROOT / "sql" / "downgrade_001.sql")
