"""Add Electricity complaint fields."""

from alembic import op
import sqlalchemy as sa

revision = "82b6d49681eb"
down_revision = "e6c4a2b91f70"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "complaints",
        sa.Column("electricity_subtype", sa.String(40), nullable=True),
    )

    op.add_column(
        "complaints",
        sa.Column("electricity_subtype_status", sa.String(20), nullable=True),
    )

    op.add_column(
        "complaints",
        sa.Column(
            "electricity_review_required",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )

    op.add_column(
        "complaints",
        sa.Column("electricity_review_reason", sa.Text(), nullable=True),
    )

    op.create_check_constraint(
        "ck_complaints_electricity_subtype_valid",
        "complaints",
        "electricity_subtype IS NULL OR electricity_subtype IN "
        "('Electricity Absence', 'Electricity Damage')",
    )

    op.create_check_constraint(
        "ck_complaints_electricity_subtype_status_valid",
        "complaints",
        "electricity_subtype_status IS NULL OR electricity_subtype_status IN "
        "('pending', 'classified', 'manual_review', 'review_required', 'unavailable')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_complaints_electricity_subtype_status_valid",
        "complaints",
        type_="check",
    )

    op.drop_constraint(
        "ck_complaints_electricity_subtype_valid",
        "complaints",
        type_="check",
    )

    op.drop_column("complaints", "electricity_review_reason")
    op.drop_column("complaints", "electricity_review_required")
    op.drop_column("complaints", "electricity_subtype_status")
    op.drop_column("complaints", "electricity_subtype")
