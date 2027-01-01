import math
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from backend.app.db.db import get_db
from backend.app.db.model import (
    Admin, Department, WasteDriver, OfficerJurisdiction,
    Country, State, District, Taluka, Village,
)
from backend.app.security.password import hash_password, verify_password
from backend.app.security.rate_limit import limiter

router = APIRouter(tags=["Waste Management"])

BASE_DIR = Path(__file__).resolve().parents[3]
FRONTEND_WASTE_DIR = BASE_DIR / "frontend" / "waste"
DRIVER_UPLOAD_DIR = BASE_DIR / "uploads" / "waste_drivers"


def _get_waste_officer(request: Request, db: Session) -> Admin:
    officer_id = request.session.get("admin_id")
    officer = db.get(Admin, officer_id) if officer_id else None

    if (
        officer is None
        or (officer.role or "").casefold() != "officer"
        or (officer.verification_status or "").casefold() != "approved"
    ):
        raise HTTPException(403, "Approved Waste Officer access required")

    department = db.get(Department, officer.department_id) if officer.department_id else None
    if department is None or (department.name or "").strip().casefold() != "waste management":
        raise HTTPException(403, "Waste Management department access required")

    return officer


def _get_current_driver(request: Request, db: Session) -> WasteDriver:
    driver_id = request.session.get("driver_id")
    driver = db.get(WasteDriver, driver_id) if driver_id else None

    if driver is None:
        raise HTTPException(401, "Driver not authenticated")

    if driver.verification_status != "approved":
        request.session.clear()
        raise HTTPException(403, "Driver approval is required")

    return driver


@router.get("/waste/driver/register")
def waste_driver_register_page():
    page = FRONTEND_WASTE_DIR / "driver_register.html"
    if not page.is_file():
        raise HTTPException(404, "Driver registration page is not installed yet")
    return FileResponse(page)


@router.get("/waste/driver/login")
def waste_driver_login_page():
    page = FRONTEND_WASTE_DIR / "driver_login.html"
    if not page.is_file():
        raise HTTPException(404, "Driver login page is not installed yet")
    return FileResponse(page)

@router.post("/waste/driver/register")
@limiter.limit("5/minute")
async def register_waste_driver(
    request: Request,
    name: str = Form(...),
    email: str = Form(...),
    phone: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    jurisdiction_level: str = Form(""),
    jurisdiction_id: str = Form(""),
    license_number: str = Form(""),
    license_document: UploadFile | None = File(None),
    db: Session = Depends(get_db),
):
    name = name.strip()
    email = email.strip().lower()
    phone = phone.strip()
    license_number = license_number.strip() or None

    if len(name) < 2 or len(name) > 150:
        raise HTTPException(400, "Name must contain 2 to 150 characters")
    if "@" not in email or len(email) > 255:
        raise HTTPException(400, "Enter a valid email address")
    if len(phone) < 10 or len(phone) > 30:
        raise HTTPException(400, "Enter a valid phone number")
    if len(password) < 8 or len(password) > 128:
        raise HTTPException(400, "Password must contain 8 to 128 characters")
    if password != confirm_password:
        raise HTTPException(400, "Passwords do not match")

    driver = WasteDriver(
        name=name,
        email=email,
        phone=phone,
        password=hash_password(password),
        license_number=license_number,
        verification_status="pending",
    )
    _assign_driver_jurisdiction(
        driver,
        {
            "jurisdiction_level": jurisdiction_level,
            "jurisdiction_id": jurisdiction_id,
        },
        db,
    )

    existing_admin = db.query(Admin).filter(func.lower(Admin.email) == email).first()
    existing_driver = db.query(WasteDriver).filter(func.lower(WasteDriver.email) == email).first()
    if existing_admin or existing_driver:
        raise HTTPException(409, "An account with this email already exists")

    document_path = None
    if license_document and license_document.filename:
        suffix = Path(license_document.filename).suffix.lower()
        if suffix not in {".pdf", ".jpg", ".jpeg", ".png"}:
            raise HTTPException(400, "Licence document must be PDF, JPG, or PNG")

        content = await license_document.read()
        if len(content) > 5 * 1024 * 1024:
            raise HTTPException(400, "Licence document must be 5 MB or smaller")

        DRIVER_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        stored_name = f"{uuid4().hex}{suffix}"
        destination = DRIVER_UPLOAD_DIR / stored_name
        destination.write_bytes(content)
        document_path = str(destination)

    driver.license_document_path = document_path

    try:
        db.add(driver)
        db.commit()
        db.refresh(driver)
    except Exception:
        db.rollback()
        if document_path:
            Path(document_path).unlink(missing_ok=True)
        raise

    return {
        "message": "Driver registration submitted. A Waste Officer must approve your application.",
        "driver_id": driver.id,
        "verification_status": driver.verification_status,
    }


