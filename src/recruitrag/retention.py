"""Periodic deletion worker for expired screening runs."""

from __future__ import annotations

import logging
import os
import time

from sqlalchemy.exc import SQLAlchemyError

from . import alerts
from .storage import store_from_environment


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    interval = int(os.getenv("RETENTION_SWEEP_SECONDS", "3600"))
    if interval < 60 or interval > 86_400:
        raise ValueError("RETENTION_SWEEP_SECONDS must be between 60 and 86400.")
    store = store_from_environment("RETENTION_DATABASE_URL")
    while True:
        try:
            removed = store.purge_expired(all_tenants=True)
        except SQLAlchemyError as error:
            logging.error("Expired records could not be deleted: %s", type(error).__name__)
            alerts.alert("retention", "expired records could not be deleted")
            removed = 0
        if removed:
            logging.info("Removed %s expired screening runs.", removed)
        time.sleep(interval)


if __name__ == "__main__":
    main()
