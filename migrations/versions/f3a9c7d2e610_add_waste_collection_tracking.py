"""Add Household waste collection tracking.

Revision ID: f3a9c7d2e610
Revises: e8c4b7a21f63
"""

from alembic import op
import sqlalchemy as sa

revision = "f3a9c7d2e610"
down_revision = "e8c4b7a21f63"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "waste_collections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "complaint_id",
            sa.Integer(),
            sa.ForeignKey("complaints.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "assigned_admin_id",
            sa.Integer(),
            sa.ForeignKey("admins.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "status",
            sa.String(length=30),
            nullable=False,
            server_default="queued",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "complaint_id",
            name="uq_waste_collections_complaint",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'assigned')",
            name="ck_waste_collections_status_valid",
        ),
    )


def downgrade() -> None:
    op.drop_table("waste_collections")
