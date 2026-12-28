from sqlalchemy import and_, or_

from backend.app.db.model import (
    Admin,
    Country,
    State,
    District,
    Taluka,
    Village,
    OfficerJurisdiction,
    OfficerHealthcareCapability,
)


LOCATION_FIELDS = (
    "country_id",
    "state_id",
    "district_id",
    "taluka_id",
    "village_id",
)


def resolve_complaint_geography(db, complaint):
    """
    Resolve and validate the complaint's geographic ancestry using database IDs.

    Returns a dictionary containing all known ancestor IDs, or None when the
    location is missing, invalid, or inconsistent.
    """
    supplied = {
        field: getattr(complaint, field, None)
        for field in LOCATION_FIELDS
    }

    deepest = next(
        (field for field in reversed(LOCATION_FIELDS) if supplied[field] is not None),
        None,
    )
    if deepest is None:
        return None

    geography = {
        "country_id": None,
        "state_id": None,
        "district_id": None,
        "taluka_id": None,
        "village_id": None,
    }

    if deepest == "village_id":
        row = (
            db.query(
                Village.id,
                Taluka.id,
                District.id,
                State.id,
                Country.id,
            )
            .join(Taluka, Village.taluka_id == Taluka.id)
            .join(District, Taluka.district_id == District.id)
            .join(State, District.state_id == State.id)
            .join(Country, State.country_id == Country.id)
            .filter(Village.id == supplied["village_id"])
            .one_or_none()
        )
        if row is None:
            return None

        (
            geography["village_id"],
            geography["taluka_id"],
            geography["district_id"],
            geography["state_id"],
            geography["country_id"],
        ) = row

    elif deepest == "taluka_id":
        row = (
            db.query(Taluka.id, District.id, State.id, Country.id)
            .join(District, Taluka.district_id == District.id)
            .join(State, District.state_id == State.id)
            .join(Country, State.country_id == Country.id)
            .filter(Taluka.id == supplied["taluka_id"])
            .one_or_none()
        )
        if row is None:
            return None

        (
            geography["taluka_id"],
            geography["district_id"],
            geography["state_id"],
            geography["country_id"],
        ) = row

    elif deepest == "district_id":
        row = (
            db.query(District.id, State.id, Country.id)
            .join(State, District.state_id == State.id)
            .join(Country, State.country_id == Country.id)
            .filter(District.id == supplied["district_id"])
            .one_or_none()
        )
        if row is None:
            return None

        (
            geography["district_id"],
            geography["state_id"],
            geography["country_id"],
        ) = row

    elif deepest == "state_id":
        row = (
            db.query(State.id, Country.id)
            .join(Country, State.country_id == Country.id)
            .filter(State.id == supplied["state_id"])
            .one_or_none()
        )
        if row is None:
            return None

        geography["state_id"], geography["country_id"] = row

    elif deepest == "country_id":
        row = (
            db.query(Country.id)
            .filter(Country.id == supplied["country_id"])
            .one_or_none()
        )
        if row is None:
            return None

        geography["country_id"] = row[0]

    # Every geographic ID supplied by the complaint must agree with the
    # ancestry resolved from its most-specific location ID.
    for field, supplied_id in supplied.items():
        if supplied_id is not None and geography[field] != supplied_id:
            return None

    return geography


def eligible_officers_for_complaint(
    db,
    complaint,
    department_id=None,
    profession=None,
    service=None,
):
    """
    Return officers with approved accounts and approved jurisdiction grants.

    When healthcare capability arguments are supplied, both profession and
    service are mandatory and must match an officer capability record.
    """
    department_id = (
        department_id
        if department_id is not None
        else getattr(complaint, "department_id", None)
    )

    if department_id is None:
        return []

    if (profession is None) != (service is None):
        return []

    geography = resolve_complaint_geography(db, complaint)
    if geography is None:
        return []

    grant_matches = []

    for level in ("country", "state", "district", "taluka", "village"):
        field = f"{level}_id"
        location_id = geography[field]

        if location_id is not None:
            grant_matches.append(
                and_(
                    OfficerJurisdiction.jurisdiction_level == level,
                    getattr(OfficerJurisdiction, field) == location_id,
                )
            )

    if not grant_matches:
        return []

    query = (
        db.query(Admin)
        .join(
            OfficerJurisdiction,
            OfficerJurisdiction.officer_id == Admin.id,
        )
        .filter(
            Admin.role == "officer",
            Admin.verification_status == "Approved",
            Admin.department_id == department_id,
            OfficerJurisdiction.approval_status == "approved",
            or_(*grant_matches),
        )
    )

    if profession is not None:
        query = (
            query.join(
                OfficerHealthcareCapability,
                OfficerHealthcareCapability.officer_id == Admin.id,
            )
            .filter(
                OfficerHealthcareCapability.profession == profession,
                OfficerHealthcareCapability.service == service,
            )
        )

    return query.distinct().order_by(Admin.id.asc()).all()


def officer_has_approved_jurisdiction(db, officer_id, complaint):
    """
    Check whether a specific officer has an approved grant covering
    the complaint's resolved geographic location.

    Uses geographic IDs and ancestry only. Legacy Admin geography
    is deliberately not consulted.
    """
    if officer_id is None or complaint is None:
        return False

    geography = resolve_complaint_geography(db, complaint)
    if geography is None:
        return False

    grant_matches = []

    for level in ("country", "state", "district", "taluka", "village"):
        field = f"{level}_id"
        location_id = geography[field]

        if location_id is not None:
            grant_matches.append(
                and_(
                    OfficerJurisdiction.jurisdiction_level == level,
                    getattr(OfficerJurisdiction, field) == location_id,
                )
            )

    if not grant_matches:
        return False

    return (
        db.query(OfficerJurisdiction.id)
        .filter(
            OfficerJurisdiction.officer_id == officer_id,
            OfficerJurisdiction.approval_status == "approved",
            or_(*grant_matches),
        )
        .first()
        is not None
    )
