"""Initial Creator Brahma schema and PostgreSQL Row-Level Security (RLS)

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-23
"""

from alembic import op
from sqlalchemy import text

from app.db.models import TENANT_TABLES, Base

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)

    if bind.dialect.name == "postgresql":
        # Grant table access to runtime app role and enable + FORCE RLS on all tenant tables
        for table in TENANT_TABLES:
            op.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            op.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
            op.execute(text(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table}"))
            op.execute(
                text(
                    f"""
                    CREATE POLICY tenant_isolation_{table} ON {table}
                    USING (workspace_id = nullif(current_setting('app.workspace_id', true), ''))
                    WITH CHECK (workspace_id = nullif(current_setting('app.workspace_id', true), ''))
                    """
                )
            )
        # Ensure runtime app role has privileges on all created tables
        op.execute(
            text(
                """
                DO $$
                BEGIN
                    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'brahma_app') THEN
                        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO brahma_app;
                    END IF;
                END
                $$;
                """
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
