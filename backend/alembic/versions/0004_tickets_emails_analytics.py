"""ticketing and email mocks; read-only analytics views and role for text-to-SQL

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-15 21:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The analytics agent's SQL runs as this role, inside a read-only transaction. It can
# read these views and nothing else: no base tables, no PII columns (identifiers are
# hashed), no writes.
VIEWS = {
    "analytics_cases": """
        SELECT id AS case_id, reference, case_type, status, risk_rating, customer_ref,
               created_at
        FROM cases""",
    "analytics_documents": """
        SELECT d.id AS document_id, d.case_id, c.customer_ref, d.doc_type,
               md5(lower(btrim(d.extracted_fields #>> '{fields,document_number,value}')))
                   AS document_number_hash,
               d.created_at
        FROM documents d JOIN cases c ON c.id = d.case_id""",
    "analytics_customers": """
        SELECT customer_id, kyc_status, md5(lower(btrim(address))) AS address_hash
        FROM mock_crm_customers""",
    "analytics_actions": """
        SELECT case_id, tool_name, status, created_at FROM proposed_actions""",
}


def upgrade() -> None:
    op.create_table(
        "mock_tickets",
        sa.Column("ticket_id", sa.String(64), primary_key=True),
        sa.Column("queue", sa.String(32), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("priority", sa.String(16), nullable=False),
        sa.Column("case_reference", sa.String(64), index=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "mock_emails",
        sa.Column("email_id", sa.String(64), primary_key=True),
        sa.Column("customer_id", sa.String(64), nullable=False, index=True),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("case_reference", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    for name, sql in VIEWS.items():
        op.execute(f"CREATE VIEW {name} AS {sql}")
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'analytics_reader') THEN
                CREATE ROLE analytics_reader NOLOGIN;
            END IF;
        END $$;
        """
    )
    op.execute("GRANT analytics_reader TO CURRENT_USER")
    op.execute("GRANT USAGE ON SCHEMA public TO analytics_reader")
    for name in VIEWS:
        op.execute(f"GRANT SELECT ON {name} TO analytics_reader")


def downgrade() -> None:
    for name in VIEWS:
        op.execute(f"DROP VIEW IF EXISTS {name}")
    op.drop_table("mock_emails")
    op.drop_table("mock_tickets")
