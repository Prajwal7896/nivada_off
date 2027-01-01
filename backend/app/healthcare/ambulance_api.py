import json
import os
import httpx
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pathlib import Path
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db.db import get_db
from backend.app.db.model import (
    User, Admin, Hospital, HospitalService, HospitalAssignment, Complaint, ComplaintCategory,
    Ambulance, AmbulanceCrew, AmbulanceAssignment, AmbulanceGPSHistory,
    AmbulanceDispatchHistory, Notification, VerificationReview,
)

router = APIRouter(tags=["Ambulances"])
FRONTEND_DIR = Path(__file__).resolve().parents[3] / "frontend" / "hospital"
ACTIVE_STATES = {"Assigned", "Dispatched", "En Route to Patient", "Arrived at Patient", "Transporting Patient", "Arrived at Hospital"}
ALL_STATES = ACTIVE_STATES | {"Completed", "Cancelled"}
TRANSITIONS = {
    "Assigned": {"Dispatched", "Cancelled"},
    "Dispatched": {"En Route to Patient", "Cancelled"},
    "En Route to Patient": {"Arrived at Patient", "Cancelled"},
    "Arrived at Patient": {"Transporting Patient"},
    "Transporting Patient": {"Arrived at Hospital"},
    "Arrived at Hospital": {"Completed"},
}


class AmbulanceCreate(BaseModel):
    vehicle_number: str = Field(min_length=2, max_length=30)
    vehicle_type: str = Field(min_length=2, max_length=80)
    capacity: int = Field(ge=1, le=50)
    capabilities: list[str] = Field(default_factory=list, max_length=40)


class CrewCreate(BaseModel):
    user_id: int
    crew_role: str = Field(min_length=2, max_length=50)


class AmbulanceReview(BaseModel):
    verification_status: str
    remarks: str | None = Field(default=None, max_length=2000)


class AvailabilityUpdate(BaseModel):
    availability: str


class DispatchRequest(BaseModel):
    complaint_id: int
    ambulance_id: int


