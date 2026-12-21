"""Дерево скрипта и шаги звонка.

Ревизия добавляет script_nodes и call_steps, не переписывая базу 001.
downgrade снимает таблицы и возвращает прежнюю сигнатуру fn_complete_call.
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

from app.core.sql_split import split_sql

revision = "003_script_tree"
down_revision = "002_lead_score"
branch_labels = None
depends_on = None

ROOT = Path(__file__).resolve().parents[2]


def _execute(path: Path) -> None:
    script = path.read_text(encoding="utf-8")
    bind = op.get_bind()
    for statement in split_sql(script):
        bind.exec_driver_sql(statement.replace("%", "%%"))


def upgrade() -> None:
    _execute(ROOT / "sql" / "003_upgrade.sql")


def downgrade() -> None:
    _execute(ROOT / "sql" / "003_downgrade.sql")
