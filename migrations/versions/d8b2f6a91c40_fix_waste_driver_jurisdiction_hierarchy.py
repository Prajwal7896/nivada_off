"""Fix Waste Driver jurisdiction hierarchy constraint.

Revision ID: d8b2f6a91c40
Revises: c3f8a1d92b70
"""

from alembic import op

revision = "d8b2f6a91c40"
down_revision = "c3f8a1d92b70"
branch_labels = None
depends_on = None


_NEW_CONSTRAINT = (
    "(jurisdiction_level IS NULL AND country_id IS NULL AND state_id IS NULL "
    "AND district_id IS NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
    "(jurisdiction_level = 'country' AND country_id IS NOT NULL AND state_id IS NULL "
    "AND district_id IS NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
    "(jurisdiction_level = 'state' AND country_id IS NOT NULL AND state_id IS NOT NULL "
    "AND district_id IS NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
    "(jurisdiction_level = 'district' AND country_id IS NOT NULL AND state_id IS NOT NULL "
    "AND district_id IS NOT NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
    "(jurisdiction_level = 'taluka' AND country_id IS NOT NULL AND state_id IS NOT NULL "
    "AND district_id IS NOT NULL AND taluka_id IS NOT NULL AND village_id IS NULL) OR "
    "(jurisdiction_level = 'village' AND country_id IS NOT NULL AND state_id IS NOT NULL "
    "AND district_id IS NOT NULL AND taluka_id IS NOT NULL AND village_id IS NOT NULL)"
)

_OLD_CONSTRAINT = (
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
    "AND district_id IS NULL AND taluka_id IS NULL AND village_id IS NOT NULL)"
)


def upgrade() -> None:
    op.drop_constraint(
        "ck_waste_drivers_jurisdiction_assignment",
        "waste_drivers",
        type_="check",
    )
    op.create_check_constraint(
        "ck_waste_drivers_jurisdiction_assignment",
        "waste_drivers",
        _NEW_CONSTRAINT,
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_waste_drivers_jurisdiction_assignment",
        "waste_drivers",
        type_="check",
    )
    op.create_check_constraint(
        "ck_waste_drivers_jurisdiction_assignment",
        "waste_drivers",
        _OLD_CONSTRAINT,
    )
