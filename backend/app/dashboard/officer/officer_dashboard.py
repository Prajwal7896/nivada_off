from pathlib import Path
from datetime import datetime
import json

from fastapi import APIRouter, Request, Depends, HTTPException , Body
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from backend.app.db.db import get_db
from backend.app.security.rate_limit import limiter
from backend.app.db.model import (
    Admin,
    Assignment,
    Department,
    Country,
    State,
    District,
    Taluka,
    Village,
    Complaint,
    User,
    ComplaintCategory,
    Notification,
    ComplaintHistory,
    Hospital,
    HospitalService,
    HealthcarePrediction,
    OfficerJurisdiction,
    OfficerJurisdictionHistory
)

from backend.app.db.cache import invalidate_complaint_cache
from backend.app.healthcare.capability_matching import assign_healthcare_officer
from backend.app.services.jurisdiction_eligibility import (
    officer_has_approved_jurisdiction,
)

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parents[4]
FRONTEND_OFFICER_DIR = BASE_DIR / "frontend" / "officer"


def get_current_officer(request: Request, db: Session):
    officer_id = request.session.get("admin_id")

    if not officer_id:
        raise HTTPException(
            status_code=401,
            detail="Officer not authenticated"
        )

    officer = db.query(Admin).filter(
        Admin.id == officer_id,
        Admin.role == "officer"
    ).first()

    if not officer:
        raise HTTPException(
            status_code=401,
            detail="Officer not found"
        )

    if officer.verification_status != "Approved":
        raise HTTPException(status_code=403, detail="Officer verification is required")

    return officer

def officer_complaint_access_filter(db: Session, officer_id: int):
    assignment_subquery = db.query(Assignment.complaint_id).filter(
        Assignment.admin_id == officer_id,
        Assignment.status.in_(("assigned", "pending", "in progress")),
    )

    return or_(
        Complaint.assigned_admin_id == officer_id,
        Complaint.id.in_(assignment_subquery),
    )


@router.get("/officer/dashboard")
def officer_dashboard(
    request: Request,
    db: Session = Depends(get_db)
):
    try:
        get_current_officer(request, db)
    except HTTPException:
        request.session.clear()
        return FileResponse(
            FRONTEND_OFFICER_DIR / "officer_login.html"
        )

    return FileResponse(
        FRONTEND_OFFICER_DIR / "officer_dashboard.html"
    )

