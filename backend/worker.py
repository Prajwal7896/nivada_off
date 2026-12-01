from backend.app.complaint.translator import translate_to_english
import asyncio
import logging
import os
import time
import socket
from datetime import datetime

from sqlalchemy import func

from backend.app.db.db import SessionLocal
from backend.app.db.model import (
    Complaint,
    Admin,
    Assignment,
    ComplaintAIJob,
    ComplaintCategory,
    Department,
    PredictionLog,
    WorkerHeartbeat,
)
from backend.app.db.redis_client import connect_redis, close_redis
from backend.app.db.cache import invalidate_complaint_cache_async
from backend.app.complaint.ai_queue import (
    claim_next_job,
    retry_or_fail_job,
)
from backend.app.complaint.complaints import (
    predict_category,
    get_department_name,
)

POLL_INTERVAL_SECONDS = float(os.getenv("AI_WORKER_POLL_SECONDS", "2"))

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

logger = logging.getLogger("nivada.ai_worker")

WORKER_HOSTNAME = socket.gethostname()
WORKER_ID = f"{WORKER_HOSTNAME}-{os.getpid()}"


def update_worker_heartbeat(status="running", success=False, error=None):
    now = datetime.utcnow()

    with SessionLocal() as db:
        heartbeat = db.get(WorkerHeartbeat, WORKER_ID)

        if heartbeat is None:
            heartbeat = WorkerHeartbeat(
                worker_id=WORKER_ID,
                hostname=WORKER_HOSTNAME,
                process_id=os.getpid(),
                status=status,
                started_at=now,
                last_heartbeat_at=now,
            )
            db.add(heartbeat)
        else:
            heartbeat.status = status
            heartbeat.last_heartbeat_at = now

        if success:
            heartbeat.last_success_at = now
            heartbeat.last_error = None
        elif error:
            heartbeat.last_error = str(error)[:2000]

        db.commit()


def process_job(job_data: dict) -> bool:
    job_id = job_data["job_id"]
    complaint_id = job_data["complaint_id"]

    try:
        # Read complaint data and release the session before inference.
        with SessionLocal() as db:
            complaint = db.get(Complaint, complaint_id)

            if complaint is None:
                raise RuntimeError(
                    f"Complaint {complaint_id} does not exist"
                )

            complaint_text = complaint.complaint_text
            village_id = complaint.village_id
            taluka_id = complaint.taluka_id
            district_id = complaint.district_id

        # ONNX inference happens without holding a database transaction.
        english_text = translate_to_english(complaint_text)
        category_name, confidence = predict_category(english_text)

        # Save classification and job completion atomically.
        with SessionLocal() as db:
            job = (
                db.query(ComplaintAIJob)
                .filter(
                    ComplaintAIJob.id == job_id,
                    ComplaintAIJob.status == "processing",
                )
                .with_for_update()
                .first()
            )

            if job is None:
                logger.warning("Job %s is no longer processing", job_id)
                return False

            complaint = (
                db.query(Complaint)
                .filter(Complaint.id == complaint_id)
                .with_for_update()
                .first()
            )

            if complaint is None:
                raise RuntimeError(
                    f"Complaint {complaint_id} disappeared"
                )

            # Protect against duplicate prediction logs.
            if complaint.ai_status == "completed":
                job.status = "completed"
                job.locked_at = None
                job.last_error = None
                db.commit()
                return True

            category = (
                db.query(ComplaintCategory)
                .filter(
                    func.lower(ComplaintCategory.name)
                    == category_name.lower()
                )
                .first()
            )

            if category is None:
                raise RuntimeError(
                    f"Category '{category_name}' does not exist"
                )

            department_name = get_department_name(category.name)

            if not department_name:
                raise RuntimeError(
                    f"No department mapping for '{category.name}'"
                )

            department = (
                db.query(Department)
                .filter(
                    func.lower(Department.name)
                    == department_name.lower()
                )
                .first()
            )

            if department is None:
                raise RuntimeError(
                    f"Department '{department_name}' does not exist"
                )

            matching_officers = (
                db.query(Admin)
                .filter(
                    Admin.role == "officer",
                    Admin.department_id == department.id,
                    Admin.village_id == village_id,
                )
                .order_by(Admin.id.asc())
                .all()
                if village_id is not None
                else []
            )

            existing_assignment_ids = {
                row[0]
                for row in db.query(Assignment.admin_id)
                .filter(Assignment.complaint_id == complaint.id)
                .all()
            }

            for officer in matching_officers:
                if officer.id not in existing_assignment_ids:
                    db.add(
                        Assignment(
                            complaint_id=complaint.id,
                            admin_id=officer.id,
                            status="assigned",
                        )
                    )

            complaint.assigned_admin_id = (
                matching_officers[0].id if matching_officers else None
            )

            logger.info(
                "AI_ASSIGNMENT complaint=%s department_id=%s village_id=%s officer_ids=%s",
                complaint.id,
                department.id,
                village_id,
                [officer.id for officer in matching_officers],
            )

            complaint.ai_confidence = confidence
            complaint.ai_status = "completed"

            db.add(
                PredictionLog(
                    complaint_id=complaint.id,
                    predicted_category=category.name,
                    confidence=confidence,
                    model_version="2",
                )
            )

            job.status = "completed"
            job.locked_at = None
            job.last_error = None

            db.commit()

        logger.info(
            "Completed AI job %s for complaint %s: category=%s confidence=%.4f",
            job_id,
            complaint_id,
            category_name,
            confidence,
        )
        return True

    except Exception as exc:
        logger.exception(
            "AI processing failed for job %s, complaint %s",
            job_id,
            complaint_id,
        )
        retry_or_fail_job(job_id, str(exc))
        return False


