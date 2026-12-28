"""Add Waste subtype tracking.

Revision ID: e8c4b7a21f63
Revises: d7f2a9c41b60
"""

from alembic import op
import sqlalchemy as sa

revision = "e8c4b7a21f63"
down_revision = "d7f2a9c41b60"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "complaints",
        sa.Column("waste_subtype", sa.String(length=50), nullable=True),
    )
    op.add_column(
        "complaints",
        sa.Column("waste_subtype_status", sa.String(length=20), nullable=True),
    )
    op.create_check_constraint(
        "ck_complaints_waste_subtype_status_valid",
        "complaints",
        "waste_subtype_status IS NULL OR waste_subtype_status IN "
        "('pending', 'manual_review', 'classified')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_complaints_waste_subtype_status_valid",
        "complaints",
        type_="check",
    )
    op.drop_column("complaints", "waste_subtype_status")
    op.drop_column("complaints", "waste_subtype")
