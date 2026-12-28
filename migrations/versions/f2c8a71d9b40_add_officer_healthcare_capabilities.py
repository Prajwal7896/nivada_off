"""Add exact healthcare capabilities for officers."""

from alembic import op
import sqlalchemy as sa

revision = "f2c8a71d9b40"
down_revision = "e91a6c4f2b80"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "officer_healthcare_capabilities",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("officer_id", sa.Integer(), nullable=False),
        sa.Column("profession", sa.String(length=160), nullable=False),
        sa.Column("service", sa.String(length=40), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["officer_id"],
            ["admins.id"],
            name="fk_officer_healthcare_capabilities_officer_id_admins",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "officer_id",
            "profession",
            "service",
            name="uq_officer_healthcare_capability",
        ),
    )
    op.create_index(
        "ix_officer_healthcare_capabilities_officer_id",
        "officer_healthcare_capabilities",
        ["officer_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_officer_healthcare_capabilities_officer_id",
        table_name="officer_healthcare_capabilities",
    )
    op.drop_table("officer_healthcare_capabilities")
