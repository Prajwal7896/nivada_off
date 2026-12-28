from pathlib import Path
from datetime import datetime
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.db.db import get_db
from backend.app.db.model import (
    Admin, Department, OfficerDocument, Hospital, HospitalService, Complaint,
    Village, Taluka, Country, State, District, WaterVillageAlert,
    Ambulance, AmbulanceCrew, HealthcarePrediction, HospitalDocument,
    OfficerHealthcareCapability, OfficerJurisdiction, OfficerJurisdictionHistory,
    ElectricityProvider, ElectricityProviderCoverage,
)
from backend.app.auth.officer.offiice_registration import (
    HEALTHCARE_PROFESSIONS, HEALTHCARE_SERVICES,
)
from backend.app.healthcare.capability_matching import (
    retry_unassigned_manually_reviewed_complaints,
)

router = APIRouter(tags=["Administration"])
ADMIN_PAGE = Path(__file__).resolve().parents[3] / "frontend" / "admin" / "review.html"


def _reviewer(request: Request, db: Session) -> Admin:
    admin_id = request.session.get("admin_id")
    admin = db.get(Admin, admin_id) if admin_id else None
    if admin is None or (admin.role or "").casefold() not in {"admin", "platform_admin"}:
        raise HTTPException(403, "Platform administrator access required")
    return admin


@router.get("/admin/dashboard")
def admin_dashboard(request: Request, db: Session = Depends(get_db)):
    _reviewer(request, db)
    return FileResponse(ADMIN_PAGE)




@router.get("/api/admin/water-village-alerts")
def admin_water_village_alerts(
    request: Request,
    db: Session = Depends(get_db),
):
    _reviewer(request, db)

    rows = (
        db.query(WaterVillageAlert, Village, Taluka)
        .join(Village, Village.id == WaterVillageAlert.village_id)
        .outerjoin(Taluka, Taluka.id == Village.taluka_id)
        .order_by(
            WaterVillageAlert.created_at.desc(),
            WaterVillageAlert.id.desc(),
        )
        .limit(500)
        .all()
    )

    return {
        "alerts": [
            {
                "id": alert.id,
                "village_id": village.id,
                "village": village.name,
                "taluka": taluka.name if taluka else None,
                "subtype": alert.subtype,
                "season": alert.season,
                "season_year": (
                    "All-time" if alert.season == "immediate"
                    else alert.season_year
                ),
                "complaint_count": alert.complaint_count,
                "complaint_id": alert.complaint_id,
                "created_at": alert.created_at,
            }
            for alert, village, taluka in rows
        ],
        "total": len(rows),
    }