@router.post("/waste/driver/login")
@limiter.limit("5/minute")
def login_waste_driver(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    driver = db.query(WasteDriver).filter(
        func.lower(WasteDriver.email) == email.strip().lower()
    ).first()

    if driver is None or not verify_password(password, driver.password):
        raise HTTPException(401, "Invalid email or password")

    if driver.verification_status != "approved":
        raise HTTPException(
            403,
            f"Driver account is {driver.verification_status}. Contact your Waste Officer.",
        )

    request.session.clear()
    request.session["driver_id"] = driver.id
    return RedirectResponse("/waste/driver/dashboard", status_code=303)


@router.post("/waste/driver/logout")
def logout_waste_driver(request: Request):
    request.session.clear()
    return RedirectResponse("/waste/driver/login", status_code=303)


@router.get("/waste/driver/dashboard")
def waste_driver_dashboard(request: Request, db: Session = Depends(get_db)):
    _get_current_driver(request, db)
    page = FRONTEND_WASTE_DIR / "driver_dashboard.html"
    if not page.is_file():
        raise HTTPException(404, "Driver dashboard page is not installed yet")
    return FileResponse(page)


@router.get("/api/waste/driver/profile")
def waste_driver_profile(request: Request, db: Session = Depends(get_db)):
    driver = _get_current_driver(request, db)

    geography = (
        ("country", Country, driver.country_id),
        ("state", State, driver.state_id),
        ("district", District, driver.district_id),
        ("taluka", Taluka, driver.taluka_id),
        ("village", Village, driver.village_id),
    )

    jurisdiction_path = []
    for level, model, geography_id in geography:
        if geography_id is not None:
            record = db.get(model, geography_id)
            if record is not None:
                jurisdiction_path.append(record.name)

    assigned_jurisdiction = None
    if driver.jurisdiction_level:
        assigned_jurisdiction = {
            "level": driver.jurisdiction_level,
            "name": jurisdiction_path[-1] if jurisdiction_path else None,
            "path": jurisdiction_path,
        }

    return {
        "id": driver.id,
        "name": driver.name,
        "email": driver.email,
        "phone": driver.phone,
        "verification_status": driver.verification_status,
        "assigned_jurisdiction": assigned_jurisdiction,
    }



@router.post("/api/waste/driver/location")
def update_waste_driver_location(
    request: Request,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
):
    driver = _get_current_driver(request, db)

    if payload.get("action") == "stop":
        driver.current_latitude = None
        driver.current_longitude = None
        driver.gps_accuracy_m = None
        driver.gps_updated_at = None
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
        return {"success": True, "message": "Driver location sharing stopped"}

    latitude = payload.get("latitude")
    longitude = payload.get("longitude")
    accuracy = payload.get("accuracy")

    values = {
        "latitude": latitude,
        "longitude": longitude,
        "accuracy": accuracy,
    }

    for field, value in values.items():
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            raise HTTPException(400, f"Invalid GPS {field}")

    latitude = float(latitude)
    longitude = float(longitude)
    accuracy = float(accuracy)

    if not -90 <= latitude <= 90:
        raise HTTPException(400, "Latitude must be between -90 and 90")

    if not -180 <= longitude <= 180:
        raise HTTPException(400, "Longitude must be between -180 and 180")

    if not 0 < accuracy <= 10000:
        raise HTTPException(400, "GPS accuracy must be greater than 0 and at most 10000 metres")

    driver.current_latitude = latitude
    driver.current_longitude = longitude
    driver.gps_accuracy_m = accuracy
    driver.gps_updated_at = datetime.utcnow()

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "message": "Driver location updated",
        "gps_updated_at": driver.gps_updated_at.isoformat(),
    }

