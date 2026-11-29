"""lead_score и federal_district у компаний, quality_rating у звонков.

Ревизия меняет уже существующие таблицы и заполняет новые столбцы
по накопленным данным. downgrade удаляет только добавленные столбцы.
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

from app.core.sql_split import split_sql

revision = "002_lead_score"
down_revision = "001_initial"
branch_labels = None
depends_on = None

ROOT = Path(__file__).resolve().parents[2]


def _execute(path: Path) -> None:
    script = path.read_text(encoding="utf-8")
    bind = op.get_bind()
    for statement in split_sql(script):
        bind.exec_driver_sql(statement.replace("%", "%%"))


def upgrade() -> None:
    _execute(ROOT / "sql" / "002_upgrade.sql")


def downgrade() -> None:
    _execute(ROOT / "sql" / "002_downgrade.sql")