@router.get("/api/admin/review-queue")
def admin_review_queue(request: Request, db: Session = Depends(get_db)):
    _reviewer(request, db)
    officers = (db.query(Admin, Department).outerjoin(Department, Department.id == Admin.department_id)
                .filter(Admin.role == "officer", func.lower(Admin.verification_status).in_(["pending", "under review", "rejected", "resubmission required"]))
                .order_by(Admin.id).all())
    healthcare_officers = (
        db.query(Admin, Department)
        .join(Department, Department.id == Admin.department_id)
        .filter(
            Admin.role == "officer",
            func.lower(Admin.verification_status) == "approved",
            func.lower(Department.name).in_(["health", "public health"]),
        )
        .order_by(Admin.id)
        .all()
    )
    healthcare_officer_ids = [row.id for row, _ in healthcare_officers]
    capability_rows = (
        db.query(OfficerHealthcareCapability)
        .filter(OfficerHealthcareCapability.officer_id.in_(healthcare_officer_ids))
        .order_by(
            OfficerHealthcareCapability.officer_id,
            OfficerHealthcareCapability.profession,
            OfficerHealthcareCapability.service,
        )
        .all()
        if healthcare_officer_ids else []
    )
    capabilities_by_officer = {}
    for capability in capability_rows:
        capabilities_by_officer.setdefault(capability.officer_id, []).append({
            "profession": capability.profession,
            "service": capability.service,
        })

    hospitals = db.query(Hospital).filter(func.lower(Hospital.verification_status).in_(
        ["pending", "under review", "rejected", "resubmission required"]
    )).order_by(Hospital.id).all()
    all_hospitals = db.query(Hospital).order_by(Hospital.id).all()
    evidence_by_hospital = {}
    evidence_by_service = {}
    for doc in db.query(HospitalDocument).all():
        entry = {"id": doc.id, "type": doc.document_type, "name": doc.original_filename}
        target = evidence_by_hospital if doc.service_id is None else evidence_by_service
        target.setdefault(doc.hospital_id if doc.service_id is None else doc.service_id, []).append(entry)
    services = db.query(HospitalService, Hospital).join(Hospital, Hospital.id == HospitalService.hospital_id).filter(
        func.lower(HospitalService.verification_status).in_(["pending", "under review", "rejected"])).order_by(HospitalService.id).all()
    ambulances = db.query(Ambulance, Hospital).join(Hospital, Hospital.id == Ambulance.hospital_id).filter(
        func.lower(Ambulance.verification_status).in_(["pending", "rejected"])).order_by(Ambulance.id).all()
    crews = db.query(AmbulanceCrew, Ambulance).join(Ambulance, Ambulance.id == AmbulanceCrew.ambulance_id).filter(
        func.lower(AmbulanceCrew.verification_status).in_(["pending", "rejected"])).order_by(AmbulanceCrew.id).all()
    uncertain = db.query(HealthcarePrediction, Complaint).join(Complaint, Complaint.id == HealthcarePrediction.complaint_id).filter(
        HealthcarePrediction.status.in_(["review_required", "unavailable"])
    ).order_by(HealthcarePrediction.created_at.asc()).limit(200).all()
    document_rows = db.query(OfficerDocument).filter(OfficerDocument.officer_id.in_([row.id for row, _ in officers])).all() if officers else []
    docs_by_officer = {}
    for doc in document_rows:
        docs_by_officer.setdefault(doc.officer_id, []).append({"id": doc.id, "type": doc.document_type, "name": doc.original_filename})
    return {
        "officers": [{"id": row.id, "name": row.username, "email": row.email,
                      "employee_code": row.employee_code, "profession": row.profession,
                      "department": dept.name if dept else None,
                      "status": row.verification_status,
                      "documents": docs_by_officer.get(row.id, [])}
                     for row, dept in officers],
        "healthcare_officers": [
            {
                "id": row.id,
                "name": row.username,
                "email": row.email,
                "department": dept.name,
                "capabilities": capabilities_by_officer.get(row.id, []),
            }
            for row, dept in healthcare_officers
        ],
        "healthcare_professions": sorted(HEALTHCARE_PROFESSIONS),
        "healthcare_services": sorted(HEALTHCARE_SERVICES),
        "hospitals": [{"id": h.id, "name": h.name, "address": h.address,
                       "phone": h.phone, "status": h.verification_status,
                       "documents": evidence_by_hospital.get(h.id, [])} for h in hospitals],
        "all_hospitals": [{"id": h.id, "name": h.name, "status": h.verification_status,
                           "subscription_tier": h.subscription_tier,
                           "official_rating": h.official_rating} for h in all_hospitals],
        "services": [{"id": s.id, "hospital": h.name, "service": s.service_type,
                      "availability": s.availability, "capacity": s.capacity,
                      "professions": s.professions, "status": s.verification_status,
                      "documents": evidence_by_service.get(s.id, [])} for s, h in services],
        "ambulances": [{"id": a.id, "hospital": h.name, "vehicle_number": a.vehicle_number,
                        "status": a.verification_status} for a, h in ambulances],
        "crew": [{"id": c.id, "ambulance_id": c.ambulance_id, "user_id": c.user_id,
                  "role": c.crew_role, "status": c.verification_status} for c, _ in crews],
        "uncertain_predictions": [{"id": p.id, "complaint_id": p.complaint_id,
                                   "stage": p.model_stage, "label": p.label,
                                   "status": p.status, "error": p.error,
                                   "complaint_text": c.complaint_text,
                                   "created_at": p.created_at} for p, c in uncertain],
    }

