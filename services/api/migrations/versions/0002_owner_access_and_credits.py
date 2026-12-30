"""Add owner/user roles, credit balance columns, platform_settings, and credit_transactions

Revision ID: 0002_owner_credits
Revises: 0001_initial
Create Date: 2026-12-25
"""

import os

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision = "0002_owner_credits"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

OWNER_EMAIL = os.getenv("OWNER_EMAIL", "").strip().lower()


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Add role and credit tracking columns to users
    op.add_column("users", sa.Column("app_role", sa.String(length=16), nullable=False, server_default="USER"))
    op.add_column("users", sa.Column("credits_allocated", sa.Integer(), nullable=False, server_default="5"))
    op.add_column("users", sa.Column("credits_consumed", sa.Integer(), nullable=False, server_default="0"))

    if bind.dialect.name == "postgresql":
        op.execute(text("ALTER TABLE users ADD CONSTRAINT ck_user_credits_allocated_nonneg CHECK (credits_allocated >= 0)"))
        op.execute(text("ALTER TABLE users ADD CONSTRAINT ck_user_credits_consumed_nonneg CHECK (credits_consumed >= 0)"))

    # Promote exact owner email to OWNER when configured via OWNER_EMAIL env var
    if OWNER_EMAIL:
        op.execute(
            text("UPDATE users SET app_role = 'OWNER' WHERE lower(email) = :owner_email").bindparams(owner_email=OWNER_EMAIL)
        )

    # 2. Platform settings table (configurable default free credits)
    op.create_table(
        "platform_settings",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("default_free_credits", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("updated_by", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.execute(text("INSERT INTO platform_settings (id, default_free_credits) VALUES ('default', 5) ON CONFLICT (id) DO NOTHING"))

    # 3. Credit transactions history table
    op.create_table(
        "credit_transactions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=True),
        sa.Column("tx_type", sa.String(length=32), nullable=False),
        sa.Column("operation_type", sa.String(length=64), nullable=False),
        sa.Column("credits_delta", sa.Integer(), nullable=False),
        sa.Column("balance_after", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="completed"),
        sa.Column("request_id", sa.String(length=128), nullable=True, unique=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_credit_tx_user_created", "credit_transactions", ["user_id", "created_at"])

    if bind.dialect.name == "postgresql":
        op.execute(
            text(
                """
                DO $$
                BEGIN
                    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'brahma_app') THEN
                        GRANT SELECT, INSERT, UPDATE, DELETE ON platform_settings, credit_transactions TO brahma_app;
                    END IF;
                END
                $$;
                """
            )
        )


def downgrade() -> None:
    op.drop_index("ix_credit_tx_user_created", table_name="credit_transactions")
    op.drop_table("credit_transactions")
    op.drop_table("platform_settings")
    op.drop_column("users", "credits_consumed")
    op.drop_column("users", "credits_allocated")
    op.drop_column("users", "app_role")
