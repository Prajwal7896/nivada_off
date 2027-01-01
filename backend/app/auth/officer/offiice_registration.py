import re
import os
import secrets
import json
from pathlib import Path
from fastapi import APIRouter, Form, Depends, Request, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse, FileResponse
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from backend.app.security.rate_limit import limiter
from backend.app.security.password import hash_password
from backend.app.db.db import get_db
from backend.app.db.model import (
    Admin,
    Department,
    Country,
    State,
    District,
    Taluka,
    Village,
    OfficerDocument,
    VerificationReview,
    Hospital,
    HospitalService,
    HospitalDocument,
    OfficerHealthcareCapability,
    OfficerJurisdiction,
    OfficerJurisdictionHistory,
)
from backend.app.auth.officer.professions import options_for

router = APIRouter()


HEALTHCARE_SERVICES = {
    "Ambulance",
    "Surgery",
    "Appointment",
    "Medicine",
}

HEALTHCARE_PROFESSIONS = {
    "Cardiologist & Cardiothoracic Surgeon",
    "Dentist",
    "Dermatologist",
    "Diabetologist",
    "ENT Specialist",
    "Endocrinologist",
    "Gastroenterologist",
    "Gynecologist & Obstetrician",
    "Hematologist",
    "Infectious Disease Specialist",
    "Nephrologist",
    "Neurologist & Neurosurgeon",
    "Oncologist",
    "Ophthalmologist",
    "Orthopedic Surgeon",
    "Pediatrician",
    "Plastic Surgeon",
    "Psychiatrist",
    "Pulmonologist",
    "Radiologist",
    "Rheumatologist",
}


@router.get("/api/officer/professions")
def officer_professions(department_id: int, db: Session = Depends(get_db)):
    department = db.get(Department, department_id)
    if department is None:
        return JSONResponse(status_code=404, content={"detail": "Department not found"})
    return {"department_id": department.id, "professions": options_for(department.name)}


@router.post("/api/admin/officers/{officer_id}/verification")
def review_officer(officer_id: int, request: Request, status: str = Form(...), remarks: str = Form(""),
                   db: Session = Depends(get_db)):
    reviewer_id = request.session.get("admin_id")
    reviewer = db.get(Admin, reviewer_id) if reviewer_id else None
    if reviewer is None or (reviewer.role or "").casefold() not in {"admin", "platform_admin"}:
        return JSONResponse(status_code=403, content={"detail": "Platform administrator access required"})
    if status not in {"Under Review", "Approved", "Rejected", "Resubmission Required"}:
        return JSONResponse(status_code=422, content={"detail": "Unsupported verification status"})
    if status in {"Rejected", "Resubmission Required"} and not remarks.strip():
        return JSONResponse(status_code=422, content={"detail": "Remarks are required for rejection or resubmission"})
    officer = db.query(Admin).filter_by(id=officer_id, role="officer").with_for_update().first()
    if officer is None:
        return JSONResponse(status_code=404, content={"detail": "Officer not found"})
    officer.verification_status = status
    db.add(VerificationReview(entity_type="officer", entity_id=officer.id, status=status,
                              reviewer_admin_id=reviewer.id, remarks=remarks[:2000] or None))
    db.commit()
    return {"officer_id": officer.id, "verification_status": status,
            "reviewer_id": reviewer.id, "remarks": remarks[:2000]}


@router.get("/api/admin/officers/{officer_id}/documents")
def officer_documents(officer_id: int, request: Request, db: Session = Depends(get_db)):
    reviewer_id = request.session.get("admin_id")
    reviewer = db.get(Admin, reviewer_id) if reviewer_id else None
    if reviewer is None or (reviewer.role or "").casefold() not in {"admin", "platform_admin"}:
        raise HTTPException(status_code=403, detail="Platform administrator access required")
    return [{"id": doc.id, "document_type": doc.document_type,
             "original_filename": doc.original_filename, "content_type": doc.content_type,
             "uploaded_at": doc.uploaded_at}
            for doc in db.query(OfficerDocument).filter_by(officer_id=officer_id).order_by(OfficerDocument.uploaded_at).all()]