class GPSUpdate(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy_m: float = Field(ge=0, le=1000)
    recorded_at: datetime


def _user(request: Request, db: Session):
    uid = request.session.get("user_id")
    user = db.get(User, uid) if uid else None
    if user is None:
        raise HTTPException(401, "Authentication required")
    return user


def _hospital(request: Request, db: Session):
    admin_id = request.session.get("admin_id")
    officer = db.get(Admin, admin_id) if admin_id else None

    if officer is None or (officer.role or "").casefold() != "officer":
        raise HTTPException(403, "Verified hospital officer access required")
    if officer.verification_status != "Approved":
        raise HTTPException(403, "Officer verification required")

    hospital = db.query(Hospital).filter_by(
        registered_by_officer_id=officer.id
    ).first()
    if hospital is None:
        raise HTTPException(404, "Hospital profile not found for this officer")
    return officer, hospital


def _reviewer(request: Request, db: Session):
    admin_id = request.session.get("admin_id")
    admin = db.get(Admin, admin_id) if admin_id else None
    if admin is None or (admin.role or "").casefold() not in {"admin", "platform_admin"}:
        raise HTTPException(403, "Platform administrator access required")
    return admin


def _route_payload(route_value):
    """Return route data as a JSON object for API consumers."""
    if not route_value:
        return None
    if isinstance(route_value, dict):
        return route_value
    try:
        parsed = json.loads(route_value)
        return parsed if isinstance(parsed, dict) else None
    except (TypeError, ValueError):
        return None


def _calculate_road_route(start_lat, start_lon, end_lat, end_lon):
    """
    Request a real road route from OSRM.
    Returns GeoJSON Feature data, or None if routing is unavailable.
    """
    try:
        coordinates = (start_lat, start_lon, end_lat, end_lon)
        if not all(
            isinstance(value, (int, float)) and
            -90 <= value <= 90 if index in (0, 2)
            else isinstance(value, (int, float)) and -180 <= value <= 180
            for index, value in enumerate(coordinates)
        ):
            return None

        base_url = os.getenv(
            "CIVIX_OSRM_URL",
            "https://router.project-osrm.org"
        ).rstrip("/")

        url = (
            f"{base_url}/route/v1/driving/"
            f"{start_lon},{start_lat};{end_lon},{end_lat}"
        )

        response = httpx.get(
            url,
            params={
                "overview": "full",
                "geometries": "geojson",
                "steps": "false",
            },
            timeout=4.0,
        )
        response.raise_for_status()
        payload = response.json()

        routes = payload.get("routes") or []
        if payload.get("code") != "Ok" or not routes:
            return None

        selected = routes[0]
        geometry = selected.get("geometry")
        if not isinstance(geometry, dict) or not geometry.get("coordinates"):
            return None

        distance_m = float(selected["distance"])
        duration_seconds = float(selected["duration"])

        return {
            "type": "Feature",
            "geometry": geometry,
            "properties": {
                "distance_km": round(distance_m / 1000, 2),
                "duration_seconds": int(round(duration_seconds)),
                "source": "OSRM",
                "generated_at": datetime.utcnow().isoformat() + "Z",
            },
        }
    except Exception:
        # Routing is optional. Never prevent GPS or dispatch from working.
        return None


@router.get("/ambulance/crew")
def crew_portal(request: Request, db: Session = Depends(get_db)):
    user = _user(request, db)
    if not db.query(AmbulanceCrew.id).filter_by(user_id=user.id, verification_status="Verified").first():
        raise HTTPException(403, "Authorized ambulance crew required")
    return FileResponse(FRONTEND_DIR / "crew.html")


@router.post("/api/hospital/ambulances", status_code=201)
def create_ambulance(payload: AmbulanceCreate, request: Request, db: Session = Depends(get_db)):
    _, hospital = _hospital(request, db)
    if not db.query(HospitalService.id).filter_by(hospital_id=hospital.id, service_type="Ambulance").first():
        raise HTTPException(409, "Configure the Ambulance service before registering vehicles")
    ambulance = Ambulance(hospital_id=hospital.id, vehicle_number=payload.vehicle_number.strip().upper(),
                          vehicle_type=payload.vehicle_type.strip(), capacity=payload.capacity,
                          capabilities=json.dumps([x.strip() for x in payload.capabilities if x.strip()]))
    db.add(ambulance)
    db.commit()
    db.refresh(ambulance)
    return {"id": ambulance.id, "verification_status": ambulance.verification_status,
            "availability": ambulance.availability}


@router.get("/api/hospital/ambulances")
def list_ambulances(request: Request, db: Session = Depends(get_db)):
    _, hospital = _hospital(request, db)
    rows = db.query(Ambulance).filter_by(hospital_id=hospital.id).order_by(Ambulance.id).all()
    return [{"id": row.id, "vehicle_number": row.vehicle_number, "vehicle_type": row.vehicle_type,
             "capacity": row.capacity, "capabilities": json.loads(row.capabilities),
             "verification_status": row.verification_status, "availability": row.availability}
            for row in rows]


@router.get("/api/hospital/ambulances/{ambulance_id}/crew")
def list_crew(ambulance_id: int, request: Request, db: Session = Depends(get_db)):
    _, hospital = _hospital(request, db)
    ambulance = db.query(Ambulance).filter_by(id=ambulance_id, hospital_id=hospital.id).first()
    if ambulance is None:
        raise HTTPException(404, "Ambulance not found")
    rows = db.query(AmbulanceCrew).filter_by(ambulance_id=ambulance_id).order_by(AmbulanceCrew.id).all()
    return [{"id": row.id, "user_id": row.user_id, "crew_role": row.crew_role,
             "verification_status": row.verification_status} for row in rows]


@router.post("/api/hospital/ambulances/{ambulance_id}/crew", status_code=201)
def register_crew(ambulance_id: int, payload: CrewCreate, request: Request, db: Session = Depends(get_db)):
    _, hospital = _hospital(request, db)
    ambulance = db.query(Ambulance).filter_by(id=ambulance_id, hospital_id=hospital.id).first()
    if ambulance is None:
        raise HTTPException(404, "Ambulance not found")
    if db.get(User, payload.user_id) is None:
        raise HTTPException(404, "Crew account not found")
    crew = AmbulanceCrew(ambulance_id=ambulance.id, user_id=payload.user_id, crew_role=payload.crew_role.strip())
    db.add(crew)
    db.commit()
    db.refresh(crew)
    return {"id": crew.id, "verification_status": crew.verification_status}


@router.post("/api/admin/ambulances/{ambulance_id}/verification")
def review_ambulance(ambulance_id: int, payload: AmbulanceReview, request: Request, db: Session = Depends(get_db)):
    reviewer = _reviewer(request, db)
    if payload.verification_status not in {"Verified", "Rejected", "Pending"}:
        raise HTTPException(422, "Unsupported ambulance verification status")
    ambulance = db.query(Ambulance).filter_by(id=ambulance_id).with_for_update().first()
    if ambulance is None:
        raise HTTPException(404, "Ambulance not found")
    hospital = db.get(Hospital, ambulance.hospital_id)
    owner = db.get(User, hospital.owner_user_id) if hospital else None
    if owner and owner.email and reviewer.email and owner.email.casefold() == reviewer.email.casefold():
        raise HTTPException(403, "Hospital owners cannot verify their own ambulance")
    if payload.verification_status == "Rejected" and not (payload.remarks or "").strip():
        raise HTTPException(422, "Remarks are required for rejection")
    ambulance.verification_status = payload.verification_status
    service = db.query(HospitalService).filter_by(hospital_id=ambulance.hospital_id, service_type="Ambulance").first()
    ambulance.availability = "Available" if payload.verification_status == "Verified" and service and service.verification_status == "Verified" and service.availability == "Available" else "Not Available"
    db.add(VerificationReview(entity_type="ambulance", entity_id=ambulance.id,
                              status=payload.verification_status, reviewer_admin_id=reviewer.id,
                              remarks=payload.remarks))
    db.commit()
    return {"ambulance_id": ambulance.id, "verification_status": ambulance.verification_status,
            "availability": ambulance.availability, "reviewer_id": reviewer.id}


@router.post("/api/admin/ambulance-crew/{crew_id}/verification")
def review_crew(crew_id: int, payload: AmbulanceReview, request: Request, db: Session = Depends(get_db)):
    reviewer = _reviewer(request, db)
    if payload.verification_status not in {"Verified", "Rejected", "Pending"}:
        raise HTTPException(422, "Unsupported crew verification status")
    crew = db.query(AmbulanceCrew).filter_by(id=crew_id).with_for_update().first()
    if crew is None:
        raise HTTPException(404, "Crew member not found")
    crew_user = db.get(User, crew.user_id)
    if crew_user and crew_user.email and reviewer.email and crew_user.email.casefold() == reviewer.email.casefold():
        raise HTTPException(403, "Crew members cannot verify their own authorization")
    if payload.verification_status == "Rejected" and not (payload.remarks or "").strip():
        raise HTTPException(422, "Remarks are required for rejection")
    crew.verification_status = payload.verification_status
    crew.verified_by_admin_id = reviewer.id if payload.verification_status == "Verified" else None
    db.add(VerificationReview(entity_type="ambulance_crew", entity_id=crew.id,
                              status=payload.verification_status, reviewer_admin_id=reviewer.id,
                              remarks=payload.remarks))
    db.commit()
    return {"crew_id": crew.id, "verification_status": crew.verification_status}


@router.put("/api/hospital/ambulances/{ambulance_id}/availability")
def set_ambulance_availability(ambulance_id: int, payload: AvailabilityUpdate, request: Request,
                               db: Session = Depends(get_db)):
    _, hospital = _hospital(request, db)
    if payload.availability not in {"Available", "Not Available"}:
        raise HTTPException(422, "Unsupported ambulance availability")
    ambulance = db.query(Ambulance).filter_by(id=ambulance_id, hospital_id=hospital.id).with_for_update().first()
    if ambulance is None:
        raise HTTPException(404, "Ambulance not found")
    if payload.availability == "Available":
        service = db.query(HospitalService).filter_by(hospital_id=hospital.id, service_type="Ambulance",
                                                       verification_status="Verified", availability="Available").first()
        if hospital.verification_status != "Approved" or ambulance.verification_status != "Verified" or service is None:
            raise HTTPException(409, "Hospital, ambulance and service must all be verified and available")
    ambulance.availability = payload.availability
    db.commit()
    return {"ambulance_id": ambulance.id, "availability": ambulance.availability}


@router.post("/api/hospital/ambulance-dispatch", status_code=201)
def assign_ambulance(payload: DispatchRequest, request: Request, db: Session = Depends(get_db)):
    _, hospital = _hospital(request, db)
    ambulance = db.query(Ambulance).filter_by(id=payload.ambulance_id, hospital_id=hospital.id).with_for_update().first()
    if ambulance is None:
        raise HTTPException(404, "Ambulance not found")
    if hospital.verification_status != "Approved" or ambulance.verification_status != "Verified" or ambulance.availability != "Available":
        raise HTTPException(409, "Ambulance does not meet dispatch eligibility")
    service = db.query(HospitalService).filter_by(hospital_id=hospital.id, service_type="Ambulance",
                                                  verification_status="Verified", availability="Available").first()
    if service is None:
        raise HTTPException(409, "Hospital ambulance service is not verified and available")
    complaint = db.query(Complaint).filter_by(id=payload.complaint_id).with_for_update().first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    category = db.get(ComplaintCategory, complaint.category_id)
    if category is None or category.name.strip().casefold() != "health":
        raise HTTPException(404, "Complaint not found")
    hospital_assignment = db.query(HospitalAssignment).filter_by(
        complaint_id=complaint.id, hospital_id=hospital.id, service_type="Ambulance",
    ).filter(HospitalAssignment.status.in_(["assigned", "acknowledged", "in progress"])).first()
    if hospital_assignment is None:
        raise HTTPException(409, "Complaint is not actively assigned to this hospital for Ambulance service")
    verified_crew = db.query(AmbulanceCrew).filter_by(
        ambulance_id=ambulance.id, verification_status="Verified"
    ).order_by(AmbulanceCrew.id).with_for_update().all()
    crew = next((
        candidate for candidate in verified_crew
        if not db.query(AmbulanceAssignment.id).join(
            AmbulanceCrew, AmbulanceAssignment.crew_id == AmbulanceCrew.id
        ).filter(
            AmbulanceCrew.user_id == candidate.user_id,
            AmbulanceAssignment.status.notin_(["Completed", "Cancelled"]),
        ).first()
    ), None)
    if crew is None:
        raise HTTPException(409, "No verified crew member is available for dispatch")
    conflict = db.query(AmbulanceAssignment.id).filter(
        AmbulanceAssignment.ambulance_id == ambulance.id,
        AmbulanceAssignment.status.notin_(["Completed", "Cancelled"]),
    ).first()
    complaint_conflict = db.query(AmbulanceAssignment.id).filter(
        AmbulanceAssignment.complaint_id == complaint.id,
        AmbulanceAssignment.status.notin_(["Completed", "Cancelled"]),
    ).first()
    if conflict or complaint_conflict:
        raise HTTPException(409, "Ambulance or complaint already has an active dispatch")
    assignment = AmbulanceAssignment(complaint_id=complaint.id, ambulance_id=ambulance.id,
                                    crew_id=crew.id,
                                    destination_latitude=complaint.latitude,
                                    destination_longitude=complaint.longitude)
    db.add(assignment)
    db.flush()
    db.add(AmbulanceDispatchHistory(assignment_id=assignment.id, status="Assigned",
                                    actor_user_id=request.session.get("user_id"), reason="Hospital dispatched ambulance"))
    db.add(Notification(user_id=complaint.user_id, complaint_id=complaint.id,
                        title="Ambulance assigned", message="An ambulance has been assigned to your complaint.",
                        notification_type="ambulance_dispatch"))
    ambulance.availability = "Not Available"
    db.commit()
    db.refresh(assignment)

    # Calculate an initial route only when the ambulance has recent GPS.
    gps_is_recent = (
        ambulance.current_latitude is not None
        and ambulance.current_longitude is not None
        and ambulance.gps_updated_at is not None
        and (datetime.utcnow() - ambulance.gps_updated_at).total_seconds() <= 120
    )

    if gps_is_recent:
        route = _calculate_road_route(
            ambulance.current_latitude,
            ambulance.current_longitude,
            assignment.destination_latitude,
            assignment.destination_longitude,
        )
        assignment.route_geojson = json.dumps(route) if route else None
        assignment.eta_seconds = (
            route["properties"]["duration_seconds"] if route else None
        )
        db.commit()
        db.refresh(assignment)

    return {
        "assignment_id": assignment.id,
        "status": assignment.status,
        "route_status": "available" if assignment.route_geojson else "unavailable",
        "route": _route_payload(assignment.route_geojson),
        "eta_seconds": assignment.eta_seconds,
    }


@router.post("/api/ambulance/assignments/{assignment_id}/status")
def transition_dispatch(assignment_id: int, status: str, request: Request,
                        db: Session = Depends(get_db)):
    admin_id = request.session.get("admin_id")
    officer = db.get(Admin, admin_id) if admin_id else None
    user_id = request.session.get("user_id")
    user = db.get(User, user_id) if user_id else None

    hospital = None
    actor_user_id = None

    if admin_id:
        if officer is None or (officer.role or "").casefold() != "officer":
            raise HTTPException(403, "Verified hospital officer access required")
        if officer.verification_status != "Approved":
            raise HTTPException(403, "Officer verification required")
        hospital = db.query(Hospital).filter_by(
            registered_by_officer_id=officer.id
        ).first()
        if hospital is None:
            raise HTTPException(404, "Hospital profile not found for this officer")
    elif user is None:
        raise HTTPException(401, "Authentication required")
    else:
        actor_user_id = user.id

    assignment = None
    if hospital:
        assignment = db.query(AmbulanceAssignment).join(Ambulance).filter(
            AmbulanceAssignment.id == assignment_id,
            Ambulance.hospital_id == hospital.id,
        ).with_for_update().first()
    elif user:
        # Allow verified assigned crew to manage their own vehicle's dispatch.
        assignment = db.query(AmbulanceAssignment).join(
            AmbulanceCrew, AmbulanceAssignment.crew_id == AmbulanceCrew.id
        ).filter(
            AmbulanceAssignment.id == assignment_id,
            AmbulanceCrew.user_id == user.id,
            AmbulanceCrew.verification_status == "Verified",
        ).with_for_update().first()

    if assignment is None:
        raise HTTPException(404, "Dispatch assignment not found")
    if status not in TRANSITIONS.get(assignment.status, set()):
        raise HTTPException(409, "Invalid ambulance state transition")
    assignment.status = status
    assignment.updated_at = datetime.utcnow()
    db.add(AmbulanceDispatchHistory(assignment_id=assignment.id, status=status,
                                    actor_user_id=actor_user_id))
    complaint = db.get(Complaint, assignment.complaint_id)
    if complaint:
        db.add(Notification(user_id=complaint.user_id, complaint_id=complaint.id,
                            title="Ambulance status updated",
                            message=f"Ambulance status is now {status}.",
                            notification_type="ambulance_status"))
    ambulance = db.query(Ambulance).filter_by(id=assignment.ambulance_id).with_for_update().first()
    if status in {"Completed", "Cancelled"}:
        service = db.query(HospitalService).filter_by(hospital_id=ambulance.hospital_id, service_type="Ambulance",
                                                      verification_status="Verified", availability="Available").first()
        hospital = db.get(Hospital, ambulance.hospital_id)
        ambulance.availability = "Available" if service and hospital and hospital.verification_status == "Approved" else "Not Available"
    db.commit()
    return {"assignment_id": assignment.id, "status": assignment.status}


@router.get("/api/ambulance/my-assignments")
def crew_assignments(request: Request, db: Session = Depends(get_db)):
    user = _user(request, db)
    authorized = select(AmbulanceCrew.id).filter_by(
        user_id=user.id, verification_status="Verified")
    rows = db.query(AmbulanceAssignment, Complaint).join(
        Complaint, Complaint.id == AmbulanceAssignment.complaint_id
    ).filter(AmbulanceAssignment.crew_id.in_(authorized),
             AmbulanceAssignment.status.notin_(["Completed", "Cancelled"])).order_by(
        AmbulanceAssignment.created_at.desc()).all()
    return [{"assignment_id": row.id, "status": row.status,
             "complaint_id": complaint.id, "destination": {"latitude": complaint.latitude,
             "longitude": complaint.longitude, "address": complaint.address},
             "route_status": "unavailable" if row.route_geojson is None else "available",
             "route": _route_payload(row.route_geojson),
             "eta_seconds": row.eta_seconds}
            for row, complaint in rows]


@router.post("/api/ambulance/{ambulance_id}/gps")
def update_gps(ambulance_id: int, payload: GPSUpdate, request: Request, db: Session = Depends(get_db)):
    if request.session.get("admin_id"):
        raise HTTPException(403, "Only verified ambulance crew can publish GPS")

    user = _user(request, db)
    crew = db.query(AmbulanceCrew).filter_by(ambulance_id=ambulance_id, user_id=user.id,
                                             verification_status="Verified").first()
    if crew is None:
        raise HTTPException(403, "Authorized ambulance crew required")
    now = datetime.utcnow()
    if payload.recorded_at.replace(tzinfo=None) > now + timedelta(minutes=2):
        raise HTTPException(422, "GPS timestamp is in the future")
    if payload.recorded_at.replace(tzinfo=None) < now - timedelta(minutes=10):
        raise HTTPException(422, "GPS update is too old")
    ambulance = db.query(Ambulance).filter_by(id=ambulance_id).with_for_update().first()
    active = db.query(AmbulanceAssignment).filter(
        AmbulanceAssignment.ambulance_id == ambulance_id,
        AmbulanceAssignment.crew_id == crew.id,
        AmbulanceAssignment.status.in_(ACTIVE_STATES),
    ).order_by(AmbulanceAssignment.created_at.desc()).first()
    if ambulance is None or active is None:
        raise HTTPException(409, "GPS updates require an active dispatch")
    ambulance.current_latitude = payload.latitude
    ambulance.current_longitude = payload.longitude
    ambulance.gps_accuracy_m = payload.accuracy_m
    ambulance.gps_updated_at = payload.recorded_at.replace(tzinfo=None)
    db.add(AmbulanceGPSHistory(ambulance_id=ambulance.id, assignment_id=active.id,
                               updated_by_user_id=user.id, latitude=payload.latitude,
                               longitude=payload.longitude, accuracy_m=payload.accuracy_m,
                               recorded_at=payload.recorded_at.replace(tzinfo=None)))
    # Commit accepted GPS independently of the external routing service.
    db.commit()

    route = _calculate_road_route(
        payload.latitude,
        payload.longitude,
        active.destination_latitude,
        active.destination_longitude,
    )

    # Do not keep displaying an old route if recalculation fails.
    active.route_geojson = json.dumps(route) if route else None
    active.eta_seconds = (
        route["properties"]["duration_seconds"] if route else None
    )
    db.commit()
    db.refresh(active)

    return {
        "ambulance_id": ambulance.id,
        "recorded_at": ambulance.gps_updated_at,
        "accuracy_m": ambulance.gps_accuracy_m,
        "stale": False,
        "route": _route_payload(active.route_geojson),
        "eta_seconds": active.eta_seconds,
        "route_status": "available" if active.route_geojson else "unavailable",
    }


@router.get("/api/user/healthcare/complaints/{complaint_id}/ambulance")
def track_ambulance(complaint_id: int, request: Request, db: Session = Depends(get_db)):
    user = _user(request, db)
    complaint = db.query(Complaint).filter_by(id=complaint_id, user_id=user.id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    assignment = db.query(AmbulanceAssignment).filter_by(complaint_id=complaint.id).order_by(AmbulanceAssignment.created_at.desc()).first()
    if assignment is None:
        raise HTTPException(404, "No ambulance dispatch for this complaint")
    ambulance = db.get(Ambulance, assignment.ambulance_id)
    gps = db.query(AmbulanceGPSHistory).filter_by(assignment_id=assignment.id).order_by(AmbulanceGPSHistory.recorded_at.desc()).first()
    stale = gps is None or (datetime.utcnow() - gps.recorded_at).total_seconds() > 120
    return {
        "assignment_id": assignment.id,
        "status": assignment.status,
        "location": {
            "latitude": gps.latitude,
            "longitude": gps.longitude,
            "accuracy_m": gps.accuracy_m,
            "updated_at": gps.recorded_at,
        } if gps else None,
        "destination": {
            "latitude": assignment.destination_latitude,
            "longitude": assignment.destination_longitude,
            "address": complaint.address,
        },
        "stale_location": stale,
        "route": _route_payload(assignment.route_geojson),
        "eta_seconds": assignment.eta_seconds,
        "route_status": "available" if assignment.route_geojson else "unavailable",
        "ambulance_id": ambulance.id,
    }
