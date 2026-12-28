import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from backend.app.db.db import Base
from backend.app.db.model import (
    Admin,
    Country,
    ElectricityProvider,
    ElectricityProviderCoverage,
)
from backend.app.admin import review


@pytest.fixture
def test_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()

    reviewer = Admin(
        username="test-electricity-admin",
        email="electricity-admin@test.local",
        password="test-hash",
        role="platform_admin",
        verification_status="approved",
    )
    db.add(reviewer)
    db.commit()

    yield db, reviewer

    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def make_request(admin_id, payload=None, method="POST", query=""):
    body = json.dumps(payload or {}).encode()
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    path = "/api/admin/electricity/providers"

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "headers": [(b"content-type", b"application/json")],
        "client": ("testclient", 123),
        "server": ("testserver", 80),
        "session": {"admin_id": admin_id},
    }
    return Request(scope, receive)


def create_provider(db, reviewer):
    return review.admin_create_electricity_provider(
        request=make_request(reviewer.id),
        payload={
            "name": "Test Electricity Provider",
            "website_url": "https://provider.test",
            "customer_care_phone": "1800123456",
            "customer_care_email": "support@provider.test",
            "evidence_url": "https://evidence.test/provider",
        },
        db=db,
    )


def test_provider_creation_starts_pending(test_db):
    db, reviewer = test_db

    response = create_provider(db, reviewer)

    assert response["success"] is True
    assert response["provider"]["name"] == "Test Electricity Provider"
    assert response["provider"]["verification_status"] == "pending"
    assert response["provider"]["created_by_admin_id"] == reviewer.id

    saved = db.get(ElectricityProvider, response["provider"]["id"])
    assert saved is not None
    assert saved.verification_status == "pending"


def test_provider_creation_rejects_non_https_website(test_db):
    db, reviewer = test_db

    with pytest.raises(review.HTTPException) as exc:
        review.admin_create_electricity_provider(
            request=make_request(reviewer.id),
            payload={
                "name": "Invalid Provider",
                "website_url": "http://provider.test",
                "evidence_url": "https://evidence.test/provider",
            },
            db=db,
        )

    assert exc.value.status_code == 422
    assert db.query(ElectricityProvider).count() == 0


def test_provider_list_filters_by_status(test_db):
    db, reviewer = test_db

    create_provider(db, reviewer)

    response = review.admin_list_electricity_providers(
        request=make_request(
            reviewer.id,
            method="GET",
            query="status=pending&limit=10",
        ),
        db=db,
    )

    assert response["success"] is True
    assert response["status_filter"] == "pending"
    assert response["count"] == 1
    assert response["items"][0]["verification_status"] == "pending"

    verified = review.admin_list_electricity_providers(
        request=make_request(
            reviewer.id,
            method="GET",
            query="status=verified",
        ),
        db=db,
    )
    assert verified["count"] == 0


def test_provider_approval_records_reviewer(test_db):
    db, reviewer = test_db
    created = create_provider(db, reviewer)
    provider_id = created["provider"]["id"]

    response = review.admin_decide_electricity_provider(
        provider_id=provider_id,
        request=make_request(reviewer.id),
        payload={"action": "approve"},
        db=db,
    )

    assert response["success"] is True
    assert response["verification_status"] == "verified"
    assert response["verified_by_admin_id"] == reviewer.id
    assert response["verified_at"] is not None

    saved = db.get(ElectricityProvider, provider_id)
    assert saved.verification_status == "verified"


def test_rejected_provider_cannot_be_directly_reapproved(test_db):
    db, reviewer = test_db
    created = create_provider(db, reviewer)
    provider_id = created["provider"]["id"]

    review.admin_decide_electricity_provider(
        provider_id=provider_id,
        request=make_request(reviewer.id),
        payload={"action": "reject"},
        db=db,
    )

    with pytest.raises(review.HTTPException) as exc:
        review.admin_decide_electricity_provider(
            provider_id=provider_id,
            request=make_request(reviewer.id),
            payload={"action": "approve"},
            db=db,
        )

    assert exc.value.status_code == 409
    assert db.get(ElectricityProvider, provider_id).verification_status == "rejected"


def test_coverage_creation_starts_pending(test_db):
    db, reviewer = test_db
    created = create_provider(db, reviewer)
    provider_id = created["provider"]["id"]

    country = Country(name="Test Country")
    db.add(country)
    db.commit()
    db.refresh(country)

    response = review.admin_create_electricity_provider_coverage(
        provider_id=provider_id,
        request=make_request(reviewer.id),
        payload={
            "jurisdiction_level": "country",
            "location_id": country.id,
            "evidence_url": "https://evidence.test/coverage",
        },
        db=db,
    )

    assert response["success"] is True
    assert response["coverage"]["jurisdiction_level"] == "country"
    assert response["coverage"]["location_id"] == country.id
    assert response["coverage"]["verification_status"] == "pending"

    saved = db.get(ElectricityProviderCoverage, response["coverage"]["id"])
    assert saved.country_id == country.id
    assert saved.state_id is None
    assert saved.district_id is None
    assert saved.taluka_id is None
    assert saved.village_id is None


