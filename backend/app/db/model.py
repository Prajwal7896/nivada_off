from sqlalchemy import (
    Column, Integer, String, Text, TIMESTAMP, Boolean, Float,
    ForeignKey, DateTime, Index, UniqueConstraint, CheckConstraint
)
from sqlalchemy import text
from sqlalchemy.sql import func
from backend.app.db.db import Base
from datetime import datetime


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String)
    email = Column(String, unique=True)
    password = Column(String)
    phone = Column(String)
    role = Column(String, default="citizen")
    village_id = Column(Integer, ForeignKey("villages.id"), nullable=True, index=True)
    created_at = Column(TIMESTAMP, server_default=func.now())

class PredictionLog(Base):
    __tablename__ = "prediction_logs"

    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer)
    predicted_category = Column(String(100))
    confidence = Column(Float)
    model_version = Column(String(50))
    created_at = Column(DateTime, default=datetime.utcnow)

class Admin(Base):
    __tablename__ = "admins"

    id = Column(Integer, primary_key=True)
    username = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False)
    password = Column(String, nullable=False)

    phone = Column(String)
    employee_code = Column(String, unique=True)
    designation = Column(String)
    profession = Column(String(120), nullable=True)
    verification_status = Column(String(30), nullable=False, default="pending", server_default="pending")

    department_id = Column(Integer, ForeignKey("departments.id"))

    country_id = Column(Integer, ForeignKey("countries.id"))
    state_id = Column(Integer, ForeignKey("states.id"))
    district_id = Column(Integer, ForeignKey("districts.id"))
    taluka_id = Column(Integer, ForeignKey("talukas.id"))
    village_id = Column(Integer, ForeignKey("villages.id"))

    role = Column(String, default="officer")
    created_at = Column(TIMESTAMP, server_default=func.now())


class Department(Base):
    __tablename__ = "departments"
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True)
    description = Column(Text)
    created_at = Column(TIMESTAMP, server_default=func.now())


class Country(Base):
    __tablename__ = "countries"
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True)


class State(Base):
    __tablename__ = "states"

    __table_args__ = (
        Index("ix_states_country_name", "country_id", "name"),
    )
    id = Column(Integer, primary_key=True)
    name = Column(String)
    country_id = Column(Integer, ForeignKey("countries.id"))


class District(Base):
    __tablename__ = "districts"

    __table_args__ = (
        Index("ix_districts_state_name", "state_id", "name"),
    )
    id = Column(Integer, primary_key=True)
    name = Column(String)
    state_id = Column(Integer, ForeignKey("states.id"))


class Taluka(Base):
    __tablename__ = "talukas"
    id = Column(Integer, primary_key=True)
    name = Column(String)
    __table_args__ = (
        Index("ix_talukas_district_name", "district_id", "name"),
    )
    district_id = Column(Integer, ForeignKey("districts.id"))


class Village(Base):
    __tablename__ = "villages"
    __table_args__ = (
        Index("ix_villages_taluka_name", "taluka_id", "name"),
    )
    id = Column(Integer, primary_key=True)
    name = Column(String)
    taluka_id = Column(Integer, ForeignKey("talukas.id"))


class ComplaintCategory(Base):
    __tablename__ = "complaint_categories"
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True)
    description = Column(Text)


