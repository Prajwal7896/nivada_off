"""Allow manually reviewed Electricity subtype status."""

from alembic import op

revision = "a4c9e7b2d610"
down_revision = "82b6d49681eb"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint(
        "ck_complaints_electricity_subtype_status_valid",
        "complaints",
        type_="check",
    )
    op.create_check_constraint(
        "ck_complaints_electricity_subtype_status_valid",
        "complaints",
        "electricity_subtype_status IS NULL OR electricity_subtype_status IN "
        "('pending', 'classified', 'manual_review', 'review_required', "
        "'unavailable', 'manually_reviewed')",
    )


def downgrade():
    op.execute(
        "UPDATE complaints "
        "SET electricity_subtype_status = 'manual_review' "
        "WHERE electricity_subtype_status = 'manually_reviewed'"
    )
    op.drop_constraint(
        "ck_complaints_electricity_subtype_status_valid",
        "complaints",
        type_="check",
    )
    op.create_check_constraint(
        "ck_complaints_electricity_subtype_status_valid",
        "complaints",
        "electricity_subtype_status IS NULL OR electricity_subtype_status IN "
        "('pending', 'classified', 'manual_review', 'review_required', 'unavailable')",
    )
