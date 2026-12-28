
import json
import logging

import anyio
from fastapi import APIRouter, Depends, HTTPException
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from backend.app.db.db import get_db
from backend.app.db.model import (
    Country,
    State,
    District,
    Taluka,
    Village,
    Department,
)
from backend.app.db import redis_client as redis_store


router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)

CACHE_TTL = 3600
CACHE_VERSION = "v2"


async def _redis_set(redis, key: str, value: str):
    await redis.set(key, value, ex=CACHE_TTL)


def get_cached_data(cache_key: str, db_loader):
    """
    Read data from Redis first.
    If Redis misses or fails, fetch data from PostgreSQL.
    Cache the PostgreSQL result when Redis is available.
    """

    versioned_key = f"geo:{CACHE_VERSION}:{cache_key}"

    redis = redis_store.redis_client

    if redis is not None:
        try:
            cached_data = anyio.from_thread.run(
                redis.get,
                versioned_key,
            )

            # Check against None so an empty JSON list is also a valid cache hit.
            if cached_data is not None:
                try:
                    return json.loads(cached_data)
                except (json.JSONDecodeError, TypeError):
                    logger.warning(
                        "Invalid Redis cache for key: %s",
                        versioned_key,
                    )

        except RedisError:
            logger.exception(
                "Redis read failed for key: %s",
                versioned_key,
            )
        except RuntimeError:
            logger.exception(
                "Redis read execution failed for key: %s",
                versioned_key,
            )

    # PostgreSQL fallback
    data = db_loader()

    if redis is not None:
        try:
            serialized_data = json.dumps(data)

            anyio.from_thread.run(
                _redis_set,
                redis,
                versioned_key,
                serialized_data,
            )

        except RedisError:
            logger.exception(
                "Redis write failed for key: %s",
                versioned_key,
            )
        except RuntimeError:
            logger.exception(
                "Redis write execution failed for key: %s",
                versioned_key,
            )

    return data


@router.get("/departments")
def get_departments(db: Session = Depends(get_db)):
    return get_cached_data(
        "departments",
        lambda: [
            {"id": item.id, "name": item.name}
            for item in db.query(Department)
            .order_by(Department.name)
            .all()
        ],
    )


@router.get("/countries")
def get_countries(db: Session = Depends(get_db)):
    return get_cached_data(
        "countries",
        lambda: [
            {"id": item.id, "name": item.name}
            for item in db.query(Country)
            .order_by(Country.name)
            .all()
        ],
    )


@router.get("/states/{country_id}")
def get_states(country_id: int, db: Session = Depends(get_db)):
    return get_cached_data(
        f"states:{country_id}",
        lambda: [
            {"id": item.id, "name": item.name}
            for item in db.query(State)
            .filter(State.country_id == country_id)
            .order_by(State.name)
            .all()
        ],
    )


@router.get("/districts/{state_id}")
def get_districts(state_id: int, db: Session = Depends(get_db)):
    return get_cached_data(
        f"districts:{state_id}",
        lambda: [
            {"id": item.id, "name": item.name}
            for item in db.query(District)
            .filter(District.state_id == state_id)
            .order_by(District.name)
            .all()
        ],
    )


@router.get("/talukas/{district_id}")
def get_talukas(district_id: int, db: Session = Depends(get_db)):
    return get_cached_data(
        f"talukas:{district_id}",
        lambda: [
            {"id": item.id, "name": item.name}
            for item in db.query(Taluka)
            .filter(Taluka.district_id == district_id)
            .order_by(Taluka.name)
            .all()
        ],
    )


@router.get("/villages/{taluka_id}")
def get_villages(taluka_id: int, db: Session = Depends(get_db)):
    return get_cached_data(
        f"villages:{taluka_id}",
        lambda: [
            {"id": item.id, "name": item.name}
            for item in db.query(Village)
            .filter(Village.taluka_id == taluka_id)
            .order_by(Village.name)
            .all()
        ],
    )