@router.get("/waste/officer/dashboard")
def waste_officer_dashboard(request: Request, db: Session = Depends(get_db)):
    _get_waste_officer(request, db)
    page = FRONTEND_WASTE_DIR / "officer_dashboard.html"
    if not page.is_file():
        raise HTTPException(404, "Waste Officer dashboard page is not installed yet")
    return FileResponse(page)


@router.get("/api/waste/officer/drivers")
def waste_driver_review_queue(request: Request, db: Session = Depends(get_db)):
    _get_waste_officer(request, db)

    drivers = (
        db.query(WasteDriver)
        .filter(WasteDriver.verification_status.in_(["pending", "rejected"]))
        .order_by(WasteDriver.created_at.asc())
        .all()
    )

    return {
        "drivers": [
            {
                "id": driver.id,
                "name": driver.name,
                "email": driver.email,
                "phone": driver.phone,
                "license_number": driver.license_number,
                "has_license_document": bool(driver.license_document_path),
                "verification_status": driver.verification_status,
                "review_remarks": driver.review_remarks,
                "jurisdiction_level": driver.jurisdiction_level,
                "jurisdiction_name": _driver_jurisdiction_name(driver, db),
                "jurisdiction_path": _driver_jurisdiction_path(driver, db),
                "jurisdiction_full_path": ", ".join(_driver_jurisdiction_path(driver, db)),
                "country_id": driver.country_id,
                "state_id": driver.state_id,
                "district_id": driver.district_id,
                "taluka_id": driver.taluka_id,
                "village_id": driver.village_id,
                "created_at": driver.created_at.isoformat() if driver.created_at else None,
            }
            for driver in drivers
        ]
    }


@router.get("/api/waste/officer/monitoring")
def waste_driver_monitoring(
    request: Request,
    db: Session = Depends(get_db),
):
    officer = _get_waste_officer(request, db)

    grants = (
        db.query(OfficerJurisdiction)
        .filter(
            OfficerJurisdiction.officer_id == officer.id,
            OfficerJurisdiction.approval_status == "approved",
        )
        .all()
    )

    if not grants:
        return {
            "drivers": [],
            "message": "No approved monitoring jurisdiction is assigned.",
        }

    allowed_levels = ("country", "state", "district", "taluka", "village")
    grant_conditions = []

    for grant in grants:
        level = (grant.jurisdiction_level or "").casefold()

        if level not in allowed_levels:
            continue

        geography_id = getattr(grant, f"{level}_id", None)

        if geography_id is not None:
            grant_conditions.append(
                getattr(WasteDriver, f"{level}_id") == geography_id
            )

    if not grant_conditions:
        return {
            "drivers": [],
            "message": "No valid approved monitoring jurisdiction is assigned.",
        }

    drivers = (
        db.query(WasteDriver)
        .filter(
            WasteDriver.verification_status == "approved",
            WasteDriver.jurisdiction_level.isnot(None),
            or_(*grant_conditions),
        )
        .order_by(WasteDriver.name.asc())
        .all()
    )

    now = datetime.utcnow()
    geography_models = (
        ("country", Country),
        ("state", State),
        ("district", District),
        ("taluka", Taluka),
        ("village", Village),
    )

    results = []

    for driver in drivers:
        jurisdiction_path = []

        for level, model in geography_models:
            geography_id = getattr(driver, f"{level}_id", None)

            if geography_id is not None:
                geography = db.get(model, geography_id)

                if geography is not None:
                    jurisdiction_path.append(geography.name)

        updated_at = driver.gps_updated_at
        age_seconds = None

        if updated_at is not None:
            if updated_at.tzinfo is not None:
                updated_at = updated_at.replace(tzinfo=None)

            age_seconds = max(0, (now - updated_at).total_seconds())

        if (
            age_seconds is not None
            and age_seconds <= 120
        ):
            status = "active"
        elif age_seconds is not None and age_seconds <= 900:
            status = "stale"
        else:
            status = "offline"

        location = None

        if (
            status == "active"
            and driver.gps_accuracy_m is not None
            and math.isfinite(float(driver.gps_accuracy_m))
            and 0 < driver.gps_accuracy_m <= 50
            and -90 <= driver.current_latitude <= 90
            and -180 <= driver.current_longitude <= 180
        ):
            location = {
                "latitude": driver.current_latitude,
                "longitude": driver.current_longitude,
                "accuracy_m": driver.gps_accuracy_m,
            }

        results.append({
            "id": driver.id,
            "name": driver.name,
            "phone": driver.phone,
            "status": status,
            "jurisdiction_level": driver.jurisdiction_level,
            "jurisdiction_path": jurisdiction_path,
            "location": location,
            "gps_updated_at": (
                driver.gps_updated_at.isoformat()
                if driver.gps_updated_at else None
            ),
            "last_update_age_seconds": (
                int(age_seconds) if age_seconds is not None else None
            ),
        })

    return {
        "drivers": results,
        "message": None,
    }
