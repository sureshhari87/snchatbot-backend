"""Durable, privacy-minimized checkout receipts and separately mutable delivery jobs."""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)

from database import Base

TABLES = frozenset({"razorpay_inbox_events", "razorpay_inbox_jobs", "razorpay_inbox_workers"})


class WebhookInboxEvent(Base):
    __tablename__ = "razorpay_inbox_events"
    id = Column(String(32), primary_key=True)
    scope = Column(String(80), nullable=False)
    account_id = Column(String(100), nullable=False)
    event_key = Column(String(180), nullable=False)
    body_sha256 = Column(String(64), nullable=False)
    event_name = Column(String(80), nullable=False)
    payload_json = Column(Text, nullable=False)
    received_at = Column(DateTime, nullable=False)
    request_id = Column(String(100), nullable=True)
    __table_args__ = (
        UniqueConstraint("scope", "account_id", "event_key", name="uq_rzp_inbox_event_key"),
        UniqueConstraint("scope", "account_id", "body_sha256", name="uq_rzp_inbox_body"),
    )


class WebhookInboxJob(Base):
    __tablename__ = "razorpay_inbox_jobs"
    event_id = Column(String(32), ForeignKey("razorpay_inbox_events.id"), primary_key=True)
    state = Column(String(20), nullable=False)
    attempts = Column(Integer, nullable=False)
    due_at = Column(DateTime, nullable=False)
    lease_token = Column(String(32), nullable=True)
    lease_until = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=False)
    completed_at = Column(DateTime, nullable=True)
    error_category = Column(String(50), nullable=True)
    outcome = Column(String(50), nullable=True)
    __table_args__ = (
        CheckConstraint("attempts >= 0", name="ck_rzp_inbox_attempts"),
        CheckConstraint(
            "state IN ('pending','processing','retry','done','dead_letter')",
            name="ck_rzp_inbox_state",
        ),
        Index("ix_rzp_inbox_due", "state", "due_at", "lease_until"),
    )


class WebhookInboxWorker(Base):
    __tablename__ = "razorpay_inbox_workers"
    id = Column(String(32), primary_key=True)
    scope = Column(String(80), nullable=False, index=True)
    last_seen_at = Column(DateTime, nullable=False)


def install_receipt_guard(connection):
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql("""
            CREATE OR REPLACE FUNCTION sona_webhook_receipt_immutable() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
                RAISE EXCEPTION 'Webhook receipts are immutable';
            END $$
        """)
        connection.exec_driver_sql("""
            CREATE TRIGGER razorpay_inbox_immutable BEFORE UPDATE OR DELETE
            ON razorpay_inbox_events FOR EACH ROW
            EXECUTE FUNCTION sona_webhook_receipt_immutable()
        """)
    elif connection.dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            connection.exec_driver_sql(f"""
                CREATE TRIGGER razorpay_inbox_no_{action.lower()} BEFORE {action}
                ON razorpay_inbox_events BEGIN
                    SELECT RAISE(ABORT, 'Webhook receipts are immutable');
                END
            """)


@event.listens_for(WebhookInboxEvent.__table__, "after_create")
def _guard_receipts(target, connection, **kwargs):
    install_receipt_guard(connection)
