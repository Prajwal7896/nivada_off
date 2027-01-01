"""Add selected Electricity provider reference to complaints."""

from alembic import op
import sqlalchemy as sa


revision = "6d3a9f2c1b80"
down_revision = "25f9c05c6325"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "complaints",
        sa.Column("electricity_provider_id", sa.Integer(), nullable=True),
    )
    op.create_index(
        "ix_complaints_electricity_provider_id",
        "complaints",
        ["electricity_provider_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_complaints_electricity_provider_id",
        "complaints",
        "electricity_providers",
        ["electricity_provider_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade():
    op.drop_constraint(
        "fk_complaints_electricity_provider_id",
        "complaints",
        type_="foreignkey",
    )
    op.drop_index(
        "ix_complaints_electricity_provider_id",
        table_name="complaints",
    )
    op.drop_column("complaints", "electricity_provider_id")