@router.get("/api/waste/officer/drivers/{driver_id}/license-document")
def get_waste_driver_license_document(
    driver_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    _get_waste_officer(request, db)

    driver = db.get(WasteDriver, driver_id)
    if driver is None or not driver.license_document_path:
        raise HTTPException(404, "Licence document not found")

    upload_root = DRIVER_UPLOAD_DIR.resolve()
    stored_path = Path(driver.license_document_path).resolve()

    if not stored_path.is_relative_to(upload_root) or not stored_path.is_file():
        raise HTTPException(404, "Licence document not found")

    import mimetypes
    media_type = mimetypes.guess_type(stored_path.name)[0] or "application/octet-stream"

    return FileResponse(
        stored_path,
        media_type=media_type,
        filename=stored_path.name,
    )

def _assign_driver_jurisdiction(
    driver: WasteDriver,
    payload: dict,
    db: Session,
) -> None:
    level = str(payload.get("jurisdiction_level", "")).strip().lower()
    raw_id = payload.get("jurisdiction_id")

    if level not in {"country", "state", "district", "taluka", "village"}:
        raise HTTPException(400, "Select a valid jurisdiction level")

    if isinstance(raw_id, bool) or not (
        isinstance(raw_id, int)
        or (isinstance(raw_id, str) and raw_id.strip().isdigit())
    ):
        raise HTTPException(400, "Select a valid jurisdiction")

    try:
        selected_id = int(raw_id)
    except (TypeError, ValueError):
        raise HTTPException(400, "Select a valid jurisdiction")

    if selected_id <= 0:
        raise HTTPException(400, "Select a valid jurisdiction")

    country_id = state_id = district_id = taluka_id = village_id = None

    if level == "country":
        selected = db.get(Country, selected_id)
        if selected is None:
            raise HTTPException(400, "Selected country does not exist")
        country_id = selected.id

    elif level == "state":
        selected = db.get(State, selected_id)
        if selected is None or db.get(Country, selected.country_id) is None:
            raise HTTPException(400, "Selected state or its country does not exist")
        country_id = selected.country_id
        state_id = selected.id

    elif level == "district":
        selected = db.get(District, selected_id)
        if selected is None:
            raise HTTPException(400, "Selected district does not exist")
        parent_state = db.get(State, selected.state_id)
        if parent_state is None or db.get(Country, parent_state.country_id) is None:
            raise HTTPException(400, "Selected district has an invalid geography hierarchy")
        country_id = parent_state.country_id
        state_id = parent_state.id
        district_id = selected.id

    elif level == "taluka":
        selected = db.get(Taluka, selected_id)
        if selected is None:
            raise HTTPException(400, "Selected taluka does not exist")
        parent_district = db.get(District, selected.district_id)
        parent_state = db.get(State, parent_district.state_id) if parent_district else None
        if parent_state is None or db.get(Country, parent_state.country_id) is None:
            raise HTTPException(400, "Selected taluka has an invalid geography hierarchy")
        country_id = parent_state.country_id
        state_id = parent_state.id
        district_id = parent_district.id
        taluka_id = selected.id

    else:
        selected = db.get(Village, selected_id)
        if selected is None:
            raise HTTPException(400, "Selected village does not exist")
        parent_taluka = db.get(Taluka, selected.taluka_id)
        parent_district = db.get(District, parent_taluka.district_id) if parent_taluka else None
        parent_state = db.get(State, parent_district.state_id) if parent_district else None
        if parent_state is None or db.get(Country, parent_state.country_id) is None:
            raise HTTPException(400, "Selected village has an invalid geography hierarchy")
        country_id = parent_state.country_id
        state_id = parent_state.id
        district_id = parent_district.id
        taluka_id = parent_taluka.id
        village_id = selected.id

    driver.jurisdiction_level = level
    driver.country_id = country_id
    driver.state_id = state_id
    driver.district_id = district_id
    driver.taluka_id = taluka_id
    driver.village_id = village_id


def _driver_jurisdiction_path(driver: WasteDriver, db: Session) -> list[str]:
    try:
        _validate_existing_driver_jurisdiction(driver, db)
    except HTTPException:
        return []
    path = []
    for level, model in (
        ("country", Country),
        ("state", State),
        ("district", District),
        ("taluka", Taluka),
        ("village", Village),
    ):
        geography_id = getattr(driver, f"{level}_id", None)
        if geography_id is not None:
            record = db.get(model, geography_id)
            if record is None:
                return []
            path.append(record.name)
    return path


def _driver_jurisdiction_name(driver: WasteDriver, db: Session) -> str | None:
    level = (driver.jurisdiction_level or "").casefold()
    if level not in {"country", "state", "district", "taluka", "village"}:
        return None
    model = {
        "country": Country,
        "state": State,
        "district": District,
        "taluka": Taluka,
        "village": Village,
    }[level]
    record = db.get(model, getattr(driver, f"{level}_id", None))
    return record.name if record else None


def _validate_existing_driver_jurisdiction(driver: WasteDriver, db: Session) -> None:
    level = (driver.jurisdiction_level or "").casefold()
    if level not in {"country", "state", "district", "taluka", "village"}:
        raise HTTPException(400, "Driver has no valid operating jurisdiction")
    selected_id = getattr(driver, f"{level}_id", None)
    expected = WasteDriver()
    _assign_driver_jurisdiction(
        expected,
        {"jurisdiction_level": level, "jurisdiction_id": selected_id},
        db,
    )
    fields = ("country_id", "state_id", "district_id", "taluka_id", "village_id")
    if any(getattr(driver, field) != getattr(expected, field) for field in fields):
        raise HTTPException(400, "Driver operating jurisdiction is incomplete or invalid")


@router.post("/api/waste/officer/drivers/{driver_id}/decision")
def decide_waste_driver(
    driver_id: int,
    request: Request,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
):
    officer = _get_waste_officer(request, db)

    action = str(payload.get("action", "")).strip().lower()
    remarks = str(payload.get("remarks", "")).strip() or None

    if action not in {"approve", "reject"}:
        raise HTTPException(400, "Action must be approve or reject")

    if remarks and len(remarks) > 2000:
        raise HTTPException(400, "Remarks must not exceed 2000 characters")

    driver = db.get(WasteDriver, driver_id)
    if driver is None:
        raise HTTPException(404, "Driver application not found")

    if driver.verification_status not in {"pending", "rejected"}:
        raise HTTPException(409, "This driver application has already been approved")

    if action == "approve":
        _validate_existing_driver_jurisdiction(driver, db)

    driver.verification_status = "approved" if action == "approve" else "rejected"
    driver.reviewed_by_admin_id = officer.id
    driver.review_remarks = remarks
    driver.reviewed_at = datetime.utcnow()

    db.commit()
    db.refresh(driver)

    return {
        "message": f"Driver application {driver.verification_status}",
        "driver_id": driver.id,
        "verification_status": driver.verification_status,
        "jurisdiction_level": driver.jurisdiction_level,
    }