@router.get("/api/officer/profile")
def officer_profile(
    request: Request,
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)

    department = db.query(Department).filter(
        Department.id == officer.department_id
    ).first()

    country = db.query(Country).filter(
        Country.id == officer.country_id
    ).first()

    state = db.query(State).filter(
        State.id == officer.state_id
    ).first()

    district = db.query(District).filter(
        District.id == officer.district_id
    ).first()

    taluka = db.query(Taluka).filter(
        Taluka.id == officer.taluka_id
    ).first()

    village = db.query(Village).filter(
        Village.id == officer.village_id
    ).first()

    jurisdiction_rows = (
        db.query(OfficerJurisdiction)
        .filter(OfficerJurisdiction.officer_id == officer.id)
        .order_by(OfficerJurisdiction.created_at.desc(), OfficerJurisdiction.id.desc())
        .all()
    )

    jurisdiction_levels = {
        "country": ("country_id", Country),
        "state": ("state_id", State),
        "district": ("district_id", District),
        "taluka": ("taluka_id", Taluka),
        "village": ("village_id", Village),
    }

    jurisdictions = []

    for grant in jurisdiction_rows:
        level = grant.jurisdiction_level
        location_field, location_model = jurisdiction_levels[level]
        location = db.get(location_model, getattr(grant, location_field))

        names = {
            "country": None,
            "state": None,
            "district": None,
            "taluka": None,
            "village": None,
        }

        if level == "country":
            names["country"] = location.name
        elif level == "state":
            names["state"] = location.name
            names["country"] = db.get(Country, location.country_id).name
        elif level == "district":
            names["district"] = location.name
            state_row = db.get(State, location.state_id)
            names["state"] = state_row.name
            names["country"] = db.get(Country, state_row.country_id).name
        elif level == "taluka":
            names["taluka"] = location.name
            district_row = db.get(District, location.district_id)
            state_row = db.get(State, district_row.state_id)
            names["district"] = district_row.name
            names["state"] = state_row.name
            names["country"] = db.get(Country, state_row.country_id).name
        else:
            names["village"] = location.name
            taluka_row = db.get(Taluka, location.taluka_id)
            district_row = db.get(District, taluka_row.district_id)
            state_row = db.get(State, district_row.state_id)
            names["taluka"] = taluka_row.name
            names["district"] = district_row.name
            names["state"] = state_row.name
            names["country"] = db.get(Country, state_row.country_id).name

        full_path = ", ".join(
            names[key]
            for key in ("village", "taluka", "district", "state", "country")
            if names[key]
        )

        jurisdictions.append({
            "id": grant.id,
            "level": level,
            "location_id": getattr(grant, location_field),
            "name": location.name,
            "full_path": full_path,
            "approval_status": grant.approval_status,
            "rejection_reason": grant.rejection_reason,
            "created_at": grant.created_at.isoformat() if grant.created_at else None,
            "approved_at": grant.approved_at.isoformat() if grant.approved_at else None,
        })

    return {
        "id": officer.id,
        "name": officer.username,
        "email": officer.email,
        "phone": officer.phone,
        "employee_code": officer.employee_code,
        "designation": officer.designation,
        "role": officer.role,
        "department": {
            "id": department.id if department else None,
            "name": department.name if department else None
        },
        "location": {
            "country_id": country.id if country else None,
            "country": country.name if country else None,
            "state_id": state.id if state else None,
            "state": state.name if state else None,
            "district_id": district.id if district else None,
            "district": district.name if district else None,
            "taluka_id": taluka.id if taluka else None,
            "taluka": taluka.name if taluka else None,
            "village_id": village.id if village else None,
            "village": village.name if village else None
        },
        "jurisdictions": jurisdictions
    }


@router.post("/api/officer/jurisdictions")
async def submit_officer_jurisdictions(
    request: Request,
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "A valid JSON request body is required.")

    if not isinstance(payload, dict):
        raise HTTPException(400, "Request body must be a JSON object.")

    requested = payload.get("jurisdictions")
    if not isinstance(requested, list) or not requested:
        raise HTTPException(400, "Select at least one jurisdiction.")

    if len(requested) > 100:
        raise HTTPException(422, "A maximum of 100 jurisdictions can be submitted.")

    levels = {
        "country": ("country_id", Country),
        "state": ("state_id", State),
        "district": ("district_id", District),
        "taluka": ("taluka_id", Taluka),
        "village": ("village_id", Village),
    }

    validated = []
    seen = set()

    for item in requested:
        if not isinstance(item, dict) or set(item.keys()) != {"level", "id"}:
            raise HTTPException(400, "Each jurisdiction must contain only level and id.")

        level = item["level"]
        location_id = item["id"]

        if not isinstance(level, str) or level not in levels:
            raise HTTPException(422, "Invalid jurisdiction level.")

        if isinstance(location_id, bool) or not isinstance(location_id, int) or location_id <= 0:
            raise HTTPException(422, "Jurisdiction IDs must be positive integers.")

        key = (level, location_id)
        if key in seen:
            raise HTTPException(400, "Duplicate jurisdiction selected.")

        seen.add(key)
        location_field, location_model = levels[level]
        location = db.get(location_model, location_id)

        if location is None:
            raise HTTPException(404, f"Selected {level} was not found.")

        validated.append((level, location_field, location_id))

    try:
        for level, location_field, location_id in validated:
            duplicate = db.query(OfficerJurisdiction).filter(
                OfficerJurisdiction.officer_id == officer.id,
                OfficerJurisdiction.jurisdiction_level == level,
                getattr(OfficerJurisdiction, location_field) == location_id,
                OfficerJurisdiction.approval_status.in_(("pending", "approved"))
            ).first()

            if duplicate:
                raise HTTPException(
                    409,
                    f"This {level} is already pending or approved in your profile."
                )

        created_ids = []

        for level, location_field, location_id in validated:
            grant = OfficerJurisdiction(
                officer_id=officer.id,
                jurisdiction_level=level,
                approval_status="pending",
                **{location_field: location_id}
            )
            db.add(grant)
            db.flush()

            db.add(OfficerJurisdictionHistory(
                jurisdiction_id=grant.id,
                actor_admin_id=None,
                action="submitted",
                previous_status=None,
                new_status="pending",
                reason="Submitted from officer profile"
            ))
            created_ids.append(grant.id)

        db.commit()

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "A jurisdiction request already exists. Refresh your profile and try again."
        )
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "message": "Jurisdiction requests submitted for admin approval.",
        "created_ids": created_ids,
        "approval_status": "pending"
    }




