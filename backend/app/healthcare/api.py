import json
import math
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import FileResponse
from pathlib import Path
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from backend.app.db.db import get_db
from backend.app.db.model import (
    Complaint, HealthcarePrediction, Hospital, HospitalService,
    HospitalAssignment, User, Admin, Department, Notification, ComplaintCategory,
    VerificationReview,
    HospitalAssignmentHistory,
    Ambulance, AmbulanceAssignment, AmbulanceCrew,
    HospitalDocument,
)
from backend.app.healthcare.inference import SERVICES
from backend.app.healthcare.capability_matching import assign_healthcare_officer

router = APIRouter(tags=["Healthcare"])
FRONTEND_DIR = Path(__file__).resolve().parents[3] / "frontend" / "hospital"
AVAILABILITY = {"Available", "Temporarily Unavailable", "Not Available"}
VERIFICATION = {"Pending", "Under Review", "Verified", "Rejected"}


class HospitalRegistration(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    address: str = Field(min_length=5, max_length=2000)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    phone: str = Field(min_length=7, max_length=30)


class HospitalProfileUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    address: str = Field(min_length=5, max_length=2000)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    phone: str = Field(min_length=7, max_length=30)


class ServiceUpdate(BaseModel):
    description: str = Field(default="", max_length=4000)
    professions: list[str] = Field(default_factory=list, max_length=100)
    availability: str = "Available"
    capacity: int | None = Field(default=None, ge=0)


class AssignmentRequest(BaseModel):
    hospital_id: int
    idempotency_key: str = Field(min_length=8, max_length=100)


class VerificationReviewPayload(BaseModel):
    status: str
    remarks: str | None = Field(default=None, max_length=2000)


class HealthcareManualReview(BaseModel):
    profession: str = Field(min_length=2, max_length=160)
    service: str
    remarks: str = Field(min_length=3, max_length=2000)


class HospitalOfficialInfoUpdate(BaseModel):
    subscription_tier: str = Field(pattern="^(low|high)$")
    official_rating: float = Field(ge=0, le=5)


def _user(request: Request, db: Session) -> User:
    uid = request.session.get("user_id")
    user = db.get(User, uid) if uid else None
    if user is None:
        raise HTTPException(401, "Authentication required")
    return user


def _hospital(request: Request, db: Session) -> Hospital:
    admin_id = request.session.get("admin_id")
    officer = db.get(Admin, admin_id) if admin_id else None

    if officer is None or (officer.role or "").casefold() != "officer":
        raise HTTPException(403, "Verified hospital officer access required")

    if officer.verification_status != "Approved":
        raise HTTPException(403, "Officer verification required")

    hospital = db.query(Hospital).filter(
        Hospital.registered_by_officer_id == officer.id
    ).first()

    if hospital is None:
        raise HTTPException(404, "Hospital profile not found for this officer")

    return hospital


def _reviewer(request: Request, db: Session):
    from backend.app.db.model import Admin
    reviewer_id = request.session.get("admin_id")
    reviewer = db.get(Admin, reviewer_id) if reviewer_id else None
    if reviewer is None or (reviewer.role or "").casefold() not in {"admin", "platform_admin"}:
        raise HTTPException(403, "Platform administrator access required")
    return reviewer


async def _store_hospital_document(upload: UploadFile, hospital_id: int,
                                   document_type: str, service_id: int | None = None):
    data = await upload.read(10 * 1024 * 1024 + 1)
    if not data or len(data) > 10 * 1024 * 1024:
        raise HTTPException(400, "Each document must be between 1 byte and 10 MB")
    mime = upload.content_type or ""
    signatures = {
        "application/pdf": data.startswith(b"%PDF-"),
        "image/jpeg": data.startswith(b"\xff\xd8\xff"),
        "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
    }
    if not signatures.get(mime, False):
        raise HTTPException(400, "Only valid PDF, JPEG, or PNG documents are accepted")
    root = Path(__file__).resolve().parents[1] / "uploads" / "hospitals"
    root.mkdir(parents=True, exist_ok=True)
    extension = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}[mime]
    path = root / f"hospital_{hospital_id}_{secrets.token_hex(16)}{extension}"
    with path.open("xb") as output:
        output.write(data)
    return HospitalDocument(hospital_id=hospital_id, service_id=service_id,
                            document_type=document_type, file_path=str(path),
                            original_filename=Path(upload.filename or "document").name[:255],
                            content_type=mime)


@router.get("/hospital/portal")
def hospital_portal(request: Request, db: Session = Depends(get_db)):
    _hospital(request, db)
    return FileResponse(FRONTEND_DIR / "portal.html")


