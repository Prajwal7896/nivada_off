from alembic import op
import sqlalchemy as sa

revision = "d7f2a9c41b60"
down_revision = "c6e4a1d9b203"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "complaints",
        sa.Column("waste_location_type", sa.String(length=30), nullable=True),
    )
    op.create_check_constraint(
        "ck_complaints_waste_location_type_valid",
        "complaints",
        "waste_location_type IS NULL OR waste_location_type IN ('Household', 'Public Place')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_complaints_waste_location_type_valid",
        "complaints",
        type_="check",
    )
    op.drop_column("complaints", "waste_location_type")
