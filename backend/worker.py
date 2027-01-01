from backend.app.complaint.translator import translate_to_english
import asyncio
import logging
import os
import re
import signal
import time
import socket
from datetime import datetime

from sqlalchemy import func

from backend.app.db.db import SessionLocal
from backend.app.db.model import (
    Complaint,
    Assignment,
    ComplaintAIJob,
    ComplaintCategory,
    Department,
    PredictionLog,
    WorkerHeartbeat,
    HealthcarePrediction,
    WasteCollection,
)
from backend.app.healthcare.capability_matching import (
    select_healthcare_officer,
)
from backend.app.services.jurisdiction_eligibility import eligible_officers_for_complaint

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


_ELECTRICITY_WIRE_PATTERN = re.compile(
    r"\b(?:wire|wires|cable|cables|conductor|power line|electric line)\b",
    re.IGNORECASE,
)

_ELECTRICITY_HAZARD_PATTERN = re.compile(
    r"\b(?:fallen|downed|hanging|exposed|bare|live|sparking|spark|"
    r"snapped|broken|dangling|lying|touching|on the ground)\b",
    re.IGNORECASE,
)


def is_possible_live_wire_hazard(text: str) -> bool:
    """Conservative live-wire flag with local negation handling."""
    if not isinstance(text, str) or not text.strip():
        return False

    negation_words = {
        "no", "not", "never", "without",
        "isn't", "aren't", "wasn't", "weren't",
        "doesn't", "don't", "didn't", "cannot", "can't",
    }

    # Evaluate separate clauses so a negated statement does not suppress
    # a genuine hazard mentioned after "but" or "however".
    clauses = re.split(
        r"[.!?;\n]+|\b(?:but|however|although|except|yet)\b",
        text,
        flags=re.IGNORECASE,
    )

    for clause in clauses:
        if not _ELECTRICITY_WIRE_PATTERN.search(clause):
            continue

        for hazard in _ELECTRICITY_HAZARD_PATTERN.finditer(clause):
            before = re.findall(
                r"[\w']+",
                clause[:hazard.start()].lower(),
            )[-5:]

            after = re.findall(
                r"[\w']+",
                clause[hazard.end():].lower(),
            )[:3]

            # "not only exposed" is not a negated hazard.
            before_negated = any(
                word in negation_words
                and not (
                    word == "not"
                    and index + 1 < len(before)
                    and before[index + 1] == "only"
                )
                for index, word in enumerate(before)
            )

            after_negated = any(
                word in negation_words
                for word in after
            )

            if before_negated or after_negated:
                continue

            return True

    return False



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



