from fastapi import APIRouter, Depends, Request, HTTPException
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from sqlalchemy import text, func
from pathlib import Path
import json

from backend.app.db.db import get_db
from backend.app.db.model import (
    Complaint,
    ComplaintCategory,
    Country,
    State,
    District,
    Taluka,
    Village,
    Department
)
from backend.app.db.cache import cache_complaint_response

router = APIRouter()
BASE_DIR = Path(__file__).resolve().parents[4]
FRONTEND_DIR = BASE_DIR / "frontend"

templates = Jinja2Templates(
    directory=str(FRONTEND_DIR)
)


@router.get("/user/map")
def user_map(request: Request):
    return templates.TemplateResponse(
        request,
        "user/map.html"
    )

def get_current_user(request: Request):
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="User not authenticated"
        )

    return user_id


@router.get("/api/user/options")
def get_filter_options(
    request: Request,
    db: Session = Depends(get_db)
):
    get_current_user(request)

    categories = (
        db.query(ComplaintCategory)
        .order_by(ComplaintCategory.name.asc())
        .all()
    )

    statuses = (
        db.query(Complaint.status)
        .filter(Complaint.status.isnot(None))
        .distinct()
        .order_by(Complaint.status.asc())
        .all()
    )

    priorities = (
        db.query(Complaint.priority)
        .filter(Complaint.priority.isnot(None))
        .distinct()
        .order_by(Complaint.priority.asc())
        .all()
    )

    return {
        "categories": [
            {
                "id": category.id,
                "name": category.name
            }
            for category in categories
        ],
        "statuses": [
            row[0]
            for row in statuses
        ],
        "priorities": [
            row[0]
            for row in priorities
        ]
    }
