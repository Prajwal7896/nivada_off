import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from backend.app.db.db import Base
from backend.app.db.model import (
    Admin,
    Complaint,
    ComplaintCategory,
    ComplaintHistory,
    Country,
    Department,
    District,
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
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()

    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture
def setup_data(db):
    electricity = Department(name="Electricity")
    other_department = Department(name="Public Health")
    category = ComplaintCategory(name="Electricity")
    other_category = ComplaintCategory(name="Health")

    db.add_all([
        electricity,
        other_department,
        category,
        other_category,
    ])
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

    return {
        "electricity_department_id": electricity.id,
        "other_department_id": other_department.id,
        "category_id": category.id,
        "other_category_id": other_category.id,
        "geo": {
            "country_id": country.id,
            "state_id": state.id,
            "district_id": district.id,
            "taluka_id": taluka.id,
            "village_id": village.id,
        },
        "village_id": village.id,
        "sibling_village_id": sibling.id,
    }


def make_officer(db, setup_data, name="electricity-officer",
                 department_id=None):
    geo = setup_data["geo"]

    officer = Admin(
        username=name,
        email=f"{name}@test.local",
        password="test-hash",
        role="officer",
        verification_status="Approved",
        department_id=(
            department_id or setup_data["electricity_department_id"]
        ),
        country_id=geo["country_id"],
        state_id=geo["state_id"],
        district_id=geo["district_id"],
        taluka_id=geo["taluka_id"],
        village_id=geo["village_id"],
    )
    db.add(officer)
    db.flush()
    return officer


def add_grant(db, officer, setup_data, status="approved",
              village_id=None):
    grant = OfficerJurisdiction(
        officer_id=officer.id,
        jurisdiction_level="village",
        village_id=(
            village_id or setup_data["village_id"]
        ),
        approval_status=status,
    )
    db.add(grant)
    db.flush()
    return grant


def make_complaint(db, setup_data, officer,
                   category_id=None, reason=None):
    complaint = Complaint(
        category_id=category_id or setup_data["category_id"],
        department_id=setup_data["electricity_department_id"],
        assigned_admin_id=officer.id,
        complaint_text="Electricity supply or infrastructure complaint",
        address="Test address",
        status="pending",
        priority="medium",
        electricity_subtype=None,
        electricity_subtype_status="review_required",
        electricity_review_required=True,
        electricity_review_reason=reason or
            "electricity_subtype_requires_manual_review",
        **setup_data["geo"],
    )
    db.add(complaint)
    db.flush()
    return complaint


def make_request(officer_id, complaint_id=1):
    path = (
        f"/api/officer/electricity/complaints/{complaint_id}/review"
    )
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 1234),
        "session": {"admin_id": officer_id},
    })


def valid_payload(subtype="Electricity Absence"):
    return {
        "subtype": subtype,
        "remarks": "Reviewed and verified by the officer.",
    }


def call_review(db, officer, complaint, payload):
    return dashboard.officer_manual_electricity_review(
        complaint_id=complaint.id,
        request=make_request(officer.id, complaint.id),
        payload=payload,
        db=db,
    )


def test_electricity_review_saves_subtype_and_history(db, setup_data):
    officer = make_officer(db, setup_data)
    add_grant(db, officer, setup_data)
    complaint = make_complaint(db, setup_data, officer)

    original_status = complaint.status

    response = call_review(
        db, officer, complaint, valid_payload("Electricity Absence")
    )

    db.refresh(complaint)

    assert response["success"] is True
    assert response["electricity_subtype"] == "Electricity Absence"
    assert response["electricity_subtype_status"] == "manually_reviewed"
    assert response["electricity_review_required"] is False
    assert response["electricity_review_reason"] is None
    assert response["reviewer_id"] == officer.id

    assert complaint.status == original_status
    assert complaint.electricity_subtype == "Electricity Absence"
    assert complaint.electricity_review_required is False

    history = db.query(ComplaintHistory).filter_by(
        complaint_id=complaint.id,
        action="electricity_manual_review",
    ).one()

    assert history.performed_by == officer.id
    assert history.old_status == original_status
    assert history.new_status == original_status
    assert "Reviewed and verified" in history.description


