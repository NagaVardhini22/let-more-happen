from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "creator_brahma",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.jobs.tasks"],
)

celery_app.conf.update(
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_reject_on_worker_lost=True,
    task_time_limit=1200,
    task_soft_time_limit=1080,
    broker_transport_options={"visibility_timeout": 3600},
    task_routes={
        "app.jobs.tasks.dispatch_due_jobs": {"queue": "maintenance"},
        "app.jobs.tasks.run_profile_refresh_task": {"queue": "intelligence"},
        "app.jobs.tasks.run_reminder_scan_task": {"queue": "notifications"},
    },
    beat_schedule={
        "dispatch-due-jobs-every-minute": {
            "task": "app.jobs.tasks.dispatch_due_jobs",
            "schedule": 60.0,
        },
        "scan-due-reminders-every-minute": {
            "task": "app.jobs.tasks.run_reminder_scan_task",
            "schedule": 60.0,
        },
        "periodic-2h-refresh-sweep": {
            "task": "app.jobs.tasks.enqueue_due_profile_refreshes",
            "schedule": crontab(minute="0", hour="*/2"),
        },
    },
)
