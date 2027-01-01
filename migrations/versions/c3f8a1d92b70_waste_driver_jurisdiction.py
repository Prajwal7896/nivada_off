"""Add jurisdiction assignment to Waste Drivers.

Revision ID: c3f8a1d92b70
Revises: a7d9e2f4b610
"""

from alembic import op
import sqlalchemy as sa

revision = "c3f8a1d92b70"
down_revision = "a7d9e2f4b610"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "waste_drivers",
        sa.Column("jurisdiction_level", sa.String(length=20), nullable=True),
    )

    for column, table in (
        ("country_id", "countries"),
        ("state_id", "states"),
        ("district_id", "districts"),
        ("taluka_id", "talukas"),
        ("village_id", "villages"),
    ):
        op.add_column(
            "waste_drivers",
            sa.Column(column, sa.Integer(), nullable=True),
        )
        op.create_foreign_key(
            f"fk_waste_drivers_{column}_{table}",
            "waste_drivers",
            table,
            [column],
            ["id"],
        )

    op.create_check_constraint(
        "ck_waste_drivers_jurisdiction_assignment",
        "waste_drivers",
        "(jurisdiction_level IS NULL AND country_id IS NULL AND state_id IS NULL "
        "AND district_id IS NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
        "(jurisdiction_level = 'country' AND country_id IS NOT NULL AND state_id IS NULL "
        "AND district_id IS NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
        "(jurisdiction_level = 'state' AND country_id IS NULL AND state_id IS NOT NULL "
        "AND district_id IS NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
        "(jurisdiction_level = 'district' AND country_id IS NULL AND state_id IS NULL "
        "AND district_id IS NOT NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
        "(jurisdiction_level = 'taluka' AND country_id IS NULL AND state_id IS NULL "
        "AND district_id IS NULL AND taluka_id IS NOT NULL AND village_id IS NULL) OR "
        "(jurisdiction_level = 'village' AND country_id IS NULL AND state_id IS NULL "
        "AND district_id IS NULL AND taluka_id IS NULL AND village_id IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_waste_drivers_jurisdiction_assignment",
        "waste_drivers",
        type_="check",
    )

    for column, table in reversed((
        ("country_id", "countries"),
        ("state_id", "states"),
        ("district_id", "districts"),
        ("taluka_id", "talukas"),
        ("village_id", "villages"),
    )):
        op.drop_constraint(
            f"fk_waste_drivers_{column}_{table}",
            "waste_drivers",
            type_="foreignkey",
        )
        op.drop_column("waste_drivers", column)

    op.drop_column("waste_drivers", "jurisdiction_level")