async def run_worker():
    try:
        redis_connected = await connect_redis()
        if not redis_connected:
            logger.warning(
                "Redis unavailable; worker will continue without cache invalidation"
            )
    except Exception:
        logger.exception("Redis connection failed; continuing without Redis")

    logger.info("NIVADA AI worker started: %s", WORKER_ID)

    try:
        try:
            await asyncio.to_thread(update_worker_heartbeat)
        except Exception:
            logger.exception("Initial worker heartbeat failed")

        last_heartbeat = time.monotonic()

        while True:
            if time.monotonic() - last_heartbeat >= 15:
                try:
                    await asyncio.to_thread(update_worker_heartbeat)
                except Exception:
                    logger.exception("Worker heartbeat update failed")
                last_heartbeat = time.monotonic()

            try:
                job = claim_next_job()
            except Exception as exc:
                logger.exception(
                    "Could not claim an AI job; retrying after 5 seconds"
                )
                try:
                    await asyncio.to_thread(
                        update_worker_heartbeat, error=str(exc)
                    )
                except Exception:
                    logger.exception("Could not record worker database error")
                await asyncio.sleep(5)
                continue

            if job is None:
                await asyncio.sleep(POLL_INTERVAL_SECONDS)
                continue

            try:
                success = await asyncio.to_thread(process_job, job)
            except Exception as exc:
                logger.exception(
                    "Unexpected worker error while processing job %s",
                    job.get("job_id")
                )
                try:
                    await asyncio.to_thread(
                        update_worker_heartbeat, error=str(exc)
                    )
                except Exception:
                    logger.exception("Could not record worker processing error")
                await asyncio.sleep(5)
                continue

            if success:
                try:
                    await asyncio.to_thread(
                        update_worker_heartbeat, success=True
                    )
                except Exception:
                    logger.exception("Could not record successful worker job")

                try:
                    await invalidate_complaint_cache_async()
                except Exception:
                    logger.exception(
                        "Cache invalidation failed; worker will continue"
                    )
            else:
                try:
                    await asyncio.to_thread(
                        update_worker_heartbeat,
                        error="Job processing failed; retry/failure handling was invoked."
                    )
                except Exception:
                    logger.exception("Could not record worker job failure")

    except asyncio.CancelledError:
        logger.info("Worker shutdown requested")
        raise

    finally:
        try:
            await asyncio.to_thread(
                update_worker_heartbeat, status="stopped"
            )
        except Exception:
            logger.exception("Could not mark worker as stopped")

        try:
            await close_redis()
        except Exception:
            logger.exception("Redis shutdown failed")

        logger.info("NIVADA AI worker stopped")


if __name__ == "__main__":
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        logger.info("Worker stopped by user")



