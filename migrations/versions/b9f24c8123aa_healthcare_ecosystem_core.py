"""Add healthcare prediction, hospital services and assignment records."""
from alembic import op
import sqlalchemy as sa

revision = "b9f24c8123aa"
down_revision = ("01bfc811d221", "c41e9a7b2d60")
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("admins", sa.Column("profession", sa.String(120), nullable=True))
    op.add_column("admins", sa.Column("verification_status", sa.String(30), nullable=False, server_default="pending"))
    # Preserve access for officers who were already registered before verification metadata existed.
    op.execute("UPDATE admins SET verification_status = 'Approved' WHERE role = 'officer'")
    op.create_table(
        "officer_documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("officer_id", sa.Integer(), sa.ForeignKey("admins.id"), nullable=False),
        sa.Column("document_type", sa.String(50), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_officer_documents_officer_id", "officer_documents", ["officer_id"])
    op.create_table(
        "verification_reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entity_type", sa.String(30), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("reviewer_admin_id", sa.Integer(), sa.ForeignKey("admins.id"), nullable=True),
        sa.Column("remarks", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_verification_reviews_entity", "verification_reviews", ["entity_type", "entity_id", "created_at"])
    op.create_table(
        "healthcare_predictions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("complaint_id", sa.Integer(), sa.ForeignKey("complaints.id"), nullable=False),
        sa.Column("model_stage", sa.String(30), nullable=False),
        sa.Column("label", sa.String(160)), sa.Column("confidence", sa.Float()),
        sa.Column("model_identifier", sa.String(255)), sa.Column("model_version", sa.String(100)),
        sa.Column("status", sa.String(30), nullable=False), sa.Column("error", sa.Text()),
        sa.Column("reviewer_admin_id", sa.Integer(), sa.ForeignKey("admins.id")),
        sa.Column("review_remarks", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_healthcare_predictions_complaint_id", "healthcare_predictions", ["complaint_id"])
    op.create_table(
        "hospitals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False), sa.Column("address", sa.Text(), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False), sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("phone", sa.String(30), nullable=False),
        sa.Column("verification_status", sa.String(30), nullable=False, server_default="pending"),
        sa.Column("subscription_tier", sa.String(30), nullable=True),
        sa.Column("official_rating", sa.Float()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "hospital_services",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), sa.ForeignKey("hospitals.id"), nullable=False),
        sa.Column("service_type", sa.String(30), nullable=False), sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("professions", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("availability", sa.String(30), nullable=False, server_default="Available"), sa.Column("capacity", sa.Integer()),
        sa.Column("verification_status", sa.String(30), nullable=False, server_default="pending"),
        sa.Column("verifier_admin_id", sa.Integer(), sa.ForeignKey("admins.id")), sa.Column("verification_remarks", sa.Text()),
        sa.Column("verified_at", sa.DateTime()), sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("hospital_id", "service_type", name="uq_hospital_service_type"),
    )
    op.create_index("ix_hospital_services_hospital_id", "hospital_services", ["hospital_id"])
    op.create_index("ix_hospital_services_match", "hospital_services", ["service_type", "verification_status", "availability"])
    op.create_table(
        "hospital_documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), sa.ForeignKey("hospitals.id"), nullable=False),
        sa.Column("service_id", sa.Integer(), sa.ForeignKey("hospital_services.id")),
        sa.Column("document_type", sa.String(50), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_hospital_documents_hospital_id", "hospital_documents", ["hospital_id"])
    op.create_index("ix_hospital_documents_service_id", "hospital_documents", ["service_id"])
    op.create_table(
        "hospital_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("complaint_id", sa.Integer(), sa.ForeignKey("complaints.id"), nullable=False),
        sa.Column("hospital_id", sa.Integer(), sa.ForeignKey("hospitals.id"), nullable=False),
        sa.Column("service_type", sa.String(30), nullable=False),
        sa.Column("status", sa.String(30), nullable=False, server_default="assigned"), sa.Column("reason", sa.Text()),
        sa.Column("rejection_reason", sa.Text()), sa.Column("resolution", sa.Text()),
        sa.Column("idempotency_key", sa.String(100), unique=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_hospital_assignments_complaint_id", "hospital_assignments", ["complaint_id"])
    op.create_index("ix_hospital_assignments_hospital_status", "hospital_assignments", ["hospital_id", "status"])
    op.create_table(
        "hospital_assignment_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("assignment_id", sa.Integer(), sa.ForeignKey("hospital_assignments.id"), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_hospital_assignment_history_assignment", "hospital_assignment_history", ["assignment_id", "created_at"])
    op.create_table(
        "ambulances",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), sa.ForeignKey("hospitals.id"), nullable=False),
        sa.Column("vehicle_number", sa.String(30), nullable=False, unique=True),
        sa.Column("vehicle_type", sa.String(80), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("capabilities", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("verification_status", sa.String(30), nullable=False, server_default="Pending"),
        sa.Column("availability", sa.String(30), nullable=False, server_default="Not Available"),
        sa.Column("current_latitude", sa.Float()), sa.Column("current_longitude", sa.Float()),
        sa.Column("gps_accuracy_m", sa.Float()), sa.Column("gps_updated_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ambulances_hospital_id", "ambulances", ["hospital_id"])
    op.create_table(
        "ambulance_crew",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ambulance_id", sa.Integer(), sa.ForeignKey("ambulances.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("crew_role", sa.String(50), nullable=False),
        sa.Column("verification_status", sa.String(30), nullable=False, server_default="Pending"),
        sa.Column("verified_by_admin_id", sa.Integer(), sa.ForeignKey("admins.id")),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("ambulance_id", "user_id", name="uq_ambulance_crew_user"),
    )
    op.create_index("ix_ambulance_crew_ambulance_id", "ambulance_crew", ["ambulance_id"])
    op.create_index("ix_ambulance_crew_user_id", "ambulance_crew", ["user_id"])
    op.create_table(
        "ambulance_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("complaint_id", sa.Integer(), sa.ForeignKey("complaints.id"), nullable=False),
        sa.Column("ambulance_id", sa.Integer(), sa.ForeignKey("ambulances.id"), nullable=False),
        sa.Column("status", sa.String(40), nullable=False, server_default="Assigned"),
        sa.Column("destination_latitude", sa.Float()), sa.Column("destination_longitude", sa.Float()),
        sa.Column("route_geojson", sa.Text()), sa.Column("eta_seconds", sa.Integer()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ambulance_assignments_complaint_id", "ambulance_assignments", ["complaint_id"])
    op.create_index("ix_ambulance_assignments_ambulance_id", "ambulance_assignments", ["ambulance_id"])
    op.create_table(
        "ambulance_gps_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ambulance_id", sa.Integer(), sa.ForeignKey("ambulances.id"), nullable=False),
        sa.Column("assignment_id", sa.Integer(), sa.ForeignKey("ambulance_assignments.id")),
        sa.Column("updated_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False), sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("accuracy_m", sa.Float(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_ambulance_gps_history_vehicle_time", "ambulance_gps_history", ["ambulance_id", "recorded_at"])
    op.create_table(
        "ambulance_dispatch_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("assignment_id", sa.Integer(), sa.ForeignKey("ambulance_assignments.id"), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id")),
        sa.Column("reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ambulance_dispatch_history_assignment", "ambulance_dispatch_history", ["assignment_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_ambulance_dispatch_history_assignment", table_name="ambulance_dispatch_history")
    op.drop_table("ambulance_dispatch_history")
    op.drop_index("ix_ambulance_gps_history_vehicle_time", table_name="ambulance_gps_history")
    op.drop_table("ambulance_gps_history")
    op.drop_index("ix_ambulance_assignments_ambulance_id", table_name="ambulance_assignments")
    op.drop_index("ix_ambulance_assignments_complaint_id", table_name="ambulance_assignments")
    op.drop_table("ambulance_assignments")
    op.drop_index("ix_ambulance_crew_user_id", table_name="ambulance_crew")
    op.drop_index("ix_ambulance_crew_ambulance_id", table_name="ambulance_crew")
    op.drop_table("ambulance_crew")
    op.drop_index("ix_ambulances_hospital_id", table_name="ambulances")
    op.drop_table("ambulances")
    op.drop_index("ix_hospital_assignment_history_assignment", table_name="hospital_assignment_history")
    op.drop_table("hospital_assignment_history")
    op.drop_table("hospital_assignments")
    op.drop_index("ix_hospital_documents_service_id", table_name="hospital_documents")
    op.drop_index("ix_hospital_documents_hospital_id", table_name="hospital_documents")
    op.drop_table("hospital_documents")
    op.drop_index("ix_hospital_services_match", table_name="hospital_services")
    op.drop_index("ix_hospital_services_hospital_id", table_name="hospital_services")
    op.drop_table("hospital_services")
    op.drop_table("hospitals")
    op.drop_index("ix_healthcare_predictions_complaint_id", table_name="healthcare_predictions")
    op.drop_table("healthcare_predictions")
    op.drop_column("admins", "verification_status")
    op.drop_column("admins", "profession")
    op.drop_index("ix_verification_reviews_entity", table_name="verification_reviews")
    op.drop_table("verification_reviews")
    op.drop_index("ix_officer_documents_officer_id", table_name="officer_documents")
    op.drop_table("officer_documents")
