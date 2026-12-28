"""Add nullable village association to citizen profiles."""

from alembic import op
import sqlalchemy as sa

revision = "b4d8e2f6a190"
down_revision = "a7c3e91b6d20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("village_id", sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        "fk_users_village_id_villages",
        "users",
        "villages",
        ["village_id"],
        ["id"]
    )
    op.create_index(
        "ix_users_village_id",
        "users",
        ["village_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_users_village_id", table_name="users")
    op.drop_constraint(
        "fk_users_village_id_villages",
        "users",
        type_="foreignkey"
    )
    op.drop_column("users", "village_id")
