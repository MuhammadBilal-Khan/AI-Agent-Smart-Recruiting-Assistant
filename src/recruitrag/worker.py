"""Process durable recruiting jobs for every organization that has work due."""
import argparse
import logging
import os
import time

from sqlalchemy.exc import SQLAlchemyError

from . import alerts, autopilot, health
from .settings import validate_public_url
from .storage import MAX_ATTEMPTS, store_from_environment

log = logging.getLogger(__name__)
WATCH_SECONDS = 300


def process_one(store) -> bool:
    job = store.claim_job()
    if job is None:
        return False
    try:
        if job["kind"] == "mark_due_tasks":
            store.mark_due_tasks()
        elif job["kind"] == "execute_automation":
            store.execute_automation(job.get("payload"))
        elif job["kind"] == "assess_application":
            autopilot.assess(store, job["payload"]["application_id"])
        elif job["kind"] == "send_email":
            autopilot.send_email(store, job["payload"]["communication_id"])
        elif job["kind"] == "interview_reminder":
            autopilot.remind(store, job["payload"])
        else:
            raise ValueError("Unknown job kind")
    except Exception as error:
        # The message is kept with the job, inside the customer's own records, and not in the server log.
        log.error("Job %s failed on attempt %s: %s\n%s", job["job_id"], job["attempt"], type(error).__name__, alerts.trace(error))
        store.finish_job(job["job_id"], job["attempt"], False, f"{type(error).__name__}: {error}")
        if job["attempt"] >= MAX_ATTEMPTS:
            alerts.alert("worker", f"a {job['kind']} job gave up: {alerts.where(error)}")
    else:
        store.finish_job(job["job_id"], job["attempt"], True)
    return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant-id", action="append", default=[])
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    tenant_ids = args.tenant_id or [value.strip() for value in os.getenv("WORKER_TENANT_IDS", "").split(",") if value.strip()]
    if not os.getenv("DATABASE_URL"):
        parser.error("Set DATABASE_URL before running the worker.")
    logging.basicConfig(level=logging.INFO)
    validate_public_url()
    checked = time.monotonic()  # the first check waits, so a restart can catch up first
    base = store_from_environment()
    try:
        while True:
            try:
                # One job per organization per round, so a busy customer cannot hold up the others.
                processed = [process_one(base.for_tenant(tenant))
                             for tenant in dict.fromkeys(tenant_ids or base.tenants_with_work())]
            except SQLAlchemyError:
                if args.once:
                    raise
                log.exception("Database unavailable while polling jobs")
                alerts.alert("worker", "the database is unavailable")
                time.sleep(15)
                continue
            if args.once:
                break
            if time.monotonic() - checked > WATCH_SECONDS:
                checked = time.monotonic()
                for problem in health.problems(base):
                    alerts.alert("health check", f"{problem} needs attention")
            if not any(processed):
                time.sleep(2)
    finally:
        base.engine.dispose()


if __name__ == "__main__":
    main()