class Complaint(Base):
    __tablename__ = "complaints"
    __table_args__ = (
        CheckConstraint(
            "water_subtype IS NULL OR water_subtype IN "
            "('Flood', 'Lack of Water', 'Water Overflow', 'Water Pollution')",
            name="ck_complaints_water_subtype_valid"
        ),
        CheckConstraint(
            "waste_location_type IS NULL OR waste_location_type IN ('Household', 'Public Place')",
            name="ck_complaints_waste_location_type_valid"
        ),
        CheckConstraint(
            "waste_subtype_status IS NULL OR waste_subtype_status IN "
            "('pending', 'manual_review', 'classified')",
            name="ck_complaints_waste_subtype_status_valid"
        ),
        CheckConstraint(
            "electricity_subtype IS NULL OR electricity_subtype IN "
            "('Electricity Absence', 'Electricity Damage')",
            name="ck_complaints_electricity_subtype_valid"
        ),
        CheckConstraint(
            "electricity_subtype_status IS NULL OR electricity_subtype_status IN "
            "('pending', 'classified', 'manual_review', 'review_required', 'unavailable', 'manually_reviewed')",
            name="ck_complaints_electricity_subtype_status_valid"
        ),
    )
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    category_id = Column(Integer, ForeignKey("complaint_categories.id"))
    department_id = Column(Integer, ForeignKey("departments.id"))
    assigned_admin_id = Column(Integer, ForeignKey("admins.id"))
    complaint_text = Column(Text)
    address = Column(Text)
    latitude = Column(Float)
    longitude = Column(Float)
    country_id = Column(Integer, ForeignKey("countries.id"))
    state_id = Column(Integer, ForeignKey("states.id"))
    district_id = Column(Integer, ForeignKey("districts.id"))
    taluka_id = Column(Integer, ForeignKey("talukas.id"))
    village_id = Column(Integer, ForeignKey("villages.id"))
    water_subtype = Column(String(40), nullable=True)
    electricity_subtype = Column(String(40), nullable=True)
    electricity_subtype_status = Column(String(20), nullable=True)
    electricity_review_required = Column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    electricity_review_reason = Column(Text, nullable=True)
    electricity_provider_id = Column(
        Integer,
        ForeignKey("electricity_providers.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    waste_location_type = Column(String(30), nullable=True)
    waste_subtype = Column(String(50), nullable=True)
    waste_subtype_status = Column(String(20), nullable=True)
    image_path = Column(Text)
    status = Column(String, default="pending")
    priority = Column(String, default="medium")
    ai_confidence = Column(Float)
    ai_status = Column(
        String(20),
        nullable=False,
        default="queued",
        server_default="queued"
    )
    timestamp = Column(TIMESTAMP, server_default=func.now())
    updated_at = Column(TIMESTAMP, server_default=func.now(), onupdate=func.now())


class WasteCollection(Base):
    """Household waste collection tracking, separate from complaint status."""

    __tablename__ = "waste_collections"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'assigned')",
            name="ck_waste_collections_status_valid",
        ),
        UniqueConstraint(
            "complaint_id",
            name="uq_waste_collections_complaint",
        ),
    )

    id = Column(Integer, primary_key=True)
    complaint_id = Column(
        Integer,
        ForeignKey("complaints.id", ondelete="CASCADE"),
        nullable=False,
    )
    assigned_admin_id = Column(
        Integer,
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
    )
    status = Column(
        String(30),
        nullable=False,
        default="queued",
        server_default="queued",
    )
    created_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        server_default=func.now(),
    )


class ComplaintAIJob(Base):
    __tablename__ = "complaint_ai_jobs"

    __table_args__ = (
        Index(
            "ix_complaint_ai_jobs_claim",
            "status",
            "next_retry_at",
            "created_at"
        ),
    )

    id = Column(Integer, primary_key=True)
    complaint_id = Column(
        Integer,
        ForeignKey("complaints.id"),
        nullable=False,
        unique=True
    )

    status = Column(
        String(20),
        nullable=False,
        default="queued",
        server_default="queued"
    )

    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    max_attempts = Column(Integer, nullable=False, default=5, server_default="5")
    next_retry_at = Column(
        TIMESTAMP,
        nullable=False,
        server_default=func.now()
    )
    locked_at = Column(TIMESTAMP, nullable=True)
    last_error = Column(Text, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now())
    updated_at = Column(
        TIMESTAMP,
        server_default=func.now(),
        onupdate=func.now()
    )


class ComplaintEvidence(Base):
    __tablename__ = "complaint_evidence"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"))
    file_path = Column(Text)
    file_type = Column(String)
    description = Column(Text)
    uploaded_at = Column(TIMESTAMP, server_default=func.now())


class ComplaintEmbedding(Base):
    __tablename__ = "complaint_embeddings"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"))
    embedding_id = Column(String)
    embedding_model = Column(String)
    created_at = Column(TIMESTAMP, server_default=func.now())


