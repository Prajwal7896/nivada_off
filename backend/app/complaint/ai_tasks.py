import asyncio
import logging

from backend.app.complaint.ai_queue import claim_next_job
from backend.app.db.cache import invalidate_complaint_cache_async

logger = logging.getLogger(__name__)


def process_complaint_ai_job(complaint_id: int) -> None:
    """
    Process only the AI job belonging to the newly submitted complaint.
    This is a one-shot FastAPI background task, not a permanent worker.
    """
    try:
        # Lazy import avoids a circular import: worker.py imports
        # prediction helpers from complaints.py.
        from backend.worker import process_job

        job = claim_next_job(complaint_id=complaint_id)
        if job is None:
            logger.info(
                "No due AI job found for complaint %s",
                complaint_id
            )
            return

        success = process_job(job)

        if not success:
            logger.warning(
                "AI processing attempt failed for complaint %s; "
                "the existing queue retry policy will handle it",
                complaint_id
            )

    except Exception:
        logger.exception(
            "Background AI processing failed for complaint %s",
            complaint_id
        )

    finally:
        try:
            # This callback is synchronous and runs in FastAPI's
            # background thread, so asyncio.run() is safe here.
            asyncio.run(invalidate_complaint_cache_async())
        except Exception:
            logger.exception(
                "Could not invalidate complaint cache after AI processing"
            )
