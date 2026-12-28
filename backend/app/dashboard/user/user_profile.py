from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field, field_validator
import os

from backend.app.db.db import get_db
from backend.app.security.rate_limit import limiter
from backend.app.db.model import (
    User, Village, Taluka, District, State
)

router = APIRouter()

BASE_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "../../../..")
)

FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")


class ProfileUpdate(BaseModel):
    username: str = Field(min_length=2, max_length=50)
    phone: str = Field(pattern=r"^\d{10}$")
    village_id: int | None = None

    @field_validator("username", "phone", mode="before")
    @classmethod
    def strip_whitespace(cls, value):
        if isinstance(value, str):
            return value.strip()
        return value

@router.get("/user/profile")
def user_profile_page(request: Request):

    if not request.session.get("user_id"):
        return RedirectResponse(
            url="/user/login",
            status_code=303
        )

    return FileResponse(
        os.path.join(
            FRONTEND_DIR,
            "user",
            "user_profile.html"
        )
    )


def _profile_payload(db: Session, user: User):
    location = None

    if user.village_id is not None:
        location = (
            db.query(
                Village.id,
                Village.taluka_id,
                Taluka.district_id,
                District.state_id,
                State.country_id
            )
            .join(Taluka, Village.taluka_id == Taluka.id)
            .join(District, Taluka.district_id == District.id)
            .join(State, District.state_id == State.id)
            .filter(Village.id == user.village_id)
            .first()
        )

    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "phone": user.phone,
        "role": user.role,
        "village_id": user.village_id,
        "country_id": location.country_id if location else None,
        "state_id": location.state_id if location else None,
        "district_id": location.district_id if location else None,
        "taluka_id": location.taluka_id if location else None,
        "created_at": (
            user.created_at.isoformat()
            if user.created_at else None
        )
    }


@router.get("/api/user/profile")
def get_user_profile(
    request: Request,
    db: Session = Depends(get_db)
):
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated"
        )

    user = (
        db.query(User)
        .filter(User.id == user_id)
        .first()
    )

    if not user:
        request.session.clear()
        raise HTTPException(
            status_code=401,
            detail="User session is invalid"
        )

    return _profile_payload(db, user)


@router.put("/api/user/profile")
@limiter.limit("5/minute")
def update_user_profile(
    data: ProfileUpdate,
    request: Request,
    db: Session = Depends(get_db)
):
    user_id = request.session.get("user_id")

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated"
        )

    user = (
        db.query(User)
        .filter(User.id == user_id)
        .first()
    )

    if not user:
        raise HTTPException(
            status_code=404,
            detail="User not found"
        )

    username = data.username.strip()
    phone = data.phone.strip()

    if len(username) < 2:
        raise HTTPException(
            status_code=400,
            detail="Username must contain at least 2 characters"
        )

    if not phone.isdigit() or len(phone) != 10:
        raise HTTPException(
            status_code=400,
            detail="Phone number must contain exactly 10 digits"
        )

    user.username = username
    user.phone = phone

    if "village_id" in data.model_fields_set:
        if data.village_id is not None:
            village = db.query(Village).filter(
                Village.id == data.village_id
            ).first()
            if not village:
                raise HTTPException(
                    status_code=400,
                    detail="Selected village does not exist"
                )

        user.village_id = data.village_id

    db.commit()
    db.refresh(user)

    request.session["user_name"] = user.username

    return _profile_payload(db, user)


@router.post("/api/user/logout")
def logout(request: Request):
    request.session.clear()

    return {
        "success": True,
        "message": "Logged out successfully"
    }