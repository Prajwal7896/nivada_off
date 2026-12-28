"""Add nullable Water complaint subtype."""

from alembic import op
import sqlalchemy as sa

revision = "a7c3e91b6d20"
down_revision = "f2c8a71d9b40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "complaints",
        sa.Column("water_subtype", sa.String(length=40), nullable=True)
    )
    op.create_check_constraint(
        "ck_complaints_water_subtype_valid",
        "complaints",
        "water_subtype IS NULL OR water_subtype IN "
        "('Flood', 'Lack of Water', 'Water Overflow', 'Water Pollution')"
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_complaints_water_subtype_valid",
        "complaints",
        type_="check"
    )
    op.drop_column("complaints", "water_subtype")
