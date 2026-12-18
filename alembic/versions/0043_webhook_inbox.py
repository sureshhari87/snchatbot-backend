"""Durable checkout webhook receipts and retryable processing, disabled by default."""

import sqlalchemy as sa

from alembic import op

revision = "0043_webhook_inbox"
down_revision = "0042_b2c_gst"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "razorpay_inbox_events",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("scope", sa.String(80), nullable=False),
        sa.Column("account_id", sa.String(100), nullable=False),
        sa.Column("event_key", sa.String(180), nullable=False),
        sa.Column("body_sha256", sa.String(64), nullable=False),
        sa.Column("event_name", sa.String(80), nullable=False),
        sa.Column("payload_json", sa.Text, nullable=False),
        sa.Column("received_at", sa.DateTime, nullable=False),
        sa.Column("request_id", sa.String(100)),
        sa.UniqueConstraint("scope", "account_id", "event_key", name="uq_rzp_inbox_event_key"),
        sa.UniqueConstraint("scope", "account_id", "body_sha256", name="uq_rzp_inbox_body"),
    )
    op.create_table(
        "razorpay_inbox_jobs",
        sa.Column(
            "event_id", sa.String(32), sa.ForeignKey("razorpay_inbox_events.id"), primary_key=True
        ),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("due_at", sa.DateTime, nullable=False),
        sa.Column("lease_token", sa.String(32)),
        sa.Column("lease_until", sa.DateTime),
        sa.Column("updated_at", sa.DateTime, nullable=False),
        sa.Column("completed_at", sa.DateTime),
        sa.Column("error_category", sa.String(50)),
        sa.Column("outcome", sa.String(50)),
        sa.CheckConstraint("attempts >= 0", name="ck_rzp_inbox_attempts"),
        sa.CheckConstraint(
            "state IN ('pending','processing','retry','done','dead_letter')",
            name="ck_rzp_inbox_state",
        ),
    )
    op.create_index("ix_rzp_inbox_due", "razorpay_inbox_jobs", ["state", "due_at", "lease_until"])
    op.create_table(
        "razorpay_inbox_workers",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("scope", sa.String(80), nullable=False),
        sa.Column("last_seen_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_razorpay_inbox_workers_scope", "razorpay_inbox_workers", ["scope"])
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION sona_webhook_receipt_immutable() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
                RAISE EXCEPTION 'Webhook receipts are immutable';
            END $$""")
        op.execute("""CREATE TRIGGER razorpay_inbox_immutable BEFORE UPDATE OR DELETE
            ON razorpay_inbox_events FOR EACH ROW
            EXECUTE FUNCTION sona_webhook_receipt_immutable()""")
    elif bind.dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            op.execute(f"""CREATE TRIGGER razorpay_inbox_no_{action.lower()} BEFORE {action}
                ON razorpay_inbox_events BEGIN
                SELECT RAISE(ABORT, 'Webhook receipts are immutable'); END""")


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM razorpay_inbox_events LIMIT 1")).first():
        raise RuntimeError("Refusing to discard durable webhook receipts")
    op.drop_table("razorpay_inbox_workers")
    op.drop_table("razorpay_inbox_jobs")
    op.drop_table("razorpay_inbox_events")
    if bind.dialect.name == "postgresql":
        op.execute("DROP FUNCTION sona_webhook_receipt_immutable()")