@router.get("/api/user/geography/location")
def get_geography_location(
    country_id: int | None = None,
    state_id: int | None = None,
    district_id: int | None = None,
    taluka_id: int | None = None,
    village_id: int | None = None,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    selections = [
        (village_id, "v.id", Village, "village", 13),
        (taluka_id, "v.taluka_id", Taluka, "taluka", 11),
        (district_id, "t.district_id", District, "district", 10),
        (state_id, "d.state_id", State, "state", 7),
        (country_id, "s.country_id", Country, "country", 5),
    ]

    for selected_id, filter_column, model, level, zoom in selections:
        if selected_id is None:
            continue

        location = db.query(model).filter(
            model.id == selected_id
        ).first()

        # India navigation must not depend on Maharashtra-only village data.
        if level == "country" and location and location.name.casefold() == "india":
            return {
                "latitude": 22.0,
                "longitude": 82.5,
                "bounds": [
                    [6.5, 68.0],
                    [37.5, 97.5]
                ],
                "zoom": 5,
                "level": "country",
                "name": "India"
            }

        # Maharashtra navigation must cover the entire state.
        if level == "state" and location and location.name.casefold() == "maharashtra":
            return {
                "latitude": 19.5,
                "longitude": 76.0,
                "bounds": [
                    [15.6, 72.6],
                    [22.1, 80.9]
                ],
                "zoom": 6,
                "level": "state",
                "name": "Maharashtra"
            }

        result = db.execute(
            text(f"""
                SELECT
                    ST_Y(ST_Centroid(ST_Collect(v.geometry))) AS latitude,
                    ST_X(ST_Centroid(ST_Collect(v.geometry))) AS longitude,
                    ST_YMin(ST_Extent(v.geometry)) AS south,
                    ST_XMin(ST_Extent(v.geometry)) AS west,
                    ST_YMax(ST_Extent(v.geometry)) AS north,
                    ST_XMax(ST_Extent(v.geometry)) AS east
                FROM villages v
                JOIN talukas t ON v.taluka_id = t.id
                JOIN districts d ON t.district_id = d.id
                JOIN states s ON d.state_id = s.id
                WHERE {filter_column} = :selected_id
                  AND v.geometry IS NOT NULL
                  AND ST_XMin(Box3D(v.geometry)) >= -180
                  AND ST_XMax(Box3D(v.geometry)) <= 180
                  AND ST_YMin(Box3D(v.geometry)) >= -90
                  AND ST_YMax(Box3D(v.geometry)) <= 90
            """),
            {"selected_id": selected_id}
        ).mappings().first()

        if (
            not result
            or result["latitude"] is None
            or result["longitude"] is None
            or result["south"] is None
            or result["west"] is None
            or result["north"] is None
            or result["east"] is None
        ):
            raise HTTPException(
                status_code=404,
                detail=f"{level.title()} geometry not available"
            )

        return {
            "latitude": float(result["latitude"]),
            "longitude": float(result["longitude"]),
            "bounds": [
                [float(result["south"]), float(result["west"])],
                [float(result["north"]), float(result["east"])]
            ],
            "zoom": zoom,
            "level": level,
            "name": location.name if location else ""
        }

    return {
        "latitude": 20.5937,
        "longitude": 78.9629,
        "bounds": None,
        "zoom": 5,
        "level": "world",
        "name": "All Locations"
    }



@router.get("/api/user/geography/search")
def search_user_geography(
    request: Request,
    q: str,
    db: Session = Depends(get_db)
):
    get_current_user(request)

    query_text = q.strip()

    if len(query_text) < 2:
        return {"results": [], "count": 0}

    if len(query_text) > 100:
        raise HTTPException(
            status_code=400,
            detail="Search query must be 100 characters or fewer"
        )

    pattern = f"%{query_text}%"
    results = []

    def add_result(level, item, country=None, state=None,
                   district=None, taluka=None, village=None):
        names = {
            "village": village.name if village else None,
            "taluka": taluka.name if taluka else None,
            "district": district.name if district else None,
            "state": state.name if state else None,
            "country": country.name if country else None,
        }

        ids = {
            "village_id": village.id if village else None,
            "taluka_id": taluka.id if taluka else None,
            "district_id": district.id if district else None,
            "state_id": state.id if state else None,
            "country_id": country.id if country else None,
        }

        hierarchy = [
            names[key]
            for key in ("country", "state", "district", "taluka", "village")
            if names[key]
        ]

        results.append({
            "id": item.id,
            "level": level,
            "name": item.name,
            **ids,
            **names,
            "full_path": " → ".join(hierarchy)
        })

    # Countries
    for country in (
        db.query(Country)
        .filter(Country.name.ilike(pattern))
        .order_by(Country.name.asc())
        .limit(20)
        .all()
    ):
        add_result("country", country, country=country)

    # States
    state_rows = (
        db.query(State, Country)
        .join(Country, Country.id == State.country_id)
        .filter(State.name.ilike(pattern))
        .order_by(State.name.asc())
        .limit(20)
        .all()
    )
    for state, country in state_rows:
        add_result("state", state, country=country, state=state)

    # Districts
    district_rows = (
        db.query(District, State, Country)
        .join(State, State.id == District.state_id)
        .join(Country, Country.id == State.country_id)
        .filter(District.name.ilike(pattern))
        .order_by(District.name.asc())
        .limit(20)
        .all()
    )
    for district, state, country in district_rows:
        add_result(
            "district", district,
            country=country, state=state, district=district
        )

    # Talukas
    taluka_rows = (
        db.query(Taluka, District, State, Country)
        .join(District, District.id == Taluka.district_id)
        .join(State, State.id == District.state_id)
        .join(Country, Country.id == State.country_id)
        .filter(Taluka.name.ilike(pattern))
        .order_by(Taluka.name.asc())
        .limit(20)
        .all()
    )
    for taluka, district, state, country in taluka_rows:
        add_result(
            "taluka", taluka,
            country=country, state=state,
            district=district, taluka=taluka
        )

    # Villages
    village_rows = (
        db.query(Village, Taluka, District, State, Country)
        .join(Taluka, Taluka.id == Village.taluka_id)
        .join(District, District.id == Taluka.district_id)
        .join(State, State.id == District.state_id)
        .join(Country, Country.id == State.country_id)
        .filter(Village.name.ilike(pattern))
        .order_by(Village.name.asc())
        .limit(20)
        .all()
    )
    for village, taluka, district, state, country in village_rows:
        add_result(
            "village", village,
            country=country, state=state,
            district=district, taluka=taluka, village=village
        )

    results.sort(key=lambda item: (
        item["name"].casefold(),
        item["level"],
        item["full_path"].casefold()
    ))

    results = results[:20]

    return {
        "results": results,
        "count": len(results)
    }

@router.get("/api/user/geography")
def get_geography(
    request: Request,
    country_id: int | None = None,
    state_id: int | None = None,
    district_id: int | None = None,
    taluka_id: int | None = None,
    db: Session = Depends(get_db)
):
    get_current_user(request)

    if taluka_id:
        villages = (
            db.query(Village)
            .filter(Village.taluka_id == taluka_id)
            .order_by(Village.name.asc())
            .all()
        )

        return {
            "villages": [
                {
                    "id": village.id,
                    "name": village.name
                }
                for village in villages
            ]
        }

    if district_id:
        talukas = (
            db.query(Taluka)
            .filter(Taluka.district_id == district_id)
            .order_by(Taluka.name.asc())
            .all()
        )

        return {
            "talukas": [
                {
                    "id": taluka.id,
                    "name": taluka.name
                }
                for taluka in talukas
            ]
        }

    if state_id:
        districts = (
            db.query(District)
            .filter(District.state_id == state_id)
            .order_by(District.name.asc())
            .all()
        )

        return {
            "districts": [
                {
                    "id": district.id,
                    "name": district.name
                }
                for district in districts
            ]
        }

    if country_id:
        states = (
            db.query(State)
            .filter(State.country_id == country_id)
            .order_by(State.name.asc())
            .all()
        )

        return {
            "states": [
                {
                    "id": state.id,
                    "name": state.name
                }
                for state in states
            ]
        }

    countries = (
        db.query(Country)
        .order_by(Country.name.asc())
        .all()
    )

    return {
        "countries": [
            {
                "id": country.id,
                "name": country.name
            }
            for country in countries
        ]
    }


@router.get("/api/user/map")
@cache_complaint_response("user_map")
def get_map_data(
    request: Request,
    country_id: int | None = None,
    state_id: int | None = None,
    district_id: int | None = None,
    taluka_id: int | None = None,
    village_id: int | None = None,
    category_id: int | None = None,
    status: str | None = None,
    priority: str | None = None,
    db: Session = Depends(get_db)
):
    get_current_user(request)

    query = db.query(Complaint)

    if country_id:
        query = query.filter(
            Complaint.country_id == country_id
        )

    if state_id:
        query = query.filter(
            Complaint.state_id == state_id
        )

    if district_id:
        query = query.filter(
            Complaint.district_id == district_id
        )

    if taluka_id:
        query = query.filter(
            Complaint.taluka_id == taluka_id
        )

    if village_id:
        query = query.filter(
            Complaint.village_id == village_id
        )

    if category_id:
        query = query.filter(
            Complaint.category_id == category_id
        )

    if status:
        query = query.filter(
            Complaint.status == status
        )

    if priority:
        query = query.filter(
            Complaint.priority == priority
        )

    complaints = query.outerjoin(
        ComplaintCategory,
        Complaint.category_id == ComplaintCategory.id
    ).with_entities(
        Complaint.latitude,
        Complaint.longitude,
        Complaint.status,
        Complaint.priority,
        ComplaintCategory.name
    ).order_by(
        Complaint.timestamp.desc()
    ).all()

    cells = {}

    for latitude, longitude, status_value, priority_value, category_value in complaints:
        if latitude is None or longitude is None:
            continue

        lat = round(float(latitude), 2)
        lng = round(float(longitude), 2)
        key = (lat, lng)

        if key not in cells:
            cells[key] = {
                "latitude": lat,
                "longitude": lng,
                "count": 0,
                "categories": {},
                "statuses": {},
                "priorities": {}
            }

        cell = cells[key]
        cell["count"] += 1

        category_name = category_value or "Unknown"
        status_name = str(status_value or "Unknown")
        priority_name = str(priority_value or "Unknown")

        cell["categories"][category_name] = (
            cell["categories"].get(category_name, 0) + 1
        )
        cell["statuses"][status_name] = (
            cell["statuses"].get(status_name, 0) + 1
        )
        cell["priorities"][priority_name] = (
            cell["priorities"].get(priority_name, 0) + 1
        )

    markers = [
        cell for cell in cells.values()
        if cell["count"] >= 1
    ]

    boundaries = None

    if village_id:
        boundary_query = text("""
            SELECT ST_AsGeoJSON(geometry)
            FROM villages
            WHERE id = :id
              AND geometry IS NOT NULL
            LIMIT 1
        """)

        # Maharashtra navigation must cover the entire state.
        if level == "state" and location and location.name.casefold() == "maharashtra":
            return {
                "latitude": 19.5,
                "longitude": 76.0,
                "bounds": [
                    [15.6, 72.6],
                    [22.1, 80.9]
                ],
                "zoom": 6,
                "level": "state",
                "name": "Maharashtra"
            }

        result = db.execute(
            boundary_query,
            {"id": village_id}
        ).scalar()

        if result:
            boundaries = {
                "type": "Feature",
                "properties": {
                    "type": "village",
                    "id": village_id
                },
                "geometry": __import__("json").loads(result)
            }

    elif taluka_id:
        boundary_query = text("""
            SELECT ST_AsGeoJSON(ST_Union(geometry))
            FROM villages
            WHERE taluka_id = :id
              AND geometry IS NOT NULL
        """)

        # Maharashtra navigation must cover the entire state.
        if level == "state" and location and location.name.casefold() == "maharashtra":
            return {
                "latitude": 19.5,
                "longitude": 76.0,
                "bounds": [
                    [15.6, 72.6],
                    [22.1, 80.9]
                ],
                "zoom": 6,
                "level": "state",
                "name": "Maharashtra"
            }

        result = db.execute(
            boundary_query,
            {"id": taluka_id}
        ).scalar()

        if result:
            boundaries = {
                "type": "Feature",
                "properties": {
                    "type": "taluka",
                    "id": taluka_id
                },
                "geometry": __import__("json").loads(result)
            }

    elif district_id:
        boundary_query = text("""
            SELECT ST_AsGeoJSON(ST_Union(geometry))
            FROM villages v
            JOIN talukas t ON t.id = v.taluka_id
            WHERE t.district_id = :id
              AND v.geometry IS NOT NULL
        """)

        # Maharashtra navigation must cover the entire state.
        if level == "state" and location and location.name.casefold() == "maharashtra":
            return {
                "latitude": 19.5,
                "longitude": 76.0,
                "bounds": [
                    [15.6, 72.6],
                    [22.1, 80.9]
                ],
                "zoom": 6,
                "level": "state",
                "name": "Maharashtra"
            }

        result = db.execute(
            boundary_query,
            {"id": district_id}
        ).scalar()

        if result:
            boundaries = {
                "type": "Feature",
                "properties": {
                    "type": "district",
                    "id": district_id
                },
                "geometry": __import__("json").loads(result)
            }

    elif state_id:
        boundary_query = text("""
            SELECT ST_AsGeoJSON(ST_Union(geometry))
            FROM villages v
            JOIN talukas t ON t.id = v.taluka_id
            JOIN districts d ON d.id = t.district_id
            WHERE d.state_id = :id
              AND v.geometry IS NOT NULL
        """)

        # Maharashtra navigation must cover the entire state.
        if level == "state" and location and location.name.casefold() == "maharashtra":
            return {
                "latitude": 19.5,
                "longitude": 76.0,
                "bounds": [
                    [15.6, 72.6],
                    [22.1, 80.9]
                ],
                "zoom": 6,
                "level": "state",
                "name": "Maharashtra"
            }

        result = db.execute(
            boundary_query,
            {"id": state_id}
        ).scalar()

        if result:
            boundaries = {
                "type": "Feature",
                "properties": {
                    "type": "state",
                    "id": state_id
                },
                "geometry": __import__("json").loads(result)
            }

    elif country_id:
        boundary_query = text("""
            SELECT ST_AsGeoJSON(ST_Union(geometry))
            FROM villages v
            JOIN talukas t ON t.id = v.taluka_id
            JOIN districts d ON d.id = t.district_id
            JOIN states s ON s.id = d.state_id
            WHERE s.country_id = :id
              AND v.geometry IS NOT NULL
        """)

        # Maharashtra navigation must cover the entire state.
        if level == "state" and location and location.name.casefold() == "maharashtra":
            return {
                "latitude": 19.5,
                "longitude": 76.0,
                "bounds": [
                    [15.6, 72.6],
                    [22.1, 80.9]
                ],
                "zoom": 6,
                "level": "state",
                "name": "Maharashtra"
            }

        result = db.execute(
            boundary_query,
            {"id": country_id}
        ).scalar()

        if result:
            boundaries = {
                "type": "Feature",
                "properties": {
                    "type": "country",
                    "id": country_id
                },
                "geometry": __import__("json").loads(result)
            }

    location = {}

    if village_id:
        row = (
            db.query(
                Village.id,
                Village.name,
                Taluka.id.label("taluka_id"),
                Taluka.name.label("taluka"),
                District.id.label("district_id"),
                District.name.label("district"),
                State.id.label("state_id"),
                State.name.label("state"),
                Country.id.label("country_id"),
                Country.name.label("country")
            )
            .join(Taluka, Taluka.id == Village.taluka_id)
            .join(District, District.id == Taluka.district_id)
            .join(State, State.id == District.state_id)
            .join(Country, Country.id == State.country_id)
            .filter(Village.id == village_id)
            .first()
        )

        if row:
            location = {
                "village": row.name,
                "village_id": row.id,
                "taluka": row.taluka,
                "taluka_id": row.taluka_id,
                "district": row.district,
                "district_id": row.district_id,
                "state": row.state,
                "state_id": row.state_id,
                "country": row.country,
                "country_id": row.country_id
            }

    return {
        "complaints": markers,
        "markers": markers,
        "boundaries": boundaries,
        "location": location
    }


@router.get("/api/user/map/summary")
@cache_complaint_response("user_map_summary")
def get_insights(
    request: Request,
    country_id: int | None = None,
    state_id: int | None = None,
    district_id: int | None = None,
    taluka_id: int | None = None,
    village_id: int | None = None,
    category_id: int | None = None,
    status: str | None = None,
    priority: str | None = None,
    db: Session = Depends(get_db)
):
    get_current_user(request)

    query = db.query(Complaint)

    if country_id:
        query = query.filter(Complaint.country_id == country_id)

    if state_id:
        query = query.filter(Complaint.state_id == state_id)

    if district_id:
        query = query.filter(Complaint.district_id == district_id)

    if taluka_id:
        query = query.filter(Complaint.taluka_id == taluka_id)

    if village_id:
        query = query.filter(Complaint.village_id == village_id)

    if category_id:
        query = query.filter(Complaint.category_id == category_id)

    if status:
        query = query.filter(Complaint.status == status)

    if priority:
        query = query.filter(Complaint.priority == priority)

    summary_row = query.with_entities(
        func.count(Complaint.id),
        func.count(Complaint.id).filter(
            func.lower(Complaint.status) == "pending"
        ),
        func.count(Complaint.id).filter(
            func.lower(Complaint.status).in_(["in progress", "in_progress"])
        ),
        func.count(Complaint.id).filter(
            func.lower(Complaint.status) == "resolved"
        )
    ).one()

    total, pending, in_progress, resolved = (
        int(value or 0) for value in summary_row
    )

    category_rows = query.outerjoin(
        ComplaintCategory,
        Complaint.category_id == ComplaintCategory.id
    ).with_entities(
        func.coalesce(ComplaintCategory.name, "Unknown"),
        func.count(Complaint.id).label("count")
    ).group_by(
        ComplaintCategory.name
    ).order_by(
        func.count(Complaint.id).desc()
    ).all()

    category_distribution = [
        {"name": name, "count": int(count)}
        for name, count in category_rows
    ]

    return {
        "summary": {
            "total": total,
            "pending": pending,
            "in_progress": in_progress,
            "resolved": resolved
        },
        "total": total,
        "pending": pending,
        "in_progress": in_progress,
        "resolved": resolved,
        "category_distribution": category_distribution
    }

