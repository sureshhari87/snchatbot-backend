"""Process lifecycle and read-only, privacy-minimized checkout queue monitoring."""

import json
import logging
import math
import re
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import case, delete, func, or_, select, text

from webhook_inbox import utc_now
from webhook_inbox_models import WebhookInboxEvent as Receipt
from webhook_inbox_models import WebhookInboxJob as Job
from webhook_inbox_models import WebhookInboxWorker as Worker
from webhook_inbox_worker import heartbeat, run_one

logger = logging.getLogger("snchatbot")
PREFIX = "payments.razorpay_inbox_"
ALERT_EVENTS = frozenset(
    PREFIX + name
    for name in (
        "worker_stale",
        "backlog",
        "dead_letter",
        "lease_expired",
        "database_unavailable",
        "worker_failed",
    )
)
METRICS = (
    "pending",
    "processing",
    "dead_letter",
    "expired_leases",
    "oldest_pending_seconds",
    "worker_age_seconds",
)


def report(event, **fields):
    logger.info(json.dumps({"event": event, **fields}, sort_keys=True))


def staging_settings(settings):
    if not settings.enabled or settings.scope not in {"staging:test", "test:test"}:
        raise ValueError("This supervision preparation is staging/test-only")


def production_settings(settings):
    if not settings.enabled or settings.scope != "production:live":
        raise ValueError("An explicitly enabled production LIVE scope is required")


def poll_interval(interval):
    if type(interval) not in (int, float) or not math.isfinite(interval) or not 1 <= interval <= 60:
        raise ValueError("Invalid service poll interval")


def cycle_limits(interval, max_cycles):
    if type(max_cycles) is not int or not 1 <= max_cycles <= 300:
        raise ValueError("A bounded staging cycle count is required")
    poll_interval(interval)


@dataclass
class StopFlag:
    requested: bool = False

    def request(self, *_):
        # Signal handlers only change a flag; they never take a lock or do I/O.
        self.requested = True


def queue_health(db, settings, now=None):
    now = now or utc_now()
    waiting = Job.state.in_(["pending", "retry"])
    pending, processing, dead, expired, oldest = db.execute(
        select(
            func.sum(case((waiting, 1), else_=0)),
            func.sum(case((Job.state == "processing", 1), else_=0)),
            func.sum(case((Job.state == "dead_letter", 1), else_=0)),
            func.sum(
                case(
                    (
                        (Job.state == "processing")
                        & or_(Job.lease_until.is_(None), Job.lease_until <= now),
                        1,
                    ),
                    else_=0,
                )
            ),
            func.min(case((waiting, Receipt.received_at), else_=None)),
        )
        .select_from(Job)
        .join(Receipt)
        .where(Receipt.scope == settings.scope)
    ).one()
    seen = db.scalar(select(func.max(Worker.last_seen_at)).where(Worker.scope == settings.scope))
    return {
        "pending": int(pending or 0),
        "processing": int(processing or 0),
        "dead_letter": int(dead or 0),
        "expired_leases": int(expired or 0),
        "oldest_pending_seconds": max(0, int((now - oldest).total_seconds())) if oldest else 0,
        "worker_age_seconds": max(0, int((now - seen).total_seconds())) if seen else None,
        "worker_recent": seen is not None
        and now - timedelta(seconds=settings.heartbeat_seconds)
        <= seen
        <= now + timedelta(seconds=5),
    }


def health_alerts(health, backlog_seconds):
    alerts = set()
    if not health["worker_recent"]:
        alerts.add(PREFIX + "worker_stale")
    if health["pending"] and health["oldest_pending_seconds"] >= backlog_seconds:
        alerts.add(PREFIX + "backlog")
    if health["dead_letter"]:
        alerts.add(PREFIX + "dead_letter")
    if health["expired_leases"]:
        alerts.add(PREFIX + "lease_expired")
    return alerts


class AlertGate:
    """Bound repeat attempts per process; never claim remote delivery success."""

    def __init__(self, repeat_seconds=900):
        if type(repeat_seconds) is not int or not 60 <= repeat_seconds <= 86400:
            raise ValueError("Invalid alert repeat interval")
        self.repeat_seconds = repeat_seconds
        self.last_attempt = {}

    def observe(self, active, health, send, now):
        if not set(active) <= ALERT_EVENTS:
            raise ValueError("Unknown queue alert")
        self.last_attempt = {
            key: value for key, value in self.last_attempt.items() if key in active
        }
        metrics = {
            key: min(value, 10**12)
            for key in METRICS
            if type(value := health.get(key)) is int and value >= 0
        }
        attempted = 0
        for event in sorted(active):
            previous = self.last_attempt.get(event)
            if previous is not None and timedelta(0) <= now - previous < timedelta(
                seconds=self.repeat_seconds
            ):
                continue
            self.last_attempt[event] = now
            attempted += 1
            try:
                accepted = bool(send(event, severity="error", payload=metrics.copy()))
            except Exception:
                accepted = False
            report(
                "payments.razorpay_inbox_alert_attempt",
                alert=event,
                webhook_accepted=accepted,
                remote_delivery_confirmed=False,
            )
        return attempted


