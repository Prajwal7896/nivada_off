import logging
logger = logging.getLogger(__name__)
from sqlalchemy.orm import Session
from sqlalchemy import desc

from backend.app.db.model import (
    Complaint,
    ComplaintAIJob,
    ComplaintCategory,
    Department,
    Country,
    State,
    District,
    Taluka,
    Village,
    Notification,
    CitizenVerification,
    ComplaintHistory,
    AuditLog,
    HealthcarePrediction
)




def _healthcare_status_map(db: Session, complaint_ids: list[int]):
    if not complaint_ids:
        return {}

    rows = (
        db.query(HealthcarePrediction)
        .filter(HealthcarePrediction.complaint_id.in_(complaint_ids))
        .order_by(
            HealthcarePrediction.created_at.desc(),
            HealthcarePrediction.id.desc()
        )
        .all()
    )

    result = {}
    for row in rows:
        stages = result.setdefault(row.complaint_id, {})
        if row.model_stage not in stages:
            stages[row.model_stage] = {
                "status": row.status,
                "label": row.label,
                "confidence": row.confidence,
            }

    return result

def get_user_complaints(
    db: Session,
    user_id: int,
    limit: int = 20,
    offset: int = 0
):
    complaints = (
        db.query(
            Complaint,
            ComplaintCategory.name.label("category_name"),
            Department.name.label("department_name"),
            Country.name.label("country_name"),
            State.name.label("state_name"),
            District.name.label("district_name"),
            Taluka.name.label("taluka_name"),
            Village.name.label("village_name")
        )
        .outerjoin(
            ComplaintCategory,
            Complaint.category_id == ComplaintCategory.id
        )
        .outerjoin(
            Department,
            Complaint.department_id == Department.id
        )
        .outerjoin(
            Country,
            Complaint.country_id == Country.id
        )
        .outerjoin(
            State,
            Complaint.state_id == State.id
        )
        .outerjoin(
            District,
            Complaint.district_id == District.id
        )
        .outerjoin(
            Taluka,
            Complaint.taluka_id == Taluka.id
        )
        .outerjoin(
            Village,
            Complaint.village_id == Village.id
        )
        .filter(
            Complaint.user_id == user_id,
            Complaint.status != "closed"
        )
        .order_by(desc(Complaint.timestamp), desc(Complaint.id))
        .offset(offset)
        .limit(limit)
        .all()
    )

    result = []
    healthcare_statuses = _healthcare_status_map(
        db, [row[0].id for row in complaints]
    )

    for (
        complaint,
        category_name,
        department_name,
        country_name,
        state_name,
        district_name,
        taluka_name,
        village_name
    ) in complaints:

        result.append({
            "id": complaint.id,
            "complaint_number": f"CMP-{complaint.id:06d}",
            "title": (
                complaint.complaint_text[:80]
                if complaint.complaint_text
                else "Civic Complaint"
            ),
            "description": complaint.complaint_text,
            "category": category_name,
        "water_subtype": complaint.water_subtype,
            "waste_location_type": complaint.waste_location_type,
            "waste_subtype": complaint.waste_subtype,
            "waste_subtype_status": complaint.waste_subtype_status,
            "electricity_subtype": complaint.electricity_subtype,
            "electricity_subtype_status": complaint.electricity_subtype_status,
            "electricity_review_required": complaint.electricity_review_required,
            "electricity_review_reason": complaint.electricity_review_reason,
            "department": department_name,
            "status": complaint.status,
            "priority": complaint.priority,
            "ai_confidence": complaint.ai_confidence,
            "ai_status": complaint.ai_status,
            "healthcare_status": {
                "profession": healthcare_statuses.get(complaint.id, {}).get("profession"),
                "service": healthcare_statuses.get(complaint.id, {}).get("service"),
            },
            "address": complaint.address,
            "latitude": complaint.latitude,
            "longitude": complaint.longitude,
            "country": country_name,
            "state": state_name,
            "district": district_name,
            "taluka": taluka_name,
            "village": village_name,
            "image_path": complaint.image_path,
            "submitted_date": complaint.timestamp,
            "updated_at": complaint.updated_at
        })

    return result


