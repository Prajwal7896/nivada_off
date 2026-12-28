from sqlalchemy import func

from backend.app.db.model import (
    Assignment,
    Complaint,
    HealthcarePrediction,
)
from backend.app.services.jurisdiction_eligibility import (
    eligible_officers_for_complaint,
)


ACTIVE_ASSIGNMENT_STATUSES = ("assigned", "pending", "in progress")


def select_healthcare_officer(
    db,
    complaint,
    profession,
    service,
):
    """
    Select one healthcare officer using approved jurisdiction grants,
    exact healthcare capabilities, and least active workload.

    Legacy Admin geographic fields are never used for authorization.
    """
    if (
        complaint is None
        or complaint.department_id is None
        or not profession
        or not service
    ):
        return None

    candidates = eligible_officers_for_complaint(
        db=db,
        complaint=complaint,
        department_id=complaint.department_id,
        profession=profession,
        service=service,
    )

    if not candidates:
        return None

    candidate_ids = [officer.id for officer in candidates]

    workload_rows = (
        db.query(Assignment.admin_id, func.count(Assignment.id))
        .filter(
            Assignment.admin_id.in_(candidate_ids),
            func.lower(Assignment.status).in_(ACTIVE_ASSIGNMENT_STATUSES),
        )
        .group_by(Assignment.admin_id)
        .all()
    )

    workload = {
        admin_id: count
        for admin_id, count in workload_rows
    }

    return min(
        candidates,
        key=lambda officer: (
            workload.get(officer.id, 0),
            officer.id,
        ),
    )


def assign_healthcare_officer(
    db,
    complaint,
    profession,
    service,
    assigned_by=None,
):
    """Assign a manually reviewed healthcare complaint to an eligible officer."""
    if complaint.department_id is None:
        return None

    officer = select_healthcare_officer(
        db=db,
        complaint=complaint,
        profession=profession,
        service=service,
    )

    if officer is None:
        return None

    existing_assignments = (
        db.query(Assignment)
        .filter(Assignment.complaint_id == complaint.id)
        .with_for_update()
        .all()
    )

    selected_assignment = None

    for assignment in existing_assignments:
        if assignment.admin_id == officer.id:
            selected_assignment = assignment
            continue

        if (
            (assignment.status or "").strip().casefold()
            in ACTIVE_ASSIGNMENT_STATUSES
        ):
            assignment.status = "superseded"

    if selected_assignment is None:
        db.add(
            Assignment(
                complaint_id=complaint.id,
                admin_id=officer.id,
                assigned_by=assigned_by,
                status="assigned",
            )
        )
    elif (
        (selected_assignment.status or "").strip().casefold()
        not in ACTIVE_ASSIGNMENT_STATUSES
    ):
        selected_assignment.status = "assigned"

    complaint.assigned_admin_id = officer.id
    return officer.id


def retry_unassigned_manually_reviewed_complaints(db, assigned_by=None):
    """Retry assignment after officer capabilities become available."""
    complaints = (
        db.query(Complaint)
        .filter(
            func.lower(Complaint.status) == "healthcare review",
            Complaint.assigned_admin_id.is_(None),
        )
        .order_by(Complaint.id)
        .all()
    )

    if not complaints:
        return []

    complaint_ids = [complaint.id for complaint in complaints]

    active_assignment_ids = {
        complaint_id
        for (complaint_id,) in (
            db.query(Assignment.complaint_id)
            .filter(
                Assignment.complaint_id.in_(complaint_ids),
                func.lower(Assignment.status).in_(ACTIVE_ASSIGNMENT_STATUSES),
            )
            .distinct()
            .all()
        )
    }

    latest_predictions = {}

    prediction_rows = (
        db.query(HealthcarePrediction)
        .filter(
            HealthcarePrediction.complaint_id.in_(complaint_ids),
            HealthcarePrediction.model_stage.in_(("profession", "service")),
        )
        .order_by(
            HealthcarePrediction.created_at.desc(),
            HealthcarePrediction.id.desc(),
        )
        .all()
    )

    for prediction in prediction_rows:
        key = (prediction.complaint_id, prediction.model_stage)
        latest_predictions.setdefault(key, prediction)

    assigned = []

    for complaint in complaints:
        if complaint.id in active_assignment_ids:
            continue

        profession = latest_predictions.get(
            (complaint.id, "profession")
        )
        service = latest_predictions.get(
            (complaint.id, "service")
        )

        if (
            profession is None
            or service is None
            or (profession.status or "").casefold() != "manually_reviewed"
            or (service.status or "").casefold() != "manually_reviewed"
            or not (profession.label or "").strip()
            or not (service.label or "").strip()
        ):
            continue

        officer_id = assign_healthcare_officer(
            db,
            complaint,
            profession.label,
            service.label,
            assigned_by=assigned_by,
        )

        if officer_id is not None:
            assigned.append({
                "complaint_id": complaint.id,
                "officer_id": officer_id,
            })

    return assigned
