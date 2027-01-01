from pathlib import Path
from datetime import date, datetime, timedelta
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from backend.app.db.db import SessionLocal
from backend.app.db.model import (
    Complaint, User, Notification, WaterVillageAlert
)


def process_water_village_alert(complaint_id: int) -> bool:
    with SessionLocal() as db:
        complaint = db.get(Complaint, complaint_id)
        if complaint is None or complaint.village_id is None:
            return False

        subtype = complaint.water_subtype
        if subtype not in {
            "Flood", "Lack of Water", "Water Overflow", "Water Pollution"
        }:
            return False

        created = complaint.timestamp
        event_date = created.date() if created else date.today()
        year = event_date.year

        if subtype in ("Flood", "Water Pollution"):
            season = "immediate"
            season_year = 1
            count = 1
            title = f"Village Water Alert: {subtype}"
            message = (
                f"A {subtype} complaint has been classified in your village. "
                "Please follow official safety guidance."
            )
        else:
            if subtype == "Lack of Water":
                season = "summer"
                start = date(year, 3, 1)
                end = date(year, 6, 1)
            else:
                season = "monsoon"
                start = date(year, 6, 1)
                end = date(year, 10, 1)

            if not start <= event_date < end:
                return False

            count = (
                db.query(func.count(Complaint.id))
                .filter(
                    Complaint.village_id == complaint.village_id,
                    Complaint.water_subtype == subtype,
                    Complaint.ai_status == "completed",
                    Complaint.timestamp >= datetime.combine(start, datetime.min.time()),
                    Complaint.timestamp < datetime.combine(end, datetime.min.time()),
                )
                .scalar()
                or 0
            )

            if count < 50:
                return False

            season_year = year
            title = f"Village Water Alert: {subtype}"
            message = (
                f"Your village has received {count} {subtype} complaints "
                f"during the {season} season of {year}. "
                "Authorities should review the situation."
            )

        alert = WaterVillageAlert(
            village_id=complaint.village_id,
            subtype=subtype,
            season=season,
            season_year=season_year,
            complaint_count=count,
            complaint_id=complaint.id,
        )

        try:
            with db.begin_nested():
                db.add(alert)
                db.flush()
        except IntegrityError:
            return False

        citizen_ids = [
            row[0] for row in
            db.query(User.id).filter(
                User.village_id == complaint.village_id,
                func.lower(User.role) == "citizen",
            ).all()
        ]

        for user_id in citizen_ids:
            db.add(Notification(
                user_id=user_id,
                complaint_id=complaint.id,
                title=title,
                message=message,
                notification_type="warning",
            ))

        db.commit()
        return True
