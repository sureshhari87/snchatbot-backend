"""Opt-in ingress. Acknowledgment means committed receipt, not completed payment."""

import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from webhook_inbox_models import TABLES as TABLES
from webhook_inbox_models import WebhookInboxEvent, WebhookInboxJob, WebhookInboxWorker


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class InboxCollision(Exception):
    pass


@dataclass(frozen=True)
class InboxSettings:
    enabled: bool = False
    worker_enabled: bool = False
    scope: str = "test:test"
    max_attempts: int = 8
    lease_seconds: int = 120
    retry_seconds: int = 5
    max_retry_seconds: int = 900
    heartbeat_seconds: int = 300

    def __post_init__(self):
        if not re.fullmatch(r"[a-z0-9_-]{1,60}:(test|live)", self.scope):
            raise ValueError("Invalid inbox scope")
        for value, low, high in (
            (self.max_attempts, 1, 30),
            (self.lease_seconds, 30, 900),
            (self.retry_seconds, 1, 300),
            (self.max_retry_seconds, self.retry_seconds, 86400),
            (self.heartbeat_seconds, 30, 3600),
        ):
            if type(value) is not int or not low <= value <= high:
                raise ValueError("Invalid inbox limits")


def enabled():
    return os.getenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", "0").lower() in {"1", "true"}


def settings_from_env():
    active = enabled()
    worker = os.getenv("RAZORPAY_WEBHOOK_WORKER_ENABLED", "0").lower() in {"1", "true"}
    env = os.getenv("APP_ENV", "local").lower()
    key = os.getenv("RAZORPAY_KEY_ID", "")
    mode = "live" if key.startswith("rzp_live_") else "test"
    if active and not key.startswith(("rzp_test_", "rzp_live_")):
        raise ValueError("Inbox requires an explicit provider key mode")
    if active and env != "production" and mode != "test":
        raise ValueError("Non-production inbox requires TEST credentials")
    return InboxSettings(
        enabled=active,
        worker_enabled=worker,
        scope=env + ":" + mode,
        max_attempts=int(os.getenv("RAZORPAY_WEBHOOK_MAX_ATTEMPTS", "8")),
        lease_seconds=int(os.getenv("RAZORPAY_WEBHOOK_LEASE_SECONDS", "120")),
        retry_seconds=int(os.getenv("RAZORPAY_WEBHOOK_RETRY_SECONDS", "5")),
        max_retry_seconds=int(os.getenv("RAZORPAY_WEBHOOK_MAX_RETRY_SECONDS", "900")),
        heartbeat_seconds=int(os.getenv("RAZORPAY_WEBHOOK_HEARTBEAT_SECONDS", "300")),
    )


def safe_identifier(value, length=100):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9_.:-]{1," + str(length) + "}", value
    ):
        raise ValueError("Invalid webhook identifier")
    return value


def minimized_payload(payload, event_key):
    name = safe_identifier(payload.get("event"), 80)
    if not name:
        raise ValueError("Webhook event name required")
    result = {"id": event_key, "event": name, "payload": {}}
    for kind in ("payment", "order", "refund", "dispute"):
        wrapper = payload.get("payload", {})
        if not isinstance(wrapper, dict):
            raise ValueError("Invalid webhook payload")
        wrapper = wrapper.get(kind)
        if wrapper is None:
            continue
        entity = wrapper.get("entity") if isinstance(wrapper, dict) else None
        if not isinstance(entity, dict):
            raise ValueError("Invalid webhook entity")
        clean = {}
        for field in (
            "id",
            "order_id",
            "payment_id",
            "currency",
            "status",
            "refund_status",
            "entity",
        ):
            if entity.get(field) is not None:
                clean[field] = safe_identifier(entity[field])
        for field in ("amount", "amount_refunded", "created_at"):
            if field in entity:
                if type(entity[field]) is not int or entity[field] < 0:
                    raise ValueError("Invalid webhook amount or timestamp")
                clean[field] = entity[field]
        if "captured" in entity:
            if type(entity["captured"]) is not bool:
                raise ValueError("Invalid webhook capture flag")
            clean["captured"] = entity["captured"]
        result["payload"][kind] = {"entity": clean}
    return result


def _existing(db, settings, account, key, digest):
    # This is deliberately a non-locking read: worker locks must not delay redelivery ACKs.
    rows = db.scalars(
        select(WebhookInboxEvent).where(
            WebhookInboxEvent.scope == settings.scope,
            WebhookInboxEvent.account_id == account,
            or_(WebhookInboxEvent.event_key == key, WebhookInboxEvent.body_sha256 == digest),
        )
    ).all()
    for row in rows:
        if row.event_key == key and row.body_sha256 != digest:
            raise InboxCollision()
    return rows[0] if rows else None


def persist(db, raw_body, payload, event_header, settings, request_id=None, now=None):
    """Caller has verified the raw-body signature. Own and commit the receipt transaction."""
    if not settings.enabled:
        raise ValueError("Inbox is disabled")
    now = now or utc_now()
    digest = hashlib.sha256(raw_body).hexdigest()
    key = safe_identifier(event_header, 180) if event_header else "body:" + digest
    account = safe_identifier(payload.get("account_id")) or ""
    clean = minimized_payload(payload, key)
    old = _existing(db, settings, account, key, digest)
    if old:
        identity = old.id
        db.rollback()
        return identity, True
    dialect = db.get_bind().dialect.name
    insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}.get(dialect)
    if insert is None:
        raise ValueError("Unsupported inbox storage")
    event_id = uuid.uuid4().hex
    statement = (
        insert(WebhookInboxEvent)
        .values(
            id=event_id,
            scope=settings.scope,
            account_id=account,
            event_key=key,
            body_sha256=digest,
            event_name=clean["event"],
            payload_json=json.dumps(clean, sort_keys=True, separators=(",", ":")),
            received_at=now,
            request_id=safe_identifier(request_id),
        )
        .on_conflict_do_nothing()
        .returning(WebhookInboxEvent.id)
    )
    inserted = db.scalar(statement)
    if not inserted:
        old = _existing(db, settings, account, key, digest)
        if not old:
            raise RuntimeError("Inbox insert did not produce a receipt")
        identity = old.id
        db.rollback()
        return identity, True
    db.add(
        WebhookInboxJob(event_id=event_id, state="pending", attempts=0, due_at=now, updated_at=now)
    )
    db.commit()
    return event_id, False


def dependency_status(db):
    if not enabled():
        return {"status": "disabled", "critical": False}
    try:
        settings = settings_from_env()
        counts = dict(
            db.execute(
                select(WebhookInboxJob.state, func.count())
                .join(WebhookInboxEvent)
                .where(WebhookInboxEvent.scope == settings.scope)
                .group_by(WebhookInboxJob.state)
            ).all()
        )
        seen = db.scalar(
            select(func.max(WebhookInboxWorker.last_seen_at)).where(
                WebhookInboxWorker.scope == settings.scope
            )
        )
        healthy = seen is not None and seen >= utc_now() - timedelta(
            seconds=settings.heartbeat_seconds
        )
        return {
            "status": "ok" if healthy and not counts.get("dead_letter") else "degraded",
            "critical": False,
            "worker_recent": healthy,
            "pending": counts.get("pending", 0) + counts.get("retry", 0),
            "processing": counts.get("processing", 0),
            "dead_letter": counts.get("dead_letter", 0),
        }
    except Exception:
        db.rollback()
        return {"status": "error", "critical": False, "error_type": "InboxUnavailable"}