@router.get("/hospital/register")
def hospital_registration_page():
    return FileResponse(FRONTEND_DIR / "register.html")


@router.post("/api/healthcare/hospitals/register", status_code=201)
def register_hospital(payload: HospitalRegistration, request: Request, db: Session = Depends(get_db)):
    user = _user(request, db)
    if db.query(Hospital.id).filter(Hospital.owner_user_id == user.id).first():
        raise HTTPException(409, "Hospital profile already exists")
    hospital = Hospital(owner_user_id=user.id, **payload.model_dump())
    db.add(hospital)
    db.commit()
    db.refresh(hospital)
    return {"id": hospital.id, "verification_status": hospital.verification_status}


@router.put("/api/hospital/profile")
def update_hospital_profile(payload: HospitalProfileUpdate, request: Request, db: Session = Depends(get_db)):
    hospital = _hospital(request, db)
    changed = any(getattr(hospital, key) != value for key, value in payload.model_dump().items())
    for key, value in payload.model_dump().items():
        setattr(hospital, key, value)
    if changed and hospital.verification_status == "Approved":
        hospital.verification_status = "Pending"
        db.add(VerificationReview(entity_type="hospital", entity_id=hospital.id,
                                  status="Pending", reviewer_admin_id=None,
                                  remarks="Hospital profile changed; re-review required."))
    db.commit()
    return {"hospital_id": hospital.id, "verification_status": hospital.verification_status}


@router.post("/api/admin/hospitals/{hospital_id}/official-info")
def update_hospital_official_info(hospital_id: int, payload: HospitalOfficialInfoUpdate,
                                  request: Request, db: Session = Depends(get_db)):
    reviewer = _reviewer(request, db)
    hospital = db.query(Hospital).filter_by(id=hospital_id).with_for_update().first()
    if hospital is None:
        raise HTTPException(404, "Hospital not found")
    owner = db.get(User, hospital.owner_user_id)
    if owner and owner.email and reviewer.email and owner.email.casefold() == reviewer.email.casefold():
        raise HTTPException(403, "Hospital owners cannot change official hospital information")
    hospital.subscription_tier = payload.subscription_tier
    hospital.official_rating = payload.official_rating
    db.add(VerificationReview(entity_type="hospital_official_info", entity_id=hospital.id,
                              status="Updated", reviewer_admin_id=reviewer.id,
                              remarks="Official subscription tier and rating updated."))
    db.commit()
    return {"hospital_id": hospital.id, "subscription_tier": hospital.subscription_tier,
            "official_rating": hospital.official_rating}


@router.get("/api/admin/hospitals")
def admin_hospital_list(request: Request, db: Session = Depends(get_db)):
    _reviewer(request, db)

    hospitals = db.query(Hospital).order_by(
        Hospital.name.asc(), Hospital.id.asc()
    ).all()

    result = []

    for hospital in hospitals:
        officer = (
            db.get(Admin, hospital.registered_by_officer_id)
            if hospital.registered_by_officer_id else None
        )

        department = (
            db.get(Department, officer.department_id)
            if officer and officer.department_id else None
        )

        documents = db.query(HospitalDocument).filter_by(
            hospital_id=hospital.id
        ).order_by(HospitalDocument.id.asc()).all()

        facility_documents = [
            {
                "id": document.id,
                "type": document.document_type,
                "name": document.original_filename,
                "download_url": f"/api/admin/hospital-documents/{document.id}",
                "uploaded_at": document.uploaded_at,
            }
            for document in documents if document.service_id is None
        ]

        services = db.query(HospitalService).filter_by(
            hospital_id=hospital.id
        ).order_by(HospitalService.id.asc()).all()

        service_data = []

        for service in services:
            try:
                professions = json.loads(service.professions or "[]")
                if not isinstance(professions, list):
                    professions = []
            except (TypeError, ValueError):
                professions = []

            service_documents = [
                {
                    "id": document.id,
                    "type": document.document_type,
                    "name": document.original_filename,
                    "download_url": f"/api/admin/hospital-documents/{document.id}",
                    "uploaded_at": document.uploaded_at,
                }
                for document in documents
                if document.service_id == service.id
            ]

            service_data.append({
                "id": service.id,
                "service_type": service.service_type,
                "description": service.description,
                "professions": professions,
                "availability": service.availability,
                "verification_status": service.verification_status,
                "verification_remarks": service.verification_remarks,
                "evidence": service_documents,
            })

        result.append({
            "id": hospital.id,
            "name": hospital.name,
            "address": hospital.address,
            "phone": hospital.phone,
            "latitude": hospital.latitude,
            "longitude": hospital.longitude,
            "verification_status": hospital.verification_status,
            "subscription_tier": hospital.subscription_tier,
            "official_rating": hospital.official_rating,
            "created_at": hospital.created_at,
            "registered_officer": {
                "id": officer.id,
                "name": officer.username,
                "email": officer.email,
                "phone": officer.phone,
                "employee_code": officer.employee_code,
                "department": department.name if department else None,
            } if officer else None,
            "facility_evidence": facility_documents,
            "services": service_data,
        })

    return result


