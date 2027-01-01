"""Create separate Waste Driver accounts.

Revision ID: a7d9e2f4b610
Revises: c8a1f6d9e204
"""

from alembic import op
import sqlalchemy as sa


revision = "a7d9e2f4b610"
down_revision = "c8a1f6d9e204"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "waste_drivers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("phone", sa.String(length=30), nullable=False),
        sa.Column("password", sa.String(), nullable=False),
        sa.Column("license_number", sa.String(length=100), nullable=True),
        sa.Column("license_document_path", sa.Text(), nullable=True),
        sa.Column(
            "verification_status",
            sa.String(length=30),
            nullable=False,
            server_default="pending",
        ),
        sa.Column(
            "reviewed_by_admin_id",
            sa.Integer(),
            sa.ForeignKey("admins.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("review_remarks", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "verification_status IN ('pending', 'approved', 'rejected')",
            name="ck_waste_drivers_verification_status",
        ),
    )

    op.create_index(
        "ix_waste_drivers_email",
        "waste_drivers",
        ["email"],
        unique=True,
    )
    op.create_index(
        "ix_waste_drivers_status_created",
        "waste_drivers",
        ["verification_status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_waste_drivers_status_created",
        table_name="waste_drivers",
    )
    op.drop_index(
        "ix_waste_drivers_email",
        table_name="waste_drivers",
    )
    op.drop_table("waste_drivers")