@router.post("/api/admin/officers/{officer_id}/healthcare-capabilities")
async def update_officer_healthcare_capabilities(
    officer_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    reviewer = _reviewer(request, db)

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "A valid JSON request body is required.")

    if not isinstance(payload, dict):
        raise HTTPException(400, "Request body must be a JSON object.")

    capabilities = payload.get("capabilities")
    if not isinstance(capabilities, list) or not capabilities:
        raise HTTPException(
            400,
            "Provide at least one verified profession and service pair.",
        )

    if len(capabilities) > len(HEALTHCARE_PROFESSIONS) * len(HEALTHCARE_SERVICES):
        raise HTTPException(400, "Too many capability pairs were submitted.")

    validated = []
    seen = set()

    for item in capabilities:
        if not isinstance(item, dict):
            raise HTTPException(400, "Each capability must be an object.")

        profession = item.get("profession")
        service = item.get("service")

        if (
            not isinstance(profession, str)
            or not isinstance(service, str)
            or profession not in HEALTHCARE_PROFESSIONS
            or service not in HEALTHCARE_SERVICES
        ):
            raise HTTPException(400, "Select a valid healthcare profession and service.")

        pair = (profession, service)
        if pair in seen:
            raise HTTPException(400, "Duplicate profession and service pairs are not allowed.")

        seen.add(pair)
        validated.append(pair)

    officer = (
        db.query(Admin)
        .filter(Admin.id == officer_id)
        .with_for_update()
        .first()
    )
    if (
        officer is None
        or (officer.role or "").casefold() != "officer"
        or (officer.verification_status or "").casefold() != "approved"
    ):
        raise HTTPException(404, "Approved officer not found.")

    department = db.get(Department, officer.department_id) if officer.department_id else None
    if department is None or (department.name or "").strip().casefold() not in {
        "health", "public health"
    }:
        raise HTTPException(400, "Capabilities can only be managed for Health or Public Health officers.")

    try:
        (
            db.query(OfficerHealthcareCapability)
            .filter(OfficerHealthcareCapability.officer_id == officer_id)
            .delete(synchronize_session=False)
        )

        db.add_all([
            OfficerHealthcareCapability(
                officer_id=officer_id,
                profession=profession,
                service=service,
            )
            for profession, service in validated
        ])
        db.commit()
    except Exception:
        db.rollback()
        raise

    reassigned_complaints = retry_unassigned_manually_reviewed_complaints(
        db,
        assigned_by=reviewer.id,
    )
    db.commit()

    return {
        "success": True,
        "officer_id": officer_id,
        "reassigned_complaints": reassigned_complaints,
        "capabilities": [
            {"profession": profession, "service": service}
            for profession, service in validated
        ],
    }



