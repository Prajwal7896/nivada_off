from pathlib import Path

from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field
from backend.app.db.db import get_db
from backend.app.security.rate_limit import limiter
from backend.app.db.model import (
    Complaint,
    ComplaintCategory,
    ElectricityProvider,
    ElectricityProviderCoverage,
)

from backend.app.dashboard.user.comp_store import (
    get_user_complaints,
    get_complaint,
    delete_user_complaint,
    verify_resolution,
    get_user_notifications,
    mark_notification_read
)

class ElectricityProviderSelection(BaseModel):
    provider_id: int = Field(gt=0)

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parents[4]
FRONTEND_USER_DIR = BASE_DIR / "frontend" / "user"


class ResolutionVerification(BaseModel):
    verified: bool
    feedback: str | None = Field(default=None, max_length=500)

@router.get("/user/dashboard")
def user_dashboard(request: Request):
    user_id = request.session.get("user_id")

    if not user_id:
        return FileResponse(FRONTEND_USER_DIR / "user_login.html")

    return FileResponse(FRONTEND_USER_DIR / "user_dashboard.html")


@router.get("/user/submission")
def user_submission(request: Request):
    user_id = request.session.get("user_id")

    if not user_id:
        return FileResponse(FRONTEND_USER_DIR / "user_login.html")

    return FileResponse(FRONTEND_USER_DIR / "submission.html")


@router.get("/api/user/complaints")
def user_complaints(
    request: Request,
    limit: int = 20,
    offset: int = 0,
    db: Session = Depends(get_db)
):
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated"
        )

    limit = max(1, min(limit, 100))
    offset = max(0, offset)

    return get_user_complaints(
        db,
        user_id,
        limit,
        offset
    )



@router.get("/api/user/complaints/{complaint_id}")
def user_complaint(
    complaint_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated"
        )

    complaint = get_complaint(
        db,
        complaint_id,
        user_id
    )

    if not complaint:
        raise HTTPException(
            status_code=404,
            detail="Complaint not found"
        )

    return complaint



@router.get("/api/user/complaints/{complaint_id}/electricity-provider")
@limiter.limit("20/minute")
def user_electricity_provider_lookup(
    complaint_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
        )

    complaint = (
        db.query(Complaint)
        .filter(
            Complaint.id == complaint_id,
            Complaint.user_id == user_id,
        )
        .first()
    )

    if complaint is None:
        raise HTTPException(
            status_code=404,
            detail="Complaint not found",
        )

    category_name = (
        db.query(ComplaintCategory.name)
        .filter(ComplaintCategory.id == complaint.category_id)
        .scalar()
    )

    if not category_name or category_name.strip().casefold() != "electricity":
        raise HTTPException(
            status_code=400,
            detail="Provider lookup is only available for Electricity complaints",
        )

    geography = {
        "country": complaint.country_id,
        "state": complaint.state_id,
        "district": complaint.district_id,
        "taluka": complaint.taluka_id,
        "village": complaint.village_id,
    }

    if not any(value is not None for value in geography.values()):
        return {
            "success": True,
            "status": "manual_verification_required",
            "reason": "complaint_geography_missing",
            "provider": None,
        }

    rows = (
        db.query(ElectricityProvider, ElectricityProviderCoverage)
        .join(
            ElectricityProviderCoverage,
            ElectricityProviderCoverage.provider_id == ElectricityProvider.id,
        )
        .filter(
            ElectricityProvider.verification_status == "verified",
            ElectricityProviderCoverage.verification_status == "verified",
        )
        .all()
    )

    matched_providers = {}

    coverage_fields = {
        "country": "country_id",
        "state": "state_id",
        "district": "district_id",
        "taluka": "taluka_id",
        "village": "village_id",
    }

    for provider, coverage in rows:
        level = coverage.jurisdiction_level
        field = coverage_fields.get(level)

        if not field:
            continue

        complaint_location_id = geography.get(level)
        coverage_location_id = getattr(coverage, field, None)

        if (
            complaint_location_id is None
            or coverage_location_id is None
            or complaint_location_id != coverage_location_id
        ):
            continue

        matched_providers.setdefault(provider.id, {
            "id": provider.id,
            "name": provider.name,
            "website_url": provider.website_url,
            "customer_care_phone": provider.customer_care_phone,
            "customer_care_email": provider.customer_care_email,
            "matched_coverage_levels": [],
        })

        if level not in matched_providers[provider.id]["matched_coverage_levels"]:
            matched_providers[provider.id]["matched_coverage_levels"].append(level)

    if len(matched_providers) == 0:
        return {
            "success": True,
            "status": "manual_verification_required",
            "reason": "no_verified_provider_mapping",
            "provider": None,
        }

    if len(matched_providers) > 1:
        return {
            "success": True,
            "status": "manual_verification_required",
            "reason": "multiple_verified_provider_mappings",
            "provider": None,
        }

    provider_data = next(iter(matched_providers.values()))

    return {
        "success": True,
        "status": "provider_available",
        "provider": provider_data,
    }

