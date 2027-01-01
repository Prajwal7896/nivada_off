import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from backend.app.db.db import Base
from backend.app.db.model import (
    Admin,
    Department,
    Country,
    State,
    District,
    Taluka,
    Village,
    WasteDriver,
    OfficerJurisdiction,
)
from backend.app import geo
from backend.app.security.password import hash_password
from backend.app.waste import routes


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def sqlite_compatibility(connection, record):
        connection.create_function(
            "num_nonnulls",
            -1,
            lambda *values: sum(value is not None for value in values),
        )
        connection.execute("PRAGMA foreign_keys=ON")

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
def geography(db):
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

    return {
        "country": country,
        "state": state,
        "district": district,
        "taluka": taluka,
        "village": village,
    }


def make_driver(db, status="pending"):
    driver = WasteDriver(
        name="Test Waste Driver",
        email=f"driver-{status}-{db.query(WasteDriver).count()}@example.invalid",
        phone="9876543210",
        password="test-password-hash",
        verification_status=status,
    )
    db.add(driver)
    db.flush()
    return driver


def make_waste_officer(db):
    department = Department(name="Waste Management")
    db.add(department)
    db.flush()

    officer = Admin(
        username="waste-test-officer",
        email="waste-officer@example.invalid",
        password="test-password-hash",
        role="officer",
        verification_status="Approved",
        department_id=department.id,
    )
    db.add(officer)
    db.flush()
    return officer


def make_request(admin_id=None, driver_id=None, client_ip="testclient"):
    session = {}
    if admin_id is not None:
        session["admin_id"] = admin_id
    if driver_id is not None:
        session["driver_id"] = driver_id

    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/waste/test",
        "raw_path": b"/api/waste/test",
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": (client_ip, 1234),
        "session": session,
    })


@pytest.mark.parametrize(
    "level, expected_fields",
    [
        ("country", ("country_id",)),
        ("state", ("country_id", "state_id")),
        ("district", ("country_id", "state_id", "district_id")),
        ("taluka", ("country_id", "state_id", "district_id", "taluka_id")),
        (
            "village",
            ("country_id", "state_id", "district_id", "taluka_id", "village_id"),
        ),
    ],
)
def test_assign_driver_jurisdiction_builds_correct_hierarchy(
    db, geography, level, expected_fields
):
    driver = make_driver(db)
    selected = geography[level]

    routes._assign_driver_jurisdiction(
        driver,
        {
            "jurisdiction_level": level,
            "jurisdiction_id": selected.id,
        },
        db,
    )

    assert driver.jurisdiction_level == level

    actual_fields = (
        "country_id",
        "state_id",
        "district_id",
        "taluka_id",
        "village_id",
    )
    expected_ids = {
        "country_id": geography["country"].id,
        "state_id": geography["state"].id,
        "district_id": geography["district"].id,
        "taluka_id": geography["taluka"].id,
        "village_id": geography["village"].id,
    }

    for field in actual_fields:
        expected = expected_ids[field] if field in expected_fields else None
        assert getattr(driver, field) == expected


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"jurisdiction_level": "continent", "jurisdiction_id": 1},
        {"jurisdiction_level": "country", "jurisdiction_id": None},
        {"jurisdiction_level": "country", "jurisdiction_id": 0},
        {"jurisdiction_level": "country", "jurisdiction_id": -1},
        {"jurisdiction_level": "country", "jurisdiction_id": True},
        {"jurisdiction_level": "country", "jurisdiction_id": "invalid"},
        {"jurisdiction_level": "country", "jurisdiction_id": 999999},
    ],
)
def test_assign_driver_jurisdiction_rejects_invalid_selection(db, payload):
    driver = make_driver(db)

    with pytest.raises(HTTPException) as exc:
        routes._assign_driver_jurisdiction(driver, payload, db)

    assert exc.value.status_code == 400
    assert driver.jurisdiction_level is None
    assert driver.country_id is None


