"""Exercise the installed SDK pipeline, serializing envelopes without networking."""

import json
import logging
import os
import socket
from datetime import datetime

import httpx
import pytest
import sentry_sdk
from sentry_sdk import Client
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations.dedupe import DedupeIntegration
from sentry_sdk.integrations.httpx import HttpxIntegration
from sentry_sdk.transport import Transport

import main

SECRET = "private-customer@example.test OTP=938471"


class MemoryTransport(Transport):
    def __init__(self):
        super().__init__()
        self.envelopes = []

    def capture_envelope(self, envelope):
        # Round trip the wire format, not merely the before_send return value.
        self.envelopes.append(Envelope.deserialize(envelope.serialize()))

    def events(self, category):
        return [
            json.loads(item.get_bytes())
            for envelope in self.envelopes
            for item in envelope.items
            if item.headers.get("type") == category
        ]

    def wire_bytes(self):
        return b"\n".join(envelope.serialize() for envelope in self.envelopes)


@pytest.fixture
def isolated_network(monkeypatch):
    def deny_network(*args, **kwargs):
        pytest.fail("Unintended network access blocked by Sentry test isolation")

    original_socketpair = socket.socketpair
    original_connect = socket.socket.connect
    original_bind = socket.socket.bind
    original_listen = socket.socket.listen

    def internal_socketpair(family=None, type=socket.SOCK_STREAM, proto=0):
        if os.name != "nt":
            if family is None:
                return original_socketpair(type=type, proto=proto)
            return original_socketpair(family, type, proto)
        # Windows' Python socketpair fallback calls the patched connect method.
        # Bypass that guard only on a newly owned socket connecting to this
        # operation's ephemeral listener. Never unpatch methods, even briefly:
        # other threads and arbitrary localhost connections remain blocked.
        family = socket.AF_INET if family is None else family
        if (
            family not in (socket.AF_INET, socket.AF_INET6)
            or type != socket.SOCK_STREAM
            or proto != 0
        ):
            raise ValueError("Only internal TCP socketpairs are permitted")
        host = "127.0.0.1" if family == socket.AF_INET else "::1"
        with socket.socket(family, type, proto) as listener:
            original_bind(listener, (host, 0))
            original_listen(listener, 1)
            writer = socket.socket(family, type, proto)
            reader = None
            try:
                writer.setblocking(False)
                try:
                    original_connect(writer, listener.getsockname())
                except (BlockingIOError, InterruptedError):
                    pass
                listener.settimeout(2.0)
                reader, peer = listener.accept()
                if peer != writer.getsockname():
                    raise RuntimeError("Unexpected internal socketpair peer")
                reader.setblocking(True)
                writer.setblocking(True)
                return reader, writer
            except BaseException:
                writer.close()
                if reader is not None:
                    reader.close()
                raise

    monkeypatch.setattr(socket, "socketpair", internal_socketpair)
    for name in (
        "create_connection",
        "getaddrinfo",
        "gethostbyname",
        "gethostbyname_ex",
        "gethostbyaddr",
        "getnameinfo",
    ):
        monkeypatch.setattr(socket, name, deny_network)
    for name in ("connect", "connect_ex", "bind", "listen", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            monkeypatch.setattr(socket.socket, name, deny_network)


@pytest.fixture
def sdk_capture(monkeypatch, isolated_network):
    transport = MemoryTransport()
    clients = []

    with sentry_sdk.isolation_scope(), sentry_sdk.new_scope() as scope:

        def initialize_scoped_client(**options):
            options["integrations"].append(HttpxIntegration())
            client = Client(
                **options,
                transport=transport,
                auto_enabling_integrations=False,
                auto_session_tracking=False,
                enable_backpressure_handling=False,
            )
            scope.set_client(client)
            clients.append(client)
            return client

        # Use production configuration with a real Client; avoid global client
        # mutation, a network transport, and any configured production DSN.
        monkeypatch.setattr(sentry_sdk, "init", initialize_scoped_client)
        monkeypatch.setattr(main, "sentry_is_configured", lambda: True)
        monkeypatch.setattr(main, "SENTRY_DSN", "https://public@sentry.invalid/1")
        monkeypatch.setattr(main, "SENTRY_RELEASE", "sdk-test")
        monkeypatch.setattr(main, "SENTRY_TRACES_SAMPLE_RATE", 0.05)
        monkeypatch.setattr(main, "SENTRY_PROFILES_SAMPLE_RATE", 0.0)
        monkeypatch.setattr(main, "SENTRY_SEND_DEFAULT_PII", False)
        main.configure_error_monitoring()
        try:
            yield transport, clients[0]
        finally:
            clients[0].close()


def test_internal_socketpair_works_without_allowing_localhost(isolated_network):
    reader, writer = socket.socketpair()
    with reader, writer:
        reader.settimeout(2.0)
        writer.sendall(b"asyncio wakeup")
        assert reader.recv(32) == b"asyncio wakeup"
        # Protection remains active while the permitted pair is alive.
        with socket.socket() as other:
            with pytest.raises(pytest.fail.Exception, match="network access blocked"):
                other.connect(("127.0.0.1", 12345))


@pytest.mark.parametrize("address", [("192.0.2.1", 443), ("127.0.0.1", 443)])
@pytest.mark.parametrize("method", ["connect", "connect_ex"])
def test_direct_network_connections_remain_blocked(isolated_network, address, method):
    with socket.socket() as connection:
        with pytest.raises(pytest.fail.Exception, match="network access blocked"):
            getattr(connection, method)(address)


@pytest.mark.parametrize(
    "operation",
    [
        lambda: socket.create_connection(("example.invalid", 443)),
        lambda: socket.getaddrinfo("example.invalid", 443),
        lambda: socket.gethostbyname("example.invalid"),
        lambda: socket.gethostbyname_ex("example.invalid"),
        lambda: socket.gethostbyaddr("192.0.2.1"),
        lambda: socket.getnameinfo(("192.0.2.1", 443), 0),
    ],
)
def test_connection_helpers_and_dns_remain_blocked(isolated_network, operation):
    with pytest.raises(pytest.fail.Exception, match="network access blocked"):
        operation()


def test_datagrams_and_listeners_remain_blocked(isolated_network):
    with socket.socket(type=socket.SOCK_DGRAM) as datagram:
        with pytest.raises(pytest.fail.Exception, match="network access blocked"):
            datagram.sendto(b"blocked", ("192.0.2.1", 53))
    with socket.socket() as listener:
        with pytest.raises(pytest.fail.Exception, match="network access blocked"):
            listener.bind(("127.0.0.1", 0))
        with pytest.raises(pytest.fail.Exception, match="network access blocked"):
            listener.listen(1)


def test_actual_error_envelope_preserves_grouping_and_acceptance(sdk_capture):
    transport, client = sdk_capture
    assert client.options["traces_sample_rate"] == 0.05
    assert client.options["profiles_sample_rate"] == 0.0
    assert client.options["send_default_pii"] is False
    assert client.get_integration(DedupeIntegration) is not None
    with sentry_sdk.new_scope() as scope:
        scope.set_user({"email": SECRET})
        scope.set_extra("customer", SECRET)
        try:
            raise ValueError(SECRET)
        except ValueError as exc:
            assert main.capture_exception_for_monitoring(exc) is True
            assert main.capture_exception_for_monitoring(exc) is False
            assert not hasattr(exc, "_snchatbot_sentry_reported")
    events = transport.events("event")
    assert len(events) == 1
    event = events[0]
    assert len(event["event_id"]) == 32
    assert event["timestamp"]
    error = event["exception"]["values"][-1]
    assert error["type"] == "ValueError"
    assert error["value"] == "[Filtered]"
    assert (
        error["stacktrace"]["frames"][-1]["function"]
        == "test_actual_error_envelope_preserves_grouping_and_acceptance"
    )
    assert SECRET.encode() not in transport.wire_bytes()


def test_sdk_dedupe_allows_retry_after_before_send_drop(sdk_capture):
    transport, client = sdk_capture
    exc = RuntimeError(SECRET)
    sanitizer = client.options["before_send"]
    client.options["before_send"] = lambda event, hint: None
    assert main.capture_exception_for_monitoring(exc) is False
    client.options["before_send"] = sanitizer
    assert main.capture_exception_for_monitoring(exc) is True
    assert len(transport.events("event")) == 1


def test_actual_error_envelope_removes_request_and_dynamic_metadata(sdk_capture):
    transport, _ = sdk_capture
    event_id = sentry_sdk.capture_event(
        {
            "message": SECRET,
            "request": {
                "method": "POST",
                "url": "https://shop.invalid/" + SECRET,
                "headers": {"Authorization": SECRET},
                "data": SECRET,
                "query_string": SECRET,
                "cookies": SECRET,
            },
            "transaction": "/orders/" + SECRET,
            "transaction_info": {"source": "route"},
            "contexts": {
                "trace": {
                    "trace_id": "c" * 32,
                    "span_id": "d" * 16,
                    "dynamic_sampling_context": {"transaction": SECRET},
                }
            },
        }
    )
    assert event_id
    event = transport.events("event")[0]
    assert event["event_id"] == event_id
    assert event["request"] == {"method": "POST"}
    assert event["transaction"] == "<unresolved route>"
    assert all("trace" not in envelope.headers for envelope in transport.envelopes)
    assert SECRET.encode() not in transport.wire_bytes()


def seconds(value):
    if isinstance(value, (int, float)):
        return value
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


@pytest.mark.parametrize(
    "name,source,expected",
    [
        ("/orders/{order_reference}", "route", "/orders/{order_reference}"),
        ("/orders/private-customer@example.test", "route", "<unresolved route>"),
        ("/orders/{order_reference}", "url", "<unresolved route>"),
    ],
)
def test_actual_transaction_envelope_retains_timing_and_safe_routes(
    sdk_capture, name, source, expected
):
    transport, _ = sdk_capture
    # Explicit sampling here exercises serialization without changing the app's
    # 5% default. Untrusted incoming baggage must not reach envelope headers.
    transaction = sentry_sdk.continue_trace(
        {
            "sentry-trace": "a" * 32 + "-" + "b" * 16 + "-1",
            "baggage": "sentry-transaction=private-customer%40example.test,sentry-user_id=938471",
        },
        op="http.server",
        name=name,
        source=source,
    )
    transaction.sampled = True
    with sentry_sdk.start_transaction(transaction) as tx:
        tx.set_tag("customer", SECRET)
        tx.set_context("request_data", {"body": SECRET})
        with sentry_sdk.start_span(op="db.sql.query", description="SELECT " + SECRET) as span:
            span.set_data("db.params", {"email": SECRET})
            span.set_status("ok")
            span_id = span.span_id
        with sentry_sdk.start_span(op=SECRET, description=SECRET):
            pass
        tx.set_status("ok")
        trace_id, parent_id = tx.trace_id, tx.span_id
    events = transport.events("transaction")
    assert len(events) == 1
    event = events[0]
    assert event["type"] == "transaction"
    assert event["transaction"] == expected
    assert len(event["event_id"]) == 32
    assert seconds(event["timestamp"]) >= seconds(event["start_timestamp"])
    trace = event["contexts"]["trace"]
    assert trace["trace_id"] == trace_id
    assert trace["span_id"] == parent_id
    assert trace["op"] == "http.server"
    assert trace["status"] == "ok"
    assert len(event["spans"]) == 2
    child = next(span for span in event["spans"] if span["span_id"] == span_id)
    assert child["trace_id"] == trace_id
    assert child["parent_span_id"] == parent_id
    assert child["op"] == "db.sql.query"
    assert child["status"] == "ok"
    assert seconds(child["timestamp"]) >= seconds(child["start_timestamp"])
    assert event["spans"][1]["op"] == "function"
    assert all("trace" not in envelope.headers for envelope in transport.envelopes)
    assert b"private-customer" not in transport.wire_bytes()
    assert b"938471" not in transport.wire_bytes()
    assert "data" not in child and "description" not in child


def test_outgoing_httpx_does_not_propagate_sensitive_baggage(sdk_capture):
    transport, client = sdk_capture
    observed = []

    def respond(request):
        observed.append(dict(request.headers))
        return httpx.Response(200, json={"ok": True})

    transaction = sentry_sdk.continue_trace(
        {
            "sentry-trace": "a" * 32 + "-" + "b" * 16 + "-1",
            "baggage": "sentry-transaction=private-customer%40example.test,thirdparty=938471",
        },
        name=SECRET,
        op="http.server",
    )
    transaction.sampled = True
    with sentry_sdk.start_transaction(transaction):
        with httpx.Client(transport=httpx.MockTransport(respond)) as http:
            assert http.get("https://downstream.invalid/customer?otp=938471").status_code == 200
    assert client.options["trace_propagation_targets"] == []
    assert len(observed) == 1
    assert "sentry-trace" not in observed[0]
    assert "baggage" not in observed[0]
    assert b"938471" not in transport.wire_bytes()
    assert b"private-customer" not in transport.wire_bytes()


def test_other_error_loggers_still_report_without_duplicate_structured_logs(sdk_capture):
    transport, _ = sdk_capture
    main.log_event("payments.razorpay_finalization_failed", level=logging.ERROR, reason=SECRET)
    assert transport.events("event") == []
    logging.getLogger("sdk-test.other-component").error("Failure %s", SECRET)
    events = transport.events("event")
    assert len(events) == 1
    assert events[0]["level"] == "error"
    assert events[0]["message"] == "Application error log"
    assert SECRET.encode() not in transport.wire_bytes()


def test_payment_forwarding_preserves_webhook_contract_once(sdk_capture, monkeypatch):
    transport, _ = sdk_capture
    webhook_calls = []
    monkeypatch.setattr(main, "is_testing", lambda: False)
    monkeypatch.setattr(main, "MONITORING_WEBHOOK_URL", "https://monitoring.invalid/hook")
    monkeypatch.setattr(
        main, "json_http_request", lambda *a, **kw: webhook_calls.append((a, kw)) or (200, {})
    )
    payload = {
        "order_reference": "order_synthetic",
        "reason": SECRET,
        "source": "webhook",
        "payment_amount": 100,
    }
    assert (
        main.send_monitoring_alert("payments.razorpay_finalization_failed", payload=payload) is True
    )
    assert len(webhook_calls) == 1
    assert webhook_calls[0][0][2]["payload"] == payload
    events = transport.events("event")
    assert len(events) == 1
    assert events[0]["message"] == "payments.razorpay_finalization_failed"
    assert events[0]["extra"]["snchatbot"] == {"source": "webhook", "payment_amount": 100}
    assert SECRET.encode() not in transport.wire_bytes()


def test_framework_capture_still_reports_unhandled_errors(sdk_capture):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    transport, _ = sdk_capture
    application = FastAPI()

    @application.get("/sdk-error")
    def fail():
        raise RuntimeError(SECRET)

    with TestClient(application, raise_server_exceptions=False) as http:
        assert http.get("/sdk-error").status_code == 500
    events = transport.events("event")
    assert len(events) == 1
    assert events[0]["exception"]["values"][-1]["mechanism"]["handled"] is False
    assert SECRET.encode() not in transport.wire_bytes()
