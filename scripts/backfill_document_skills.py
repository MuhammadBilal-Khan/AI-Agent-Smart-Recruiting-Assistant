"""Populate the document skill index for one existing organization."""

import argparse
import os

from recruitrag.storage import store_from_environment


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant-id", required=True)
    args = parser.parse_args()
    if not os.getenv("DATABASE_URL"):
        parser.error("Set DATABASE_URL to the target database first.")
    store = store_from_environment().for_tenant(args.tenant_id)
    try:
        print(f"Processed {store.backfill_document_skills()} documents.")
    finally:
        store.engine.dispose()


if __name__ == "__main__":
    main()
