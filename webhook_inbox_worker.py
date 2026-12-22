"""Leased at-least-once processing; financial handlers retain settlement authority."""

import json
import logging
import random
import re
import uuid
from dataclasses import dataclass
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from webhook_inbox import utc_now
from webhook_inbox_models import WebhookInboxEvent, WebhookInboxJob, WebhookInboxWorker

logger = logging.getLogger("snchatbot")
TERMINAL_OUTCOMES = frozenset(
    {
        "duplicate",
        "idempotent",
        "finalized",
        "posted",
        "held",
        "updated",
        "ignored_out_of_order",
        "received",
        "ignored",
    }
)


@dataclass(frozen=True)
class Claim:
    event_id: str
    token: str


class RetryResult(Exception):
    pass


def report(event_id, state, category=None, request_id=None):
    logger.log(
        logging.ERROR if state == "dead_letter" else logging.INFO,
        json.dumps(
            {
                "event": "payments.razorpay_inbox_worker",
                "level": "error" if state == "dead_letter" else "info",
                "inbox_id": event_id,
                "state": state,
                "error_category": category,
                "request_id": request_id,
                "timestamp": utc_now().isoformat() + "Z",
            },
            sort_keys=True,
        ),
    )


def heartbeat(factory, settings, worker_id, now=None):
    if not settings.enabled or not settings.worker_enabled:
        return
    with factory() as db:
        insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
        now = now or utc_now()
        db.execute(
            insert(WebhookInboxWorker)
            .values(id=worker_id, scope=settings.scope, last_seen_at=now)
            .on_conflict_do_update(
                index_elements=["id"], set_={"last_seen_at": now, "scope": settings.scope}
            )
        )
        db.commit()


def claim_one(factory, settings, now=None, *, allow_sqlite=False, event_id=None):
    if not settings.enabled or not settings.worker_enabled:
        return None
    if event_id is not None and (
        not isinstance(event_id, str) or not re.fullmatch(r"[0-9a-f]{32}", event_id)
    ):
        raise ValueError("Invalid inbox receipt identity")
    now = now or utc_now()
    with factory() as db:
        dialect = db.get_bind().dialect.name
        if dialect != "postgresql" and not (allow_sqlite and dialect == "sqlite"):
            raise ValueError("Webhook workers require PostgreSQL")
        due = or_(
            and_(WebhookInboxJob.state.in_(["pending", "retry"]), WebhookInboxJob.due_at <= now),
            and_(WebhookInboxJob.state == "processing", WebhookInboxJob.lease_until <= now),
        )
        row = db.scalar(
            select(WebhookInboxJob)
            .join(WebhookInboxEvent)
            .where(
                WebhookInboxEvent.scope == settings.scope,
                due,
                True if event_id is None else WebhookInboxJob.event_id == event_id,
            )
            .order_by(WebhookInboxJob.due_at, WebhookInboxJob.event_id)
            .with_for_update(skip_locked=True, of=WebhookInboxJob)
            .limit(1)
        )
        if row is None:
            return None
        if row.attempts >= settings.max_attempts:
            row.state = "dead_letter"
            row.error_category = "lease_attempts_exhausted"
            row.lease_token = row.lease_until = None
            row.updated_at = now
            db.commit()
            report(row.event_id, "dead_letter", "lease_attempts_exhausted")
            return None
        token = uuid.uuid4().hex
        # Compare-and-swap also makes the single-threaded SQLite test path deterministic.
        changed = db.execute(
            update(WebhookInboxJob)
            .where(
                WebhookInboxJob.event_id == row.event_id,
                WebhookInboxJob.attempts == row.attempts,
                due,
            )
            .values(
                state="processing",
                attempts=row.attempts + 1,
                lease_token=token,
                lease_until=now + timedelta(seconds=settings.lease_seconds),
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        ).rowcount
        identity = row.event_id
        db.commit()
        return Claim(identity, token) if changed else None


def retry_delay(settings, attempts, jitter=random.random):
    base = min(settings.max_retry_seconds, settings.retry_seconds * 2 ** max(0, attempts - 1))
    return min(settings.max_retry_seconds, base + base * 0.2 * jitter())


def error_category(exc):
    if (
        isinstance(exc, HTTPException)
        and 400 <= exc.status_code < 500
        and exc.status_code not in {408, 429}
    ):
        return "payment_review_required", False
    if isinstance(exc, RetryResult):
        return "handler_not_finalized", True
    return "processing_unavailable", True


def process_claim(factory, settings, claim, handler, now=None, *, after_business_commit=None):
    if not settings.enabled or not settings.worker_enabled:
        return "disabled"
    clock = (lambda: now) if now is not None else utc_now
    with factory() as queue:
        job = queue.scalar(
            select(WebhookInboxJob)
            .where(WebhookInboxJob.event_id == claim.event_id)
            .with_for_update(of=WebhookInboxJob)
        )
        if job is None or job.state != "processing" or job.lease_token != claim.token:
            return "stale_claim"
        receipt = queue.get(WebhookInboxEvent, claim.event_id)
        if receipt.scope != settings.scope:
            return "stale_claim"
        # Keep this row locked while a DIFFERENT session executes existing handlers.
        # Some handlers commit internally. Queue completion must survive neither ahead
        # of that commit nor in it: a crash between commits safely retries settlement.
        with factory() as business:
            try:
                result = handler(business, json.loads(receipt.payload_json))
                outcome = result.get("status") if isinstance(result, dict) else None
                if outcome in {"unmatched", "finalization_failed", "retry", "order_not_found"}:
                    raise RetryResult()
                if not isinstance(outcome, str) or outcome not in TERMINAL_OUTCOMES:
                    raise RetryResult()
                business.commit()
                if after_business_commit:
                    after_business_commit()
                job.state = "done"
                job.outcome = outcome
                job.error_category = None
                job.completed_at = clock()
            except Exception as exc:
                business.rollback()
                category, retryable = error_category(exc)
                job.state = (
                    "retry" if retryable and job.attempts < settings.max_attempts else "dead_letter"
                )
                job.error_category = category
                if job.state == "retry":
                    job.due_at = clock() + timedelta(seconds=retry_delay(settings, job.attempts))
        job.updated_at = clock()
        job.lease_token = job.lease_until = None
        state, category, request_id = job.state, job.error_category, receipt.request_id
        queue.commit()
        report(claim.event_id, state, category, request_id)
        return state


def run_one(factory, settings, handler, now=None, *, allow_sqlite=False, event_id=None):
    claim = claim_one(factory, settings, now, allow_sqlite=allow_sqlite, event_id=event_id)
    return process_claim(factory, settings, claim, handler, now) if claim else "idle"
