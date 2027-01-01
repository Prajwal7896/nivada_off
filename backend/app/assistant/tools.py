import json
import logging
from typing import Any

from langchain_core.tools import StructuredTool
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request as StarletteRequest

from backend.app.assistant.schemas import (
    ComplaintDetailInput,
    ComplaintDraftInput,
    ComplaintListInput,
    GeographySearchInput,
    HealthcareSearchInput,
    ProviderLookupInput,
)
from backend.app.db.db import SessionLocal
from backend.app.db.model import (
    Complaint,
    HealthcarePrediction,
    User,
    Village,
    Taluka,
    District,
    State,
    Country,
)
from backend.app.dashboard.user.comp_store import get_complaint, get_user_complaints
from backend.app.geo import search_registration_geography
from backend.app.healthcare.api import eligible_hospitals
from backend.app.dashboard.user.user_complaints import user_electricity_provider_lookup

logger = logging.getLogger(__name__)
DISCOVERABLE_PREDICTION_STATES = {"completed", "manually_reviewed", "review_required"}


def _open_citizen_db(user_id: int) -> Session:
    db = SessionLocal()
    try:
        user = db.query(User).filter(
            User.id == user_id,
            User.role.ilike("citizen"),
        ).first()
        if user is None:
            raise PermissionError("Citizen account is no longer available.")
        return db
    except Exception:
        db.close()
        raise


def _my_location(user_id: int) -> dict[str, Any]:
    db = _open_citizen_db(user_id)
    try:
        user = db.query(User).filter(
            User.id == user_id,
            User.role.ilike("citizen"),
        ).first()

        if user is None:
            raise PermissionError("Citizen account is no longer available.")

        if user.village_id is None:
            return {
                "found": False,
                "status": "location_not_registered",
                "message": "No village is registered in your citizen profile.",
            }

        location = (
            db.query(
                Village.name,
                Taluka.name,
                District.name,
                State.name,
                Country.name,
            )
            .join(Taluka, Village.taluka_id == Taluka.id)
            .join(District, Taluka.district_id == District.id)
            .join(State, District.state_id == State.id)
            .join(Country, State.country_id == Country.id)
            .filter(Village.id == user.village_id)
            .first()
        )

        if location is None:
            return {
                "found": False,
                "status": "location_unavailable",
                "message": "Your registered village or its geography hierarchy could not be resolved.",
            }

        village, taluka, district, state, country = location

        return {
            "found": True,
            "status": "registered_location",
            "location": {
                "village": village,
                "taluka": taluka,
                "district": district,
                "state": state,
                "country": country,
                "full_path": f"{village}, {taluka}, {district}, {state}, {country}",
            },
            "source": "citizen_profile",
        }
    finally:
        db.close()


