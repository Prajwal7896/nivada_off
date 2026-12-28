"""Persist the crew member assigned to each ambulance dispatch."""
from alembic import op
import sqlalchemy as sa

revision = "d4e7a91c6b20"
down_revision = "b9f24c8123aa"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ambulance_assignments",
        sa.Column("crew_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_ambulance_assignments_crew_id",
        "ambulance_assignments",
        "ambulance_crew",
        ["crew_id"],
        ["id"],
    )
    op.create_index(
        "ix_ambulance_assignments_crew_id",
        "ambulance_assignments",
        ["crew_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_ambulance_assignments_crew_id", table_name="ambulance_assignments")
    op.drop_constraint(
        "fk_ambulance_assignments_crew_id",
        "ambulance_assignments",
        type_="foreignkey",
    )
    op.drop_column("ambulance_assignments", "crew_id")