def _require_public_health_officer(officer, db):
    department = db.query(Department).filter(
        Department.id == officer.department_id
    ).first()

    if not department or department.name.strip().casefold() != "public health":
        raise HTTPException(
            status_code=403,
            detail="Healthcare review is only available to Public Health officers."
        )

    return True



@router.post("/api/officer/electricity/complaints/{complaint_id}/review")
@limiter.limit("20/minute")
def officer_manual_electricity_review(
    complaint_id: int,
    request: Request,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
):
    officer = get_current_officer(request, db)

    department = db.query(Department).filter(
        Department.id == officer.department_id
    ).first()

    if not department or department.name.strip().casefold() != "electricity":
        raise HTTPException(
            status_code=403,
            detail="Only Electricity department officers can review these complaints.",
        )

    subtype = payload.get("subtype")
    remarks = payload.get("remarks")

    allowed_subtypes = {"Electricity Absence", "Electricity Damage"}

    if subtype not in allowed_subtypes:
        raise HTTPException(status_code=422, detail="Invalid Electricity subtype.")

    if not isinstance(remarks, str) or not 3 <= len(remarks.strip()) <= 2000:
        raise HTTPException(
            status_code=422,
            detail="Review remarks must contain between 3 and 2000 characters.",
        )

    complaint_row = (
        db.query(Complaint, ComplaintCategory)
        .join(ComplaintCategory, Complaint.category_id == ComplaintCategory.id)
        .filter(
            Complaint.id == complaint_id,
            ComplaintCategory.name.ilike("electricity"),
            officer_complaint_access_filter(db, officer.id),
        )
        .with_for_update()
        .first()
    )

    if complaint_row is None:
        raise HTTPException(status_code=404, detail="Electricity complaint not found.")

    complaint, _category = complaint_row

    if not officer_has_approved_jurisdiction(db, officer.id, complaint):
        raise HTTPException(
            status_code=404,
            detail="Complaint not found in your approved jurisdiction.",
        )

    old_status = complaint.status
    is_live_wire_hazard = (
        complaint.electricity_review_reason == "possible_live_wire_hazard"
    )

    complaint.electricity_subtype = subtype
    complaint.electricity_subtype_status = "manually_reviewed"

    if is_live_wire_hazard:
        complaint.electricity_review_required = True
        complaint.electricity_review_reason = "possible_live_wire_hazard"
        complaint.priority = "high"
    else:
        complaint.electricity_review_required = False
        complaint.electricity_review_reason = None

    history = ComplaintHistory(
        complaint_id=complaint.id,
        performed_by=officer.id,
        old_status=old_status,
        new_status=old_status,
        action="electricity_manual_review",
        description=f"Electricity subtype manually reviewed as {subtype}. Remarks: {remarks.strip()}",
    )
    db.add(history)

    try:
        db.commit()
        db.refresh(complaint)
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "complaint_id": complaint.id,
        "electricity_subtype": complaint.electricity_subtype,
        "electricity_subtype_status": complaint.electricity_subtype_status,
        "electricity_review_required": complaint.electricity_review_required,
        "electricity_review_reason": complaint.electricity_review_reason,
        "complaint_status": complaint.status,
        "reviewer_id": officer.id,
    }


