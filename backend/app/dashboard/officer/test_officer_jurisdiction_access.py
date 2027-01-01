import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from backend.app.db.db import Base
from backend.app.db.model import (
    Admin,
    Complaint,
    ComplaintCategory,
    Country,
    Department,
    District,
    HealthcarePrediction,
    Hospital,
    HospitalService,
    OfficerJurisdiction,
    State,
    Taluka,
    Village,
)
from backend.app.dashboard.officer import officer_dashboard as dashboard


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def register_postgres_compatibility(connection, record):
        connection.create_function(
            "num_nonnulls",
            -1,
            lambda *values: sum(value is not None for value in values),
        )

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()

    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture
def setup_data(db):
    department = Department(name="Public Health")
    category = ComplaintCategory(name="Health")
    db.add_all([department, category])
    db.flush()

    country = Country(name="Test Country")
    db.add(country)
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
    sibling = Village(name="Sibling Village", taluka_id=taluka.id)
    db.add_all([village, sibling])
    db.flush()

    geo = {
        "country_id": country.id,
        "state_id": state.id,
        "district_id": district.id,
        "taluka_id": taluka.id,
        "village_id": village.id,
    }

    return {
        "department_id": department.id,
        "category_id": category.id,
        "geo": geo,
        "village_id": village.id,
        "sibling_village_id": sibling.id,
    }


def make_officer(db, setup_data, name="test-officer"):
    geo = setup_data["geo"]

    officer = Admin(
        username=name,
        email=f"{name}@test.local",
        password="test-hash",
        role="officer",
        verification_status="Approved",
        department_id=setup_data["department_id"],
        # Legacy geography deliberately matches the target complaint.
        country_id=geo["country_id"],
        state_id=geo["state_id"],
        district_id=geo["district_id"],
        taluka_id=geo["taluka_id"],
        village_id=geo["village_id"],
    )
    db.add(officer)
    db.flush()
    return officer


def add_grant(
    db,
    officer,
    setup_data,
    status="approved",
    village_id=None,
):
    if village_id is None:
        village_id = setup_data["village_id"]

    grant = OfficerJurisdiction(
        officer_id=officer.id,
        jurisdiction_level="village",
        village_id=village_id,
        approval_status=status,
    )
    db.add(grant)
    db.flush()
    return grant


def make_complaint(db, setup_data, name="Test complaint"):
    complaint = Complaint(
        category_id=setup_data["category_id"],
        department_id=setup_data["department_id"],
        complaint_text=name,
        address="Test address",
        status="healthcare review",
        **setup_data["geo"],
    )
    db.add(complaint)
    db.flush()
    return complaint


def add_queue_predictions(db, complaint):
    db.add_all([
        HealthcarePrediction(
            complaint_id=complaint.id,
            model_stage="profession",
            label="Cardiologist",
            status="failed",
            model_identifier="test",
            model_version="test",
        ),
        HealthcarePrediction(
            complaint_id=complaint.id,
            model_stage="service",
            label="Appointment",
            status="failed",
            model_identifier="test",
            model_version="test",
        ),
    ])
    db.flush()


def make_request(officer_id, path="/api/officer/healthcare/review-queue"):
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 1234),
        "session": {"admin_id": officer_id},
    })


def test_review_queue_hides_complaint_outside_approved_jurisdiction(
    db, setup_data
):
    officer = make_officer(db, setup_data, "sibling-only")
    add_grant(
        db,
        officer,
        setup_data,
        status="approved",
        village_id=setup_data["sibling_village_id"],
    )

    complaint = make_complaint(db, setup_data)
    add_queue_predictions(db, complaint)
    db.flush()

    # Legacy Admin village matches the complaint, but the approved grant
    # is for a sibling village. Legacy fields must not authorize access.
    response = dashboard.officer_healthcare_review_queue(
        request=make_request(officer.id),
        db=db,
    )

    assert response["total"] == 0
    assert response["items"] == []


def test_review_queue_shows_complaint_with_approved_jurisdiction(
    db, setup_data
):
    officer = make_officer(db, setup_data, "approved-scope")
    add_grant(db, officer, setup_data, status="approved")

    complaint = make_complaint(db, setup_data)
    add_queue_predictions(db, complaint)
    db.flush()

    response = dashboard.officer_healthcare_review_queue(
        request=make_request(officer.id),
        db=db,
    )

    assert response["total"] == 1
    assert response["items"][0]["complaint_id"] == complaint.id


@pytest.mark.parametrize(
    "grant_status",
    ["pending", "rejected", "revoked"],
)
def test_manual_review_rejects_unapproved_jurisdiction(
    db, setup_data, grant_status
):
    officer = make_officer(db, setup_data, f"manual-{grant_status}")
    add_grant(
        db,
        officer,
        setup_data,
        status=grant_status,
    )
    complaint = make_complaint(db, setup_data)
    db.flush()

    payload = {
        "profession": "Cardiologist",
        "service": "Appointment",
        "remarks": "Reviewed and verified.",
    }

    with pytest.raises(HTTPException) as exc:
        dashboard.officer_manual_healthcare_review(
            complaint_id=complaint.id,
            request=make_request(
                officer.id,
                f"/api/officer/healthcare/complaints/{complaint.id}/review",
            ),
            payload=payload,
            db=db,
        )

    assert exc.value.status_code == 404
    assert db.query(HealthcarePrediction).filter(
        HealthcarePrediction.complaint_id == complaint.id
    ).count() == 0


def test_manual_review_accepts_complaint_with_approved_jurisdiction(
    db, setup_data, monkeypatch
):
    officer = make_officer(db, setup_data, "manual-approved")
    add_grant(db, officer, setup_data, status="approved")
    complaint = make_complaint(db, setup_data)

    hospital = Hospital(
        registered_by_officer_id=officer.id,
        name="Test Hospital",
        address="Test Hospital Address",
        latitude=18.0,
        longitude=73.0,
        phone="9999999999",
    )
    db.add(hospital)
    db.flush()

    db.add(HospitalService(
        hospital_id=hospital.id,
        service_type="Appointment",
        description="Test service",
        professions=json.dumps(["Cardiologist"]),
    ))
    db.flush()

    # Isolate endpoint authorization and review behavior from the
    # separate assignment-selection implementation.
    monkeypatch.setattr(
        dashboard,
        "assign_healthcare_officer",
        lambda **kwargs: officer.id,
    )

    payload = {
        "profession": "Cardiologist",
        "service": "Appointment",
        "remarks": "Reviewed and verified.",
    }

    response = dashboard.officer_manual_healthcare_review(
        complaint_id=complaint.id,
        request=make_request(
            officer.id,
            f"/api/officer/healthcare/complaints/{complaint.id}/review",
        ),
        payload=payload,
        db=db,
    )

    assert response["status"] == "manually_reviewed"
    assert response["reviewer_id"] == officer.id
    assert response["assigned_officer_id"] == officer.id

    predictions = db.query(HealthcarePrediction).filter(
        HealthcarePrediction.complaint_id == complaint.id
    ).all()

    assert {item.model_stage for item in predictions} == {
        "profession",
        "service",
    }
    assert all(item.status == "manually_reviewed" for item in predictions)