class Assignment(Base):
    __tablename__ = "assignments"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"))
    admin_id = Column(Integer, ForeignKey("admins.id"))
    assigned_by = Column(Integer, ForeignKey("admins.id"))
    assigned_at = Column(TIMESTAMP, server_default=func.now())
    status = Column(String, default="assigned")


class SLARule(Base):
    __tablename__ = "sla_rules"
    id = Column(Integer, primary_key=True)
    category_id = Column(Integer, ForeignKey("complaint_categories.id"))
    priority = Column(String)
    duration_hours = Column(Integer)
    active = Column(Boolean, default=True)


class ComplaintSLA(Base):
    __tablename__ = "complaint_sla"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"))
    sla_rule_id = Column(Integer, ForeignKey("sla_rules.id"))
    start_time = Column(TIMESTAMP, server_default=func.now())
    deadline = Column(TIMESTAMP)
    status = Column(String, default="active")


class Escalation(Base):
    __tablename__ = "escalations"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"))
    from_admin_id = Column(Integer, ForeignKey("admins.id"))
    to_admin_id = Column(Integer, ForeignKey("admins.id"))
    reason = Column(Text)
    level = Column(Integer)
    status = Column(String, default="pending")
    created_at = Column(TIMESTAMP, server_default=func.now())


class ComplaintHistory(Base):
    __tablename__ = "complaint_history"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"))
    performed_by = Column(Integer, ForeignKey("admins.id"))
    old_status = Column(String)
    new_status = Column(String)
    action = Column(String)
    description = Column(Text)
    timestamp = Column(TIMESTAMP, server_default=func.now())



class WaterVillageAlert(Base):
    __tablename__ = "water_village_alerts"
    __table_args__ = (
        UniqueConstraint(
            "village_id", "subtype", "season", "season_year",
            name="uq_water_village_alert_period"
        ),
    )

    id = Column(Integer, primary_key=True)
    village_id = Column(Integer, ForeignKey("villages.id"), nullable=False)
    subtype = Column(String(40), nullable=False)
    season = Column(String(20), nullable=False)
    season_year = Column(Integer, nullable=False)
    complaint_count = Column(Integer, nullable=False, default=0)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.now())

class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    complaint_id = Column(Integer, ForeignKey("complaints.id"))
    title = Column(String)
    message = Column(Text)
    notification_type = Column(String)
    is_read = Column(Boolean, default=False)
    created_at = Column(TIMESTAMP, server_default=func.now())


class CitizenVerification(Base):
    __tablename__ = "citizen_verifications"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"))
    user_id = Column(Integer, ForeignKey("users.id"))
    verified = Column(Boolean)
    feedback = Column(Text)
    created_at = Column(TIMESTAMP, server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer)
    admin_id = Column(Integer)
    action = Column(String)
    entity_type = Column(String)
    entity_id = Column(Integer)
    description = Column(Text)
    timestamp = Column(TIMESTAMP, server_default=func.now())
class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"

    worker_id = Column(String(100), primary_key=True)
    hostname = Column(String(255), nullable=False)
    process_id = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False, default="running")
    started_at = Column(DateTime, nullable=False, server_default=func.now())
    last_heartbeat_at = Column(DateTime, nullable=False, server_default=func.now())
    last_success_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)