@pytest.mark.parametrize("level", ["country", "state", "district", "taluka", "village"])
def test_registration_saves_selected_jurisdiction_and_hierarchy(db, geography, level):
    routes.limiter.reset()
    result = asyncio.run(routes.register_waste_driver(
        request=make_request(client_ip=f"10.0.1.{list(geography).index(level) + 1}"),
        name="Register Test Driver",
        email=f"register-{level}@example.invalid",
        phone="9876543210",
        password="correct-horse-battery",
        confirm_password="correct-horse-battery",
        jurisdiction_level=level,
        jurisdiction_id=str(geography[level].id),
        license_number="",
        license_document=None,
        db=db,
    ))

    driver = db.get(WasteDriver, result["driver_id"])
    assert driver.jurisdiction_level == level
    assert driver.country_id == geography["country"].id
    assert driver.state_id == (geography["state"].id if level != "country" else None)
    assert driver.district_id == (geography["district"].id if level in {"district", "taluka", "village"} else None)
    assert driver.taluka_id == (geography["taluka"].id if level in {"taluka", "village"} else None)
    assert driver.village_id == (geography["village"].id if level == "village" else None)


@pytest.mark.parametrize(
    "level, geography_id",
    [("", ""), ("continent", "1"), ("country", "999999"), ("country", "1.5")],
)
def test_registration_rejects_invalid_jurisdiction_without_creating_driver(db, level, geography_id):
    with pytest.raises(HTTPException) as exc:
        routes.limiter.reset()
        asyncio.run(routes.register_waste_driver(
            request=make_request(client_ip=f"10.0.2.{abs(hash((level, geography_id))) % 200 + 1}"),
            name="Register Test Driver",
            email="register-invalid@example.invalid",
            phone="9876543210",
            password="correct-horse-battery",
            confirm_password="correct-horse-battery",
            jurisdiction_level=level,
            jurisdiction_id=geography_id,
            license_number="",
            license_document=None,
            db=db,
        ))

    assert exc.value.status_code == 400
    assert db.query(WasteDriver).filter_by(email="register-invalid@example.invalid").first() is None


def test_registration_geography_search_returns_all_five_levels(db, geography):
    for item in geography.values():
        item.name = "Searchable Match"
    db.flush()

    response = geo.search_registration_geography("Search", db)

    assert {item["level"] for item in response["results"]} == {
        "country", "state", "district", "taluka", "village"
    }
    village = next(item for item in response["results"] if item["level"] == "village")
    assert village["full_path"] == (
        "Searchable Match, Searchable Match, Searchable Match, "
        "Searchable Match, Searchable Match"
    )


@pytest.mark.parametrize("status", ["pending", "rejected"])
def test_driver_login_rejects_unapproved_accounts(db, status):
    driver = make_driver(db, status=status)
    driver.password = hash_password("correct-password")
    db.flush()
    routes.limiter.reset()
    request = make_request(client_ip="10.0.3.1")

    with pytest.raises(HTTPException) as exc:
        routes.login_waste_driver(
            request=request,
            email=driver.email,
            password="correct-password",
            db=db,
        )

    assert exc.value.status_code == 403
    assert request.session == {}


def test_driver_login_sets_driver_only_session_when_approved(db):
    driver = make_driver(db, status="approved")
    driver.password = hash_password("correct-password")
    db.flush()
    routes.limiter.reset()
    request = make_request(admin_id=12345, client_ip="10.0.3.2")

    response = routes.login_waste_driver(
        request=request,
        email=driver.email,
        password="correct-password",
        db=db,
    )

    assert response.status_code == 303
    assert request.session == {"driver_id": driver.id}