@router.post("/api/admin/officer-jurisdictions/{jurisdiction_id}/decision")
async def decide_officer_jurisdiction(
    jurisdiction_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    reviewer = _reviewer(request, db)

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "A valid JSON request body is required.")

    if not isinstance(payload, dict):
        raise HTTPException(400, "Request body must be a JSON object.")

    action = payload.get("action")
    reason = payload.get("reason", "")

    if not isinstance(action, str):
        raise HTTPException(400, "A valid action is required.")

    action = action.strip().casefold()

    if action not in {"approve", "reject", "revoke", "reopen"}:
        raise HTTPException(
            422,
            "Action must be approve, reject, revoke or reopen.",
        )

    if not isinstance(reason, str):
        raise HTTPException(400, "Reason must be text.")

    reason = reason.strip()

    if action in {"reject", "revoke", "reopen"} and not reason:
        raise HTTPException(
            422,
            "A reason is required for rejection, revocation or reopening.",
        )

    if len(reason) > 2000:
        raise HTTPException(422, "Reason cannot exceed 2000 characters.")

    grant = (
        db.query(OfficerJurisdiction)
        .filter(OfficerJurisdiction.id == jurisdiction_id)
        .with_for_update()
        .first()
    )

    if grant is None:
        raise HTTPException(404, "Officer jurisdiction grant not found.")

    officer = db.get(Admin, grant.officer_id)

    if (
        officer is None
        or (officer.role or "").casefold() != "officer"
        or (officer.verification_status or "").casefold() != "approved"
    ):
        raise HTTPException(
            409,
            "Only an approved officer account can receive an approved jurisdiction.",
        )

    previous_status = grant.approval_status

    transitions = {
        "approve": ("pending", "approved"),
        "reject": ("pending", "rejected"),
        "revoke": ("approved", "revoked"),
        "reopen": (("rejected", "revoked"), "pending"),
    }

    allowed_previous, new_status = transitions[action]

    if isinstance(allowed_previous, tuple):
        valid_previous = previous_status in allowed_previous
    else:
        valid_previous = previous_status == allowed_previous

    if not valid_previous:
        raise HTTPException(
            409,
            f"Cannot {action} a jurisdiction grant with status '{previous_status}'.",
        )

    try:
        if action == "approve":
            grant.approval_status = "approved"
            grant.approved_by_admin_id = reviewer.id
            grant.approved_at = datetime.utcnow()
            grant.rejection_reason = None

        elif action == "reject":
            grant.approval_status = "rejected"
            grant.rejection_reason = reason
            grant.approved_by_admin_id = None
            grant.approved_at = None

        elif action == "revoke":
            grant.approval_status = "revoked"
            grant.rejection_reason = None

        elif action == "reopen":
            grant.approval_status = "pending"
            grant.rejection_reason = None
            grant.approved_by_admin_id = None
            grant.approved_at = None

        grant.updated_at = datetime.utcnow()

        db.add(
            OfficerJurisdictionHistory(
                jurisdiction_id=grant.id,
                actor_admin_id=reviewer.id,
                action=(
                    "reopened" if action == "reopen" else action + "d"
                    if action in {"approve", "revoke"}
                    else action + "ed"
                ),
                previous_status=previous_status,
                new_status=new_status,
                reason=reason or None,
            )
        )

        db.commit()

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "This jurisdiction conflicts with another active grant. Refresh the queue and review existing grants.",
        )
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "jurisdiction_id": grant.id,
        "officer_id": grant.officer_id,
        "previous_status": previous_status,
        "approval_status": grant.approval_status,
        "action": action,
        "reviewer_id": reviewer.id,
    }


@router.get("/api/admin/officer-jurisdictions")
def list_officer_jurisdictions(
    request: Request,
    db: Session = Depends(get_db),
):
    _reviewer(request, db)

    status = request.query_params.get("status", "pending").strip().casefold()
    allowed_statuses = {"pending", "approved", "rejected", "revoked", "all"}

    if status not in allowed_statuses:
        raise HTTPException(
            422,
            "Status must be pending, approved, rejected, revoked or all.",
        )

    try:
        limit = int(request.query_params.get("limit", "100"))
    except (TypeError, ValueError):
        raise HTTPException(422, "Limit must be an integer.")

    if limit < 1 or limit > 500:
        raise HTTPException(422, "Limit must be between 1 and 500.")

    query = (
        db.query(OfficerJurisdiction, Admin)
        .join(Admin, Admin.id == OfficerJurisdiction.officer_id)
        .filter(Admin.role == "officer")
    )

    if status != "all":
        query = query.filter(
            OfficerJurisdiction.approval_status == status
        )

    rows = (
        query
        .order_by(
            OfficerJurisdiction.created_at.desc(),
            OfficerJurisdiction.id.desc(),
        )
        .limit(limit)
        .all()
    )

    location_models = {
        "country": ("country_id", Country),
        "state": ("state_id", State),
        "district": ("district_id", District),
        "taluka": ("taluka_id", Taluka),
        "village": ("village_id", Village),
    }

    results = []

    for grant, officer in rows:
        location_id_field, location_model = location_models[
            grant.jurisdiction_level
        ]
        location_id = getattr(grant, location_id_field)
        location = db.get(location_model, location_id) if location_id else None

        results.append({
            "jurisdiction_id": grant.id,
            "officer": {
                "id": officer.id,
                "username": officer.username,
                "email": officer.email,
                "department_id": officer.department_id,
                "verification_status": officer.verification_status,
            },
            "jurisdiction": {
                "level": grant.jurisdiction_level,
                "location_id": location_id,
                "location_name": location.name if location else None,
            },
            "approval_status": grant.approval_status,
            "approved_by_admin_id": grant.approved_by_admin_id,
            "approved_at": (
                grant.approved_at.isoformat()
                if grant.approved_at else None
            ),
            "rejection_reason": grant.rejection_reason,
            "created_at": (
                grant.created_at.isoformat()
                if grant.created_at else None
            ),
            "updated_at": (
                grant.updated_at.isoformat()
                if grant.updated_at else None
            ),
        })

    return {
        "success": True,
        "status_filter": status,
        "count": len(results),
        "items": results,
    }



