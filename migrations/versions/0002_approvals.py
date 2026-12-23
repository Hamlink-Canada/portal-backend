"""Add personal Site allowances and Portal approval history."""
import sqlalchemy as sa
from alembic import op

revision = "0002_approvals"
down_revision = "portal_0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("personal_site_allowances", sa.Column("user_id", sa.String(255), primary_key=True), sa.Column("max_sites", sa.Integer, nullable=False, server_default="0"), sa.CheckConstraint("max_sites >= 0", name="valid_personal_site_limit"))
    op.create_table("personal_site_requests", sa.Column("user_id", sa.String(255), primary_key=True), sa.Column("status", sa.String(16), nullable=False), sa.Column("reason", sa.String(2000)))
    op.create_table("approval_events", sa.Column("id", sa.Integer, primary_key=True), sa.Column("kind", sa.String(24), nullable=False), sa.Column("target", sa.String(255), nullable=False), sa.Column("action", sa.String(24), nullable=False), sa.Column("actor", sa.String(255), nullable=False), sa.Column("reason", sa.String(2000)), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_approval_events_kind", "approval_events", ["kind"])
    op.create_index("ix_approval_events_target", "approval_events", ["target"])


def downgrade():
    op.drop_table("approval_events")
    op.drop_table("personal_site_requests")
    op.drop_table("personal_site_allowances")
