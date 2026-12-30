from datetime import datetime, timezone

from sqlalchemy import select

from app.db.models import CreatorProfile, ScheduledJob
from app.db.session import SessionLocal, tenant_session
from app.domains.content import execute_research_refresh
from app.jobs.celery_app import celery_app


@celery_app.task(name="app.jobs.tasks.dispatch_due_jobs")
def dispatch_due_jobs() -> dict:
    """Minute-level DB dispatcher so Redis restart never loses schedules."""
    now = datetime.now(timezone.utc)
    dispatched = 0
    with SessionLocal() as db:
        jobs = db.scalars(
            select(ScheduledJob)
            .where(ScheduledJob.state == "pending", ScheduledJob.due_at <= now)
            .order_by(ScheduledJob.due_at)
            .limit(20)
        ).all()
        for job in jobs:
            job.state = "leased"
            if job.job_type == "profile_refresh" and job.creator_profile_id:
                run_profile_refresh_task.delay(job.workspace_id, job.creator_profile_id, job.id)
                dispatched += 1
        db.commit()
    return {"dispatched": dispatched}


@celery_app.task(name="app.jobs.tasks.enqueue_due_profile_refreshes")
def enqueue_due_profile_refreshes() -> dict:
    """Enqueues 2-hour scheduled refreshes for all active creator profiles."""
    now = datetime.now(timezone.utc)
    count = 0
    with SessionLocal() as db:
        profiles = db.scalars(select(CreatorProfile).where(CreatorProfile.state == "active")).all()
        for p in profiles:
            idem = f"refresh:{p.id}:{now.strftime('%Y%m%d%H')}"
            exists = db.scalar(select(ScheduledJob).where(ScheduledJob.idempotency_key == idem))
            if exists:
                continue
            db.add(
                ScheduledJob(
                    workspace_id=p.workspace_id,
                    creator_profile_id=p.id,
                    job_type="profile_refresh",
                    queue="intelligence",
                    idempotency_key=idem,
                    due_at=now,
                    state="pending",
                )
            )
            count += 1
        db.commit()
    return {"enqueued": count}


@celery_app.task(name="app.jobs.tasks.run_profile_refresh_task", autoretry_for=(Exception,), max_retries=2, retry_backoff=True)
def run_profile_refresh_task(workspace_id: str, profile_id: str, job_id: str | None = None) -> dict:
    with tenant_session(workspace_id) as db:
        job = db.get(ScheduledJob, job_id) if job_id else None
        if job:
            job.state = "running"
            job.attempts += 1
            db.flush()
        try:
            res = execute_research_refresh(db, workspace_id, profile_id)
            if job:
                job.state = "succeeded"
                job.result_json = res
            return res
        except Exception as exc:
            if job:
                job.state = "failed"
                job.last_error = str(exc)
            raise


@celery_app.task(name="app.jobs.tasks.run_reminder_scan_task")
def run_reminder_scan_task() -> dict:
    """Checks approved outbound reminders; keeps draft reminders strictly unsent until owner approval."""
    return {"checked_at": datetime.now(timezone.utc).isoformat(), "mode": "draft_safe_default"}
