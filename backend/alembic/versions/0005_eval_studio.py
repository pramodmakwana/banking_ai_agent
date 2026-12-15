"""evaluation studio: richer stored eval runs

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-15 22:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("eval_runs", sa.Column("latency_p50_ms", sa.Float(), nullable=False, server_default="0"))
    op.add_column("eval_runs", sa.Column("latency_p95_ms", sa.Float(), nullable=False, server_default="0"))
    op.add_column("eval_runs", sa.Column("progress", postgresql.JSONB(), nullable=False, server_default="{}"))
    op.add_column("eval_runs", sa.Column("error", sa.Text()))
    op.add_column("eval_case_results", sa.Column("difficulty", sa.String(32)))
    op.add_column("eval_case_results", sa.Column("error", sa.Text()))
    op.add_column("eval_case_results", sa.Column("output", postgresql.JSONB(), nullable=False, server_default="{}"))


def downgrade() -> None:
    for col in ("output", "error", "difficulty"):
        op.drop_column("eval_case_results", col)
    for col in ("error", "progress", "latency_p95_ms", "latency_p50_ms"):
        op.drop_column("eval_runs", col)