@router.post("/api/user/complaints/{complaint_id}/electricity-provider")
@limiter.limit("10/minute")
def user_select_electricity_provider(
    complaint_id: int,
    request: Request,
    payload: ElectricityProviderSelection,
    db: Session = Depends(get_db),
):
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    complaint = (
        db.query(Complaint)
        .filter(
            Complaint.id == complaint_id,
            Complaint.user_id == user_id,
        )
        .with_for_update()
        .first()
    )

    if complaint is None:
        raise HTTPException(status_code=404, detail="Complaint not found")

    category_name = (
        db.query(ComplaintCategory.name)
        .filter(ComplaintCategory.id == complaint.category_id)
        .scalar()
    )

    if not category_name or category_name.strip().casefold() != "electricity":
        raise HTTPException(
            status_code=400,
            detail="Provider selection is only available for Electricity complaints",
        )

    geography = {
        "country": complaint.country_id,
        "state": complaint.state_id,
        "district": complaint.district_id,
        "taluka": complaint.taluka_id,
        "village": complaint.village_id,
    }

    if not any(value is not None for value in geography.values()):
        raise HTTPException(
            status_code=409,
            detail="Complaint geography requires manual provider verification",
        )

    rows = (
        db.query(ElectricityProvider, ElectricityProviderCoverage)
        .join(
            ElectricityProviderCoverage,
            ElectricityProviderCoverage.provider_id == ElectricityProvider.id,
        )
        .filter(
            ElectricityProvider.verification_status == "verified",
            ElectricityProviderCoverage.verification_status == "verified",
        )
        .all()
    )

    coverage_fields = {
        "country": "country_id",
        "state": "state_id",
        "district": "district_id",
        "taluka": "taluka_id",
        "village": "village_id",
    }

    matched_provider_ids = set()

    for provider, coverage in rows:
        level = coverage.jurisdiction_level
        field = coverage_fields.get(level)

        if not field:
            continue

        complaint_location_id = geography.get(level)
        coverage_location_id = getattr(coverage, field, None)

        if (
            complaint_location_id is not None
            and coverage_location_id == complaint_location_id
        ):
            matched_provider_ids.add(provider.id)

    if len(matched_provider_ids) == 0:
        raise HTTPException(
            status_code=409,
            detail="No verified provider mapping exists for this complaint",
        )

    if len(matched_provider_ids) > 1:
        raise HTTPException(
            status_code=409,
            detail="Multiple verified providers match. Manual verification is required",
        )

    if payload.provider_id not in matched_provider_ids:
        raise HTTPException(
            status_code=403,
            detail="Selected provider is not the verified provider for this complaint",
        )

    if complaint.electricity_provider_id == payload.provider_id:
        return {
            "success": True,
            "message": "Provider already selected",
            "complaint_id": complaint.id,
            "provider_id": payload.provider_id,
        }

    complaint.electricity_provider_id = payload.provider_id

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "message": "Electricity provider selected successfully",
        "complaint_id": complaint.id,
        "provider_id": payload.provider_id,
    }

@router.delete("/api/user/complaints/{complaint_id}")
@limiter.limit("5/minute")
def delete_complaint(
    complaint_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated"
        )

    success, message = delete_user_complaint(
        db,
        complaint_id,
        user_id
    )

    if not success:
        raise HTTPException(
            status_code=404,
            detail=message
        )

    return {
        "success": True,
        "message": message
    }


@router.post("/api/user/complaints/{complaint_id}/verify")
@limiter.limit("10/minute")
def verify_complaint(
    complaint_id: int,
    data: ResolutionVerification,
    request: Request,
    db: Session = Depends(get_db)
):
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated"
        )

    success, result = verify_resolution(
        db=db,
        complaint_id=complaint_id,
        user_id=user_id,
        verified=data.verified,
        feedback=data.feedback.strip() if data.feedback else None
    )

    if not success:
        raise HTTPException(
            status_code=400,
            detail=result
        )

    return {
        "success": True,
        "status": result
    }


@router.get("/api/user/notifications")
def user_notifications(
    request: Request,
    limit: int = 20,
    offset: int = 0,
    db: Session = Depends(get_db)
):
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated"
        )

    return get_user_notifications(
        db,
        user_id,
        limit,
        offset
    )



@router.patch("/api/user/notifications/{notification_id}/read")
def read_notification(
    notification_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated"
        )

    success = mark_notification_read(
        db,
        notification_id,
        user_id
    )

    if not success:
        raise HTTPException(
            status_code=404,
            detail="Notification not found"
        )

    return {
        "success": True,
        "message": "Notification marked as read"
    }


