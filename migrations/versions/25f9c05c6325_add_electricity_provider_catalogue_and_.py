"""Add Electricity provider catalogue and geographic coverage."""

from alembic import op
import sqlalchemy as sa

revision = "25f9c05c6325"
down_revision = "a4c9e7b2d610"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "electricity_providers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(180), nullable=False),
        sa.Column("website_url", sa.Text(), nullable=False),
        sa.Column("customer_care_phone", sa.String(50), nullable=True),
        sa.Column("customer_care_email", sa.String(255), nullable=True),
        sa.Column("evidence_url", sa.Text(), nullable=False),
        sa.Column(
            "verification_status",
            sa.String(20),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("created_by_admin_id", sa.Integer(), nullable=True),
        sa.Column("verified_by_admin_id", sa.Integer(), nullable=True),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "verification_status IN ('pending', 'verified', 'rejected')",
            name="ck_electricity_providers_verification_status",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_admin_id"],
            ["admins.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_admin_id"],
            ["admins.id"],
            ondelete="SET NULL",
        ),
    )

    op.create_index(
        "ix_electricity_providers_status_name",
        "electricity_providers",
        ["verification_status", "name"],
        unique=False,
    )

    op.create_table(
        "electricity_provider_coverages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider_id", sa.Integer(), nullable=False),
        sa.Column("jurisdiction_level", sa.String(20), nullable=False),
        sa.Column("country_id", sa.Integer(), nullable=True),
        sa.Column("state_id", sa.Integer(), nullable=True),
        sa.Column("district_id", sa.Integer(), nullable=True),
        sa.Column("taluka_id", sa.Integer(), nullable=True),
        sa.Column("village_id", sa.Integer(), nullable=True),
        sa.Column(
            "verification_status",
            sa.String(20),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("evidence_url", sa.Text(), nullable=False),
        sa.Column("reviewed_by_admin_id", sa.Integer(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "verification_status IN ('pending', 'verified', 'rejected')",
            name="ck_electricity_provider_coverages_status",
        ),
        sa.CheckConstraint(
            "(jurisdiction_level = 'country' AND country_id IS NOT NULL "
            "AND state_id IS NULL AND district_id IS NULL "
            "AND taluka_id IS NULL AND village_id IS NULL) OR "
            "(jurisdiction_level = 'state' AND country_id IS NULL "
            "AND state_id IS NOT NULL AND district_id IS NULL "
            "AND taluka_id IS NULL AND village_id IS NULL) OR "
            "(jurisdiction_level = 'district' AND country_id IS NULL "
            "AND state_id IS NULL AND district_id IS NOT NULL "
            "AND taluka_id IS NULL AND village_id IS NULL) OR "
            "(jurisdiction_level = 'taluka' AND country_id IS NULL "
            "AND state_id IS NULL AND district_id IS NULL "
            "AND taluka_id IS NOT NULL AND village_id IS NULL) OR "
            "(jurisdiction_level = 'village' AND country_id IS NULL "
            "AND state_id IS NULL AND district_id IS NULL "
            "AND taluka_id IS NULL AND village_id IS NOT NULL)",
            name="ck_electricity_provider_coverages_one_location",
        ),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["electricity_providers.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["country_id"], ["countries.id"]),
        sa.ForeignKeyConstraint(["state_id"], ["states.id"]),
        sa.ForeignKeyConstraint(["district_id"], ["districts.id"]),
        sa.ForeignKeyConstraint(["taluka_id"], ["talukas.id"]),
        sa.ForeignKeyConstraint(["village_id"], ["villages.id"]),
        sa.ForeignKeyConstraint(
            ["reviewed_by_admin_id"],
            ["admins.id"],
            ondelete="SET NULL",
        ),
    )

    op.create_index(
        "ix_electricity_provider_coverages_provider_status",
        "electricity_provider_coverages",
        ["provider_id", "verification_status"],
        unique=False,
    )

    for level in ("country", "state", "district", "taluka", "village"):
        op.create_index(
            f"uq_electricity_provider_coverage_{level}",
            "electricity_provider_coverages",
            ["provider_id", f"{level}_id"],
            unique=True,
            postgresql_where=sa.text(f"{level}_id IS NOT NULL"),
        )


def downgrade() -> None:
    for level in ("village", "taluka", "state", "district", "country"):
        op.drop_index(
            f"uq_electricity_provider_coverage_{level}",
            table_name="electricity_provider_coverages",
        )

    op.drop_index(
        "ix_electricity_provider_coverages_provider_status",
        table_name="electricity_provider_coverages",
    )

    op.drop_table("electricity_provider_coverages")

    op.drop_index(
        "ix_electricity_providers_status_name",
        table_name="electricity_providers",
    )

    op.drop_table("electricity_providers")
