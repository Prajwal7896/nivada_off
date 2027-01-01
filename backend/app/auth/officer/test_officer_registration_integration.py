import asyncio
import json
import shutil
from io import BytesIO
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.datastructures import Headers, UploadFile
from starlette.requests import Request

from backend.app.db.db import Base
from backend.app.db.model import (
    User, Admin, Department, Country, State, District, Taluka, Village,
    OfficerHealthcareCapability, Hospital, HospitalService, HospitalDocument,
    OfficerJurisdiction, OfficerJurisdictionHistory,
)
from backend.app.auth.officer import offiice_registration as registration


@pytest.fixture
def test_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, record):
        connection.create_function(
            "num_nonnulls",
            -1,
            lambda *values: sum(value is not None for value in values),
        )
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    required_tables = [
        User.__table__,
        Department.__table__,
        Country.__table__,
        State.__table__,
        District.__table__,
        Taluka.__table__,
        Village.__table__,
        Admin.__table__,
        OfficerJurisdiction.__table__,
        OfficerJurisdictionHistory.__table__,
        OfficerHealthcareCapability.__table__,
        Hospital.__table__,
        HospitalService.__table__,
        HospitalDocument.__table__,
    ]
    Base.metadata.create_all(engine, tables=required_tables)

    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()

    department = Department(name="Public Health")
    country = Country(name="Test Country")
    db.add_all([department, country])
    db.flush()

    state = State(name="Test State", country_id=country.id)
    db.add(state)
    db.flush()

    district = District(name="Test District", state_id=state.id)
    db.add(district)
    db.flush()

    taluka = Taluka(name="Test Taluka", district_id=district.id)
    db.add(taluka)
    db.flush()

    village = Village(name="Test Village", taluka_id=taluka.id)
    db.add(village)
    db.commit()

    ids = {
        "department_id": department.id,
        "country_id": country.id,
        "state_id": state.id,
        "district_id": district.id,
        "taluka_id": taluka.id,
        "village_id": village.id,
    }

    yield db, ids

    db.close()
    Base.metadata.drop_all(engine, tables=list(reversed(required_tables)))
    engine.dispose()


@pytest.fixture
def local_upload_root():
    root = Path(__file__).resolve().parent / ".registration_test_tmp"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def make_pdf(filename):
    return UploadFile(
        file=BytesIO(b"%PDF-1.4\nTest PDF content\n%%EOF"),
        filename=filename,
        headers=Headers({"content-type": "application/pdf"}),
    )


def make_request(client_host="testclient"):
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/officer/register",
        "raw_path": b"/officer/register",
        "query_string": b"",
        "headers": [],
        "client": (client_host, 123),
        "server": ("testserver", 80),
    })


def test_public_health_registration_saves_exact_capability_and_hospital(
    test_db, local_upload_root, monkeypatch
):
    db, ids = test_db

    # Redirect handler-generated upload paths into pytest's temporary folder.
    fake_module_file = (
        local_upload_root / "backend" / "app" / "auth" / "officer"
        / "offiice_registration.py"
    )
    fake_module_file.parent.mkdir(parents=True)
    fake_module_file.write_text("# isolated test path")
    monkeypatch.setattr(registration, "__file__", str(fake_module_file))

    capabilities = [{
        "profession": "Dermatologist",
        "service": "Medicine",
    }]

    response = asyncio.run(registration.officer_register(
        request=make_request(),
        name="Test Public Health Officer",
        email="public.health.test@example.invalid",
        phone="9876543210",
        employee_code="PH-TEST-001",
        designation="Medical Officer",
        password="TestPassword123!",
        confirm_password="TestPassword123!",
        profession="Doctor",
        documents=[],
        document_types=[],
        healthcare_capabilities=json.dumps(capabilities),
        jurisdiction_requests=json.dumps([
            {"level": "country", "id": ids["country_id"]},
            {"level": "district", "id": ids["district_id"]},
            {"level": "village", "id": ids["village_id"]},
        ]),
        hospital_name="Test Community Hospital",
        hospital_address="Test Road, Test City",
        hospital_phone="9876543210",
        hospital_latitude="19.0760",
        hospital_longitude="72.8777",
        hospital_services=["Medicine"],
        hospital_service_professions=json.dumps({
            "Medicine": ["Dermatologist"],
        }),
        hospital_registration_document=make_pdf("registration.pdf"),
        hospital_service_evidence=[make_pdf("medicine-evidence.pdf")],
        hospital_service_evidence_types=["Medicine"],
        **{key: str(value) for key, value in ids.items()},
        db=db,
    ))

    result = json.loads(response.body)
    assert response.status_code == 200, result
    assert result["success"] is True

    officer = db.get(Admin, result["admin_id"])
    assert officer is not None
    assert officer.role == "officer"
    assert officer.department_id == ids["department_id"]

    saved_grants = (
        db.query(OfficerJurisdiction)
        .filter_by(officer_id=officer.id)
        .order_by(OfficerJurisdiction.id)
        .all()
    )
    assert [
        (grant.jurisdiction_level, grant.approval_status)
        for grant in saved_grants
    ] == [
        ("country", "pending"),
        ("district", "pending"),
        ("village", "pending"),
    ]

    saved_history = (
        db.query(OfficerJurisdictionHistory)
        .filter(
            OfficerJurisdictionHistory.jurisdiction_id.in_(
                [grant.id for grant in saved_grants]
            )
        )
        .order_by(OfficerJurisdictionHistory.id)
        .all()
    )
    assert len(saved_history) == 3
    assert all(item.action == "submitted" for item in saved_history)
    assert all(item.new_status == "pending" for item in saved_history)
    assert all(item.actor_admin_id is None for item in saved_history)
    assert {
        item.jurisdiction_id for item in saved_history
    } == {grant.id for grant in saved_grants}

    saved_capabilities = (
        db.query(OfficerHealthcareCapability)
        .filter_by(officer_id=officer.id)
        .all()
    )
    assert [(item.profession, item.service) for item in saved_capabilities] == [
        ("Dermatologist", "Medicine")
    ]

    hospital = db.query(Hospital).filter_by(
        registered_by_officer_id=officer.id
    ).one()
    assert hospital.name == "Test Community Hospital"

    service = db.query(HospitalService).filter_by(
        hospital_id=hospital.id
    ).one()
    assert service.service_type == "Medicine"
    assert json.loads(service.professions) == ["Dermatologist"]

    hospital_documents = db.query(HospitalDocument).filter_by(
        hospital_id=hospital.id
    ).all()
    assert len(hospital_documents) == 2
    assert all(
        __import__("pathlib").Path(item.file_path).is_file()
        for item in hospital_documents
    )