@router.get("/api/officer/healthcare/review-queue")
def officer_healthcare_review_queue(
    request: Request,
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)
    _require_public_health_officer(officer, db)

    complaints = db.query(Complaint).join(
        ComplaintCategory,
        Complaint.category_id == ComplaintCategory.id
    ).filter(
        ComplaintCategory.name.ilike("health%"),
    ).order_by(
        Complaint.timestamp.desc(), Complaint.id.desc()
    ).all()

    complaints = [
        complaint
        for complaint in complaints
        if officer_has_approved_jurisdiction(
            db, officer.id, complaint
        )
    ]

    complaint_ids = [item.id for item in complaints]
    if not complaint_ids:
        return {"items": [], "total": 0}

    predictions = db.query(HealthcarePrediction).filter(
        HealthcarePrediction.complaint_id.in_(complaint_ids),
        HealthcarePrediction.model_stage.in_(("profession", "service")),
    ).order_by(
        HealthcarePrediction.created_at.desc(),
        HealthcarePrediction.id.desc(),
    ).all()

    latest = {}
    for prediction in predictions:
        latest.setdefault(
            (prediction.complaint_id, prediction.model_stage),
            prediction
        )

    items = []
    accepted = {"completed", "manually_reviewed"}

    for complaint in complaints:
        profession = latest.get((complaint.id, "profession"))
        service = latest.get((complaint.id, "service"))

        # Wait until both AI stages have produced a result.
        if profession is None or service is None:
            continue

        if profession.status in accepted and service.status in accepted:
            continue

        items.append({
            "complaint_id": complaint.id,
            "complaint_text": complaint.complaint_text,
            "address": complaint.address,
            "created_at": complaint.timestamp,
            "profession": {
                "label": profession.label,
                "status": profession.status,
                "confidence": profession.confidence,
            },
            "service": {
                "label": service.label,
                "status": service.status,
                "confidence": service.confidence,
            },
        })

    return {"items": items, "total": len(items)}


@router.post("/api/officer/healthcare/complaints/{complaint_id}/review")
def officer_manual_healthcare_review(
    complaint_id: int,
    request: Request,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
):
    officer = get_current_officer(request, db)
    _require_public_health_officer(officer, db)

    profession = payload.get("profession")
    service = payload.get("service")
    remarks = payload.get("remarks")

    if not isinstance(profession, str) or not 2 <= len(profession.strip()) <= 160:
        raise HTTPException(422, "A valid profession is required.")

    if not isinstance(service, str) or service not in {"Ambulance", "Surgery", "Appointment", "Medicine"}:
        raise HTTPException(422, "Unsupported healthcare service.")

    if not isinstance(remarks, str) or not 3 <= len(remarks.strip()) <= 2000:
        raise HTTPException(422, "Review remarks must contain 3 to 2000 characters.")

    complaint_row = db.query(Complaint, ComplaintCategory).join(
        ComplaintCategory,
        Complaint.category_id == ComplaintCategory.id
    ).filter(
        Complaint.id == complaint_id,
        ComplaintCategory.name.ilike("health%"),
    ).with_for_update().first()

    if complaint_row is None:
        raise HTTPException(
            status_code=404,
            detail="Healthcare complaint not found in your jurisdiction."
        )

    if not officer_has_approved_jurisdiction(
        db, officer.id, complaint_row[0]
    ):
        raise HTTPException(
            status_code=404,
            detail="Healthcare complaint not found in your jurisdiction."
        )

    known_professions = set()
    for row in db.query(HospitalService.professions).all():
        try:
            values = json.loads(row[0] or "[]")
            if isinstance(values, list):
                known_professions.update(
                    value for value in values if isinstance(value, str)
                )
        except (TypeError, json.JSONDecodeError):
            continue

    profession = profession.strip()
    if profession not in known_professions:
        raise HTTPException(
            status_code=422,
            detail="Profession is not present in registered hospital service capabilities."
        )

    complaint = complaint_row[0]

    for stage, label in (
        ("profession", profession),
        ("service", service),
    ):
        db.add(HealthcarePrediction(
            complaint_id=complaint.id,
            model_stage=stage,
            label=label,
            model_identifier="manual_review",
            model_version="human",
            status="manually_reviewed",
            reviewer_admin_id=officer.id,
            review_remarks=remarks.strip(),
        ))

    assigned_officer_id = assign_healthcare_officer(
        db=db,
        complaint=complaint,
        profession=profession,
        service=service,
        assigned_by=officer.id,
    )

    db.commit()

    return {
        "complaint_id": complaint.id,
        "status": "manually_reviewed",
        "reviewer_id": officer.id,
        "assigned_officer_id": assigned_officer_id,
    }