def test_coverage_creation_rejects_missing_geography(test_db):
    db, reviewer = test_db
    created = create_provider(db, reviewer)
    provider_id = created["provider"]["id"]

    with pytest.raises(review.HTTPException) as exc:
        review.admin_create_electricity_provider_coverage(
            provider_id=provider_id,
            request=make_request(reviewer.id),
            payload={
                "jurisdiction_level": "country",
                "location_id": 999999,
                "evidence_url": "https://evidence.test/coverage",
            },
            db=db,
        )

    assert exc.value.status_code == 422
    assert db.query(ElectricityProviderCoverage).count() == 0


def test_coverage_cannot_be_approved_before_provider_verification(test_db):
    db, reviewer = test_db
    created = create_provider(db, reviewer)
    provider_id = created["provider"]["id"]

    country = Country(name="Pending Provider Country")
    db.add(country)
    db.commit()
    db.refresh(country)

    coverage_response = review.admin_create_electricity_provider_coverage(
        provider_id=provider_id,
        request=make_request(reviewer.id),
        payload={
            "jurisdiction_level": "country",
            "location_id": country.id,
            "evidence_url": "https://evidence.test/coverage",
        },
        db=db,
    )
    coverage_id = coverage_response["coverage"]["id"]

    with pytest.raises(review.HTTPException) as exc:
        review.admin_decide_electricity_provider_coverage(
            coverage_id=coverage_id,
            request=make_request(reviewer.id),
            payload={"action": "approve"},
            db=db,
        )

    assert exc.value.status_code == 409
    saved = db.get(ElectricityProviderCoverage, coverage_id)
    assert saved.verification_status == "pending"


def test_verified_provider_allows_coverage_approval(test_db):
    db, reviewer = test_db
    created = create_provider(db, reviewer)
    provider_id = created["provider"]["id"]

    country = Country(name="Verified Provider Country")
    db.add(country)
    db.commit()
    db.refresh(country)

    coverage_response = review.admin_create_electricity_provider_coverage(
        provider_id=provider_id,
        request=make_request(reviewer.id),
        payload={
            "jurisdiction_level": "country",
            "location_id": country.id,
            "evidence_url": "https://evidence.test/coverage",
        },
        db=db,
    )
    coverage_id = coverage_response["coverage"]["id"]

    review.admin_decide_electricity_provider(
        provider_id=provider_id,
        request=make_request(reviewer.id),
        payload={"action": "approve"},
        db=db,
    )

    response = review.admin_decide_electricity_provider_coverage(
        coverage_id=coverage_id,
        request=make_request(reviewer.id),
        payload={"action": "approve"},
        db=db,
    )

    assert response["success"] is True
    assert response["verification_status"] == "verified"
    assert response["reviewed_by_admin_id"] == reviewer.id

    saved = db.get(ElectricityProviderCoverage, coverage_id)
    assert saved.verification_status == "verified"


def test_non_admin_cannot_create_provider(test_db):
    db, reviewer = test_db
    reviewer.role = "officer"
    db.commit()

    with pytest.raises(review.HTTPException) as exc:
        create_provider(db, reviewer)

    assert exc.value.status_code == 403
    assert db.query(ElectricityProvider).count() == 0


def test_coverage_list_filters_by_status(test_db):
    db, reviewer = test_db
    created = create_provider(db, reviewer)
    provider_id = created["provider"]["id"]

    country = Country(name="Coverage Listing Country")
    db.add(country)
    db.commit()
    db.refresh(country)

    review.admin_create_electricity_provider_coverage(
        provider_id=provider_id,
        request=make_request(reviewer.id),
        payload={
            "jurisdiction_level": "country",
            "location_id": country.id,
            "evidence_url": "https://evidence.test/listing",
        },
        db=db,
    )

    pending = review.admin_list_electricity_provider_coverages(
        request=make_request(
            reviewer.id,
            method="GET",
            query="status=pending&limit=10",
        ),
        db=db,
    )

    assert pending["success"] is True
    assert pending["count"] == 1
    assert pending["items"][0]["provider_name"] == "Test Electricity Provider"
    assert pending["items"][0]["location_name"] == "Coverage Listing Country"
    assert pending["items"][0]["verification_status"] == "pending"

    verified = review.admin_list_electricity_provider_coverages(
        request=make_request(
            reviewer.id,
            method="GET",
            query="status=verified",
        ),
        db=db,
    )

    assert verified["success"] is True
    assert verified["count"] == 0


def test_duplicate_provider_coverage_returns_conflict(test_db):
    db, reviewer = test_db
    created = create_provider(db, reviewer)
    provider_id = created["provider"]["id"]

    country = Country(name="Duplicate Coverage Country")
    db.add(country)
    db.commit()
    db.refresh(country)

    payload = {
        "jurisdiction_level": "country",
        "location_id": country.id,
        "evidence_url": "https://evidence.test/duplicate",
    }

    first = review.admin_create_electricity_provider_coverage(
        provider_id=provider_id,
        request=make_request(reviewer.id),
        payload=payload,
        db=db,
    )

    assert first["success"] is True

    with pytest.raises(review.HTTPException) as exc:
        review.admin_create_electricity_provider_coverage(
            provider_id=provider_id,
            request=make_request(reviewer.id),
            payload=payload,
            db=db,
        )

    assert exc.value.status_code == 409
    assert db.query(ElectricityProviderCoverage).count() == 1
