"""Add missing complaint category Other."""

from alembic import op
import sqlalchemy as sa

revision = "a1e70246a75a"
down_revision = "6d3a9f2c1b80"
branch_labels = None
depends_on = None

_CATEGORY_NAME = "Other"
_MARKER_DESCRIPTION = f"Added by Alembic migration {revision}"


def upgrade():
    bind = op.get_bind()
    existing = bind.execute(
        sa.text("SELECT id FROM complaint_categories WHERE name ILIKE :name"),
        {"name": _CATEGORY_NAME},
    ).fetchone()
    if existing is None:
        bind.execute(
            sa.text(
                "INSERT INTO complaint_categories (name, description) "
                "VALUES (:name, :description)"
            ),
            {"name": _CATEGORY_NAME, "description": _MARKER_DESCRIPTION},
        )


def downgrade():
    bind = op.get_bind()
    row = bind.execute(
        sa.text(
            "SELECT id FROM complaint_categories "
            "WHERE name ILIKE :name AND description = :description"
        ),
        {"name": _CATEGORY_NAME, "description": _MARKER_DESCRIPTION},
    ).fetchone()
    if row is None:
        return
    category_id = row[0]
    referenced = bind.execute(
        sa.text("SELECT 1 FROM complaints WHERE category_id = :cid LIMIT 1"),
        {"cid": category_id},
    ).fetchone()
    if referenced is not None:
        raise RuntimeError(
            "Cannot delete complaint category 'Other' (id=%d): "
            "it is referenced by existing complaints." % category_id
        )
    bind.execute(
        sa.text("DELETE FROM complaint_categories WHERE id = :cid"),
        {"cid": category_id},
    )
