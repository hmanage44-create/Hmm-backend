"""Ensure integration tables are MySQL-safe without server-side defaults on TEXT.

Revision ID: 0005_fix_integration_mysql
Revises: 0004_ai_receptionist_integration
Create Date: 2026-11-18
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0005_fix_integration_mysql"
down_revision = "0004_ai_receptionist_integration"
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "tenant_integrations" in existing_tables:
        cols = {c["name"]: c for c in inspector.get_columns("tenant_integrations")}
        if "config_json" not in cols:
            op.add_column("tenant_integrations", sa.Column("config_json", sa.Text(), nullable=False))
    else:
        # Fallback if table was missing
        op.create_table(
            "tenant_integrations",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("integration_type", sa.String(50), nullable=False, server_default="ai_receptionist", index=True),
            sa.Column("status", sa.String(30), nullable=False, server_default="disconnected"),
            sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
            sa.Column("key_hash", sa.String(64), unique=True, nullable=True, index=True),
            sa.Column("key_prefix", sa.String(16), nullable=True),
            sa.Column("key_last4", sa.String(8), nullable=True),
            sa.Column("webhook_url", sa.String(500), nullable=True),
            sa.Column("webhook_token", sa.String(64), nullable=True),
            sa.Column("encrypted_secret", sa.Text(), nullable=True),
            sa.Column("scopes", sa.String(255), nullable=False, server_default="knowledge:read,rooms:read,reservations:read,reservations:create,escalations:create"),
            sa.Column("config_json", sa.Text(), nullable=False),
            sa.Column("last_connected_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now(), nullable=False),
            sa.UniqueConstraint("tenant_id", "integration_type", name="uq_tenant_integration_type")
        )
        op.create_index("ix_tenant_integrations_tenant_type", "tenant_integrations", ["tenant_id", "integration_type"])

def downgrade():
    pass