@router.get("/api/admin/officers/{officer_id}/documents/{document_id}")
def download_officer_document(officer_id: int, document_id: int, request: Request, db: Session = Depends(get_db)):
    reviewer_id = request.session.get("admin_id")
    reviewer = db.get(Admin, reviewer_id) if reviewer_id else None
    if reviewer is None or (reviewer.role or "").casefold() not in {"admin", "platform_admin"}:
        raise HTTPException(status_code=403, detail="Platform administrator access required")
    doc = db.query(OfficerDocument).filter_by(id=document_id, officer_id=officer_id).first()
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    safe_root = (Path(__file__).resolve().parents[2] / "uploads" / "officers").resolve()
    safe_path = Path(doc.file_path).resolve()
    if safe_root not in safe_path.parents or not safe_path.is_file():
        raise HTTPException(status_code=404, detail="Document not found")
    return FileResponse(safe_path, media_type=doc.content_type, filename=doc.original_filename)


@router.post("/officer/register")
@limiter.limit("5/minute")
async def officer_register(
    request: Request,
    name: str = Form(...),
    email: str = Form(...),
    phone: str = Form(...),
    employee_code: str = Form(...),
    designation: str = Form(...),
    department_id: str = Form(...),
    country_id: str = Form(""),
    state_id: str = Form(""),
    district_id: str = Form(""),
    taluka_id: str = Form(""),
    village_id: str = Form(""),
    password: str = Form(...),
    confirm_password: str = Form(...),
    profession: str = Form(""),
    healthcare_capabilities: str = Form("[]"),
    jurisdiction_requests: str = Form("[]"),
    documents: list[UploadFile] = File(default=[]),
    document_types: list[str] = Form(default=[]),
    hospital_name: str = Form(""),
    hospital_address: str = Form(""),
    hospital_phone: str = Form(""),
    hospital_latitude: str = Form(""),
    hospital_longitude: str = Form(""),
    hospital_services: list[str] = Form(default=[]),
    hospital_service_professions: str = Form(""),
    hospital_registration_document: UploadFile | None = File(default=None),
    hospital_service_evidence: list[UploadFile] = File(default=[]),
    hospital_service_evidence_types: list[str] = Form(default=[]),
    db: Session = Depends(get_db)
):
    name = name.strip()
    email = email.strip().lower()
    phone = phone.strip()
    employee_code = employee_code.strip()
    designation = designation.strip()

    invalid = (
        not 2 <= len(name) <= 80
        or any(ord(ch) < 32 for ch in name)
        or len(email) > 254
        or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
        or not re.fullmatch(r"\d{10}", phone)
        or not 2 <= len(employee_code) <= 40
        or any(ord(ch) < 32 for ch in employee_code)
        or not 2 <= len(designation) <= 80
        or any(ord(ch) < 32 for ch in designation)
        or not 8 <= len(password) <= 128
    )

    if invalid:
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "error": "validation",
                "message": "Please check your name, email, phone, employee code, designation, and password."
            }
        )

    if password != confirm_password:
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "error": "password",
                "message": "Passwords do not match."
            }
        )

    if db.query(Admin).filter(Admin.email == email).first():
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "error": "email",
                "message": "Email already registered."
            }
        )

    if db.query(Admin).filter(Admin.employee_code == employee_code).first():
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "error": "employee_code",
                "message": "Employee code already registered."
            }
        )

    try:
        department_id = int(department_id)
        raw_legacy_geo = [
            country_id, state_id, district_id, taluka_id, village_id
        ]
        supplied_legacy_geo = [
            str(value).strip() for value in raw_legacy_geo
        ]
        if any(supplied_legacy_geo) and not all(supplied_legacy_geo):
            raise ValueError("Legacy geography must be complete or empty.")
        if all(supplied_legacy_geo):
            parsed_legacy_geo = [int(value) for value in supplied_legacy_geo]
            if any(value <= 0 for value in parsed_legacy_geo):
                raise ValueError("Legacy geography IDs must be positive.")
            country_id, state_id, district_id, taluka_id, village_id = parsed_legacy_geo
        else:
            country_id = state_id = district_id = taluka_id = village_id = None
    except (TypeError, ValueError):
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "error": "invalid_id",
                "message": "Invalid department ID or incomplete legacy geography. Leave all five legacy fields empty or provide a complete valid hierarchy."
            }
        )

    if not db.query(Department).filter(Department.id == department_id).first():
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "error": "department",
                "message": "Selected department does not exist."
            }
        )

    department = db.get(Department, department_id)
    profession_options = options_for(department.name)
    profession = profession.strip()
    if profession_options and profession not in profession_options:
        return JSONResponse(status_code=400, content={
            "success": False, "error": "profession",
            "message": "Select a valid profession for the chosen department."
        })


    is_public_health = (department.name or "").strip().casefold() == "public health"
    is_health_department = (department.name or "").strip().casefold() in {"health", "public health"}
    validated_healthcare_capabilities = []

    if is_health_department:
        try:
            submitted_capabilities = json.loads(healthcare_capabilities or "[]")
        except (TypeError, json.JSONDecodeError):
            return JSONResponse(status_code=400, content={
                "success": False,
                "error": "healthcare_capabilities",
                "message": "Invalid healthcare capability selection."
            })

        if not isinstance(submitted_capabilities, list) or not submitted_capabilities:
            return JSONResponse(status_code=400, content={
                "success": False,
                "error": "healthcare_capabilities",
                "message": "Add at least one profession and service combination."
            })

        seen_capabilities = set()
        for item in submitted_capabilities:
            if not isinstance(item, dict):
                return JSONResponse(status_code=400, content={
                    "success": False,
                    "error": "healthcare_capabilities",
                    "message": "Each capability must contain a profession and service."
                })

            selected_profession = item.get("profession")
            selected_service = item.get("service")

            if (
                not isinstance(selected_profession, str)
                or not isinstance(selected_service, str)
                or selected_profession not in HEALTHCARE_PROFESSIONS
                or selected_service not in HEALTHCARE_SERVICES
            ):
                return JSONResponse(status_code=400, content={
                    "success": False,
                    "error": "healthcare_capabilities",
                    "message": "Select a valid healthcare profession and service."
                })

            pair = (selected_profession, selected_service)
            if pair in seen_capabilities:
                return JSONResponse(status_code=400, content={
                    "success": False,
                    "error": "healthcare_capabilities",
                    "message": "Duplicate profession and service combinations are not allowed."
                })

            seen_capabilities.add(pair)
            validated_healthcare_capabilities.append(pair)

    elif (healthcare_capabilities or "").strip() not in {"", "[]"}:
        return JSONResponse(status_code=400, content={
            "success": False,
            "error": "healthcare_capabilities",
            "message": "Healthcare capabilities are only accepted for Health or Public Health officers."
        })

    validated_hospital_documents = []
    hospital_professions_by_service = {}
    selected_hospital_services = []

    if is_public_health:
        hospital_name = hospital_name.strip()
        hospital_address = hospital_address.strip()
        hospital_phone = hospital_phone.strip()

        if not 2 <= len(hospital_name) <= 200:
            return JSONResponse(status_code=400, content={
                "success": False, "error": "hospital_name",
                "message": "Enter a valid hospital name."
            })

        if not 5 <= len(hospital_address) <= 2000:
            return JSONResponse(status_code=400, content={
                "success": False, "error": "hospital_address",
                "message": "Enter a valid hospital address."
            })

        if not re.fullmatch(r"[+]?[0-9][0-9 ()-]{7,19}", hospital_phone):
            return JSONResponse(status_code=400, content={
                "success": False, "error": "hospital_phone",
                "message": "Enter a valid hospital contact number."
            })

        try:
            latitude = float(hospital_latitude)
            longitude = float(hospital_longitude)
        except (TypeError, ValueError):
            return JSONResponse(status_code=400, content={
                "success": False, "error": "hospital_location",
                "message": "Enter valid hospital latitude and longitude."
            })

        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            return JSONResponse(status_code=400, content={
                "success": False, "error": "hospital_location",
                "message": "Hospital coordinates are outside the valid range."
            })

        selected_hospital_services = [item.strip() for item in hospital_services]
        if (
            not selected_hospital_services
            or len(selected_hospital_services) > len(HEALTHCARE_SERVICES)
            or len(set(selected_hospital_services)) != len(selected_hospital_services)
            or not set(selected_hospital_services).issubset(HEALTHCARE_SERVICES)
        ):
            return JSONResponse(status_code=400, content={
                "success": False, "error": "hospital_services",
                "message": "Select one or more valid hospital services."
            })

        try:
            hospital_professions_by_service = json.loads(hospital_service_professions)
        except (TypeError, json.JSONDecodeError):
            return JSONResponse(status_code=400, content={
                "success": False, "error": "hospital_professions",
                "message": "Invalid service specialty selection."
            })

        if (
            not isinstance(hospital_professions_by_service, dict)
            or set(hospital_professions_by_service) != set(selected_hospital_services)
        ):
            return JSONResponse(status_code=400, content={
                "success": False, "error": "hospital_professions",
                "message": "Select specialties for every chosen service."
            })

        for service_type in selected_hospital_services:
            specialties = hospital_professions_by_service[service_type]
            if (
                not isinstance(specialties, list)
                or not specialties
                or len(set(specialties)) != len(specialties)
                or not set(specialties).issubset(HEALTHCARE_PROFESSIONS)
            ):
                return JSONResponse(status_code=400, content={
                    "success": False, "error": "hospital_professions",
                    "message": f"Select valid specialties for {service_type}."
                })

        if hospital_registration_document is None:
            return JSONResponse(status_code=400, content={
                "success": False, "error": "hospital_document",
                "message": "Hospital registration evidence is required."
            })

        if (
            len(hospital_service_evidence) != len(selected_hospital_services)
            or len(hospital_service_evidence_types) != len(selected_hospital_services)
            or set(hospital_service_evidence_types) != set(selected_hospital_services)
            or len(set(hospital_service_evidence_types)) != len(hospital_service_evidence_types)
        ):
            return JSONResponse(status_code=400, content={
                "success": False, "error": "service_documents",
                "message": "Upload one evidence document for each selected service."
            })

        uploads_to_validate = [(None, hospital_registration_document)]
        uploads_to_validate.extend(zip(hospital_service_evidence_types, hospital_service_evidence))

        for service_type, upload in uploads_to_validate:
            contents = await upload.read(10 * 1024 * 1024 + 1)
            if not contents or len(contents) > 10 * 1024 * 1024:
                return JSONResponse(status_code=400, content={
                    "success": False, "error": "hospital_documents",
                    "message": "Each hospital document must be between 1 byte and 10 MB."
                })

            mime = upload.content_type or ""
            signatures = {
                "application/pdf": contents.startswith(b"%PDF-"),
                "image/jpeg": contents.startswith(b"\xff\xd8\xff"),
                "image/png": contents.startswith(b"\x89PNG\r\n\x1a\n"),
            }
            if not signatures.get(mime, False):
                return JSONResponse(status_code=400, content={
                    "success": False, "error": "hospital_documents",
                    "message": "Only valid PDF, JPEG, or PNG hospital documents are accepted."
                })

            validated_hospital_documents.append((
                service_type,
                Path(upload.filename or "document").name[:255],
                mime,
                contents
            ))

    elif (
        hospital_name.strip()
        or hospital_address.strip()
        or hospital_phone.strip()
        or hospital_latitude.strip()
        or hospital_longitude.strip()
        or hospital_services
        or hospital_service_professions.strip()
        or hospital_registration_document is not None
        or hospital_service_evidence
        or hospital_service_evidence_types
    ):
        return JSONResponse(status_code=400, content={
            "success": False, "error": "hospital_department",
            "message": "Hospital registration fields are only accepted for Public Health officers."
        })

    if len(documents) > 4 or len(document_types) != len(documents):
        return JSONResponse(status_code=400, content={"success": False, "error": "documents", "message": "Invalid supporting document selection."})
    allowed_document_types = {"identity", "affiliation", "qualification", "license"}
    if any(kind not in allowed_document_types for kind in document_types):
        return JSONResponse(status_code=400, content={"success": False, "error": "documents", "message": "Unsupported document type."})
    validated_documents = []
    for upload, kind in zip(documents, document_types):
        contents = await upload.read(10 * 1024 * 1024 + 1)
        if not contents or len(contents) > 10 * 1024 * 1024:
            return JSONResponse(status_code=400, content={"success": False, "error": "documents", "message": "Each document must be between 1 byte and 10 MB."})
        mime = upload.content_type or ""
        signatures = {
            "application/pdf": contents.startswith(b"%PDF-"),
            "image/jpeg": contents.startswith(b"\xff\xd8\xff"),
            "image/png": contents.startswith(b"\x89PNG\r\n\x1a\n"),
        }
        if not signatures.get(mime, False):
            return JSONResponse(status_code=400, content={"success": False, "error": "documents", "message": "Only valid PDF, JPEG, or PNG documents are accepted."})
        validated_documents.append((kind, Path(upload.filename or "document").name[:255], mime, contents))

    # Legacy geography is optional reference data, never an assignment grant.
    # If supplied, require the complete hierarchy and validate every parent.
    if country_id is not None:
        if not db.query(Country).filter(Country.id == country_id).first():
            return JSONResponse(status_code=400, content={
                "success": False, "error": "country",
                "message": "Selected country does not exist."
            })

        if not db.query(State).filter(State.id == state_id, State.country_id == country_id).first():
            return JSONResponse(status_code=400, content={
                "success": False, "error": "state",
                "message": "Selected state does not belong to the selected country."
            })

        if not db.query(District).filter(District.id == district_id, District.state_id == state_id).first():
            return JSONResponse(status_code=400, content={
                "success": False, "error": "district",
                "message": "Selected district does not belong to the selected state."
            })

        if not db.query(Taluka).filter(Taluka.id == taluka_id, Taluka.district_id == district_id).first():
            return JSONResponse(status_code=400, content={
                "success": False, "error": "taluka",
                "message": "Selected taluka does not belong to the selected district."
            })

        if not db.query(Village).filter(Village.id == village_id, Village.taluka_id == taluka_id).first():
            return JSONResponse(status_code=400, content={
                "success": False, "error": "village",
                "message": "Selected village does not belong to the selected taluka."
            })

    try:
        requested_scopes = json.loads(jurisdiction_requests)
    except (TypeError, ValueError):
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "error": "jurisdiction",
                "message": "Invalid jurisdiction selection data."
            }
        )

    if not isinstance(requested_scopes, list) or len(requested_scopes) > 100:
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "error": "jurisdiction",
                "message": "Select no more than 100 jurisdiction scopes."
            }
        )

    jurisdiction_models = {
        "country": (Country, "country_id"),
        "state": (State, "state_id"),
        "district": (District, "district_id"),
        "taluka": (Taluka, "taluka_id"),
        "village": (Village, "village_id"),
    }

    validated_jurisdictions = []
    seen_scopes = set()

    for scope in requested_scopes:
        if not isinstance(scope, dict) or set(scope.keys()) != {"level", "id"}:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "jurisdiction",
                    "message": "Each jurisdiction must contain only level and id."
                }
            )

        level = scope.get("level")
        raw_location_id = scope.get("id")

        if not isinstance(level, str) or level not in jurisdiction_models:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "jurisdiction",
                    "message": "Unsupported jurisdiction level."
                }
            )

        if isinstance(raw_location_id, bool):
            location_id = 0
        else:
            try:
                location_id = int(raw_location_id)
            except (TypeError, ValueError):
                location_id = 0

        if location_id <= 0:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "jurisdiction",
                    "message": "Invalid jurisdiction location ID."
                }
            )

        scope_key = (level, location_id)
        if scope_key in seen_scopes:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "jurisdiction",
                    "message": "Duplicate jurisdiction scopes are not allowed."
                }
            )

        model, location_field = jurisdiction_models[level]
        if db.get(model, location_id) is None:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "jurisdiction",
                    "message": f"Selected {level} does not exist."
                }
            )

        seen_scopes.add(scope_key)
        validated_jurisdictions.append(
            (level, location_field, location_id)
        )

    admin = Admin(
        username=name,
        email=email,
        password=hash_password(password),
        phone=phone,
        employee_code=employee_code,
        designation=designation,
        profession=profession or None,
        department_id=department_id,
        country_id=country_id,
        state_id=state_id,
        district_id=district_id,
        taluka_id=taluka_id,
        village_id=village_id,
        role="officer"
    )

    stored_paths = []
    try:
        db.add(admin)
        db.flush()

        for level, location_field, location_id in validated_jurisdictions:
            grant = OfficerJurisdiction(
                officer_id=admin.id,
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
                reason="Submitted during officer registration"
            ))

        for capability_profession, capability_service in validated_healthcare_capabilities:
            db.add(OfficerHealthcareCapability(
                officer_id=admin.id,
                profession=capability_profession,
                service=capability_service,
            ))

        storage_dir = Path(__file__).resolve().parents[2] / "uploads" / "officers"
        storage_dir.mkdir(parents=True, exist_ok=True)
        for kind, original_name, mime, contents in validated_documents:
            extension = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}[mime]
            private_path = storage_dir / f"officer_{admin.id}_{secrets.token_hex(16)}{extension}"
            with private_path.open("xb") as output:
                output.write(contents)
            stored_paths.append(private_path)
            db.add(OfficerDocument(officer_id=admin.id, document_type=kind,
                                   file_path=str(private_path), original_filename=original_name,
                                   content_type=mime))
        if is_public_health:
            hospital = Hospital(
                owner_user_id=None,
                registered_by_officer_id=admin.id,
                name=hospital_name,
                address=hospital_address,
                phone=hospital_phone,
                latitude=latitude,
                longitude=longitude,
                verification_status="Pending"
            )
            db.add(hospital)
            db.flush()

            service_rows = {}
            for service_type in selected_hospital_services:
                service = HospitalService(
                    hospital_id=hospital.id,
                    service_type=service_type,
                    description="",
                    professions=json.dumps(
                        hospital_professions_by_service[service_type],
                        ensure_ascii=False
                    ),
                    availability="Not Available",
                    verification_status="Pending"
                )
                db.add(service)
                db.flush()
                service_rows[service_type] = service

            hospital_storage = (
                Path(__file__).resolve().parents[2]
                / "uploads" / "hospitals"
            )
            hospital_storage.mkdir(parents=True, exist_ok=True)

            for service_type, original_name, mime, contents in validated_hospital_documents:
                extension = {
                    "application/pdf": ".pdf",
                    "image/jpeg": ".jpg",
                    "image/png": ".png"
                }[mime]
                private_path = (
                    hospital_storage
                    / f"hospital_{hospital.id}_{secrets.token_hex(16)}{extension}"
                )
                with private_path.open("xb") as output:
                    output.write(contents)
                stored_paths.append(private_path)

                service_id = (
                    service_rows[service_type].id
                    if service_type is not None else None
                )
                db.add(HospitalDocument(
                    hospital_id=hospital.id,
                    service_id=service_id,
                    document_type=(
                        "facility_registration"
                        if service_type is None else "service_evidence"
                    ),
                    file_path=str(private_path),
                    original_filename=original_name,
                    content_type=mime
                ))

        db.commit()
        db.refresh(admin)
    except Exception as e:
        db.rollback()
        for stored_path in stored_paths:
            try:
                stored_path.unlink(missing_ok=True)
            except OSError:
                pass
        if not isinstance(e, IntegrityError):
            return JSONResponse(status_code=500, content={"success": False, "error": "registration", "message": "Registration could not be completed."})
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "error": "database",
                "message": "Registration could not be completed. Please check your details and try again."
            }
        )

    return JSONResponse(
        status_code=200,
        content={
            "success": True,
            "message": "Officer registered successfully.",
            "admin_id": admin.id,
            "employee_code": admin.employee_code
        }
    )