def dispatch_water_village_alert(complaint_id: int) -> None:
    try:
        from backend.app.water.monitoring import process_water_village_alert
        created = process_water_village_alert(complaint_id)
        if created:
            logger.info("WATER_VILLAGE_ALERT_CREATED complaint=%s", complaint_id)
    except Exception:
        logger.exception(
            "Water village alert processing failed for complaint %s",
            complaint_id,
        )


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

        electricity_case = (
            category_name.strip().casefold() == "electricity"
        )
        electricity_result = None
        electricity_hazard = False

        # The specialist is called only after Model 1 selects Electricity.
        if electricity_case:
            electricity_hazard = is_possible_live_wire_hazard(
                english_text
            )

            try:
                from backend.app.electricity.inference import (
                    predict_electricity_subtype,
                )
                electricity_result = predict_electricity_subtype(
                    english_text
                )
            except Exception:
                logger.exception(
                    "Electricity subtype inference failed for complaint %s",
                    complaint_id,
                )
                electricity_result = {
                    "label": None,
                    "predicted_label": None,
                    "confidence": None,
                    "status": "unavailable",
                    "identifier": None,
                    "version": None,
                }

            logger.info(
                "ELECTRICITY_PREDICTION complaint=%s subtype=%s "
                "confidence=%s status=%s possible_wire_hazard=%s",
                complaint_id,
                electricity_result.get("label"),
                electricity_result.get("confidence"),
                electricity_result.get("status"),
                electricity_hazard,
            )

        # Waste uses the existing broad classifier. No verified subtype
        # model is currently configured, so do not fabricate subtype labels.
        waste_case = category_name.strip().casefold() == "waste"
        if waste_case:
            logger.info(
                "WASTE_CLASSIFICATION complaint=%s category=%s "
                "subtype_inference=not_configured",
                complaint_id,
                category_name,
            )

        healthcare_results = []
        water_result = None
        from backend.app.healthcare.inference import is_health_category
        if is_health_category(category_name):
            from backend.app.healthcare.inference import predict, confidence_status
            from backend.app.healthcare.inference import InferenceUnavailable
            for stage in ("profession", "service"):
                try:
                    prediction = predict(stage, english_text)
                    threshold = float(os.getenv(
                        f"CIVIX_{stage.upper()}_CONFIDENCE_THRESHOLD", "0.60"
                    ))
                    status = confidence_status(prediction["confidence"], threshold)
                    healthcare_results.append({"stage": stage, "status": status, **prediction})
                except (InferenceUnavailable, ValueError) as exc:
                    healthcare_results.append({
                        "stage": stage, "status": "unavailable", "label": None,
                        "confidence": None, "identifier": None, "version": None,
                        "error": str(exc),
                    })

        if category_name.strip().casefold() == "water":
            try:
                from backend.app.water.inference import predict_water_subtype
                water_result = predict_water_subtype(english_text)
                logger.info(
                    "WATER_PREDICTION complaint=%s subtype=%s confidence=%s status=%s",
                    complaint_id,
                    water_result.get("label"),
                    water_result.get("confidence"),
                    water_result.get("status"),
                )
            except Exception:
                logger.exception(
                    "Water subtype inference failed for complaint %s",
                    complaint_id,
                )
                water_result = {
                    "label": None,
                    "confidence": None,
                    "status": "review_required",
                }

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
                dispatch_water_village_alert(complaint_id)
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

            complaint.category_id = category.id
            complaint.department_id = department.id
            complaint.water_subtype = (
                water_result.get("label") if water_result else None
            )

            if electricity_case:
                result_status = (
                    electricity_result.get("status")
                    if electricity_result else "unavailable"
                )
                result_label = (
                    electricity_result.get("label")
                    if electricity_result else None
                )

                if result_status == "completed" and result_label:
                    electricity_status = "classified"
                    electricity_subtype = result_label
                elif result_status == "unavailable":
                    electricity_status = "unavailable"
                    electricity_subtype = None
                else:
                    electricity_status = "review_required"
                    electricity_subtype = None

                complaint.electricity_subtype = electricity_subtype
                complaint.electricity_subtype_status = electricity_status

                complaint.electricity_review_required = (
                    electricity_hazard
                    or electricity_status != "classified"
                )

                if electricity_hazard:
                    complaint.electricity_review_reason = (
                        "possible_live_wire_hazard"
                    )
                    complaint.priority = "high"
                elif electricity_status == "unavailable":
                    complaint.electricity_review_reason = (
                        "electricity_model_unavailable"
                    )
                elif electricity_status != "classified":
                    complaint.electricity_review_reason = (
                        "electricity_subtype_requires_manual_review"
                    )
                else:
                    complaint.electricity_review_reason = None

                logger.info(
                    "ELECTRICITY_WORKFLOW complaint=%s subtype=%s "
                    "subtype_status=%s review_required=%s "
                    "priority=%s review_reason=%s",
                    complaint.id,
                    complaint.electricity_subtype,
                    complaint.electricity_subtype_status,
                    complaint.electricity_review_required,
                    complaint.priority,
                    complaint.electricity_review_reason,
                )

            if waste_case:
                # No verified Waste subtype model is configured.
                # Preserve the broad Waste category and route subtype for review.
                complaint.waste_subtype = None
                complaint.waste_subtype_status = "manual_review"

                logger.info(
                    "WASTE_WORKFLOW complaint=%s location_type=%s "
                    "department=%s subtype=%s subtype_status=%s",
                    complaint.id,
                    complaint.waste_location_type or "not_selected",
                    department.name,
                    complaint.waste_subtype or "unclassified",
                    complaint.waste_subtype_status,
                )

            healthcare_case = is_health_category(category.name)
            if healthcare_case:
                predictions_by_stage = {
                    result["stage"]: result
                    for result in healthcare_results
                    if result.get("status") == "completed"
                    and result.get("label")
                }
                profession_result = predictions_by_stage.get("profession")
                service_result = predictions_by_stage.get("service")

                selected_officer = None
                if profession_result and service_result:
                    selected_officer = select_healthcare_officer(
                        db=db,
                        complaint=complaint,
                        profession=profession_result["label"],
                        service=service_result["label"],
                    )

                matching_officers = (
                    [selected_officer] if selected_officer is not None else []
                )
            else:
                matching_officers = eligible_officers_for_complaint(
                    db=db,
                    complaint=complaint,
                    department_id=department.id,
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

            # Step 6: create one tracking record for explicitly selected
            # Household Waste complaints. Geofence and confirmation events
            # are handled by later workflow steps.
            if waste_case and complaint.waste_location_type == "Household":
                collection = (
                    db.query(WasteCollection)
                    .filter(
                        WasteCollection.complaint_id == complaint.id
                    )
                    .first()
                )

                if collection is None:
                    initial_collection_status = (
                        "assigned"
                        if complaint.assigned_admin_id is not None
                        else "queued"
                    )
                    collection = WasteCollection(
                        complaint_id=complaint.id,
                        assigned_admin_id=complaint.assigned_admin_id,
                        status=initial_collection_status,
                    )
                    db.add(collection)

                    logger.info(
                        "WASTE_COLLECTION_CREATED complaint=%s status=%s "
                        "assigned_admin_id=%s",
                        complaint.id,
                        initial_collection_status,
                        complaint.assigned_admin_id,
                    )
                else:
                    logger.info(
                        "WASTE_COLLECTION_EXISTS complaint=%s status=%s",
                        complaint.id,
                        collection.status,
                    )

            if healthcare_case:
                complaint.status = "healthcare review"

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

            for result in healthcare_results:
                db.add(HealthcarePrediction(
                    complaint_id=complaint.id,
                    model_stage=result["stage"],
                    label=result.get("label"),
                    confidence=result.get("confidence"),
                    model_identifier=result.get("identifier"),
                    model_version=result.get("version"),
                    status=result["status"],
                    error=result.get("error"),
                ))

            job.status = "completed"
            job.locked_at = None
            job.last_error = None

            db.commit()

        dispatch_water_village_alert(complaint_id)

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


def _register_shutdown_handlers(loop: asyncio.AbstractEventLoop, stop_event: asyncio.Event):
    """Register SIGINT/SIGTERM handlers that trigger graceful drain-and-exit."""
    registered = []
    previous_handlers = {}

    def request_shutdown(signum=None):
        logger.info("Shutdown signal received (%s); draining worker loop", signum)
        stop_event.set()

    for name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, request_shutdown, sig)
            registered.append(("loop", sig))
        except (NotImplementedError, RuntimeError, ValueError):
            try:
                previous_handlers[sig] = signal.getsignal(sig)

                def _threadsafe_handler(signum, frame):
                    loop.call_soon_threadsafe(request_shutdown, signum)

                signal.signal(sig, _threadsafe_handler)
                registered.append(("signal", sig))
            except (ValueError, OSError):
                logger.debug("Could not install signal handler for %s", name)

    def cleanup():
        for mode, sig in registered:
            try:
                if mode == "loop":
                    loop.remove_signal_handler(sig)
                elif sig in previous_handlers:
                    signal.signal(sig, previous_handlers[sig])
            except (NotImplementedError, RuntimeError, ValueError, OSError):
                pass

    return cleanup


