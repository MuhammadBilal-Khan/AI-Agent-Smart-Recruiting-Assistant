"""Mark due recruiting tasks for one organization. Run periodically."""
import argparse
import os

from recruitrag.storage import store_from_environment


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant-id", required=True)
    args = parser.parse_args()
    if not os.getenv("DATABASE_URL"):
        parser.error("Set DATABASE_URL before processing tasks.")
    store = store_from_environment().for_tenant(args.tenant_id)
    try:
        print(f"Marked {store.mark_due_tasks()} tasks due.")
    finally:
        store.engine.dispose()


if __name__ == "__main__":
    main()
