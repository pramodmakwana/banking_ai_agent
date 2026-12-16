"""mock company registry for business onboarding (KYC-004)

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-15 23:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mock_registry_companies",
        sa.Column("company_number", sa.String(32), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column("incorporated_on", sa.Date()),
        sa.Column("registered_address", sa.Text()),
        sa.Column("shareholders", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("officers", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("company_number", name=op.f("pk_mock_registry_companies")),
    )


def downgrade() -> None:
    op.drop_table("mock_registry_companies")
