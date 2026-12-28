from alembic import op
import sqlalchemy as sa

revision = "c6e4a1d9b203"
down_revision = "b4d8e2f6a190"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "water_village_alerts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("village_id", sa.Integer(), sa.ForeignKey("villages.id"), nullable=False),
        sa.Column("subtype", sa.String(length=40), nullable=False),
        sa.Column("season", sa.String(length=20), nullable=False),
        sa.Column("season_year", sa.Integer(), nullable=False),
        sa.Column("complaint_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("complaint_id", sa.Integer(), sa.ForeignKey("complaints.id"), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(), server_default=sa.func.now()),
        sa.UniqueConstraint(
            "village_id", "subtype", "season", "season_year",
            name="uq_water_village_alert_period"
        ),
    )


def downgrade() -> None:
    op.drop_table("water_village_alerts")