def monitor_once(factory, settings, gate, send, *, backlog_seconds=300, now=None):
    staging_settings(settings)
    return _monitor_once(factory, settings, gate, send, backlog_seconds=backlog_seconds, now=now)


def production_monitor_once(factory, settings, gate, send, *, backlog_seconds=300, now=None):
    production_settings(settings)
    return _monitor_once(factory, settings, gate, send, backlog_seconds=backlog_seconds, now=now)


def _monitor_once(factory, settings, gate, send, *, backlog_seconds, now):
    if type(backlog_seconds) is not int or not 30 <= backlog_seconds <= 86400:
        raise ValueError("Invalid queue age threshold")
    now = now or utc_now()
    try:
        with factory() as db:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SET TRANSACTION READ ONLY"))
            health = queue_health(db, settings, now)
            db.rollback()
        active = health_alerts(health, backlog_seconds)
    except Exception:
        health = {}
        active = {PREFIX + "database_unavailable"}
    gate.observe(active, health, send, now)
    report("payments.razorpay_inbox_health", database_available=bool(health), **health)
    return health


def run_worker(
    factory, settings, handler, stop, *, event_id, max_cycles, interval=2, sleep=time.sleep
):
    staging_settings(settings)
    cycle_limits(interval, max_cycles)
    if not settings.worker_enabled:
        raise ValueError("Worker is disabled")
    if not isinstance(event_id, str) or not re.fullmatch(r"[0-9a-f]{32}", event_id):
        raise ValueError("Select one staging receipt")
    if interval > settings.heartbeat_seconds / 2:
        raise ValueError("Poll interval exceeds the heartbeat budget")
    return _worker_loop(
        factory,
        settings,
        handler,
        stop,
        event_id=event_id,
        max_cycles=max_cycles,
        interval=interval,
        sleep=sleep,
    )


def run_production_worker(factory, settings, handler, stop, *, interval=2, sleep=time.sleep):
    production_settings(settings)
    poll_interval(interval)
    if not settings.worker_enabled or interval > settings.heartbeat_seconds / 2:
        raise ValueError("Explicit worker activation and a valid heartbeat interval are required")
    return _worker_loop(
        factory,
        settings,
        handler,
        stop,
        event_id=None,
        max_cycles=None,
        interval=interval,
        sleep=sleep,
    )


def _worker_loop(factory, settings, handler, stop, *, event_id, max_cycles, interval, sleep):
    worker_id = uuid.uuid4().hex
    cycles = 0
    started = False
    try:
        while not stop.requested and (max_cycles is None or cycles < max_cycles):
            started = True
            heartbeat(factory, settings, worker_id)
            result = run_one(factory, settings, handler, event_id=event_id)
            cycles += 1
            report("payments.razorpay_inbox_service_cycle", status=result)
            if result not in {"idle", "done", "retry", "dead_letter", "stale_claim"}:
                raise RuntimeError("Unexpected worker cycle result")
            if event_id is not None and result in {"done", "dead_letter"}:
                break
            if (
                not stop.requested
                and (max_cycles is None or cycles < max_cycles)
                and result != "done"
            ):
                sleep(interval)
    finally:
        if started:
            try:
                with factory() as db:
                    db.execute(
                        delete(Worker).where(Worker.id == worker_id, Worker.scope == settings.scope)
                    )
                    db.commit()
            except Exception:
                report("payments.razorpay_inbox_heartbeat_cleanup_failed")
    report("payments.razorpay_inbox_service_stopped", cycles=cycles)
    return cycles


def run_monitor(
    factory,
    settings,
    send,
    stop,
    *,
    interval=30,
    backlog_seconds=300,
    repeat_seconds=900,
    max_cycles,
    sleep=time.sleep,
):
    staging_settings(settings)
    cycle_limits(interval, max_cycles)
    return _monitor_loop(
        factory,
        settings,
        send,
        stop,
        interval=interval,
        backlog_seconds=backlog_seconds,
        repeat_seconds=repeat_seconds,
        max_cycles=max_cycles,
        sleep=sleep,
        sample=monitor_once,
    )


def run_production_monitor(
    factory,
    settings,
    send,
    stop,
    *,
    interval=30,
    backlog_seconds=300,
    repeat_seconds=900,
    sleep=time.sleep,
):
    production_settings(settings)
    poll_interval(interval)
    return _monitor_loop(
        factory,
        settings,
        send,
        stop,
        interval=interval,
        backlog_seconds=backlog_seconds,
        repeat_seconds=repeat_seconds,
        max_cycles=None,
        sleep=sleep,
        sample=production_monitor_once,
    )


def _monitor_loop(
    factory,
    settings,
    send,
    stop,
    *,
    interval,
    backlog_seconds,
    repeat_seconds,
    max_cycles,
    sleep,
    sample,
):
    if type(backlog_seconds) is not int or not 30 <= backlog_seconds <= 86400:
        raise ValueError("Invalid queue age threshold")
    gate = AlertGate(repeat_seconds)
    cycles = 0
    while not stop.requested and (max_cycles is None or cycles < max_cycles):
        sample(factory, settings, gate, send, backlog_seconds=backlog_seconds)
        cycles += 1
        if not stop.requested and (max_cycles is None or cycles < max_cycles):
            sleep(interval)
    return cycles