def _validated_https_url(value, field_name):
    value = str(value or "").strip()
    try:
        parsed = urlsplit(value)
    except ValueError:
        parsed = None

    if (
        not parsed
        or parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise HTTPException(
            422,
            f"{field_name} must be a valid HTTPS URL.",
        )

    return value


@router.post("/api/admin/electricity/providers")
def admin_create_electricity_provider(
    request: Request,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
):
    reviewer = _reviewer(request, db)

    name = str(payload.get("name") or "").strip()
    if not name or len(name) > 180:
        raise HTTPException(422, "Provider name is required and must be at most 180 characters.")

    website_url = _validated_https_url(
        payload.get("website_url"),
        "Official website",
    )
    evidence_url = _validated_https_url(
        payload.get("evidence_url"),
        "Evidence URL",
    )

    phone = str(payload.get("customer_care_phone") or "").strip() or None
    email = str(payload.get("customer_care_email") or "").strip() or None

    if phone and (len(phone) > 50 or not any(ch.isdigit() for ch in phone)):
        raise HTTPException(422, "Customer-care phone number is invalid.")

    if email:
        if len(email) > 255 or email.count("@") != 1:
            raise HTTPException(422, "Customer-care email address is invalid.")
        local, domain = email.rsplit("@", 1)
        if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
            raise HTTPException(422, "Customer-care email address is invalid.")

    provider = ElectricityProvider(
        name=name,
        website_url=website_url,
        customer_care_phone=phone,
        customer_care_email=email,
        evidence_url=evidence_url,
        verification_status="pending",
        created_by_admin_id=reviewer.id,
    )

    try:
        db.add(provider)
        db.commit()
        db.refresh(provider)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Provider could not be created because of a database conflict.")
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "provider": {
            "id": provider.id,
            "name": provider.name,
            "website_url": provider.website_url,
            "customer_care_phone": provider.customer_care_phone,
            "customer_care_email": provider.customer_care_email,
            "evidence_url": provider.evidence_url,
            "verification_status": provider.verification_status,
            "created_by_admin_id": provider.created_by_admin_id,
            "created_at": provider.created_at.isoformat() if provider.created_at else None,
        },
    }