class HealthcarePrediction(Base):
    __tablename__ = "healthcare_predictions"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    model_stage = Column(String(30), nullable=False)
    label = Column(String(160), nullable=True)
    confidence = Column(Float, nullable=True)
    model_identifier = Column(String(255), nullable=True)
    model_version = Column(String(100), nullable=True)
    status = Column(String(30), nullable=False)
    error = Column(Text, nullable=True)
    reviewer_admin_id = Column(Integer, ForeignKey("admins.id"), nullable=True)
    review_remarks = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class OfficerHealthcareCapability(Base):
    __tablename__ = "officer_healthcare_capabilities"

    id = Column(Integer, primary_key=True)
    officer_id = Column(
        Integer,
        ForeignKey("admins.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    profession = Column(String(160), nullable=False)
    service = Column(String(40), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint(
            "officer_id",
            "profession",
            "service",
            name="uq_officer_healthcare_capability",
        ),
    )


class OfficerDocument(Base):
    __tablename__ = "officer_documents"
    id = Column(Integer, primary_key=True)
    officer_id = Column(Integer, ForeignKey("admins.id"), nullable=False, index=True)
    document_type = Column(String(50), nullable=False)
    file_path = Column(Text, nullable=False)
    original_filename = Column(String(255), nullable=False)
    content_type = Column(String(100), nullable=False)
    uploaded_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class VerificationReview(Base):
    __tablename__ = "verification_reviews"
    __table_args__ = (Index("ix_verification_reviews_entity", "entity_type", "entity_id", "created_at"),)
    id = Column(Integer, primary_key=True)
    entity_type = Column(String(30), nullable=False)
    entity_id = Column(Integer, nullable=False)
    status = Column(String(40), nullable=False)
    reviewer_admin_id = Column(Integer, ForeignKey("admins.id"), nullable=True)
    remarks = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Hospital(Base):
    __tablename__ = "hospitals"
    __table_args__ = (
        UniqueConstraint("registered_by_officer_id", name="uq_hospitals_registered_by_officer_id"),
    )
    id = Column(Integer, primary_key=True)
    owner_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, unique=True)
    registered_by_officer_id = Column(Integer, ForeignKey("admins.id"), nullable=True)
    name = Column(String(200), nullable=False)
    address = Column(Text, nullable=False)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    phone = Column(String(30), nullable=False)
    verification_status = Column(String(30), nullable=False, default="pending", server_default="pending")
    subscription_tier = Column(String(30), nullable=True)
    official_rating = Column(Float, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class HospitalService(Base):
    __tablename__ = "hospital_services"
    __table_args__ = (
        Index("ix_hospital_services_match", "service_type", "verification_status", "availability"),
        UniqueConstraint("hospital_id", "service_type", name="uq_hospital_service_type"),
    )
    id = Column(Integer, primary_key=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=False, index=True)
    service_type = Column(String(30), nullable=False)
    description = Column(Text, nullable=False, default="")
    professions = Column(Text, nullable=False, default="[]")
    availability = Column(String(30), nullable=False, default="Available")
    capacity = Column(Integer, nullable=True)
    verification_status = Column(String(30), nullable=False, default="pending", server_default="pending")
    verifier_admin_id = Column(Integer, ForeignKey("admins.id"), nullable=True)
    verification_remarks = Column(Text, nullable=True)
    verified_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class HospitalDocument(Base):
    __tablename__ = "hospital_documents"
    id = Column(Integer, primary_key=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=False, index=True)
    service_id = Column(Integer, ForeignKey("hospital_services.id"), nullable=True, index=True)
    document_type = Column(String(50), nullable=False)
    file_path = Column(Text, nullable=False)
    original_filename = Column(String(255), nullable=False)
    content_type = Column(String(100), nullable=False)
    uploaded_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class HospitalAssignment(Base):
    __tablename__ = "hospital_assignments"
    __table_args__ = (Index("ix_hospital_assignments_hospital_status", "hospital_id", "status"),)
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=False)
    service_type = Column(String(30), nullable=False)
    status = Column(String(30), nullable=False, default="assigned", server_default="assigned")
    reason = Column(Text, nullable=True)
    rejection_reason = Column(Text, nullable=True)
    resolution = Column(Text, nullable=True)
    idempotency_key = Column(String(100), nullable=True, unique=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class HospitalAssignmentHistory(Base):
    __tablename__ = "hospital_assignment_history"
    __table_args__ = (Index("ix_hospital_assignment_history_assignment", "assignment_id", "created_at"),)
    id = Column(Integer, primary_key=True)
    assignment_id = Column(Integer, ForeignKey("hospital_assignments.id"), nullable=False)
    status = Column(String(30), nullable=False)
    actor_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    reason = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Ambulance(Base):
    __tablename__ = "ambulances"
    id = Column(Integer, primary_key=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=False, index=True)
    vehicle_number = Column(String(30), nullable=False, unique=True)
    vehicle_type = Column(String(80), nullable=False)
    capacity = Column(Integer, nullable=False)
    capabilities = Column(Text, nullable=False, default="[]")
    verification_status = Column(String(30), nullable=False, default="Pending", server_default="Pending")
    availability = Column(String(30), nullable=False, default="Not Available", server_default="Not Available")
    current_latitude = Column(Float, nullable=True)
    current_longitude = Column(Float, nullable=True)
    gps_accuracy_m = Column(Float, nullable=True)
    gps_updated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class AmbulanceCrew(Base):
    __tablename__ = "ambulance_crew"
    __table_args__ = (UniqueConstraint("ambulance_id", "user_id", name="uq_ambulance_crew_user"),)
    id = Column(Integer, primary_key=True)
    ambulance_id = Column(Integer, ForeignKey("ambulances.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    crew_role = Column(String(50), nullable=False)
    verification_status = Column(String(30), nullable=False, default="Pending", server_default="Pending")
    verified_by_admin_id = Column(Integer, ForeignKey("admins.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class AmbulanceAssignment(Base):
    __tablename__ = "ambulance_assignments"
    id = Column(Integer, primary_key=True)
    complaint_id = Column(Integer, ForeignKey("complaints.id"), nullable=False, index=True)
    ambulance_id = Column(Integer, ForeignKey("ambulances.id"), nullable=False, index=True)
    crew_id = Column(Integer, ForeignKey("ambulance_crew.id"), nullable=True, index=True)
    status = Column(String(40), nullable=False, default="Assigned", server_default="Assigned")
    destination_latitude = Column(Float, nullable=True)
    destination_longitude = Column(Float, nullable=True)
    route_geojson = Column(Text, nullable=True)
    eta_seconds = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class AmbulanceGPSHistory(Base):
    __tablename__ = "ambulance_gps_history"
    __table_args__ = (Index("ix_ambulance_gps_history_vehicle_time", "ambulance_id", "recorded_at"),)
    id = Column(Integer, primary_key=True)
    ambulance_id = Column(Integer, ForeignKey("ambulances.id"), nullable=False)
    assignment_id = Column(Integer, ForeignKey("ambulance_assignments.id"), nullable=True)
    updated_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    accuracy_m = Column(Float, nullable=False)
    recorded_at = Column(DateTime, nullable=False)


class AmbulanceDispatchHistory(Base):
    __tablename__ = "ambulance_dispatch_history"
    __table_args__ = (Index("ix_ambulance_dispatch_history_assignment", "assignment_id", "created_at"),)
    id = Column(Integer, primary_key=True)
    assignment_id = Column(Integer, ForeignKey("ambulance_assignments.id"), nullable=False)
    status = Column(String(40), nullable=False)
    actor_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    reason = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class OfficerJurisdiction(Base):
    __tablename__ = "officer_jurisdictions"

    __table_args__ = (
        CheckConstraint(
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
        CheckConstraint(
            "approval_status IN ('pending', 'approved', 'rejected', 'revoked')",
            name="ck_officer_jurisdiction_approval_status",
        ),
        Index(
            "ix_officer_jurisdictions_officer_status",
            "officer_id",
            "approval_status",
        ),
        Index(
            "ix_officer_jurisdictions_level_status",
            "jurisdiction_level",
            "approval_status",
        ),
        Index(
            "uq_officer_jurisdiction_country_active",
            "officer_id", "country_id",
            unique=True,
            postgresql_where=text(
                "country_id IS NOT NULL AND approval_status IN ('pending', 'approved')"
            ),
        ),
        Index(
            "uq_officer_jurisdiction_state_active",
            "officer_id", "state_id",
            unique=True,
            postgresql_where=text(
                "state_id IS NOT NULL AND approval_status IN ('pending', 'approved')"
            ),
        ),
        Index(
            "uq_officer_jurisdiction_district_active",
            "officer_id", "district_id",
            unique=True,
            postgresql_where=text(
                "district_id IS NOT NULL AND approval_status IN ('pending', 'approved')"
            ),
        ),
        Index(
            "uq_officer_jurisdiction_taluka_active",
            "officer_id", "taluka_id",
            unique=True,
            postgresql_where=text(
                "taluka_id IS NOT NULL AND approval_status IN ('pending', 'approved')"
            ),
        ),
        Index(
            "uq_officer_jurisdiction_village_active",
            "officer_id", "village_id",
            unique=True,
            postgresql_where=text(
                "village_id IS NOT NULL AND approval_status IN ('pending', 'approved')"
            ),
        ),
    )

    id = Column(Integer, primary_key=True)
    officer_id = Column(
        Integer,
        ForeignKey("admins.id", ondelete="CASCADE"),
        nullable=False,
    )

    jurisdiction_level = Column(String(20), nullable=False)

    country_id = Column(Integer, ForeignKey("countries.id"), nullable=True)
    state_id = Column(Integer, ForeignKey("states.id"), nullable=True)
    district_id = Column(Integer, ForeignKey("districts.id"), nullable=True)
    taluka_id = Column(Integer, ForeignKey("talukas.id"), nullable=True)
    village_id = Column(Integer, ForeignKey("villages.id"), nullable=True)

    approval_status = Column(
        String(20),
        nullable=False,
        default="pending",
        server_default="pending",
    )

    approved_by_admin_id = Column(
        Integer,
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at = Column(DateTime, nullable=True)
    rejection_reason = Column(Text, nullable=True)

    created_at = Column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class OfficerJurisdictionHistory(Base):
    __tablename__ = "officer_jurisdiction_history"

    __table_args__ = (
        CheckConstraint(
            "action IN ('submitted', 'approved', 'rejected', 'revoked', 'reopened')",
            name="ck_officer_jurisdiction_history_action",
        ),
        Index(
            "ix_officer_jurisdiction_history_grant_time",
            "jurisdiction_id",
            "created_at",
        ),
    )

    id = Column(Integer, primary_key=True)
    jurisdiction_id = Column(
        Integer,
        ForeignKey("officer_jurisdictions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    actor_admin_id = Column(
        Integer,
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
    )
    action = Column(String(20), nullable=False)
    previous_status = Column(String(20), nullable=True)
    new_status = Column(String(20), nullable=False)
    reason = Column(Text, nullable=True)
    created_at = Column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )





class WasteDriver(Base):
    __tablename__ = "waste_drivers"

    __table_args__ = (
        CheckConstraint(
            "verification_status IN ('pending', 'approved', 'rejected')",
            name="ck_waste_drivers_verification_status",
        ),
        CheckConstraint(
            "(jurisdiction_level IS NULL AND country_id IS NULL AND state_id IS NULL "
            "AND district_id IS NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
            "(jurisdiction_level = 'country' AND country_id IS NOT NULL AND state_id IS NULL "
            "AND district_id IS NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
            "(jurisdiction_level = 'state' AND country_id IS NOT NULL AND state_id IS NOT NULL "
            "AND district_id IS NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
            "(jurisdiction_level = 'district' AND country_id IS NOT NULL AND state_id IS NOT NULL "
            "AND district_id IS NOT NULL AND taluka_id IS NULL AND village_id IS NULL) OR "
            "(jurisdiction_level = 'taluka' AND country_id IS NOT NULL AND state_id IS NOT NULL "
            "AND district_id IS NOT NULL AND taluka_id IS NOT NULL AND village_id IS NULL) OR "
            "(jurisdiction_level = 'village' AND country_id IS NOT NULL AND state_id IS NOT NULL "
            "AND district_id IS NOT NULL AND taluka_id IS NOT NULL AND village_id IS NOT NULL)",
            name="ck_waste_drivers_jurisdiction_assignment",
        ),
        Index(
            "ix_waste_drivers_status_created",
            "verification_status",
            "created_at",
        ),
    )

    id = Column(Integer, primary_key=True)
    name = Column(String(150), nullable=False)
    email = Column(String(255), nullable=False, unique=True, index=True)
    phone = Column(String(30), nullable=False)
    password = Column(String, nullable=False)
    license_number = Column(String(100), nullable=True)
    license_document_path = Column(Text, nullable=True)

    jurisdiction_level = Column(String(20), nullable=True)
    country_id = Column(Integer, ForeignKey("countries.id"), nullable=True)
    state_id = Column(Integer, ForeignKey("states.id"), nullable=True)
    district_id = Column(Integer, ForeignKey("districts.id"), nullable=True)
    taluka_id = Column(Integer, ForeignKey("talukas.id"), nullable=True)
    village_id = Column(Integer, ForeignKey("villages.id"), nullable=True)

    current_latitude = Column(Float, nullable=True)
    current_longitude = Column(Float, nullable=True)
    gps_accuracy_m = Column(Float, nullable=True)
    gps_updated_at = Column(DateTime, nullable=True)

    verification_status = Column(
        String(30), nullable=False,
        default="pending", server_default="pending"
    )
    reviewed_by_admin_id = Column(
        Integer,
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
    )
    review_remarks = Column(Text, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    created_at = Column(
        DateTime, nullable=False,
        default=datetime.utcnow, server_default=func.now()
    )




class ElectricityProvider(Base):
    __tablename__ = "electricity_providers"

    __table_args__ = (
        CheckConstraint(
            "verification_status IN ('pending', 'verified', 'rejected')",
            name="ck_electricity_providers_verification_status",
        ),
        Index(
            "ix_electricity_providers_status_name",
            "verification_status",
            "name",
        ),
    )

    id = Column(Integer, primary_key=True)
    name = Column(String(180), nullable=False)
    website_url = Column(Text, nullable=False)
    customer_care_phone = Column(String(50), nullable=True)
    customer_care_email = Column(String(255), nullable=True)
    evidence_url = Column(Text, nullable=False)

    verification_status = Column(
        String(20),
        nullable=False,
        default="pending",
        server_default="pending",
    )

    created_by_admin_id = Column(
        Integer,
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
    )
    verified_by_admin_id = Column(
        Integer,
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
    )
    verified_at = Column(DateTime, nullable=True)

    created_at = Column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ElectricityProviderCoverage(Base):
    __tablename__ = "electricity_provider_coverages"

    __table_args__ = (
        CheckConstraint(
            "verification_status IN ('pending', 'verified', 'rejected')",
            name="ck_electricity_provider_coverages_status",
        ),
        CheckConstraint(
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
        Index(
            "ix_electricity_provider_coverages_provider_status",
            "provider_id",
            "verification_status",
        ),
        Index(
            "uq_electricity_provider_coverage_country",
            "provider_id",
            "country_id",
            unique=True,
            postgresql_where=text("country_id IS NOT NULL"),
        ),
        Index(
            "uq_electricity_provider_coverage_state",
            "provider_id",
            "state_id",
            unique=True,
            postgresql_where=text("state_id IS NOT NULL"),
        ),
        Index(
            "uq_electricity_provider_coverage_district",
            "provider_id",
            "district_id",
            unique=True,
            postgresql_where=text("district_id IS NOT NULL"),
        ),
        Index(
            "uq_electricity_provider_coverage_taluka",
            "provider_id",
            "taluka_id",
            unique=True,
            postgresql_where=text("taluka_id IS NOT NULL"),
        ),
        Index(
            "uq_electricity_provider_coverage_village",
            "provider_id",
            "village_id",
            unique=True,
            postgresql_where=text("village_id IS NOT NULL"),
        ),
    )

    id = Column(Integer, primary_key=True)

    provider_id = Column(
        Integer,
        ForeignKey("electricity_providers.id", ondelete="CASCADE"),
        nullable=False,
    )

    jurisdiction_level = Column(String(20), nullable=False)

    country_id = Column(Integer, ForeignKey("countries.id"), nullable=True)
    state_id = Column(Integer, ForeignKey("states.id"), nullable=True)
    district_id = Column(Integer, ForeignKey("districts.id"), nullable=True)
    taluka_id = Column(Integer, ForeignKey("talukas.id"), nullable=True)
    village_id = Column(Integer, ForeignKey("villages.id"), nullable=True)

    verification_status = Column(
        String(20),
        nullable=False,
        default="pending",
        server_default="pending",
    )

    evidence_url = Column(Text, nullable=False)

    reviewed_by_admin_id = Column(
        Integer,
        ForeignKey("admins.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at = Column(DateTime, nullable=True)

    created_at = Column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