@router.get("/api/officer/healthcare")
def officer_healthcare(
    request: Request,
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)

    department = db.query(Department).filter(
        Department.id == officer.department_id
    ).first()

    if not department or department.name.strip().casefold() != "public health":
        raise HTTPException(
            status_code=403,
            detail="Healthcare management is only available to Public Health officers."
        )

    hospital = db.query(Hospital).filter(
        Hospital.registered_by_officer_id == officer.id
    ).first()

    if not hospital:
        return {
            "registered": False,
            "hospital": None,
            "services": []
        }

    services = db.query(HospitalService).filter(
        HospitalService.hospital_id == hospital.id
    ).order_by(HospitalService.id.asc()).all()

    service_data = []

    for service in services:
        try:
            professions = json.loads(service.professions or "[]")
            if not isinstance(professions, list):
                professions = []
        except (TypeError, json.JSONDecodeError):
            professions = []

        service_data.append({
            "id": service.id,
            "service_type": service.service_type,
            "professions": professions,
            "availability": service.availability,
            "verification_status": service.verification_status
        })

    return {
        "registered": True,
        "hospital": {
            "id": hospital.id,
            "name": hospital.name,
            "address": hospital.address,
            "phone": hospital.phone,
            "verification_status": hospital.verification_status
        },
        "services": service_data
    }


@router.put("/api/officer/healthcare/services/{service_id}/availability")
def update_officer_healthcare_availability(
    service_id: int,
    payload: dict = Body(...),
    request: Request = None,
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)

    department = db.query(Department).filter(
        Department.id == officer.department_id
    ).first()

    if not department or department.name.strip().casefold() != "public health":
        raise HTTPException(
            status_code=403,
            detail="Healthcare management is only available to Public Health officers."
        )

    availability = payload.get("availability")

    allowed_values = {
        "Available",
        "Temporarily Unavailable",
        "Not Available"
    }

    if availability not in allowed_values:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Invalid availability value.",
                "allowed_values": sorted(allowed_values)
            }
        )

    hospital = db.query(Hospital).filter(
        Hospital.registered_by_officer_id == officer.id
    ).first()

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="No hospital is registered to this officer."
        )

    if (hospital.verification_status or "").strip().casefold() != "approved":
        raise HTTPException(
            status_code=403,
            detail="Hospital approval is required before changing service availability."
        )

    service = db.query(HospitalService).filter(
        HospitalService.id == service_id,
        HospitalService.hospital_id == hospital.id
    ).first()

    if not service:
        raise HTTPException(
            status_code=404,
            detail="Hospital service not found for this officer."
        )

    if (service.verification_status or "").strip().casefold() != "verified":
        raise HTTPException(
            status_code=403,
            detail="Service verification is required before changing availability."
        )

    service.availability = availability
    service.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(service)

    return {
        "success": True,
        "service_id": service.id,
        "service_type": service.service_type,
        "availability": service.availability,
        "verification_status": service.verification_status
    }