@router.get("/api/hospital/dashboard")
def hospital_dashboard(request: Request, db: Session = Depends(get_db)):
    hospital = _hospital(request, db)
    services = db.query(HospitalService).filter(HospitalService.hospital_id == hospital.id).all()
    assignments = db.query(HospitalAssignment).filter(HospitalAssignment.hospital_id == hospital.id).all()
    counts = {key: sum(row.status.casefold() == key for row in assignments) for key in ("assigned", "pending", "in progress", "resolved")}
    return {
        "hospital": {"id": hospital.id, "name": hospital.name, "address": hospital.address,
                     "latitude": hospital.latitude, "longitude": hospital.longitude,
                     "phone": hospital.phone, "verification_status": hospital.verification_status,
                     "subscription_tier": hospital.subscription_tier, "official_rating": hospital.official_rating},
        "services": [{"service_type": x.service_type, "description": x.description,
                      "professions": json.loads(x.professions), "availability": x.availability,
                      "capacity": x.capacity, "verification_status": x.verification_status,
                      "verification_remarks": x.verification_remarks,
                      "evidence_count": db.query(func.count(HospitalDocument.id)).filter_by(service_id=x.id).scalar() or 0,
                      "updated_at": x.updated_at}
                     for x in services],
        "registration_evidence_count": db.query(func.count(HospitalDocument.id)).filter_by(
            hospital_id=hospital.id, service_id=None).scalar() or 0,
        "assigned_complaints": len(assignments), "pending_complaints": counts["assigned"],
        "active_complaints": sum(row.status in {"acknowledged", "in progress"} for row in assignments),
        "resolved_complaints": counts["resolved"],
        "service_distribution": [{"service": key, "count": sum(row.service_type == key for row in assignments)} for key in sorted(SERVICES)],
        "ambulances": [{"id": ambulance.id, "vehicle_number": ambulance.vehicle_number,
                        "vehicle_type": ambulance.vehicle_type, "availability": ambulance.availability,
                        "verification_status": ambulance.verification_status}
                       for ambulance in db.query(Ambulance).filter_by(hospital_id=hospital.id).order_by(Ambulance.id).all()],
        "ambulance_utilization": {
            "total": db.query(func.count(Ambulance.id)).filter_by(hospital_id=hospital.id).scalar() or 0,
            "available": db.query(func.count(Ambulance.id)).filter_by(hospital_id=hospital.id, availability="Available", verification_status="Verified").scalar() or 0,
            "active_dispatches": db.query(func.count(AmbulanceAssignment.id)).join(Ambulance, Ambulance.id == AmbulanceAssignment.ambulance_id).filter(
                Ambulance.hospital_id == hospital.id, AmbulanceAssignment.status.in_(["Assigned", "Dispatched", "En Route to Patient", "Arrived at Patient", "Transporting Patient", "Arrived at Hospital"])).scalar() or 0,
        },
    }


@router.put("/api/hospital/services/{service_type}")
def update_service(service_type: str, payload: ServiceUpdate, request: Request, db: Session = Depends(get_db)):
    if service_type not in SERVICES:
        raise HTTPException(422, "Unsupported service type")
    if payload.availability not in AVAILABILITY:
        raise HTTPException(422, "Unsupported availability status")
    if any(not value.strip() for value in payload.professions):
        raise HTTPException(422, "Profession values must not be empty")
    hospital = _hospital(request, db)
    service = db.query(HospitalService).filter_by(hospital_id=hospital.id, service_type=service_type).with_for_update().first()
    if service is None:
        service = HospitalService(hospital_id=hospital.id, service_type=service_type)
        db.add(service)
    changed = (service.description != payload.description or service.professions != json.dumps(payload.professions)
               or service.capacity != payload.capacity or service.availability != payload.availability)
    service.description = payload.description
    service.professions = json.dumps(payload.professions)
    service.capacity = payload.capacity
    service.availability = payload.availability
    if changed and service.verification_status == "Verified":
        service.verification_status = "Pending"
        service.verifier_admin_id = None
        service.verified_at = None
        service.verification_remarks = "Service details changed; review required."
        db.add(VerificationReview(entity_type="hospital_service", entity_id=service.id,
                                  status="Pending", reviewer_admin_id=None,
                                  remarks="Service details changed; re-verification required."))
    if service_type == "Ambulance" and payload.availability != "Available":
        db.query(Ambulance).filter_by(hospital_id=hospital.id).update(
            {Ambulance.availability: "Not Available"}, synchronize_session=False)
    db.commit()
    return {"service_type": service_type, "verification_status": service.verification_status,
            "availability": service.availability, "updated_at": service.updated_at}


