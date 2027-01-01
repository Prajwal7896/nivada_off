import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from backend.app.db.db import Base
from backend.app.db.model import (
    User,
    Complaint,
    ComplaintCategory,
    Country,
    State,
    District,
    Taluka,
    Village,
    ElectricityProvider,
    ElectricityProviderCoverage,
)
from backend.app.dashboard.user import user_complaints


@pytest.fixture
def setup_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()

    citizen = User(
        username="electricity-citizen",
        email="electricity-citizen@test.local",
        password="test-hash",
        role="citizen",
    )
    other_citizen = User(
        username="other-electricity-citizen",
        email="other-electricity-citizen@test.local",
        password="test-hash",
        role="citizen",
    )
    electricity = ComplaintCategory(name="Electricity")
    water = ComplaintCategory(name="Water")

    db.add_all([citizen, other_citizen, electricity, water])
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
    db.add(village)
    db.flush()

    complaint = Complaint(
        user_id=citizen.id,
        category_id=electricity.id,
        complaint_text="Electricity supply interruption",
        country_id=country.id,
        state_id=state.id,
        district_id=district.id,
        taluka_id=taluka.id,
        village_id=village.id,
    )

    db.add(complaint)
    db.flush()

    water_complaint = Complaint(
        user_id=citizen.id,
        category_id=water.id,
        complaint_text="Water supply interruption",
        country_id=country.id,
        state_id=state.id,
        district_id=district.id,
        taluka_id=taluka.id,
        village_id=village.id,
    )

    db.add(water_complaint)
    db.commit()

    data = {
        "citizen_id": citizen.id,
        "other_citizen_id": other_citizen.id,
        "complaint_id": complaint.id,
        "water_complaint_id": water_complaint.id,
        "country_id": country.id,
        "state_id": state.id,
        "district_id": district.id,
        "taluka_id": taluka.id,
        "village_id": village.id,
    }

    yield db, data

    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def make_request(user_id=None):
    async def receive():
        return {
            "type": "http.request",
            "body": b"",
            "more_body": False,
        }

    path = "/api/user/complaints/1/electricity-provider"

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [],
        "client": ("testclient", 123),
        "server": ("testserver", 80),
        "session": (
            {"user_id": user_id}
            if user_id is not None
            else {}
        ),
    }

    return Request(scope, receive)


def add_provider(
    db,
    name="Test Provider",
    provider_status="verified",
    coverage_status="verified",
    level="village",
    location_id=None,
):
    provider = ElectricityProvider(
        name=name,
        website_url="https://provider.test",
        customer_care_phone="1800123456",
        customer_care_email="support@provider.test",
        evidence_url="https://evidence.test/provider",
        verification_status=provider_status,
    )
    db.add(provider)
    db.flush()

    location_fields = {
        "country": "country_id",
        "state": "state_id",
        "district": "district_id",
        "taluka": "taluka_id",
        "village": "village_id",
    }

    coverage = ElectricityProviderCoverage(
        provider_id=provider.id,
        jurisdiction_level=level,
        verification_status=coverage_status,
        evidence_url="https://evidence.test/coverage",
        **{location_fields[level]: location_id},
    )
    db.add(coverage)
    db.commit()

    return provider


def lookup(db, data, user_id=None, complaint_id=None):
    return user_complaints.user_electricity_provider_lookup(
        complaint_id=complaint_id or data["complaint_id"],
        request=make_request(
            user_id if user_id is not None else data["citizen_id"]
        ),
        db=db,
    )


def test_verified_village_provider_is_returned(setup_db):
    db, data = setup_db

    provider = add_provider(
        db,
        location_id=data["village_id"],
    )

    response = lookup(db, data)

    assert response["status"] == "provider_available"
    assert response["provider"]["id"] == provider.id
    assert response["provider"]["name"] == provider.name
    assert "village" in response["provider"]["matched_coverage_levels"]


def test_verified_district_coverage_matches_complaint(setup_db):
    db, data = setup_db

    provider = add_provider(
        db,
        level="district",
        location_id=data["district_id"],
    )

    response = lookup(db, data)

    assert response["status"] == "provider_available"
    assert response["provider"]["id"] == provider.id
    assert "district" in response["provider"]["matched_coverage_levels"]


def test_pending_provider_is_not_returned(setup_db):
    db, data = setup_db

    add_provider(
        db,
        provider_status="pending",
        location_id=data["village_id"],
    )

    response = lookup(db, data)

    assert response["status"] == "manual_verification_required"
    assert response["reason"] == "no_verified_provider_mapping"
    assert response["provider"] is None


def test_pending_coverage_is_not_returned(setup_db):
    db, data = setup_db

    add_provider(
        db,
        coverage_status="pending",
        location_id=data["village_id"],
    )

    response = lookup(db, data)

    assert response["status"] == "manual_verification_required"
    assert response["reason"] == "no_verified_provider_mapping"


def test_multiple_verified_providers_require_manual_verification(setup_db):
    db, data = setup_db

    add_provider(
        db,
        name="Provider One",
        location_id=data["village_id"],
    )
    add_provider(
        db,
        name="Provider Two",
        location_id=data["district_id"],
        level="district",
    )

    response = lookup(db, data)

    assert response["status"] == "manual_verification_required"
    assert response["reason"] == "multiple_verified_provider_mappings"
    assert response["provider"] is None