def test_electricity_damage_subtype_is_accepted(db, setup_data):
    officer = make_officer(db, setup_data, "damage-officer")
    add_grant(db, officer, setup_data)
    complaint = make_complaint(db, setup_data, officer)

    response = call_review(
        db, officer, complaint, valid_payload("Electricity Damage")
    )

    assert response["electricity_subtype"] == "Electricity Damage"
    assert response["electricity_subtype_status"] == "manually_reviewed"


@pytest.mark.parametrize(
    "payload",
    [
        {"subtype": "Other", "remarks": "Valid remarks."},
        {"subtype": "", "remarks": "Valid remarks."},
        {"subtype": "Electricity Damage", "remarks": " "},
        {"subtype": "Electricity Damage", "remarks": "ab"},
    ],
)
def test_electricity_review_rejects_invalid_payload(
    db, setup_data, payload
):
    officer = make_officer(db, setup_data, "invalid-payload")
    add_grant(db, officer, setup_data)
    complaint = make_complaint(db, setup_data, officer)

    with pytest.raises(HTTPException) as exc:
        call_review(db, officer, complaint, payload)

    assert exc.value.status_code == 422
    assert complaint.electricity_subtype is None


def test_non_electricity_officer_is_forbidden(db, setup_data):
    officer = make_officer(
        db,
        setup_data,
        "public-health-officer",
        setup_data["other_department_id"],
    )
    add_grant(db, officer, setup_data)
    complaint = make_complaint(db, setup_data, officer)

    with pytest.raises(HTTPException) as exc:
        call_review(db, officer, complaint, valid_payload())

    assert exc.value.status_code == 403


@pytest.mark.parametrize(
    "grant_status",
    ["pending", "rejected", "revoked"],
)
def test_electricity_review_rejects_unapproved_jurisdiction(
    db, setup_data, grant_status
):
    officer = make_officer(db, setup_data, f"unapproved-{grant_status}")
    add_grant(db, officer, setup_data, status=grant_status)
    complaint = make_complaint(db, setup_data, officer)

    with pytest.raises(HTTPException) as exc:
        call_review(db, officer, complaint, valid_payload())

    assert exc.value.status_code == 404
    assert complaint.electricity_subtype is None


def test_legacy_geography_does_not_replace_approved_grant(
    db, setup_data
):
    officer = make_officer(db, setup_data, "sibling-only")
    add_grant(
        db,
        officer,
        setup_data,
        village_id=setup_data["sibling_village_id"],
    )
    complaint = make_complaint(db, setup_data, officer)

    with pytest.raises(HTTPException) as exc:
        call_review(db, officer, complaint, valid_payload())

    assert exc.value.status_code == 404


def test_inaccessible_complaint_is_not_reviewable(db, setup_data):
    officer = make_officer(db, setup_data, "not-assigned")
    add_grant(db, officer, setup_data)

    another_officer = make_officer(
        db, setup_data, "assigned-officer"
    )
    complaint = make_complaint(db, setup_data, another_officer)

    with pytest.raises(HTTPException) as exc:
        call_review(db, officer, complaint, valid_payload())

    assert exc.value.status_code == 404


def test_non_electricity_complaint_is_not_reviewable(db, setup_data):
    officer = make_officer(db, setup_data, "wrong-category")
    add_grant(db, officer, setup_data)
    complaint = make_complaint(
        db,
        setup_data,
        officer,
        category_id=setup_data["other_category_id"],
    )

    with pytest.raises(HTTPException) as exc:
        call_review(db, officer, complaint, valid_payload())

    assert exc.value.status_code == 404


def test_live_wire_hazard_remains_escalated_after_subtype_review(
    db, setup_data
):
    officer = make_officer(db, setup_data, "hazard-reviewer")
    add_grant(db, officer, setup_data)
    complaint = make_complaint(
        db,
        setup_data,
        officer,
        reason="possible_live_wire_hazard",
    )

    response = call_review(
        db, officer, complaint, valid_payload("Electricity Damage")
    )

    db.refresh(complaint)

    assert response["electricity_subtype"] == "Electricity Damage"
    assert response["electricity_subtype_status"] == "manually_reviewed"
    assert response["electricity_review_required"] is True
    assert response["electricity_review_reason"] == (
        "possible_live_wire_hazard"
    )

    assert complaint.priority == "high"
    assert complaint.electricity_review_required is True
    assert complaint.electricity_review_reason == (
        "possible_live_wire_hazard"
    )