@router.post("/api/hospital/evidence", status_code=201)
async def upload_hospital_evidence(request: Request, document_type: str = Form(...),
                                   document: UploadFile = File(...), db: Session = Depends(get_db)):
    if document_type not in {"facility_registration", "quality_certificate", "affiliation", "other"}:
        raise HTTPException(422, "Unsupported hospital document type")
    hospital = _hospital(request, db)
    record = await _store_hospital_document(document, hospital.id, document_type)
    try:
        db.add(record)
        db.commit()
        db.refresh(record)
    except Exception:
        db.rollback()
        Path(record.file_path).unlink(missing_ok=True)
        raise HTTPException(500, "Hospital evidence could not be stored")
    return {"document_id": record.id, "document_type": record.document_type,
            "uploaded_at": record.uploaded_at}


@router.post("/api/hospital/services/{service_type}/evidence", status_code=201)
async def upload_service_evidence(service_type: str, request: Request,
                                  document_type: str = Form(...), document: UploadFile = File(...),
                                  db: Session = Depends(get_db)):
    if service_type not in SERVICES:
        raise HTTPException(422, "Unsupported service type")
    if document_type not in {"service_evidence", "license", "quality_certificate", "other"}:
        raise HTTPException(422, "Unsupported service document type")
    hospital = _hospital(request, db)
    service = db.query(HospitalService).filter_by(hospital_id=hospital.id, service_type=service_type).first()
    if service is None:
        raise HTTPException(404, "Configure this service before uploading its evidence")
    record = await _store_hospital_document(document, hospital.id, document_type, service.id)
    try:
        db.add(record)
        db.commit()
        db.refresh(record)
    except Exception:
        db.rollback()
        Path(record.file_path).unlink(missing_ok=True)
        raise HTTPException(500, "Service evidence could not be stored")
    return {"document_id": record.id, "document_type": record.document_type,
            "uploaded_at": record.uploaded_at}


@router.post("/api/admin/hospitals/{hospital_id}/verification")
def review_hospital(hospital_id: int, payload: VerificationReviewPayload, request: Request, db: Session = Depends(get_db)):
    reviewer = _reviewer(request, db)
    if payload.status not in {"Under Review", "Approved", "Rejected", "Resubmission Required"}:
        raise HTTPException(422, "Unsupported hospital verification status")
    hospital = db.query(Hospital).filter_by(id=hospital_id).with_for_update().first()
    if hospital is None:
        raise HTTPException(404, "Hospital not found")
    if payload.status == "Approved" and db.query(HospitalDocument.id).filter_by(hospital_id=hospital.id, service_id=None).first() is None:
        raise HTTPException(409, "Hospital registration evidence is required before approval")
    owner = db.get(User, hospital.owner_user_id)
    if owner and owner.email and reviewer.email and owner.email.casefold() == reviewer.email.casefold():
        raise HTTPException(403, "Hospital owners cannot review their own hospital")
    if payload.status in {"Rejected", "Resubmission Required"} and not (payload.remarks or "").strip():
        raise HTTPException(422, "Remarks are required for rejection or resubmission")
    hospital.verification_status = payload.status
    db.add(VerificationReview(entity_type="hospital", entity_id=hospital.id,
                              status=payload.status, reviewer_admin_id=reviewer.id,
                              remarks=payload.remarks))
    db.commit()
    return {"hospital_id": hospital.id, "verification_status": hospital.verification_status,
            "reviewer_id": reviewer.id, "remarks": payload.remarks}


