"""Process durable recruiting jobs for configured organizations."""
import argparse
import logging
import os
import time

from sqlalchemy.exc import SQLAlchemyError

from .storage import store_from_environment

log = logging.getLogger(__name__)


def process_one(store) -> bool:
    job = store.claim_job()
    if job is None:
        return False
    try:
        if job["kind"] == "mark_due_tasks":
            store.mark_due_tasks()
        elif job["kind"] == "execute_automation":
            store.execute_automation(job.get("payload"))
        else:
            raise ValueError("Unknown job kind")
    except Exception as error:
        log.exception("Job %s failed on attempt %s", job["job_id"], job["attempt"])
        store.finish_job(job["job_id"], job["attempt"], False, f"{type(error).__name__}: {error}")
    else:
        store.finish_job(job["job_id"], job["attempt"], True)
    return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant-id", action="append", default=[])
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    tenant_ids = args.tenant_id or [value.strip() for value in os.getenv("WORKER_TENANT_IDS", "").split(",") if value.strip()]
    if not tenant_ids:
        parser.error("Provide --tenant-id or WORKER_TENANT_IDS.")
    if not os.getenv("DATABASE_URL"):
        parser.error("Set DATABASE_URL before running the worker.")
    logging.basicConfig(level=logging.INFO)
    base = store_from_environment()
    stores = [base.for_tenant(tenant) for tenant in dict.fromkeys(tenant_ids)]
    try:
        while True:
            try:
                processed = [process_one(store) for store in stores]
            except SQLAlchemyError:
                if args.once:
                    raise
                log.exception("Database unavailable while polling jobs")
                time.sleep(15)
                continue
            if args.once:
                break
            if not any(processed):
                time.sleep(5)
    finally:
        base.engine.dispose()


if __name__ == "__main__":
    main()