@router.get("/geography/search")
def search_registration_geography(q: str, db: Session = Depends(get_db)):
    """
    Public, bounded geography search for registration forms.
    Returns database IDs and the complete known ancestry for each result.
    """
    term = (q or "").strip()
    if len(term) < 2 or len(term) > 100:
        raise HTTPException(
            status_code=422,
            detail="Search text must contain between 2 and 100 characters.",
        )

    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    results = []

    for item in (
        db.query(Country)
        .filter(Country.name.ilike(pattern, escape="\\"))
        .order_by(Country.name)
        .limit(10)
        .all()
    ):
        results.append({
            "id": item.id,
            "level": "country",
            "name": item.name,
            "country_id": item.id,
            "state_id": None,
            "district_id": None,
            "taluka_id": None,
            "village_id": None,
            "country_name": item.name,
            "state_name": None,
            "district_name": None,
            "taluka_name": None,
            "village_name": None,
            "full_path": item.name,
        })

    for state, country in (
        db.query(State, Country)
        .join(Country, State.country_id == Country.id)
        .filter(State.name.ilike(pattern, escape="\\"))
        .order_by(Country.name, State.name)
        .limit(10)
        .all()
    ):
        results.append({
            "id": state.id,
            "level": "state",
            "name": state.name,
            "country_id": country.id,
            "state_id": state.id,
            "district_id": None,
            "taluka_id": None,
            "village_id": None,
            "country_name": country.name,
            "state_name": state.name,
            "district_name": None,
            "taluka_name": None,
            "village_name": None,
            "full_path": f"{state.name}, {country.name}",
        })

    for district, state, country in (
        db.query(District, State, Country)
        .join(State, District.state_id == State.id)
        .join(Country, State.country_id == Country.id)
        .filter(District.name.ilike(pattern, escape="\\"))
        .order_by(Country.name, State.name, District.name)
        .limit(10)
        .all()
    ):
        results.append({
            "id": district.id,
            "level": "district",
            "name": district.name,
            "country_id": country.id,
            "state_id": state.id,
            "district_id": district.id,
            "taluka_id": None,
            "village_id": None,
            "country_name": country.name,
            "state_name": state.name,
            "district_name": district.name,
            "taluka_name": None,
            "village_name": None,
            "full_path": f"{district.name}, {state.name}, {country.name}",
        })

    for taluka, district, state, country in (
        db.query(Taluka, District, State, Country)
        .join(District, Taluka.district_id == District.id)
        .join(State, District.state_id == State.id)
        .join(Country, State.country_id == Country.id)
        .filter(Taluka.name.ilike(pattern, escape="\\"))
        .order_by(Country.name, State.name, District.name, Taluka.name)
        .limit(10)
        .all()
    ):
        results.append({
            "id": taluka.id,
            "level": "taluka",
            "name": taluka.name,
            "country_id": country.id,
            "state_id": state.id,
            "district_id": district.id,
            "taluka_id": taluka.id,
            "village_id": None,
            "country_name": country.name,
            "state_name": state.name,
            "district_name": district.name,
            "taluka_name": taluka.name,
            "village_name": None,
            "full_path": f"{taluka.name}, {district.name}, {state.name}, {country.name}",
        })

    for village, taluka, district, state, country in (
        db.query(Village, Taluka, District, State, Country)
        .join(Taluka, Village.taluka_id == Taluka.id)
        .join(District, Taluka.district_id == District.id)
        .join(State, District.state_id == State.id)
        .join(Country, State.country_id == Country.id)
        .filter(Village.name.ilike(pattern, escape="\\"))
        .order_by(
            Country.name, State.name, District.name, Taluka.name, Village.name
        )
        .limit(10)
        .all()
    ):
        results.append({
            "id": village.id,
            "level": "village",
            "name": village.name,
            "country_id": country.id,
            "state_id": state.id,
            "district_id": district.id,
            "taluka_id": taluka.id,
            "village_id": village.id,
            "country_name": country.name,
            "state_name": state.name,
            "district_name": district.name,
            "taluka_name": taluka.name,
            "village_name": village.name,
            "full_path": (
                f"{village.name}, {taluka.name}, {district.name}, "
                f"{state.name}, {country.name}"
            ),
        })

    results.sort(key=lambda item: (item["full_path"].casefold(), item["level"]))
    return {"results": results[:50]}
