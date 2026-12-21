"""Synthetic-only profiling tests: no provider calls or application database."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

import webhook_profile as profile


def collect(records):
    def emit(event, request, **fields):
        records.append({"event": event, **fields})

    return emit


def test_inactive_provider_preserves_result():
    result = (200, {"private_payload": "not_logged"})

    @profile.provider_timing
    def provider(method, path):
        return result

    assert provider("GET", "payments/private_identifier") is result
    assert profile._active.get() is None


@pytest.mark.parametrize(
    "path,expected",
    [
        ("orders/order_private", "orders"),
        ("payments/pay_private", "payments"),
        ("payments/pay_private/refunds?skip=0", "payment_refunds"),
        ("orders/order_private/payments", "order_payments"),
        ("disputes?payment_id=pay_private", "disputes"),
        ("refunds/rfnd_private", "refunds"),
        ("https://example.invalid/private", "other"),
        (None, "other"),
    ],
)
def test_route_categories_are_bounded(path, expected):
    assert profile.route_kind(path) == expected


def test_provider_timings_hide_paths_payloads_and_credentials():
    records = []
    result = (200, {"private_payload": "synthetic-confidential"})

    @profile.provider_timing
    def provider(method, path, **kwargs):
        return result

    with profile.capture(collect(records), None, sql_timing_available=False):
        with profile.phase("handler"):
            assert (
                provider("GET", "payments/pay_private?credential=private", auth="private") is result
            )
        with profile.phase("commit"):
            pass
    entry = records[0]
    assert entry["provider_timings"]["GET:payments"]["count"] == 1
    assert entry["profile_complete"] is True
    assert set(entry["phases_ms"]) == {"handler", "commit"}
    assert "private" not in str(entry)
    assert entry["durations_overlap"] is True


def test_provider_exception_is_not_replaced():
    records = []
    failure = RuntimeError("synthetic-private-error")

    @profile.provider_timing
    def provider(method, path):
        raise failure

    with pytest.raises(RuntimeError) as caught:
        with profile.capture(collect(records), None, sql_timing_available=False):
            provider("GET", "orders/order_private")
    assert caught.value is failure
    assert records[0]["provider_timings"]["GET:orders"]["errors"] == 1
    assert records[0]["profile_complete"] is False
    assert "synthetic-private-error" not in str(records)
    assert profile._active.get() is None


def test_provider_http_failure_is_counted_without_altering_return():
    records = []

    @profile.provider_timing
    def provider(method, path):
        return 503, {"private": "not_logged"}

    with profile.capture(collect(records), None, sql_timing_available=False):
        assert provider(method="GET", path="orders/order_private")[0] == 503
    assert records[0]["provider_timings"]["GET:orders"]["errors"] == 1


def test_sql_timings_are_idempotently_installed_and_do_not_log_parameters():
    engine = create_engine("sqlite://")
    records = []
    try:
        assert profile.install_sql_timing(engine)
        assert profile.install_sql_timing(engine)
        with engine.connect() as conn:
            with profile.capture(collect(records), None, sql_timing_available=True):
                assert (
                    conn.execute(
                        text("SELECT :value"), {"value": "synthetic-confidential"}
                    ).scalar()
                    == "synthetic-confidential"
                )
        entry = records[0]
        assert entry["sql_timings"]["SELECT"]["count"] == 1
        assert entry["sql_timings"]["SELECT"]["errors"] == 0
        assert "synthetic-confidential" not in str(entry)
        assert ":value" not in str(entry)
    finally:
        engine.dispose()


def test_sql_error_preserves_database_exception():
    engine = create_engine("sqlite://")
    records = []
    try:
        assert profile.install_sql_timing(engine)
        with engine.connect() as conn:
            with pytest.raises(DBAPIError):
                with profile.capture(collect(records), None, sql_timing_available=True):
                    conn.execute(text("SELECT synthetic_private_missing_column"))
        assert records[0]["sql_timings"]["SELECT"]["errors"] == 1
        assert "synthetic_private_missing_column" not in str(records)
    finally:
        engine.dispose()


def test_emit_failure_does_not_change_business_result():
    def broken(*args, **kwargs):
        raise RuntimeError("synthetic logger error")

    with profile.capture(broken, None, sql_timing_available=False):
        result = "settlement_preserved"
    assert result == "settlement_preserved"
    assert profile._active.get() is None


def test_sql_listener_setup_failure_is_nonfatal(monkeypatch):
    from sqlalchemy import event

    engine = create_engine("sqlite://")

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic listener failure")

    try:
        monkeypatch.setattr(event, "listen", broken)
        assert profile.install_sql_timing(engine) is False
    finally:
        engine.dispose()


def test_nested_profiles_restore_outer_context():
    outer, inner = [], []

    @profile.provider_timing
    def provider(method, path):
        return 200, {}

    with profile.capture(collect(outer), None, sql_timing_available=False):
        provider("GET", "orders/order_private")
        with profile.capture(collect(inner), None, sql_timing_available=False):
            provider("GET", "payments/pay_private")
            provider("GET", "payments/pay_private")
        provider("GET", "orders/order_private")
    assert outer[0]["provider_timings"]["GET:orders"]["count"] == 2
    assert inner[0]["provider_timings"]["GET:payments"]["count"] == 2
    assert "GET:payments" not in outer[0]["provider_timings"]


def test_concurrent_profiles_do_not_mix():
    barrier = Barrier(2)

    @profile.provider_timing
    def provider(method, path):
        return 200, {}

    def run(path):
        records = []
        with profile.capture(collect(records), None, sql_timing_available=False):
            barrier.wait(timeout=5)
            provider("GET", path)
        return records[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run, "payments/pay_private")
        second = pool.submit(run, "orders/order_private")
        assert set(first.result()["provider_timings"]) == {"GET:payments"}
        assert set(second.result()["provider_timings"]) == {"GET:orders"}


def test_provider_collection_error_is_visible_and_preserves_return(monkeypatch):
    records = []
    result = (200, {"private": "synthetic"})

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic diagnostic failure")

    @profile.provider_timing
    def provider(method, path):
        return result

    monkeypatch.setattr(profile, "_bucket", broken)
    with profile.capture(collect(records), None, sql_timing_available=False):
        assert provider("GET", "orders/order_private") is result
    assert records[0]["collection_errors"] == 1
    assert records[0]["profile_complete"] is True
    assert "synthetic diagnostic failure" not in str(records)


def test_sql_collection_error_does_not_change_query(monkeypatch):
    engine = create_engine("sqlite://")
    records = []

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic diagnostic failure")

    try:
        assert profile.install_sql_timing(engine)
        monkeypatch.setattr(profile, "_bucket", broken)
        with engine.connect() as conn:
            with profile.capture(collect(records), None, sql_timing_available=True):
                assert conn.execute(text("SELECT 1")).scalar() == 1
        assert records[0]["collection_errors"] == 1
        assert records[0]["profile_complete"] is True
    finally:
        engine.dispose()
