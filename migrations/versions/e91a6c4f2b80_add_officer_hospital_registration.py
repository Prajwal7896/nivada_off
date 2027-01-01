"""Allow public health officers to register hospitals."""

from alembic import op
import sqlalchemy as sa

revision = "e91a6c4f2b80"
down_revision = "d4e7a91c6b20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "hospitals",
        "owner_user_id",
        existing_type=sa.Integer(),
        nullable=True,
    )

    op.add_column(
        "hospitals",
        sa.Column("registered_by_officer_id", sa.Integer(), nullable=True),
    )

    op.create_foreign_key(
        "fk_hospitals_registered_by_officer_id_admins",
        "hospitals",
        "admins",
        ["registered_by_officer_id"],
        ["id"],
    )

    op.create_unique_constraint(
        "uq_hospitals_registered_by_officer_id",
        "hospitals",
        ["registered_by_officer_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_hospitals_registered_by_officer_id",
        "hospitals",
        type_="unique",
    )
    op.drop_constraint(
        "fk_hospitals_registered_by_officer_id_admins",
        "hospitals",
        type_="foreignkey",
    )
    op.drop_column("hospitals", "registered_by_officer_id")

    op.alter_column(
        "hospitals",
        "owner_user_id",
        existing_type=sa.Integer(),
        nullable=False,
    )