def test_driver_auth_endpoints_are_rate_limited(db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from slowapi import _rate_limit_exceeded_handler
    from slowapi.errors import RateLimitExceeded
    from backend.app.db.db import get_db

    routes.limiter.reset()
    test_app = FastAPI()
    test_app.state.limiter = routes.limiter
    test_app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    test_app.include_router(routes.router)
    test_app.dependency_overrides[get_db] = lambda: db

    client = TestClient(test_app)
    try:
        login_statuses = [
            client.post(
                "/waste/driver/login",
                data={"email": "nobody@example.invalid", "password": "wrong-password"},
            ).status_code
            for _ in range(6)
        ]
        assert login_statuses[:5] == [401, 401, 401, 401, 401]
        assert login_statuses[5] == 429

        routes.limiter.reset()
        register_statuses = [
            client.post(
                "/waste/driver/register",
                data={
                    "name": "Rate Limited Driver",
                    "email": "ratelimit@example.invalid",
                    "phone": "9876543210",
                    "password": "correct-horse-battery",
                    "confirm_password": "correct-horse-battery",
                    "jurisdiction_level": "",
                    "jurisdiction_id": "",
                },
            ).status_code
            for _ in range(6)
        ]
        assert register_statuses[:5] == [400, 400, 400, 400, 400]
        assert register_statuses[5] == 429
    finally:
        routes.limiter.reset()


def test_driver_logout_clears_session():
    request = make_request(driver_id=42)
    response = routes.logout_waste_driver(request)
    assert response.status_code == 303
    assert request.session == {}


def test_officer_login_does_not_authenticate_driver_account(db):
    from backend.app.auth.officer.officer_login import officer_login

    driver = make_driver(db, status="approved")
    driver.password = hash_password("correct-password")
    db.flush()

    response = officer_login(
        request=make_request(),
        email=driver.email,
        password="correct-password",
        db=db,
    )

    assert response.status_code == 303
    assert response.headers["location"].endswith("?error=invalid")


def test_approval_requires_jurisdiction(db):
    officer = make_waste_officer(db)
    driver = make_driver(db)

    with pytest.raises(HTTPException) as exc:
        routes.decide_waste_driver(
            driver_id=driver.id,
            request=make_request(admin_id=officer.id),
            payload={"action": "approve"},
            db=db,
        )

    assert exc.value.status_code == 400
    db.refresh(driver)
    assert driver.verification_status == "pending"
    assert driver.jurisdiction_level is None


def test_approval_keeps_registration_selected_jurisdiction(db, geography):
    officer = make_waste_officer(db)
    driver = make_driver(db)
    routes._assign_driver_jurisdiction(driver, {
        "jurisdiction_level": "district",
        "jurisdiction_id": geography["district"].id,
    }, db)
    db.flush()

    response = routes.decide_waste_driver(
        driver_id=driver.id,
        request=make_request(admin_id=officer.id),
        payload={"action": "approve", "jurisdiction_level": "country", "jurisdiction_id": 999999},
        db=db,
    )

    assert response["verification_status"] == "approved"
    assert driver.jurisdiction_level == "district"
    assert (driver.country_id, driver.state_id, driver.district_id) == (
        geography["country"].id, geography["state"].id, geography["district"].id
    )
    assert driver.taluka_id is None
    assert driver.village_id is None


def test_rejection_does_not_require_jurisdiction(db):
    officer = make_waste_officer(db)
    driver = make_driver(db)

    response = routes.decide_waste_driver(
        driver_id=driver.id,
        request=make_request(admin_id=officer.id),
        payload={"action": "reject", "remarks": "Test rejection"},
        db=db,
    )

    assert response["verification_status"] == "rejected"
    assert response["jurisdiction_level"] is None

    db.refresh(driver)
    assert driver.verification_status == "rejected"
    assert driver.reviewed_by_admin_id == officer.id
    assert driver.review_remarks == "Test rejection"
    assert driver.jurisdiction_level is None


def test_review_queue_returns_registration_jurisdiction_path(db, geography):
    officer = make_waste_officer(db)
    driver = make_driver(db)
    routes._assign_driver_jurisdiction(driver, {
        "jurisdiction_level": "taluka",
        "jurisdiction_id": geography["taluka"].id,
    }, db)

    response = routes.waste_driver_review_queue(make_request(admin_id=officer.id), db)
    application = next(item for item in response["drivers"] if item["id"] == driver.id)
    assert application["jurisdiction_level"] == "taluka"
    assert application["jurisdiction_name"] == "Test Taluka"
    assert application["jurisdiction_full_path"] == "Test Country, Test State, Test District, Test Taluka"
    assert application["jurisdiction_path"] == [
        "Test Country", "Test State", "Test District", "Test Taluka"
    ]


def test_driver_profile_returns_assigned_jurisdiction_path(db, geography):
    driver = make_driver(db, status="approved")

    routes._assign_driver_jurisdiction(
        driver,
        {
            "jurisdiction_level": "village",
            "jurisdiction_id": geography["village"].id,
        },
        db,
    )
    db.commit()

    response = routes.waste_driver_profile(
        request=make_request(driver_id=driver.id),
        db=db,
    )

    assert response["assigned_jurisdiction"] == {
        "level": "village",
        "name": "Test Village",
        "path": [
            "Test Country",
            "Test State",
            "Test District",
            "Test Taluka",
            "Test Village",
        ],
    }


def test_driver_profile_rejects_unapproved_driver(db):
    driver = make_driver(db, status="pending")

    with pytest.raises(HTTPException) as exc:
        routes.waste_driver_profile(
            request=make_request(driver_id=driver.id),
            db=db,
        )

    assert exc.value.status_code == 403


def test_driver_location_requires_authenticated_driver(db):
    with pytest.raises(HTTPException) as exc:
        routes.update_waste_driver_location(
            request=make_request(),
            payload={
                "latitude": 19.076,
                "longitude": 72.8777,
                "accuracy": 10,
            },
            db=db,
        )

    assert exc.value.status_code == 401


def test_driver_location_rejects_unapproved_driver(db):
    driver = make_driver(db, status="pending")

    with pytest.raises(HTTPException) as exc:
        routes.update_waste_driver_location(
            request=make_request(driver_id=driver.id),
            payload={
                "latitude": 19.076,
                "longitude": 72.8777,
                "accuracy": 10,
            },
            db=db,
        )

    assert exc.value.status_code == 403


def test_driver_location_saves_valid_coordinates(db):
    driver = make_driver(db, status="approved")

    response = routes.update_waste_driver_location(
        request=make_request(driver_id=driver.id),
        payload={
            "latitude": 19.076,
            "longitude": 72.8777,
            "accuracy": 12.5,
        },
        db=db,
    )

    db.refresh(driver)

    assert response["success"] is True
    assert driver.current_latitude == pytest.approx(19.076)
    assert driver.current_longitude == pytest.approx(72.8777)
    assert driver.gps_accuracy_m == pytest.approx(12.5)
    assert driver.gps_updated_at is not None
    assert response["gps_updated_at"]


def test_driver_location_stop_clears_last_shared_position(db):
    driver = make_driver(db, status="approved")
    driver.current_latitude = 19.076
    driver.current_longitude = 72.8777
    driver.gps_accuracy_m = 10
    driver.gps_updated_at = datetime.utcnow()
    db.flush()

    response = routes.update_waste_driver_location(
        request=make_request(driver_id=driver.id),
        payload={"action": "stop"},
        db=db,
    )

    db.refresh(driver)
    assert response["success"] is True
    assert driver.current_latitude is None
    assert driver.current_longitude is None
    assert driver.gps_accuracy_m is None
    assert driver.gps_updated_at is None


@pytest.mark.parametrize(
    "payload",
    [
        {"latitude": 91, "longitude": 72, "accuracy": 10},
        {"latitude": -91, "longitude": 72, "accuracy": 10},
        {"latitude": 19, "longitude": 181, "accuracy": 10},
        {"latitude": 19, "longitude": -181, "accuracy": 10},
        {"latitude": 19, "longitude": 72, "accuracy": 0},
        {"latitude": 19, "longitude": 72, "accuracy": -1},
        {"latitude": 19, "longitude": 72, "accuracy": 10001},
        {"latitude": True, "longitude": 72, "accuracy": 10},
        {"latitude": 19, "longitude": False, "accuracy": 10},
        {"latitude": 19, "longitude": 72, "accuracy": True},
        {"latitude": float("nan"), "longitude": 72, "accuracy": 10},
        {"latitude": 19, "longitude": float("inf"), "accuracy": 10},
        {"latitude": 19, "longitude": 72, "accuracy": float("nan")},
        {"latitude": 19, "accuracy": 10},
    ],
)
def test_driver_location_rejects_invalid_gps_payload(db, payload):
    driver = make_driver(db, status="approved")

    with pytest.raises(HTTPException) as exc:
        routes.update_waste_driver_location(
            request=make_request(driver_id=driver.id),
            payload=payload,
            db=db,
        )

    assert exc.value.status_code == 400
    assert driver.current_latitude is None
    assert driver.current_longitude is None
    assert driver.gps_updated_at is None


def add_monitoring_grant(db, officer, level, geography_id, status="approved"):
    grant = OfficerJurisdiction(
        officer_id=officer.id,
        jurisdiction_level=level,
        **{f"{level}_id": geography_id},
        approval_status=status,
    )
    db.add(grant)
    db.flush()
    return grant


def assign_monitoring_driver(db, geography, name, email_suffix):
    driver = make_driver(db, status="approved")
    driver.name = name
    driver.email = f"monitor-{email_suffix}@example.invalid"

    routes._assign_driver_jurisdiction(
        driver,
        {
            "jurisdiction_level": "village",
            "jurisdiction_id": geography["village"].id,
        },
        db,
    )
    db.flush()
    return driver


def test_monitoring_returns_only_drivers_in_approved_jurisdiction(db, geography):
    officer = make_waste_officer(db)
    add_monitoring_grant(
        db, officer, "village", geography["village"].id
    )

    matching = assign_monitoring_driver(
        db, geography, "Matching Driver", "matching"
    )

    # A sibling village is outside the officer's village grant.
    sibling = Village(
        name="Outside Village",
        taluka_id=geography["taluka"].id,
    )
    db.add(sibling)
    db.flush()

    outside = make_driver(db, status="approved")
    outside.email = "monitor-outside@example.invalid"
    routes._assign_driver_jurisdiction(
        outside,
        {
            "jurisdiction_level": "village",
            "jurisdiction_id": sibling.id,
        },
        db,
    )
    db.flush()

    now = datetime.utcnow()
    matching.current_latitude = 19.076
    matching.current_longitude = 72.8777
    matching.gps_accuracy_m = 10
    matching.gps_updated_at = now - timedelta(seconds=30)
    db.commit()

    response = routes.waste_driver_monitoring(
        request=make_request(admin_id=officer.id),
        db=db,
    )

    assert len(response["drivers"]) == 1
    result = response["drivers"][0]
    assert result["id"] == matching.id
    assert result["name"] == "Matching Driver"
    assert result["status"] == "active"
    assert result["location"] == {
        "latitude": 19.076,
        "longitude": 72.8777,
        "accuracy_m": 10,
    }
    assert result["jurisdiction_path"] == [
        "Test Country",
        "Test State",
        "Test District",
        "Test Taluka",
        "Test Village",
    ]
    assert outside.id not in [item["id"] for item in response["drivers"]]


@pytest.mark.parametrize("level", ["country", "state", "district", "taluka", "village"])
def test_monitoring_grants_cover_only_matching_jurisdiction_level(db, geography, level):
    officer = make_waste_officer(db)
    selected = geography[level]
    routes._assign_driver_jurisdiction(
        (matching := make_driver(db, status="approved")),
        {"jurisdiction_level": level, "jurisdiction_id": selected.id},
        db,
    )

    model_parents = {
        "country": (Country, {}),
        "state": (State, {"country_id": geography["country"].id}),
        "district": (District, {"state_id": geography["state"].id}),
        "taluka": (Taluka, {"district_id": geography["district"].id}),
        "village": (Village, {"taluka_id": geography["taluka"].id}),
    }
    model, parents = model_parents[level]
    sibling = model(name=f"Outside {level}", **parents)
    db.add(sibling)
    db.flush()

    outside = make_driver(db, status="approved")
    routes._assign_driver_jurisdiction(
        outside,
        {"jurisdiction_level": level, "jurisdiction_id": sibling.id},
        db,
    )
    add_monitoring_grant(db, officer, level, selected.id)
    db.flush()

    response = routes.waste_driver_monitoring(
        request=make_request(admin_id=officer.id),
        db=db,
    )

    assert [driver["id"] for driver in response["drivers"]] == [matching.id]


def test_monitoring_ignores_pending_jurisdiction_grants(db, geography):
    officer = make_waste_officer(db)
    add_monitoring_grant(
        db,
        officer,
        "village",
        geography["village"].id,
        status="pending",
    )
    assign_monitoring_driver(db, geography, "Pending Grant Driver", "pending")

    response = routes.waste_driver_monitoring(
        request=make_request(admin_id=officer.id),
        db=db,
    )

    assert response["drivers"] == []
    assert "No approved monitoring jurisdiction" in response["message"]


def test_monitoring_rejects_unauthenticated_officer(db):
    with pytest.raises(HTTPException) as exc:
        routes.waste_driver_monitoring(
            request=make_request(),
            db=db,
        )

    assert exc.value.status_code == 403


def test_monitoring_rejects_non_waste_management_officer(db):
    officer = make_waste_officer(db)
    department = db.query(Department).filter(
        Department.id == officer.department_id
    ).first()
    department.name = "Public Health"
    db.flush()

    with pytest.raises(HTTPException) as exc:
        routes.waste_driver_monitoring(
            request=make_request(admin_id=officer.id),
            db=db,
        )

    assert exc.value.status_code == 403


def test_monitoring_hides_stale_and_offline_coordinates(db, geography):
    officer = make_waste_officer(db)
    add_monitoring_grant(
        db, officer, "village", geography["village"].id
    )

    active = assign_monitoring_driver(db, geography, "Active Driver", "active")
    stale = assign_monitoring_driver(db, geography, "Stale Driver", "stale")
    offline = assign_monitoring_driver(db, geography, "Offline Driver", "offline")

    now = datetime.utcnow()

    for driver in (active, stale, offline):
        driver.current_latitude = 19.076
        driver.current_longitude = 72.8777
        driver.gps_accuracy_m = 10

    active.gps_updated_at = now - timedelta(seconds=30)
    stale.gps_updated_at = now - timedelta(minutes=5)
    offline.gps_updated_at = now - timedelta(minutes=20)

    db.commit()

    response = routes.waste_driver_monitoring(
        request=make_request(admin_id=officer.id),
        db=db,
    )

    by_id = {item["id"]: item for item in response["drivers"]}

    assert by_id[active.id]["status"] == "active"
    assert by_id[active.id]["location"] is not None

    assert by_id[stale.id]["status"] == "stale"
    assert by_id[stale.id]["location"] is None

    assert by_id[offline.id]["status"] == "offline"
    assert by_id[offline.id]["location"] is None


def test_monitoring_uses_server_time_boundaries_and_hides_inaccurate_locations(db, geography):
    officer = make_waste_officer(db)
    add_monitoring_grant(db, officer, "village", geography["village"].id)
    drivers = {
        "active": assign_monitoring_driver(db, geography, "At active boundary", "boundary-active"),
        "stale": assign_monitoring_driver(db, geography, "Stale boundary", "boundary-stale"),
        "stale_last_minute": assign_monitoring_driver(db, geography, "Stale last minute", "boundary-last"),
        "offline": assign_monitoring_driver(db, geography, "Offline boundary", "boundary-offline"),
        "no_update": assign_monitoring_driver(db, geography, "No update", "boundary-none"),
        "poor_accuracy": assign_monitoring_driver(db, geography, "Poor accuracy", "boundary-poor"),
    }
    now = datetime.utcnow()
    for driver in drivers.values():
        driver.current_latitude = 19.076
        driver.current_longitude = 72.8777
        driver.gps_accuracy_m = 10
    drivers["active"].gps_updated_at = now - timedelta(seconds=119)
    drivers["stale"].gps_updated_at = now - timedelta(seconds=121)
    drivers["stale_last_minute"].gps_updated_at = now - timedelta(seconds=899)
    drivers["offline"].gps_updated_at = now - timedelta(seconds=901)
    drivers["poor_accuracy"].gps_updated_at = now - timedelta(seconds=30)
    drivers["poor_accuracy"].gps_accuracy_m = 51
    db.commit()

    response = routes.waste_driver_monitoring(
        request=make_request(admin_id=officer.id),
        db=db,
    )
    by_id = {driver["id"]: driver for driver in response["drivers"]}

    assert by_id[drivers["active"].id]["status"] == "active"
    assert by_id[drivers["active"].id]["location"] is not None
    assert by_id[drivers["stale"].id]["status"] == "stale"
    assert by_id[drivers["stale_last_minute"].id]["status"] == "stale"
    assert by_id[drivers["offline"].id]["status"] == "offline"
    assert by_id[drivers["no_update"].id]["status"] == "offline"
    assert by_id[drivers["poor_accuracy"].id]["status"] == "active"
    assert by_id[drivers["poor_accuracy"].id]["location"] is None


def test_monitoring_returns_empty_when_officer_has_no_grants(db, geography):
    officer = make_waste_officer(db)
    assign_monitoring_driver(db, geography, "Unassigned Scope Driver", "no-grant")

    response = routes.waste_driver_monitoring(
        request=make_request(admin_id=officer.id),
        db=db,
    )

    assert response["drivers"] == []
    assert response["message"] == (
        "No approved monitoring jurisdiction is assigned."
    )
