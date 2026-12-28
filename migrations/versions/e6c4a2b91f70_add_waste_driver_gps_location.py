"""Add GPS location fields to Waste Drivers.

Revision ID: e6c4a2b91f70
Revises: d8b2f6a91c40
"""

from alembic import op
import sqlalchemy as sa

revision = "e6c4a2b91f70"
down_revision = "d8b2f6a91c40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "waste_drivers",
        sa.Column("current_latitude", sa.Float(), nullable=True),
    )
    op.add_column(
        "waste_drivers",
        sa.Column("current_longitude", sa.Float(), nullable=True),
    )
    op.add_column(
        "waste_drivers",
        sa.Column("gps_accuracy_m", sa.Float(), nullable=True),
    )
    op.add_column(
        "waste_drivers",
        sa.Column("gps_updated_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_waste_drivers_gps_updated_at",
        "waste_drivers",
        ["gps_updated_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_waste_drivers_gps_updated_at",
        table_name="waste_drivers",
    )
    op.drop_column("waste_drivers", "gps_updated_at")
    op.drop_column("waste_drivers", "gps_accuracy_m")
    op.drop_column("waste_drivers", "current_longitude")
    op.drop_column("waste_drivers", "current_latitude")