@router.post("/api/admin/hospital-services/{service_id}/verification")
def review_hospital_service(service_id: int, payload: VerificationReviewPayload, request: Request, db: Session = Depends(get_db)):
    reviewer = _reviewer(request, db)
    if payload.status not in {"Under Review", "Verified", "Rejected", "Pending"}:
        raise HTTPException(422, "Unsupported service verification status")
    service = db.query(HospitalService).filter_by(id=service_id).with_for_update().first()
    if service is None:
        raise HTTPException(404, "Service not found")
    if payload.status == "Verified" and db.query(HospitalDocument.id).filter_by(hospital_id=service.hospital_id, service_id=service.id).first() is None:
        raise HTTPException(409, "Service evidence is required before verification")
    hospital = db.get(Hospital, service.hospital_id)
    owner = db.get(User, hospital.owner_user_id) if hospital else None
    if owner and owner.email and reviewer.email and owner.email.casefold() == reviewer.email.casefold():
        raise HTTPException(403, "Hospital owners cannot review their own service")
    if payload.status == "Rejected" and not (payload.remarks or "").strip():
        raise HTTPException(422, "Remarks are required for rejection")
    service.verification_status = payload.status
    service.verifier_admin_id = reviewer.id if payload.status == "Verified" else None
    service.verification_remarks = payload.remarks
    service.verified_at = datetime.utcnow() if payload.status == "Verified" else None
    db.add(VerificationReview(entity_type="hospital_service", entity_id=service.id,
                              status=payload.status, reviewer_admin_id=reviewer.id,
                              remarks=payload.remarks))
    db.commit()
    return {"service_id": service.id, "verification_status": service.verification_status,
            "reviewer_id": reviewer.id, "verified_at": service.verified_at}


@router.get("/api/admin/hospital-documents/{document_id}")
def download_hospital_document(document_id: int, request: Request, db: Session = Depends(get_db)):
    _reviewer(request, db)
    document = db.get(HospitalDocument, document_id)
    if document is None:
        raise HTTPException(404, "Document not found")
    safe_root = (Path(__file__).resolve().parents[1] / "uploads" / "hospitals").resolve()
    safe_path = Path(document.file_path).resolve()
    if safe_root not in safe_path.parents or not safe_path.is_file():
        raise HTTPException(404, "Document not found")
    return FileResponse(safe_path, media_type=document.content_type,
                        filename=document.original_filename)


@router.get("/api/admin/verification-history")
def verification_history(request: Request, entity_type: str | None = None,
                         entity_id: int | None = None, db: Session = Depends(get_db)):
    _reviewer(request, db)
    query = db.query(VerificationReview)
    if entity_type:
        query = query.filter(VerificationReview.entity_type == entity_type)
    if entity_id is not None:
        query = query.filter(VerificationReview.entity_id == entity_id)
    rows = query.order_by(VerificationReview.created_at.desc()).limit(200).all()
    return [{"entity_type": row.entity_type, "entity_id": row.entity_id, "status": row.status,
             "reviewer_admin_id": row.reviewer_admin_id, "remarks": row.remarks,
             "created_at": row.created_at} for row in rows]


def _latest_prediction(db: Session, complaint_id: int, stage: str):
    return db.query(HealthcarePrediction).filter_by(complaint_id=complaint_id, model_stage=stage).order_by(HealthcarePrediction.created_at.desc(), HealthcarePrediction.id.desc()).first()


def _distance_km(lat1, lon1, lat2, lon2):
    radius = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat, dlon = math.radians(lat2-lat1), math.radians(lon2-lon1)
    a = math.sin(dlat/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dlon/2)**2
    return radius * 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))


def eligible_hospitals(db: Session, complaint: Complaint, profession: str, service_type: str, radius_km: float | None = None):
    if service_type not in SERVICES:
        return []
    rows = (db.query(Hospital, HospitalService)
            .join(HospitalService, HospitalService.hospital_id == Hospital.id)
            .filter(Hospital.verification_status == "Approved",
                    HospitalService.service_type == service_type,
                    HospitalService.verification_status == "Verified",
                    HospitalService.availability == "Available")
            .all())
    result = []
    for hospital, service in rows:
        try:
            supported = json.loads(service.professions)
        except (TypeError, json.JSONDecodeError):
            continue
        if profession not in supported:
            continue
        if service_type == "Ambulance":
            dispatchable = db.query(Ambulance.id).join(
                AmbulanceCrew, AmbulanceCrew.ambulance_id == Ambulance.id
            ).filter(Ambulance.hospital_id == hospital.id,
                     Ambulance.verification_status == "Verified",
                     Ambulance.availability == "Available",
                     AmbulanceCrew.verification_status == "Verified",
                     ~db.query(AmbulanceAssignment.id).filter(
                         AmbulanceAssignment.ambulance_id == Ambulance.id,
                         AmbulanceAssignment.status.notin_(["Completed", "Cancelled"]),
                     ).exists()).first()
            if dispatchable is None:
                continue
        active = db.query(func.count(HospitalAssignment.id)).filter(
            HospitalAssignment.hospital_id == hospital.id,
            HospitalAssignment.service_type == service_type,
            HospitalAssignment.status.in_(["assigned", "acknowledged", "in progress"]),
        ).scalar() or 0
        if service.capacity is None or active >= service.capacity:
            continue
        distance = None
        if complaint.latitude is not None and complaint.longitude is not None:
            distance = _distance_km(complaint.latitude, complaint.longitude, hospital.latitude, hospital.longitude)
            if radius_km is not None and distance > radius_km:
                continue
        # Tier preference: high/high, low/high, low/low, high/low; safety eligibility precedes ranking.
        tier = (hospital.subscription_tier or "").casefold()
        rating_high = hospital.official_rating is not None and hospital.official_rating >= 4
        if tier == "high" and rating_high:
            rank = 0
        elif tier == "low" and rating_high:
            rank = 1
        elif tier == "low" and hospital.official_rating is not None:
            rank = 2
        elif tier == "high" and hospital.official_rating is not None:
            rank = 3
        elif tier == "low":
            rank = 4
        elif tier == "high":
            rank = 5
        else:
            rank = 6 if rating_high else 7 if hospital.official_rating is not None else 8
        result.append({"id": hospital.id, "name": hospital.name, "address": hospital.address,
                       "latitude": hospital.latitude, "longitude": hospital.longitude,
                       "rating": hospital.official_rating, "subscription_tier": hospital.subscription_tier,
                       "service": service.service_type, "availability": service.availability,
                       "professions": supported, "verification_status": hospital.verification_status,
                       "distance_km": distance, "_rank": rank})
    result.sort(key=lambda item: (item["_rank"], item["distance_km"] if item["distance_km"] is not None else float("inf"), item["id"]))
    for item in result:
        item.pop("_rank")
    return result