@router.get("/api/admin/electricity/providers")
def admin_list_electricity_providers(
    request: Request,
    db: Session = Depends(get_db),
):
    _reviewer(request, db)

    status = request.query_params.get("status", "all").strip().casefold()
    allowed = {"pending", "verified", "rejected", "all"}
    if status not in allowed:
        raise HTTPException(422, "Status must be pending, verified, rejected or all.")

    try:
        limit = int(request.query_params.get("limit", "100"))
    except (TypeError, ValueError):
        raise HTTPException(422, "Limit must be an integer.")

    if not 1 <= limit <= 500:
        raise HTTPException(422, "Limit must be between 1 and 500.")

    query = db.query(ElectricityProvider)
    if status != "all":
        query = query.filter(ElectricityProvider.verification_status == status)

    providers = (
        query.order_by(
            ElectricityProvider.created_at.desc(),
            ElectricityProvider.id.desc(),
        )
        .limit(limit)
        .all()
    )

    return {
        "success": True,
        "status_filter": status,
        "count": len(providers),
        "items": [
            {
                "id": item.id,
                "name": item.name,
                "website_url": item.website_url,
                "customer_care_phone": item.customer_care_phone,
                "customer_care_email": item.customer_care_email,
                "evidence_url": item.evidence_url,
                "verification_status": item.verification_status,
                "created_by_admin_id": item.created_by_admin_id,
                "verified_by_admin_id": item.verified_by_admin_id,
                "verified_at": item.verified_at.isoformat() if item.verified_at else None,
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in providers
        ],
    }


@router.post("/api/admin/electricity/providers/{provider_id}/decision")
def admin_decide_electricity_provider(
    provider_id: int,
    request: Request,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
):
    reviewer = _reviewer(request, db)

    action = str(payload.get("action") or "").strip().casefold()
    if action not in {"approve", "reject"}:
        raise HTTPException(422, "Action must be approve or reject.")

    provider = db.get(ElectricityProvider, provider_id)
    if provider is None:
        raise HTTPException(404, "Electricity provider not found.")

    if provider.verification_status == "rejected" and action == "approve":
        raise HTTPException(
            409,
            "Rejected providers cannot be approved directly. Create a corrected provider record for review.",
        )

    if action == "approve":
        provider.verification_status = "verified"
        provider.verified_by_admin_id = reviewer.id
        provider.verified_at = datetime.utcnow()
    else:
        provider.verification_status = "rejected"
        provider.verified_by_admin_id = None
        provider.verified_at = None

    try:
        db.commit()
        db.refresh(provider)
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "provider_id": provider.id,
        "verification_status": provider.verification_status,
        "verified_by_admin_id": provider.verified_by_admin_id,
        "verified_at": provider.verified_at.isoformat() if provider.verified_at else None,
        "action": action,
    }


_ELECTRICITY_COVERAGE_LOCATIONS = {
    "country": ("country_id", Country),
    "state": ("state_id", State),
    "district": ("district_id", District),
    "taluka": ("taluka_id", Taluka),
    "village": ("village_id", Village),
}


@router.post("/api/admin/electricity/providers/{provider_id}/coverages")
def admin_create_electricity_provider_coverage(
    provider_id: int,
    request: Request,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
):
    reviewer = _reviewer(request, db)

    provider = db.get(ElectricityProvider, provider_id)
    if provider is None:
        raise HTTPException(404, "Electricity provider not found.")

    level = str(payload.get("jurisdiction_level") or "").strip().casefold()
    if level not in _ELECTRICITY_COVERAGE_LOCATIONS:
        raise HTTPException(
            422,
            "Jurisdiction level must be country, state, district, taluka or village.",
        )

    location_field, location_model = _ELECTRICITY_COVERAGE_LOCATIONS[level]
    location_id = payload.get("location_id")

    if isinstance(location_id, bool):
        raise HTTPException(422, "A valid location ID is required.")

    try:
        location_id = int(location_id)
    except (TypeError, ValueError):
        raise HTTPException(422, "A valid location ID is required.")

    if location_id <= 0 or db.get(location_model, location_id) is None:
        raise HTTPException(422, "The selected geography does not exist.")

    evidence_url = _validated_https_url(
        payload.get("evidence_url"),
        "Coverage evidence URL",
    )

    coverage = ElectricityProviderCoverage(
        provider_id=provider.id,
        jurisdiction_level=level,
        **{location_field: location_id},
        verification_status="pending",
        evidence_url=evidence_url,
    )

    try:
        db.add(coverage)
        db.commit()
        db.refresh(coverage)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "This provider already has a coverage record for that geography.",
        )
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "coverage": {
            "id": coverage.id,
            "provider_id": coverage.provider_id,
            "provider_name": provider.name,
            "jurisdiction_level": coverage.jurisdiction_level,
            "location_id": location_id,
            "location_name": db.get(location_model, location_id).name,
            "verification_status": coverage.verification_status,
            "evidence_url": coverage.evidence_url,
        },
    }


