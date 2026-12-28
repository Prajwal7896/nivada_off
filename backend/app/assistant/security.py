from dataclasses import dataclass

from fastapi import HTTPException, Request
from sqlalchemy import func

from backend.app.db.db import SessionLocal
from backend.app.db.model import User


@dataclass(frozen=True)
class CitizenActor:
    """Server-derived assistant identity; never populated from model input."""

    user_id: int


def citizen_id_from_session(request: Request) -> int:
    value = request.session.get("user_id")
    if not isinstance(value, int) or value <= 0:
        raise HTTPException(status_code=401, detail={
            "code": "authentication_required",
            "message": "Sign in as a citizen to use the assistant.",
        })
    return value


def verify_citizen(user_id: int) -> bool:
    db = SessionLocal()
    try:
        return db.query(User.id).filter(
            User.id == user_id,
            func.lower(User.role) == "citizen",
        ).first() is not None
    finally:
        db.close()