def test_public_health_registration_rejects_duplicate_capability(test_db):
    db, ids = test_db

    duplicate_capabilities = [
        {"profession": "Dermatologist", "service": "Medicine"},
        {"profession": "Dermatologist", "service": "Medicine"},
    ]

    response = asyncio.run(registration.officer_register(
        request=make_request(),
        name="Duplicate Capability Officer",
        email="duplicate.capability@example.invalid",
        phone="9876543211",
        employee_code="PH-TEST-002",
        designation="Medical Officer",
        password="TestPassword123!",
        confirm_password="TestPassword123!",
        profession="Doctor",
        healthcare_capabilities=json.dumps(duplicate_capabilities),
        documents=[],
        document_types=[],
        hospital_name="",
        hospital_address="",
        hospital_phone="",
        hospital_latitude="",
        hospital_longitude="",
        hospital_services=[],
        hospital_service_professions="",
        hospital_registration_document=None,
        hospital_service_evidence=[],
        hospital_service_evidence_types=[],
        **{key: str(value) for key, value in ids.items()},
        db=db,
    ))

    result = json.loads(response.body)
    assert response.status_code == 400
    assert result["error"] == "healthcare_capabilities"
    assert db.query(Admin).filter_by(
        email="duplicate.capability@example.invalid"
    ).first() is None




@pytest.mark.parametrize(
    "jurisdiction_requests, expected_message, client_host",
    [
        (
            "{invalid-json",
            "Invalid jurisdiction selection data.",
            "invalid-malformed",
        ),
        (
            json.dumps([{"level": "continent", "id": 1}]),
            "Unsupported jurisdiction level.",
            "invalid-level",
        ),
        (
            json.dumps([{"level": "village", "id": 999999}]),
            "Selected village does not exist.",
            "invalid-location",
        ),
        (
            json.dumps([
                {"level": "village", "id": 1},
                {"level": "village", "id": 1},
            ]),
            "Duplicate jurisdiction scopes are not allowed.",
            "invalid-duplicate",
        ),
    ],
    ids=[
        "malformed-json",
        "unsupported-level",
        "nonexistent-location",
        "duplicate-scope",
    ],
)
def test_registration_rejects_invalid_jurisdiction_requests(
    test_db, jurisdiction_requests, expected_message, client_host
):
    db, ids = test_db
    email = "invalid.jurisdiction@example.invalid"

    response = asyncio.run(registration.officer_register(
        request=make_request(client_host=client_host),
        name="Invalid Jurisdiction Officer",
        email=email,
        phone="9876543212",
        employee_code="PH-INVALID-001",
        designation="Medical Officer",
        password="TestPassword123!",
        confirm_password="TestPassword123!",
        profession="Doctor",
        healthcare_capabilities=json.dumps([
            {"profession": "Dermatologist", "service": "Medicine"}
        ]),
        jurisdiction_requests=jurisdiction_requests,
        documents=[],
        document_types=[],
        hospital_name="Test Community Hospital",
        hospital_address="Test Road, Test City",
        hospital_phone="9876543210",
        hospital_latitude="19.0760",
        hospital_longitude="72.8777",
        hospital_services=["Medicine"],
        hospital_service_professions=json.dumps({
            "Medicine": ["Dermatologist"],
        }),
        hospital_registration_document=make_pdf("registration.pdf"),
        hospital_service_evidence=[make_pdf("medicine-evidence.pdf")],
        hospital_service_evidence_types=["Medicine"],
        **{key: str(value) for key, value in ids.items()},
        db=db,
    ))

    result = json.loads(response.body)

    assert response.status_code == 400
    assert result["error"] == "jurisdiction"
    assert result["message"] == expected_message
    assert db.query(Admin).filter_by(email=email).first() is None


def test_public_health_and_health_share_profession_options():
    from backend.app.auth.officer.professions import options_for

    assert options_for("Public Health") == options_for("Health")
    assert "Doctor" in options_for("Public Health")
    assert "Nurse" in options_for("Public Health")

