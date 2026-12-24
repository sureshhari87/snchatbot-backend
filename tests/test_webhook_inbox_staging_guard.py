"""Offline Render restart compatibility; never connects or changes schema/flags."""

from unittest.mock import MagicMock, patch

import pytest
from test_billing_staging_guard import complete_tables

from scripts import local_staging as local
from scripts import render_staging as render

URL = (
    "postgresql://staging_owner:synthetic@ep-staging.example.neon.tech/"
    "snchatbot_staging?sslmode=require"
)


def connection(revision=local.WEBHOOK_INBOX_REVISION, missing=None, identity=None):
    tables = (
        complete_tables()
        | local.B2C_GST_TABLES
        | local.WEBHOOK_INBOX_TABLES
        | {
            "order_cancellations",
            "order_cancellation_events",
            "purchase_identities",
            "purchase_identity_reviews",
            "purchase_identity_uses",
            "customer_profiles",
            "customer_contact_challenges",
            "account_erasure_receipts",
        }
    )
    tables.discard(missing)
    conn = MagicMock()

    def execute(statement):
        result = MagicMock()
        if statement == "SET TRANSACTION READ ONLY":
            return result
        if statement == "SELECT current_database(), current_user":
            result.fetchone.return_value = identity or (local.DATABASE, local.ROLE)
        elif "FROM pg_tables" in statement:
            result.__iter__.return_value = iter((name,) for name in tables)
        elif "FROM alembic_version" in statement:
            result.fetchall.return_value = [(revision,)]
        elif "SELECT table_name, column_name" in statement:
            columns = {
                ("users", "deletion_frozen_at"),
                ("complaint_tickets", "deletion_requested_at"),
                ("complaint_tickets", "deletion_auth_at"),
                ("complaint_tickets", "deletion_confirmed_at"),
                ("account_erasure_receipts", "id"),
                ("account_erasure_receipts", "actor_id"),
                ("account_erasure_receipts", "deleted_counts"),
                ("account_erasure_receipts", "created_at"),
                ("account_erasure_receipts", "external_cleanup_pending"),
            }
            result.fetchall.return_value = [row for row in columns if row[1] != missing]
        elif "information_schema.columns" in statement:
            result.fetchall.return_value = (
                [] if missing == "verified_order_id" else [("verified_order_id",)]
            )
        elif statement == "SELECT count(*) FROM products":
            result.fetchone.return_value = (1,)
        else:
            pytest.fail("Unexpected staging preflight SQL")
        return result

    conn.execute.side_effect = execute
    return conn


@pytest.mark.parametrize(
    "expected",
    [
        local.REVISION,
        local.REVIEW_PHOTOS_REVISION,
        local.B2C_GST_REVISION,
        local.WEBHOOK_INBOX_REVISION,
    ],
)
@pytest.mark.parametrize(
    "missing",
    [
        None,
        *sorted(local.WEBHOOK_INBOX_TABLES),
        "push_devices",
        "savings_entries",
        "reward_entries",
        "billing_tax_approvals",
        "customer_profiles",
        "verified_order_id",
    ],
)
def test_0043_descendant_preserves_all_read_only_schema_guards(monkeypatch, expected, missing):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_INBOX_ENABLED", "0")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_WORKER_ENABLED", "0")
    conn = connection(missing=missing)
    with patch("psycopg.connect") as connect:
        connect.return_value.__enter__.return_value = conn
        if missing:
            with pytest.raises(ValueError, match="missing"):
                local.preflight(URL, expected_revision=expected, allow_descendants=True)
        else:
            assert (
                local.preflight(URL, expected_revision=expected, allow_descendants=True) == "ready"
            )
        connect.assert_called_once_with(URL, connect_timeout=10)
    sql = [call.args[0] for call in conn.execute.call_args_list]
    assert sql[0] == "SET TRANSACTION READ ONLY"
    assert all(statement.startswith("SELECT ") for statement in sql[1:])
    conn.commit.assert_not_called()
    assert local.os.environ["RAZORPAY_WEBHOOK_INBOX_ENABLED"] == "0"
    assert local.os.environ["RAZORPAY_WEBHOOK_WORKER_ENABLED"] == "0"


@pytest.mark.parametrize("revision", [local.B2C_GST_REVISION, "0044_unreviewed"])
def test_0043_requirement_rejects_older_or_unknown_revision(revision):
    conn = connection(revision=revision)
    with patch("psycopg.connect") as connect:
        connect.return_value.__enter__.return_value = conn
        with pytest.raises(ValueError, match="Unexpected schema revision"):
            local.preflight(
                URL, expected_revision=local.WEBHOOK_INBOX_REVISION, allow_descendants=True
            )
    conn.commit.assert_not_called()


def test_other_database_identity_is_rejected_before_schema_read():
    conn = connection(identity=("another_database", local.ROLE))
    with patch("psycopg.connect") as connect:
        connect.return_value.__enter__.return_value = conn
        with pytest.raises(ValueError, match="Unexpected database identity"):
            local.preflight(URL, allow_descendants=True)
    assert len(conn.execute.call_args_list) == 2


def test_render_launcher_accepts_0043_after_restart_without_writes():
    conn = connection()
    with patch("psycopg.connect") as connect:
        connect.return_value.__enter__.return_value = conn
        render.verify_database(URL)
    statements = [call.args[0] for call in conn.execute.call_args_list]
    assert statements.count("SET TRANSACTION READ ONLY") == 2
    assert all(
        statement == "SET TRANSACTION READ ONLY" or statement.startswith("SELECT ")
        for statement in statements
    )
    assert statements[-1] == "SELECT count(*) FROM products"
    conn.commit.assert_not_called()


@pytest.mark.parametrize(
    "missing",
    [
        None,
        "account_erasure_receipts",
        "deletion_frozen_at",
        "deletion_requested_at",
        "deletion_auth_at",
        "deletion_confirmed_at",
        "external_cleanup_pending",
        "razorpay_inbox_jobs",
        "verified_order_id",
    ],
)
def test_0046_launch_schema_retains_read_only_guards(missing):
    conn = connection(revision=local.ACCOUNT_DELETION_REVISION, missing=missing)
    with patch("psycopg.connect") as connect:
        connect.return_value.__enter__.return_value = conn
        if missing:
            with pytest.raises(ValueError, match="missing"):
                render.verify_launch_schema(URL)
        else:
            render.verify_launch_schema(URL)
    assert conn.execute.call_args_list[0].args == ("SET TRANSACTION READ ONLY",)
    assert all(call.args[0].startswith("SELECT ") for call in conn.execute.call_args_list[1:])
    conn.commit.assert_not_called()


@pytest.mark.parametrize(
    "revision",
    [
        local.WEBHOOK_INBOX_REVISION,
        "0044_deletion_confirmation",
        "0045_deletion_freeze",
        "0047_unreviewed",
    ],
)
def test_integrated_render_rejects_wrong_schema_before_server_start(revision):
    conn = connection(revision=revision)
    with (
        patch.object(render, "render_environment", return_value={"DATABASE_URL": URL}),
        patch("psycopg.connect") as connect,
        patch("os.execv") as execute,
    ):
        connect.return_value.__enter__.return_value = conn
        assert render.main() == 1
    execute.assert_not_called()
    conn.commit.assert_not_called()
