import asyncio
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from backend.app.db.db import Base
from backend.app.db.model import Admin, Department, OfficerHealthcareCapability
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

    department = Department(name="Health")
    db.add(department)
    db.flush()

    reviewer = Admin(
        username="test-admin",
        email="admin@test.local",
        password="test-hash",
        role="platform_admin",
        verification_status="approved",
    )
    officer = Admin(
        username="test-officer",
        email="officer@test.local",
        password="test-hash",
        role="officer",
        verification_status="approved",
        department_id=department.id,
    )
    db.add_all([reviewer, officer])
    db.commit()

    yield db, reviewer, officer

    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def make_request(admin_id, payload):
    body = json.dumps(payload).encode()
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/admin/officers/1/healthcare-capabilities",
        "raw_path": b"/api/admin/officers/1/healthcare-capabilities",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
        "client": ("testclient", 123),
        "server": ("testserver", 80),
        "session": {"admin_id": admin_id},
    }
    return Request(scope, receive)


def test_capability_update_triggers_assignment_retry(test_db, monkeypatch):
    db, reviewer, officer = test_db
    retry_calls = []

    def fake_retry(session, assigned_by=None):
        retry_calls.append((session, assigned_by))
        return [{"complaint_id": 123, "officer_id": officer.id}]

    monkeypatch.setattr(
        review,
        "retry_unassigned_manually_reviewed_complaints",
        fake_retry,
    )

    payload = {
        "capabilities": [{
            "profession": "Cardiologist & Cardiothoracic Surgeon",
            "service": "Appointment",
        }]
    }

    response = asyncio.run(
        review.update_officer_healthcare_capabilities(
            officer_id=officer.id,
            request=make_request(reviewer.id, payload),
            db=db,
        )
    )

    assert response["success"] is True
    assert response["reassigned_complaints"] == [
        {"complaint_id": 123, "officer_id": officer.id}
    ]
    assert len(retry_calls) == 1
    assert retry_calls[0] == (db, reviewer.id)

    saved = (
        db.query(OfficerHealthcareCapability)
        .filter_by(officer_id=officer.id)
        .all()
    )
    assert [(item.profession, item.service) for item in saved] == [
        ("Cardiologist & Cardiothoracic Surgeon", "Appointment")
    ]


def test_capability_update_rejects_invalid_pair(test_db, monkeypatch):
    db, reviewer, officer = test_db
    retry_calls = []

    monkeypatch.setattr(
        review,
        "retry_unassigned_manually_reviewed_complaints",
        lambda *args, **kwargs: retry_calls.append(True) or [],
    )

    payload = {
        "capabilities": [{
            "profession": "Invalid Profession",
            "service": "Appointment",
        }]
    }

    with pytest.raises(review.HTTPException) as exc:
        asyncio.run(
            review.update_officer_healthcare_capabilities(
                officer_id=officer.id,
                request=make_request(reviewer.id, payload),
                db=db,
            )
        )

    assert exc.value.status_code == 400
    assert retry_calls == []


def test_capability_update_requires_platform_admin(test_db):
    db, reviewer, officer = test_db
    reviewer.role = "officer"
    db.commit()

    payload = {
        "capabilities": [{
            "profession": "Cardiologist & Cardiothoracic Surgeon",
            "service": "Appointment",
        }]
    }

    with pytest.raises(review.HTTPException) as exc:
        asyncio.run(
            review.update_officer_healthcare_capabilities(
                officer_id=officer.id,
                request=make_request(reviewer.id, payload),
                db=db,
            )
        )

    assert exc.value.status_code == 403


