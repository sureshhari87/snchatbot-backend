"""Explicitly activated checkout webhook worker. No work occurs by default."""

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", help="Explicitly permit processing queued events"
    )
    parser.add_argument("--once", action="store_true", help="Process at most one event and exit")
    args = parser.parse_args()
    if not args.run:
        print("Worker not started. No database or provider access performed.")
        return 0
    if Path(".env").exists():
        print("Worker stopped: use explicit service environment, not a working-directory .env.")
        return 2
    if (
        os.getenv("RAZORPAY_WEBHOOK_INBOX_ENABLED") != "1"
        or os.getenv("RAZORPAY_WEBHOOK_WORKER_ENABLED") != "1"
    ):
        print("Worker stopped: both explicit enable settings are required.")
        return 2
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from webhook_inbox import settings_from_env

        settings = settings_from_env()
        from config import DATABASE_URL

        if not DATABASE_URL.startswith("postgresql"):
            raise ValueError("Persistent PostgreSQL is required")
        import main as backend
        from database import SessionLocal
        from webhook_inbox_worker import heartbeat, run_one

        worker_id = uuid.uuid4().hex
        while True:
            heartbeat(SessionLocal, settings, worker_id)
            result = run_one(SessionLocal, settings, backend.apply_razorpay_webhook)
            print(json.dumps({"event": "webhook_worker.cycle", "status": result}), flush=True)
            if args.once:
                return 0
            if result == "idle":
                time.sleep(2)
    except KeyboardInterrupt:
        return 0
    except Exception:
        print(
            "Worker stopped safely. Check sanitized worker logs; no automatic deployment performed."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
