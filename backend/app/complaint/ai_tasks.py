import logging

from starlette.concurrency import run_in_threadpool

from backend.app.complaint.ai_queue import claim_next_job
from backend.app.db.cache import invalidate_complaint_cache_async

logger = logging.getLogger(__name__)


async def process_complaint_ai_job(complaint_id: int) -> None:
    """
    Process one complaint using FastAPI's event loop and a thread-pool
    for synchronous AI/database work.
    """
    try:
        from backend.worker import process_job

        job = await run_in_threadpool(
            claim_next_job,
            complaint_id=complaint_id
        )

        if job is None:
            logger.info(
                "No due AI job found for complaint %s",
                complaint_id
            )
            return

        success = await run_in_threadpool(process_job, job)

        if not success:
            logger.warning(
                "AI processing attempt failed for complaint %s",
                complaint_id
            )

    except Exception:
        logger.exception(
            "Background AI processing failed for complaint %s",
            complaint_id
        )

    finally:
        try:
            await invalidate_complaint_cache_async()
        except Exception:
            logger.exception(
                "Could not invalidate complaint cache after AI processing"
            )