def test_missing_complaint_geography_requires_manual_verification(setup_db):
    db, data = setup_db

    complaint = db.get(Complaint, data["complaint_id"])
    complaint.country_id = None
    complaint.state_id = None
    complaint.district_id = None
    complaint.taluka_id = None
    complaint.village_id = None
    db.commit()

    response = lookup(db, data)

    assert response["status"] == "manual_verification_required"
    assert response["reason"] == "complaint_geography_missing"


def test_another_citizen_cannot_lookup_complaint(setup_db):
    db, data = setup_db

    with pytest.raises(HTTPException) as exc:
        lookup(
            db,
            data,
            user_id=data["other_citizen_id"],
        )

    assert exc.value.status_code == 404


def test_non_electricity_complaint_is_rejected(setup_db):
    db, data = setup_db

    with pytest.raises(HTTPException) as exc:
        lookup(
            db,
            data,
            complaint_id=data["water_complaint_id"],
        )

    assert exc.value.status_code == 400


def test_unauthenticated_lookup_is_rejected(setup_db):
    db, data = setup_db

    with pytest.raises(HTTPException) as exc:
        user_complaints.user_electricity_provider_lookup(
            complaint_id=data["complaint_id"],
            request=make_request(),
            db=db,
        )

    assert exc.value.status_code == 401


def select_provider(db, data, provider_id, user_id=None, complaint_id=None):
    return user_complaints.user_select_electricity_provider(
        complaint_id=complaint_id or data["complaint_id"],
        request=make_request(
            user_id if user_id is not None else data["citizen_id"]
        ),
        payload=user_complaints.ElectricityProviderSelection(
            provider_id=provider_id
        ),
        db=db,
    )


def test_provider_selection_is_persisted(setup_db):
    db, data = setup_db

    provider = add_provider(
        db,
        location_id=data["village_id"],
    )

    response = select_provider(db, data, provider.id)

    db.refresh(db.get(Complaint, data["complaint_id"]))

    complaint = db.get(Complaint, data["complaint_id"])

    assert response["success"] is True
    assert response["provider_id"] == provider.id
    assert complaint.electricity_provider_id == provider.id


def test_repeated_provider_selection_is_idempotent(setup_db):
    db, data = setup_db

    provider = add_provider(
        db,
        location_id=data["village_id"],
    )

    first = select_provider(db, data, provider.id)
    second = select_provider(db, data, provider.id)

    assert first["success"] is True
    assert second["success"] is True
    assert second["message"] == "Provider already selected"

    complaint = db.get(Complaint, data["complaint_id"])
    assert complaint.electricity_provider_id == provider.id


def test_unverified_provider_cannot_be_selected(setup_db):
    db, data = setup_db

    provider = add_provider(
        db,
        provider_status="pending",
        location_id=data["village_id"],
    )

    with pytest.raises(HTTPException) as exc:
        select_provider(db, data, provider.id)

    assert exc.value.status_code == 409
    assert db.get(Complaint, data["complaint_id"]).electricity_provider_id is None


def test_provider_from_another_village_cannot_be_selected(setup_db):
    db, data = setup_db

    valid_provider = add_provider(
        db,
        name="Valid Provider",
        location_id=data["village_id"],
    )

    other_village = Village(
        name="Other Test Village",
        taluka_id=data["taluka_id"],
    )
    db.add(other_village)
    db.commit()

    unrelated_provider = add_provider(
        db,
        name="Unrelated Provider",
        location_id=other_village.id,
    )

    with pytest.raises(HTTPException) as exc:
        select_provider(db, data, unrelated_provider.id)

    assert exc.value.status_code == 403
    assert db.get(Complaint, data["complaint_id"]).electricity_provider_id is None


def test_ambiguous_provider_mapping_cannot_be_selected(setup_db):
    db, data = setup_db

    provider_one = add_provider(
        db,
        name="Provider One",
        location_id=data["village_id"],
    )

    add_provider(
        db,
        name="Provider Two",
        level="district",
        location_id=data["district_id"],
    )

    with pytest.raises(HTTPException) as exc:
        select_provider(db, data, provider_one.id)

    assert exc.value.status_code == 409
    assert db.get(Complaint, data["complaint_id"]).electricity_provider_id is None


def test_another_citizen_cannot_select_provider(setup_db):
    db, data = setup_db

    provider = add_provider(
        db,
        location_id=data["village_id"],
    )

    with pytest.raises(HTTPException) as exc:
        select_provider(
            db,
            data,
            provider.id,
            user_id=data["other_citizen_id"],
        )

    assert exc.value.status_code == 404
    assert db.get(Complaint, data["complaint_id"]).electricity_provider_id is None


def test_non_electricity_complaint_cannot_select_provider(setup_db):
    db, data = setup_db

    provider = add_provider(
        db,
        location_id=data["village_id"],
    )

    with pytest.raises(HTTPException) as exc:
        select_provider(
            db,
            data,
            provider.id,
            complaint_id=data["water_complaint_id"],
        )

    assert exc.value.status_code == 400
    assert db.get(Complaint, data["complaint_id"]).electricity_provider_id is None


def test_missing_verified_mapping_cannot_select_provider(setup_db):
    db, data = setup_db

    with pytest.raises(HTTPException) as exc:
        select_provider(db, data, 999999)

    assert exc.value.status_code == 409
    assert db.get(Complaint, data["complaint_id"]).electricity_provider_id is None
