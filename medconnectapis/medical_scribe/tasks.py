import logging

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings

from .services import (
    RetryableGenerationError,
    execute_generation_request,
    finalize_request_failure,
)

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    soft_time_limit=settings.SCRIBE_TASK_SOFT_TIME_LIMIT,
    time_limit=settings.SCRIBE_TASK_TIME_LIMIT,
)
def generate_draft_task(self, request_id: int) -> None:
    is_retry = (getattr(self.request, "retries", 0) or 0) > 0
    try:
        execute_generation_request(request_id, is_retry=is_retry)
    except SoftTimeLimitExceeded:
        finalize_request_failure(request_id, error_code="TIMEOUT")
    except RetryableGenerationError as exc:
        retries = getattr(self.request, "retries", 0) or 0
        if retries >= settings.SCRIBE_MAX_RETRIES:
            finalize_request_failure(request_id, error_code=exc.error_code)
            return
        raise self.retry(
            exc=RetryableGenerationError(exc.error_code),
            countdown=min(2**retries, 10),
            max_retries=settings.SCRIBE_MAX_RETRIES,
        ) from None
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "scribe_task_error request_id=%s error_type=%s",
            request_id,
            type(exc).__name__,
        )
        finalize_request_failure(request_id, error_code="INTERNAL_ERROR")
