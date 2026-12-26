"""Celery Beat wakes a durable PostgreSQL queue; every job has a persisted due time."""
import logging
from concurrent.futures import ThreadPoolExecutor
from celery import Celery
from app.config import settings
from app.dispatch import dispatch_order, due_jobs
from app.redis_client import get_redis

logger = logging.getLogger(__name__)
celery = Celery("tomato_live", broker=settings.redis_url, backend=settings.redis_url)
celery.conf.update(
    task_default_queue=settings.dispatch_queue_name,
    task_routes={"app.tasks.*": {"queue": settings.dispatch_queue_name}},
    worker_prefetch_multiplier=1,
    broker_pool_limit=settings.celery_broker_pool_limit,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_ignore_result=True,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "sweep-durable-dispatch-jobs": {
            "task": "app.tasks.sweep_dispatch",
            "schedule": settings.dispatch_poll_seconds,
            "options": {"expires": 2.0},
        }
    },
)


@celery.task(name="app.tasks.dispatch_ready_order")
def dispatch_ready_order(order_id):
    offer = dispatch_order(order_id)
    return offer.id if offer else None


def _process_one(order_id):
    try:
        dispatch_order(order_id)
        return 1
    except Exception:
        # The committed due job remains available for a future sweep.
        logger.exception("Dispatch failed for order %s", order_id)
        return 0


@celery.task(name="app.tasks.sweep_dispatch")
def sweep_dispatch():
    order_ids = due_jobs(limit=100)
    # Each call opens its own SessionLocal; no Session is shared between
    # threads. Bound parallel I/O by the worker SQL connection pool.
    workers = min(settings.dispatch_sweep_workers, settings.db_pool_size, len(order_ids))
    if workers <= 1:
        return sum(_process_one(oid) for oid in order_ids)
    # Initialize the process-local Redis client before threads use it.
    get_redis()
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dispatch") as pool:
        return sum(pool.map(_process_one, order_ids))