async def _sleep_or_stop(stop_event: asyncio.Event, timeout: float) -> None:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        pass


async def run_worker(stop_event: asyncio.Event | None = None):
    if stop_event is None:
        stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    cleanup_signals = _register_shutdown_handlers(loop, stop_event)

    logger.info("NIVADA AI worker started: %s", WORKER_ID)

    try:
        try:
            await asyncio.to_thread(update_worker_heartbeat)
        except Exception:
            logger.exception("Initial worker heartbeat failed")

        last_heartbeat = time.monotonic()

        while not stop_event.is_set():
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
                await _sleep_or_stop(stop_event, 5)
                continue

            if job is None:
                await _sleep_or_stop(stop_event, POLL_INTERVAL_SECONDS)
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
                await _sleep_or_stop(stop_event, 5)
                continue

            if success:
                try:
                    await asyncio.to_thread(
                        update_worker_heartbeat, success=True
                    )
                except Exception:
                    logger.exception("Could not record successful worker job")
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
        cleanup_signals()

        try:
            await asyncio.to_thread(
                update_worker_heartbeat, status="stopped"
            )
        except Exception:
            logger.exception("Could not mark worker as stopped")

        logger.info("NIVADA AI worker stopped")


if __name__ == "__main__":
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        logger.info("Worker stopped by user")