@router.get("/api/user/healthcare/complaints/{complaint_id}/hospitals")
def match_hospitals(complaint_id: int, request: Request, radius_km: float | None = None,
                    offset: int = 0, limit: int = 10, rating_min: float | None = None,
                    subscription_tier: str | None = None, db: Session = Depends(get_db)):
    user = _user(request, db)
    complaint = db.query(Complaint).filter_by(id=complaint_id, user_id=user.id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    profession = _latest_prediction(db, complaint.id, "profession")
    service = _latest_prediction(db, complaint.id, "service")
    discoverable = {"completed", "manually_reviewed", "review_required"}
    if (
        profession is None
        or service is None
        or profession.status not in discoverable
        or service.status not in discoverable
        or not isinstance(profession.label, str)
        or not profession.label.strip()
        or not isinstance(service.label, str)
        or service.label not in SERVICES
    ):
        raise HTTPException(409, "Healthcare classification is pending or unavailable")

    is_provisional = (
        profession.status == "review_required"
        or service.status == "review_required"
    )
    if radius_km is not None and not 0 < radius_km <= 500:
        raise HTTPException(422, "Radius must be between 0 and 500 km")
    if offset < 0 or limit < 1:
        raise HTTPException(422, "Pagination values must be positive")
    if rating_min is not None and not 0 <= rating_min <= 5:
        raise HTTPException(422, "Rating must be between 0 and 5")
    if subscription_tier is not None and subscription_tier not in {"high", "low"}:
        raise HTTPException(422, "Unsupported subscription tier")
    results = eligible_hospitals(db, complaint, profession.label, service.label, radius_km)
    if rating_min is not None:
        results = [item for item in results if item["rating"] is not None and item["rating"] >= rating_min]
    if subscription_tier:
        results = [item for item in results if (item["subscription_tier"] or "").casefold() == subscription_tier]
    current_assignment = db.query(HospitalAssignment).filter(
        HospitalAssignment.complaint_id == complaint.id,
        HospitalAssignment.status.in_(["assigned", "acknowledged", "in progress"]),
    ).order_by(HospitalAssignment.created_at.desc()).first()
    return {"items": results[offset:offset+min(limit, 50)], "offset": offset,
            "limit": min(limit, 50), "total": len(results), "profession": profession.label,
            "service": service.label,
            "assignment_status": current_assignment.status if current_assignment else "unassigned",
            "selected_hospital_id": current_assignment.hospital_id if current_assignment else None,
            "citizen_location": {"latitude": complaint.latitude, "longitude": complaint.longitude},
            "is_provisional": is_provisional,
            "review_status": "pending_officer_review" if is_provisional else "approved",
            "profession_status": profession.status,
            "service_status": service.status}


@router.get("/api/user/healthcare/complaints/{complaint_id}/predictions")
def healthcare_predictions(complaint_id: int, request: Request, db: Session = Depends(get_db)):
    user = _user(request, db)
    complaint = db.query(Complaint).filter_by(id=complaint_id, user_id=user.id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    rows = db.query(HealthcarePrediction).filter_by(complaint_id=complaint_id).order_by(HealthcarePrediction.created_at.asc()).all()
    return [{"stage": row.model_stage, "label": row.label, "confidence": row.confidence,
             "status": row.status, "created_at": row.created_at} for row in rows]


@router.post("/api/user/healthcare/complaints/{complaint_id}/assignment", status_code=201)
def assign_hospital(complaint_id: int, payload: AssignmentRequest, request: Request, db: Session = Depends(get_db)):
    user = _user(request, db)
    complaint = db.query(Complaint).filter_by(id=complaint_id, user_id=user.id).with_for_update().first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    existing = db.query(HospitalAssignment).filter_by(idempotency_key=payload.idempotency_key).first()
    if existing:
        if existing.complaint_id != complaint_id or existing.hospital_id != payload.hospital_id:
            raise HTTPException(409, "Idempotency key already used for a different assignment")
        return {"assignment_id": existing.id, "status": existing.status, "service_type": existing.service_type}
    profession, service = _latest_prediction(db, complaint.id, "profession"), _latest_prediction(db, complaint.id, "service")
    accepted = {"completed", "manually_reviewed"}
    if not profession or not service or profession.status not in accepted or service.status not in accepted:
        raise HTTPException(409, "Classification requires review")
    eligible_ids = {item["id"] for item in eligible_hospitals(db, complaint, profession.label, service.label)}
    if payload.hospital_id not in eligible_ids:
        raise HTTPException(409, "Hospital is no longer eligible")
    service_row = db.query(HospitalService).filter_by(
        hospital_id=payload.hospital_id, service_type=service.label,
        verification_status="Verified", availability="Available",
    ).with_for_update().first()
    hospital_row = db.query(Hospital).filter_by(
        id=payload.hospital_id, verification_status="Approved",
    ).first()
    if service_row is None or hospital_row is None or profession.label not in json.loads(service_row.professions):
        raise HTTPException(409, "Hospital service is no longer eligible")
    current_load = db.query(func.count(HospitalAssignment.id)).filter(
        HospitalAssignment.hospital_id == payload.hospital_id,
        HospitalAssignment.service_type == service.label,
        HospitalAssignment.status.in_(["assigned", "acknowledged", "in progress"]),
    ).scalar() or 0
    if service_row.capacity is None or current_load >= service_row.capacity:
        raise HTTPException(409, "Hospital service has no remaining capacity")
    active = db.query(HospitalAssignment.id).filter(
        HospitalAssignment.complaint_id == complaint.id,
        HospitalAssignment.status.in_(["assigned", "acknowledged", "in progress"]),
    ).first()
    if active:
        raise HTTPException(409, "Complaint already has an active hospital assignment")
    assignment = HospitalAssignment(complaint_id=complaint.id, hospital_id=payload.hospital_id,
                                    service_type=service.label,
                                    idempotency_key=payload.idempotency_key, reason="Citizen selected eligible hospital")
    db.add(assignment)
    db.flush()
    db.add(HospitalAssignmentHistory(assignment_id=assignment.id, status="assigned",
                                     actor_user_id=user.id, reason="Citizen selected eligible hospital"))
    if hospital_row.owner_user_id is not None:
        db.add(Notification(user_id=hospital_row.owner_user_id, complaint_id=complaint.id,
                            title="Healthcare complaint assigned",
                            message=f"Complaint {complaint.id} has been assigned to your hospital.",
                            notification_type="hospital_assignment"))
    complaint.status = "assigned"
    complaint.updated_at = datetime.utcnow()
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        repeated = db.query(HospitalAssignment).filter_by(idempotency_key=payload.idempotency_key).first()
        if repeated and repeated.complaint_id == complaint_id and repeated.hospital_id == payload.hospital_id:
            return {"assignment_id": repeated.id, "status": repeated.status, "service_type": repeated.service_type}
        raise HTTPException(409, "Assignment request conflicts with an existing request")
    db.refresh(assignment)
    return {"assignment_id": assignment.id, "status": assignment.status, "service_type": assignment.service_type}


@router.post("/api/admin/healthcare/complaints/{complaint_id}/review")
def manual_healthcare_review(complaint_id: int, payload: HealthcareManualReview,
                             request: Request, db: Session = Depends(get_db)):
    reviewer = _reviewer(request, db)
    if payload.service not in SERVICES:
        raise HTTPException(422, "Unsupported healthcare service")
    if not payload.profession.strip():
        raise HTTPException(422, "Profession is required")
    # Human routing labels must be represented by an actual hospital service record.
    known_professions = set()
    for row in db.query(HospitalService.professions).all():
        try:
            known_professions.update(json.loads(row[0] or "[]"))
        except (TypeError, json.JSONDecodeError):
            continue
    if payload.profession not in known_professions:
        raise HTTPException(422, "Profession is not present in registered hospital service capabilities")
    complaint_row = db.query(Complaint, ComplaintCategory).join(
        ComplaintCategory, Complaint.category_id == ComplaintCategory.id
    ).filter(Complaint.id == complaint_id).first()
    if complaint_row is None or complaint_row[1].name.strip().casefold() != "health":
        raise HTTPException(404, "Complaint not found")
    complaint = complaint_row[0]
    for stage, label in (("profession", payload.profession), ("service", payload.service)):
        db.add(HealthcarePrediction(complaint_id=complaint.id, model_stage=stage, label=label,
                                    model_identifier="manual_review", model_version="human",
                                    status="manually_reviewed", reviewer_admin_id=reviewer.id,
                                    review_remarks=payload.remarks.strip()))

    assigned_officer_id = assign_healthcare_officer(
        db=db,
        complaint=complaint,
        profession=payload.profession,
        service=payload.service,
        assigned_by=reviewer.id,
    )

    db.commit()
    return {
        "complaint_id": complaint.id,
        "status": "manually_reviewed",
        "assigned_officer_id": assigned_officer_id,
    }


@router.get("/api/hospital/complaints")
def hospital_complaints(request: Request, db: Session = Depends(get_db)):
    hospital = _hospital(request, db)
    rows = db.query(HospitalAssignment, Complaint).join(Complaint, Complaint.id == HospitalAssignment.complaint_id).filter(
        HospitalAssignment.hospital_id == hospital.id).order_by(HospitalAssignment.created_at.desc()).all()
    return [{"assignment_id": a.id, "complaint_id": c.id, "status": a.status,
             "service_type": a.service_type,
             "created_at": a.created_at, "complaint_text": c.complaint_text if a.status != "assigned" else None,
             "address": c.address if a.status != "assigned" else None} for a, c in rows]


@router.post("/api/hospital/complaints/{assignment_id}/status")
def update_assignment(assignment_id: int, status: str, request: Request, remarks: str | None = None, db: Session = Depends(get_db)):
    hospital = _hospital(request, db)
    allowed = {"assigned": {"acknowledged", "rejected"}, "acknowledged": {"in progress", "rejected"}, "in progress": {"resolved"}}
    row = db.query(HospitalAssignment).filter_by(id=assignment_id, hospital_id=hospital.id).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Assignment not found")
    if status not in allowed.get(row.status, set()):
        raise HTTPException(409, "Invalid assignment status transition")
    if status == "rejected":
        if not remarks or not remarks.strip():
            raise HTTPException(422, "A rejection reason is required")
        row.rejection_reason = remarks.strip()
    if status == "resolved":
        row.resolution = (remarks or "").strip() or None
    row.status = status
    row.updated_at = datetime.utcnow()
    complaint = db.get(Complaint, row.complaint_id)
    if complaint:
        complaint.status = {"acknowledged": "acknowledged", "rejected": "awaiting assignment",
                            "in progress": "in progress", "resolved": "resolved"}[status]
        complaint.updated_at = datetime.utcnow()
    db.add(HospitalAssignmentHistory(assignment_id=row.id, status=status,
                                     actor_user_id=None,
                                     reason=(remarks or "").strip() or None))
    if complaint:
        db.add(Notification(user_id=complaint.user_id, complaint_id=complaint.id,
                            title="Healthcare complaint updated",
                            message=f"Hospital assignment {row.id} is now {status}.",
                            notification_type="hospital_assignment_status"))
    db.commit()
    return {"assignment_id": row.id, "status": row.status}


@router.get("/api/user/healthcare/complaints/{complaint_id}/assignment-history")
def citizen_assignment_history(complaint_id: int, request: Request, db: Session = Depends(get_db)):
    user = _user(request, db)
    complaint = db.query(Complaint).filter_by(id=complaint_id, user_id=user.id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    assignments = db.query(HospitalAssignment).filter_by(complaint_id=complaint.id).order_by(HospitalAssignment.created_at.asc()).all()
    return [{"assignment_id": a.id, "hospital_id": a.hospital_id, "service": a.service_type,
             "status": a.status, "reason": a.reason, "rejection_reason": a.rejection_reason,
             "resolution": a.resolution,
             "history": [{"status": h.status, "reason": h.reason, "created_at": h.created_at}
                         for h in db.query(HospitalAssignmentHistory).filter_by(assignment_id=a.id).order_by(HospitalAssignmentHistory.created_at.asc()).all()]}
            for a in assignments]