@router.get("/api/admin/electricity/provider-coverages")
def admin_list_electricity_provider_coverages(
    request: Request,
    db: Session = Depends(get_db),
):
    _reviewer(request, db)

    status = request.query_params.get("status", "all").strip().casefold()
    allowed = {"pending", "verified", "rejected", "all"}
    if status not in allowed:
        raise HTTPException(422, "Status must be pending, verified, rejected or all.")

    try:
        limit = int(request.query_params.get("limit", "200"))
    except (TypeError, ValueError):
        raise HTTPException(422, "Limit must be an integer.")

    if not 1 <= limit <= 500:
        raise HTTPException(422, "Limit must be between 1 and 500.")

    query = (
        db.query(ElectricityProviderCoverage, ElectricityProvider)
        .join(
            ElectricityProvider,
            ElectricityProvider.id == ElectricityProviderCoverage.provider_id,
        )
    )

    if status != "all":
        query = query.filter(
            ElectricityProviderCoverage.verification_status == status
        )

    rows = (
        query.order_by(
            ElectricityProviderCoverage.created_at.desc(),
            ElectricityProviderCoverage.id.desc(),
        )
        .limit(limit)
        .all()
    )

    items = []

    for coverage, provider in rows:
        location_field, location_model = _ELECTRICITY_COVERAGE_LOCATIONS[
            coverage.jurisdiction_level
        ]
        location_id = getattr(coverage, location_field)
        location = db.get(location_model, location_id) if location_id else None

        items.append({
            "id": coverage.id,
            "provider_id": provider.id,
            "provider_name": provider.name,
            "provider_verification_status": provider.verification_status,
            "jurisdiction_level": coverage.jurisdiction_level,
            "location_id": location_id,
            "location_name": location.name if location else None,
            "verification_status": coverage.verification_status,
            "evidence_url": coverage.evidence_url,
            "reviewed_by_admin_id": coverage.reviewed_by_admin_id,
            "reviewed_at": (
                coverage.reviewed_at.isoformat()
                if coverage.reviewed_at else None
            ),
            "created_at": (
                coverage.created_at.isoformat()
                if coverage.created_at else None
            ),
        })

    return {
        "success": True,
        "status_filter": status,
        "count": len(items),
        "items": items,
    }


@router.post("/api/admin/electricity/provider-coverages/{coverage_id}/decision")
def admin_decide_electricity_provider_coverage(
    coverage_id: int,
    request: Request,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
):
    reviewer = _reviewer(request, db)

    action = str(payload.get("action") or "").strip().casefold()
    if action not in {"approve", "reject"}:
        raise HTTPException(422, "Action must be approve or reject.")

    coverage = db.get(ElectricityProviderCoverage, coverage_id)
    if coverage is None:
        raise HTTPException(404, "Electricity provider coverage not found.")

    provider = db.get(ElectricityProvider, coverage.provider_id)
    if provider is None:
        raise HTTPException(409, "The coverage provider no longer exists.")

    if action == "approve":
        if provider.verification_status != "verified":
            raise HTTPException(
                409,
                "Verify the provider before approving its geographic coverage.",
            )

        coverage.verification_status = "verified"
        coverage.reviewed_by_admin_id = reviewer.id
        coverage.reviewed_at = datetime.utcnow()

    else:
        coverage.verification_status = "rejected"
        coverage.reviewed_by_admin_id = reviewer.id
        coverage.reviewed_at = datetime.utcnow()

    try:
        db.commit()
        db.refresh(coverage)
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "coverage_id": coverage.id,
        "provider_id": provider.id,
        "provider_name": provider.name,
        "verification_status": coverage.verification_status,
        "reviewed_by_admin_id": coverage.reviewed_by_admin_id,
        "reviewed_at": (
            coverage.reviewed_at.isoformat()
            if coverage.reviewed_at else None
        ),
        "action": action,
    }