def get_complaint(
    db: Session,
    complaint_id: int,
    user_id: int
):
    result = (
        db.query(
            Complaint,
            ComplaintCategory.name.label("category_name"),
            Department.name.label("department_name"),
            Country.name.label("country_name"),
            State.name.label("state_name"),
            District.name.label("district_name"),
            Taluka.name.label("taluka_name"),
            Village.name.label("village_name")
        )
        .outerjoin(
            ComplaintCategory,
            Complaint.category_id == ComplaintCategory.id
        )
        .outerjoin(
            Department,
            Complaint.department_id == Department.id
        )
        .outerjoin(
            Country,
            Complaint.country_id == Country.id
        )
        .outerjoin(
            State,
            Complaint.state_id == State.id
        )
        .outerjoin(
            District,
            Complaint.district_id == District.id
        )
        .outerjoin(
            Taluka,
            Complaint.taluka_id == Taluka.id
        )
        .outerjoin(
            Village,
            Complaint.village_id == Village.id
        )
        .filter(
            Complaint.id == complaint_id,
            Complaint.user_id == user_id
        )
        .first()
    )

    if not result:
        return None

    (
        complaint,
        category_name,
        department_name,
        country_name,
        state_name,
        district_name,
        taluka_name,
        village_name
    ) = result

    healthcare_statuses = _healthcare_status_map(db, [complaint.id])

    return {
        "id": complaint.id,
        "complaint_number": f"CMP-{complaint.id:06d}",
        "title": (
            complaint.complaint_text[:80]
            if complaint.complaint_text
            else "Civic Complaint"
        ),
        "description": complaint.complaint_text,
        "category": category_name,
        "water_subtype": complaint.water_subtype,
            "waste_location_type": complaint.waste_location_type,
            "waste_subtype": complaint.waste_subtype,
            "waste_subtype_status": complaint.waste_subtype_status,
            "electricity_subtype": complaint.electricity_subtype,
            "electricity_subtype_status": complaint.electricity_subtype_status,
            "electricity_review_required": complaint.electricity_review_required,
            "electricity_review_reason": complaint.electricity_review_reason,
        "department": department_name,
        "status": complaint.status,
        "priority": complaint.priority,
        "ai_confidence": complaint.ai_confidence,
            "ai_status": complaint.ai_status,
            "healthcare_status": {
                "profession": healthcare_statuses.get(complaint.id, {}).get("profession"),
                "service": healthcare_statuses.get(complaint.id, {}).get("service"),
            },
        "address": complaint.address,
        "latitude": complaint.latitude,
        "longitude": complaint.longitude,
        "country": country_name,
        "state": state_name,
        "district": district_name,
        "taluka": taluka_name,
        "village": village_name,
        "image_path": complaint.image_path,
        "timestamp": complaint.timestamp,
        "updated_at": complaint.updated_at
    }



def delete_user_complaint(
    db: Session,
    complaint_id: int,
    user_id: int
):
    complaint = (
        db.query(Complaint)
        .filter(
            Complaint.id == complaint_id,
            Complaint.user_id == user_id
        )
        .first()
    )

    if not complaint:
        existing = (
            db.query(Complaint.id)
            .filter(Complaint.id == complaint_id)
            .first()
        )

        logger.warning(
            "DELETE_DIAGNOSTIC complaint_exists=%s",
            existing is not None
        )
        return False, "Complaint not found"

    audit = AuditLog(
        user_id=user_id,
        action="DELETE_COMPLAINT",
        entity_type="complaint",
        entity_id=complaint_id,
        description="Citizen deleted their complaint"
    )

    db.add(audit)

    try:
        # Remove only records that reference this complaint.
        db.query(ComplaintAIJob).filter(
            ComplaintAIJob.complaint_id == complaint_id
        ).delete(synchronize_session=False)

        db.query(HealthcarePrediction).filter(
            HealthcarePrediction.complaint_id == complaint_id
        ).delete(synchronize_session=False)

        db.delete(complaint)
        db.commit()

    except Exception:
        db.rollback()
        logger.exception(
            "Failed to delete complaint id=%s for user_id=%s",
            complaint_id,
            user_id
        )
        return False, "Failed to delete complaint"

    return True, "Complaint deleted successfully"


