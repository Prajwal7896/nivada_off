"""Add multi-level officer jurisdiction grants and audit history.

Revision ID: c8a1f6d9e204
Revises: f3a9c7d2e610
"""

from alembic import op
import sqlalchemy as sa


revision = "c8a1f6d9e204"
down_revision = "f3a9c7d2e610"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "officer_jurisdictions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "officer_id",
            sa.Integer(),
            sa.ForeignKey("admins.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("jurisdiction_level", sa.String(length=20), nullable=False),
        sa.Column("country_id", sa.Integer(), sa.ForeignKey("countries.id")),
        sa.Column("state_id", sa.Integer(), sa.ForeignKey("states.id")),
        sa.Column("district_id", sa.Integer(), sa.ForeignKey("districts.id")),
        sa.Column("taluka_id", sa.Integer(), sa.ForeignKey("talukas.id")),
        sa.Column("village_id", sa.Integer(), sa.ForeignKey("villages.id")),
        sa.Column(
            "approval_status",
            sa.String(length=20),
            nullable=False,
            server_default="pending",
        ),
        sa.Column(
            "approved_by_admin_id",
            sa.Integer(),
            sa.ForeignKey("admins.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            """
            num_nonnulls(country_id, state_id, district_id, taluka_id, village_id) = 1
            AND (
                (jurisdiction_level = 'country' AND country_id IS NOT NULL)
                OR (jurisdiction_level = 'state' AND state_id IS NOT NULL)
                OR (jurisdiction_level = 'district' AND district_id IS NOT NULL)
                OR (jurisdiction_level = 'taluka' AND taluka_id IS NOT NULL)
                OR (jurisdiction_level = 'village' AND village_id IS NOT NULL)
            )
            """,
            name="ck_officer_jurisdiction_level_location",
        ),
        sa.CheckConstraint(
            "approval_status IN ('pending', 'approved', 'rejected', 'revoked')",
            name="ck_officer_jurisdiction_approval_status",
        ),
    )

    op.create_index(
        "ix_officer_jurisdictions_officer_status",
        "officer_jurisdictions",
        ["officer_id", "approval_status"],
    )
    op.create_index(
        "ix_officer_jurisdictions_level_status",
        "officer_jurisdictions",
        ["jurisdiction_level", "approval_status"],
    )

    for level in ("country", "state", "district", "taluka", "village"):
        op.create_index(
            f"uq_officer_jurisdiction_{level}_active",
            "officer_jurisdictions",
            ["officer_id", f"{level}_id"],
            unique=True,
            postgresql_where=sa.text(
                f"{level}_id IS NOT NULL AND approval_status IN ('pending', 'approved')"
            ),
        )

    op.create_table(
        "officer_jurisdiction_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "jurisdiction_id",
            sa.Integer(),
            sa.ForeignKey("officer_jurisdictions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "actor_admin_id",
            sa.Integer(),
            sa.ForeignKey("admins.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("previous_status", sa.String(length=20), nullable=True),
        sa.Column("new_status", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "action IN ('submitted', 'approved', 'rejected', 'revoked', 'reopened')",
            name="ck_officer_jurisdiction_history_action",
        ),
    )

    op.create_index(
        "ix_officer_jurisdiction_history_grant_time",
        "officer_jurisdiction_history",
        ["jurisdiction_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_officer_jurisdiction_history_grant_time",
        table_name="officer_jurisdiction_history",
    )
    op.drop_table("officer_jurisdiction_history")

    for level in ("country", "state", "district", "taluka", "village"):
        op.drop_index(
            f"uq_officer_jurisdiction_{level}_active",
            table_name="officer_jurisdictions",
        )

    op.drop_index(
        "ix_officer_jurisdictions_level_status",
        table_name="officer_jurisdictions",
    )
    op.drop_index(
        "ix_officer_jurisdictions_officer_status",
        table_name="officer_jurisdictions",
    )
    op.drop_table("officer_jurisdictions")