@router.get("/api/officer/complaints")
def officer_complaints(
    request: Request,
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)
    params = request.query_params

    limit = min(max(int(params.get("limit", 20)), 1), 100)
    offset = max(int(params.get("offset", 0)), 0)

    query = (
        db.query(Complaint, User, ComplaintCategory)
        .outerjoin(User, Complaint.user_id == User.id)
        .outerjoin(
            ComplaintCategory,
            Complaint.category_id == ComplaintCategory.id
        )
        .filter(officer_complaint_access_filter(db, officer.id))
    )

    search = params.get("search", "").strip()
    if search:
        query = query.filter(
            or_(
                Complaint.complaint_text.ilike(f"%{search}%"),
                Complaint.address.ilike(f"%{search}%")
            )
        )

    status = params.get("status", "all").strip()
    if status and status.casefold() != "all":
        query = query.filter(Complaint.status == status)

    priority = params.get("priority", "all").strip()
    if priority and priority.casefold() != "all":
        query = query.filter(Complaint.priority == priority)

    water_subtype = params.get("water_subtype", "").strip()
    if water_subtype:
        department = db.query(Department).filter(
            Department.id == officer.department_id
        ).first()

        if not department or department.name.strip().casefold() != "water supply":
            raise HTTPException(
                status_code=403,
                detail="Water queues are only available to Water Supply officers."
            )

        allowed_subtypes = {
            "Flood",
            "Lack of Water",
            "Water Overflow",
            "Water Pollution"
        }
        if water_subtype not in allowed_subtypes:
            raise HTTPException(status_code=400, detail="Invalid Water subtype")
        query = query.filter(Complaint.water_subtype == water_subtype)

    rows = (
        query.order_by(Complaint.timestamp.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    return [
        {
            "id": complaint.id,
            "complaint_text": complaint.complaint_text,
            "address": complaint.address,
            "latitude": complaint.latitude,
            "longitude": complaint.longitude,
            "status": complaint.status,
            "priority": complaint.priority,
            "ai_confidence": complaint.ai_confidence,
            "ai_status": complaint.ai_status,
            "timestamp": complaint.timestamp,
            "updated_at": complaint.updated_at,
            "category": category.name if category else None,
            "water_subtype": complaint.water_subtype,
            "electricity_subtype": complaint.electricity_subtype,
            "electricity_subtype_status": complaint.electricity_subtype_status,
            "electricity_review_required": complaint.electricity_review_required,
            "electricity_review_reason": complaint.electricity_review_reason,
            "user": {
                "id": user.id if user else None,
                "name": user.username if user else None,
                "email": user.email if user else None,
                "phone": user.phone if user else None
            }
        }
        for complaint, user, category in rows
    ]


@router.get("/api/officer/complaints/{complaint_id}")
def officer_complaint(
    complaint_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)

    result = (
        db.query(Complaint, User, ComplaintCategory)
        .outerjoin(User, Complaint.user_id == User.id)
        .outerjoin(
            ComplaintCategory,
            Complaint.category_id == ComplaintCategory.id
        )
        .filter(
            Complaint.id == complaint_id,
            officer_complaint_access_filter(db, officer.id)
        )
        .first()
    )

    if not result:
        raise HTTPException(
            status_code=404,
            detail="Complaint not found"
        )

    complaint, user, category = result

    return {
        "id": complaint.id,
        "complaint_text": complaint.complaint_text,
        "address": complaint.address,
        "latitude": complaint.latitude,
        "longitude": complaint.longitude,
        "status": complaint.status,
        "priority": complaint.priority,
        "ai_confidence": complaint.ai_confidence,
            "ai_status": complaint.ai_status,
        "image_path": complaint.image_path,
        "timestamp": complaint.timestamp,
        "updated_at": complaint.updated_at,
        "category": category.name if category else None,
            "water_subtype": complaint.water_subtype,
            "electricity_subtype": complaint.electricity_subtype,
            "electricity_subtype_status": complaint.electricity_subtype_status,
            "electricity_review_required": complaint.electricity_review_required,
            "electricity_review_reason": complaint.electricity_review_reason,
        "user": {
            "id": user.id if user else None,
            "name": user.username if user else None,
            "email": user.email if user else None,
            "phone": user.phone if user else None
        }
    }


@router.get("/api/officer/stats")
def officer_stats(
    request: Request,
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)

    complaints = db.query(Complaint).filter(
        officer_complaint_access_filter(db, officer.id)
    )

    total = complaints.count()

    pending = complaints.filter(
        Complaint.status == "pending"
    ).count()

    in_progress = complaints.filter(
        Complaint.status == "in_progress"
    ).count()

    resolved = complaints.filter(
        Complaint.status == "resolved"
    ).count()

    rejected = complaints.filter(
        Complaint.status == "rejected"
    ).count()

    return {
        "total": total,
        "pending": pending,
        "in_progress": in_progress,
        "resolved": resolved,
        "rejected": rejected
    }



@router.patch("/api/officer/complaints/{complaint_id}/status")
@limiter.limit("20/minute")
def update_complaint_status(
    complaint_id: int,
    request: Request,
    status: str,
    payload: dict | None = Body(default=None),
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)

    allowed_statuses = {
        "pending",
        "in_progress",
        "resolved",
        "rejected"
    }

    if status not in allowed_statuses:
        raise HTTPException(
            status_code=400,
            detail="Invalid status"
        )

    complaint = db.query(Complaint).filter(
        Complaint.id == complaint_id,
        officer_complaint_access_filter(db, officer.id)
    ).first()

    if not complaint:
        raise HTTPException(
            status_code=404,
            detail="Complaint not found"
        )

    remark = (payload or {}).get("remark", "")

    if not isinstance(remark, str):
        raise HTTPException(
            status_code=400,
            detail="Remark must be text"
        )

    remark = remark.strip()

    if len(remark) > 500:
        raise HTTPException(
            status_code=400,
            detail="Remark cannot exceed 500 characters"
        )

    old_status = complaint.status
    complaint.status = status

    if remark:
        description = remark
        action = "officer_remark" if old_status == status else "status_update"
    else:
        description = (
            f"Officer changed complaint status from "
            f"{old_status} to {status}"
        )
        action = "status_update"

    history = ComplaintHistory(
        complaint_id=complaint.id,
        performed_by=officer.id,
        old_status=old_status,
        new_status=status,
        action=action,
        description=description
    )

    db.add(history)
    db.commit()
    invalidate_complaint_cache()
    db.refresh(complaint)

    return {
        "success": True,
        "complaint_id": complaint.id,
        "old_status": old_status,
        "new_status": complaint.status,
        "remark": remark or None
    }


@router.get("/api/officer/complaints/{complaint_id}/history")
def officer_complaint_history(
    complaint_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)

    complaint = db.query(Complaint).filter(
        Complaint.id == complaint_id,
        officer_complaint_access_filter(db, officer.id)
    ).first()

    if not complaint:
        raise HTTPException(
            status_code=404,
            detail="Complaint not found"
        )

    history_records = (
        db.query(ComplaintHistory)
        .filter(ComplaintHistory.complaint_id == complaint_id)
        .order_by(ComplaintHistory.id.asc())
        .all()
    )

    return [
        {
            "id": item.id,
            "old_status": item.old_status,
            "new_status": item.new_status,
            "action": item.action,
            "description": item.description,
            "timestamp": (
                getattr(item, "timestamp", None)
                or getattr(item, "created_at", None)
            )
        }
        for item in history_records
    ]


@router.get("/api/officer/notifications")
def officer_notifications(
    request: Request,
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)

    notifications = db.query(Notification).filter(
        Notification.user_id == officer.id
    ).order_by(
        Notification.created_at.desc()
    ).all()

    return [
        {
            "id": notification.id,
            "complaint_id": notification.complaint_id,
            "title": notification.title,
            "message": notification.message,
            "notification_type": notification.notification_type,
            "is_read": notification.is_read,
            "created_at": notification.created_at
        }
        for notification in notifications
    ]


@router.patch("/api/officer/notifications/{notification_id}/read")
def officer_notification_read(
    notification_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    officer = get_current_officer(request, db)

    notification = db.query(Notification).filter(
        Notification.id == notification_id,
        Notification.user_id == officer.id
    ).first()

    if not notification:
        raise HTTPException(
            status_code=404,
            detail="Notification not found"
        )

    notification.is_read = True

    db.commit()

    return {
        "success": True,
        "message": "Notification marked as read"
    }