def verify_resolution(
    db: Session,
    complaint_id: int,
    user_id: int,
    verified: bool,
    feedback: str = None
):
    complaint = (
        db.query(Complaint)
        .filter(
            Complaint.id == complaint_id,
            Complaint.user_id == user_id
        )
        .first()
    )

    if not complaint:

        return False, "Complaint not found"

    if not complaint.status:
        return False, "Invalid complaint status"

    if complaint.status.lower() != "resolved":
        return False, "Complaint is not awaiting verification"

    verification = CitizenVerification(
        complaint_id=complaint_id,
        user_id=user_id,
        verified=verified,
        feedback=feedback
    )

    db.add(verification)

    old_status = complaint.status

    if verified:

        complaint.status = "closed"

        history = ComplaintHistory(
            complaint_id=complaint_id,
            performed_by=None,
            old_status=old_status,
            new_status="closed",
            action="citizen_verified_resolution",
            description="Citizen confirmed that the complaint was resolved"
        )

        notification = Notification(
            user_id=user_id,
            complaint_id=complaint_id,
            title="Complaint Closed",
            message="Your complaint has been successfully closed after resolution verification.",
            notification_type="success"
        )

    else:

        complaint.status = "reopened"

        history = ComplaintHistory(
            complaint_id=complaint_id,
            performed_by=None,
            old_status=old_status,
            new_status="reopened",
            action="citizen_rejected_resolution",
            description="Citizen reported that the complaint was not actually resolved"
        )

        notification = Notification(
            user_id=user_id,
            complaint_id=complaint_id,
            title="Complaint Reopened",
            message="Your complaint has been reopened and returned to the officer workflow.",
            notification_type="warning"
        )

    db.add(history)
    db.add(notification)

    audit = AuditLog(
        user_id=user_id,
        action="VERIFY_RESOLUTION",
        entity_type="complaint",
        entity_id=complaint_id,
        description=(
            "Citizen confirmed resolution"
            if verified
            else "Citizen rejected resolution"
        )
    )

    db.add(audit)

    try:
        db.commit()
        db.refresh(complaint)

    except Exception:
        db.rollback()
        return False, "Failed to process resolution verification"

    return True, complaint.status


def get_user_notifications(
    db: Session,
    user_id: int,
    limit: int = 20,
    offset: int = 0
):
    limit = max(1, min(limit, 100))
    offset = max(0, offset)

    notifications = (
        db.query(Notification)
        .filter(Notification.user_id == user_id)
        .order_by(
            desc(Notification.created_at),
            desc(Notification.id)
        )
        .offset(offset)
        .limit(limit)
        .all()
    )

    return [
        {
            "id": notification.id,
            "complaint_id": notification.complaint_id,
            "title": notification.title,
            "message": notification.message,
            "notification_type": notification.notification_type,
            "is_read": notification.is_read,
            "created_at": notification.created_at
        }
        for notification in notifications
    ]


def mark_notification_read(
    db: Session,
    notification_id: int,
    user_id: int
):
    notification = (
        db.query(Notification)
        .filter(
            Notification.id == notification_id,
            Notification.user_id == user_id
        )
        .first()
    )

    if not notification:
        return False

    notification.is_read = True

    try:
        db.commit()
    except Exception:
        db.rollback()
        return False

    return True


def get_active_complaint_count(
    db: Session,
    user_id: int
):
    return (
        db.query(Complaint)
        .filter(
            Complaint.user_id == user_id,
            Complaint.status != "closed"
        )
        .count()
    )


def get_resolved_complaints(
    db: Session,
    user_id: int
):
    return (
        db.query(Complaint)
        .filter(
            Complaint.user_id == user_id,
            Complaint.status == "resolved"
        )
        .order_by(
            desc(Complaint.updated_at)
        )
        .all()
    )