def _date(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _complaint_summary(item: dict[str, Any]) -> dict[str, Any]:
    complaint_id = int(item["id"])
    return {
        "id": complaint_id,
        "complaint_number": str(item.get("complaint_number") or f"CMP-{complaint_id:06d}"),
        "category": item.get("category"),
        "status": item.get("status"),
        "priority": item.get("priority"),
        "submitted_date": _date(item.get("submitted_date") or item.get("timestamp")),
    }


def _list_complaints(user_id: int, limit: int) -> dict[str, Any]:
    db = _open_citizen_db(user_id)
    try:
        items = get_user_complaints(db, user_id, limit=min(limit, 10), offset=0)
        return {"items": [_complaint_summary(item) for item in items], "count": len(items)}
    finally:
        db.close()


def _get_complaint(user_id: int, complaint_id: int) -> dict[str, Any]:
    db = _open_citizen_db(user_id)
    try:
        item = get_complaint(db, complaint_id, user_id)
        if item is None:
            return {"found": False, "message": "Complaint not found."}
        result = _complaint_summary(item)
        result.update({
            "department": item.get("department"),
            "ai_status": item.get("ai_status"),
            "water_subtype": item.get("water_subtype"),
            "electricity_subtype": item.get("electricity_subtype"),
            "electricity_subtype_status": item.get("electricity_subtype_status"),
            "electricity_review_required": item.get("electricity_review_required"),
            "electricity_review_reason": item.get("electricity_review_reason"),
            "waste_location_type": item.get("waste_location_type"),
            "waste_subtype": item.get("waste_subtype"),
            "waste_subtype_status": item.get("waste_subtype_status"),
            "healthcare_status": item.get("healthcare_status"),
        })
        return {"found": True, "complaint": result}
    finally:
        db.close()


def _search_geography(user_id: int, query: str) -> dict[str, Any]:
    db = _open_citizen_db(user_id)
    try:
        result = search_registration_geography(query.strip(), db)
        return {"results": [
            {"level": item["level"], "name": item["name"], "full_path": item["full_path"]}
            for item in result.get("results", [])[:8]
        ]}
    finally:
        db.close()


def _find_hospitals(user_id: int, complaint_id: int, limit: int) -> dict[str, Any]:
    db = _open_citizen_db(user_id)
    try:
        complaint = db.query(Complaint).filter(
            Complaint.id == complaint_id,
            Complaint.user_id == user_id,
        ).first()
        if complaint is None:
            return {"found": False, "message": "Complaint not found."}

        labels = {}
        prediction_statuses = {}
        for stage in ("profession", "service"):
            prediction = (
                db.query(HealthcarePrediction)
                .filter_by(complaint_id=complaint.id, model_stage=stage)
                .order_by(HealthcarePrediction.created_at.desc(), HealthcarePrediction.id.desc())
                .first()
            )
            if prediction is None or prediction.status not in DISCOVERABLE_PREDICTION_STATES or not prediction.label:
                return {
                    "found": True,
                    "status": "classification_unavailable",
                    "message": "Healthcare matching is not ready for this complaint.",
                }
            labels[stage] = prediction.label
            prediction_statuses[stage] = prediction.status

        is_provisional = any(
            prediction_statuses[stage] == "review_required"
            for stage in ("profession", "service")
        )
        items = eligible_hospitals(db, complaint, labels["profession"], labels["service"])
        normalized = [{
            "id": int(item["id"]),
            "name": item["name"],
            "address": item["address"],
            "service": item["service"],
            "availability": item["availability"],
            "rating": item["rating"],
            "distance_km": item["distance_km"],
        } for item in items[:min(limit, 10)]]
        return {
            "found": True,
            "profession": labels["profession"],
            "service": labels["service"],
            "profession_status": prediction_statuses["profession"],
            "service_status": prediction_statuses["service"],
            "is_provisional": is_provisional,
            "review_status": "pending_officer_review" if is_provisional else "reviewed",
            "items": normalized,
            "count": len(normalized),
        }
    finally:
        db.close()


def _electricity_provider(user_id: int, complaint_id: int) -> dict[str, Any]:
    db = _open_citizen_db(user_id)
    try:
        request = StarletteRequest({
            "type": "http",
            "method": "GET",
            "path": f"/api/user/complaints/{complaint_id}/electricity-provider",
            "headers": [],
            "query_string": b"",
            "session": {"user_id": user_id},
        })
        endpoint = getattr(user_electricity_provider_lookup, "__wrapped__", user_electricity_provider_lookup)
        result = endpoint(complaint_id=complaint_id, request=request, db=db)
        provider = result.get("provider") if isinstance(result, dict) else None
        if provider:
            result = {
                "success": True,
                "status": result.get("status"),
                "provider": {
                    key: provider.get(key)
                    for key in ("id", "name", "website_url", "customer_care_phone", "customer_care_email", "matched_coverage_levels")
                    if key in provider
                },
            }
        return result
    finally:
        db.close()


def _json(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def build_citizen_tools(user_id: int) -> list[StructuredTool]:
    """Create an allowlist bound to the identity derived from the session."""

    async def prepare_complaint_draft(
        description: str,
        address: str,
        waste_location_type: str | None = None,
    ) -> str:
        description = description.strip()
        address = address.strip()

        if not 10 <= len(description) <= 2000:
            return _json({
                "valid": False,
                "message": "Description must contain 10 to 2000 characters."
            })

        if not address or len(address) > 300:
            return _json({
                "valid": False,
                "message": "A valid address of at most 300 characters is required."
            })

        if waste_location_type not in (None, "Household", "Public Place"):
            return _json({
                "valid": False,
                "message": "Invalid waste location type."
            })

        return _json({
            "valid": True,
            "draft": {
                "description": description,
                "address": address,
                "waste_location_type": waste_location_type,
            },
            "requires_citizen_confirmation": True,
            "submitted": False,
        })

    async def get_my_location() -> str:
        return _json(await run_in_threadpool(_my_location, user_id))

    async def list_my_complaints(limit: int = 5) -> str:
        return _json(await run_in_threadpool(_list_complaints, user_id, limit))

    async def get_my_complaint(complaint_id: int) -> str:
        return _json(await run_in_threadpool(_get_complaint, user_id, complaint_id))

    async def search_civix_geography(query: str) -> str:
        return _json(await run_in_threadpool(_search_geography, user_id, query))

    async def find_hospitals_for_my_complaint(complaint_id: int, limit: int = 5) -> str:
        return _json(await run_in_threadpool(_find_hospitals, user_id, complaint_id, limit))

    async def get_verified_electricity_provider(complaint_id: int) -> str:
        return _json(await run_in_threadpool(_electricity_provider, user_id, complaint_id))

    return [
        StructuredTool.from_function(
            name="prepare_complaint_draft",
            description=(
                "Prepare a complaint draft from details explicitly provided by the citizen. "
                "This tool NEVER submits or saves a complaint. Ask for missing description "
                "or address. Only prepare a draft when both are available. "
                "The citizen must separately confirm submission in the frontend."
            ),
            coroutine=prepare_complaint_draft,
            args_schema=ComplaintDraftInput,
        ),
        StructuredTool.from_function(
            name="get_my_location",
            description=(
                "Read the authenticated citizen's registered village and full "
                "geographic jurisdiction from their profile. Use this when the "
                "citizen asks about their area or needs location context. "
                "This tool does not access GPS or change profile information."
            ),
            coroutine=get_my_location,
        ),
        StructuredTool.from_function(
            name="list_my_complaints",

            description="List a citizen's own recent complaint summaries when asked about their complaints or to identify a complaint.",
            coroutine=list_my_complaints,
            args_schema=ComplaintListInput,
        ),
        StructuredTool.from_function(
            name="get_my_complaint",
            description="Read details and current status of one complaint owned by the authenticated citizen. If the citizen gives a complaint number such as CMP-000196, extract its numeric ID (196) and pass that integer as complaint_id. Never guess an ID.",
            coroutine=get_my_complaint,
            args_schema=ComplaintDetailInput,
        ),
        StructuredTool.from_function(
            name="search_civix_geography",
            description="Search CIVIX's stored country, state, district, taluka, and village records by place name.",
            coroutine=search_civix_geography,
            args_schema=GeographySearchInput,
        ),
        StructuredTool.from_function(
            name="find_hospitals_for_my_complaint",
            description="Discover verified, available facilities matching an owned healthcare complaint. This does not assign a facility.",
            coroutine=find_hospitals_for_my_complaint,
            args_schema=HealthcareSearchInput,
        ),
        StructuredTool.from_function(
            name="get_verified_electricity_provider",
            description="Read the verified provider matched to an owned electricity complaint. This does not select or change a provider.",
            coroutine=get_verified_electricity_provider,
            args_schema=ProviderLookupInput,
        ),
    ]
