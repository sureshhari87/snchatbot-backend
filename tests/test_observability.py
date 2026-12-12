import importlib
import json
from contextlib import nullcontext
from unittest.mock import Mock

import pytest
import sentry_sdk
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

import main


@pytest.fixture
def mocked_sdk(monkeypatch):
    # Keep module identity stable: integrations cache `import sentry_sdk` in
    # their globals, so replacing sys.modules can poison later framework tests.
    def unexpected_sdk_call(*args, **kwargs):
        pytest.fail("Unexpected real SDK operation in a mocked observability test")

    for name in ("init", "capture_message", "capture_exception", "capture_event", "flush"):
        monkeypatch.setattr(sentry_sdk, name, unexpected_sdk_call)
    for name in ("new_scope", "push_scope"):
        monkeypatch.setattr(
            sentry_sdk,
            name,
            lambda: nullcontext(Mock(spec=["set_tag", "set_extra"])),
        )

    # Configuration constructs LoggingIntegration and calls ignore_logger;
    # restore those module/class settings as well as the patched SDK functions.
    logging_integration = importlib.import_module("sentry_sdk.integrations.logging")
    monkeypatch.setattr(
        logging_integration, "_IGNORED_LOGGERS", set(logging_integration._IGNORED_LOGGERS)
    )
    integration_class = logging_integration.LoggingIntegration
    if hasattr(integration_class, "capture_sentry_logs"):
        monkeypatch.setattr(
            integration_class, "capture_sentry_logs", integration_class.capture_sentry_logs
        )
    return sentry_sdk


def test_request_id_header_is_returned(client):
    response = client.get("/health", headers={"X-Request-ID": "trace-test-123"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "trace-test-123"


def test_readiness_and_dependency_checks(client):
    ready_response = client.get("/ready")
    dependencies_response = client.get("/dependencies")

    assert ready_response.status_code == 200
    assert ready_response.json()["status"] == "ok"
    assert ready_response.json()["dependencies"]["database"]["status"] == "ok"

    assert dependencies_response.status_code == 200
    assert dependencies_response.json()["dependencies"]["database"]["critical"] is True
    assert "email" in dependencies_response.json()["dependencies"]


def test_database_dependency_reports_missing_schema_tables():
    engine = create_engine("sqlite://")
    session_local = sessionmaker(bind=engine)
    db = session_local()
    try:
        db.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        status = main.database_dependency_status(db)
    finally:
        db.close()
        engine.dispose()

    assert status["status"] == "error"
    assert status["error_type"] == "MissingDatabaseTables"
    assert status["missing_table_count"] > 0


def test_sentry_configuration_uses_safe_defaults(monkeypatch, mocked_sdk):
    init_calls = []

    monkeypatch.setattr(mocked_sdk, "init", lambda **kwargs: init_calls.append(kwargs))
    monkeypatch.setattr(main, "is_testing", lambda: False)
    monkeypatch.setattr(main, "SENTRY_DSN", "https://public@example.ingest.sentry.io/1")
    monkeypatch.setattr(main, "SENTRY_RELEASE", "test-release")
    monkeypatch.setattr(main, "SENTRY_TRACES_SAMPLE_RATE", 0.25)
    monkeypatch.setattr(main, "SENTRY_PROFILES_SAMPLE_RATE", 0.0)
    monkeypatch.setattr(main, "SENTRY_SEND_DEFAULT_PII", False)

    main.configure_error_monitoring()

    assert len(init_calls) == 1
    init_kwargs = init_calls[0]
    assert init_kwargs["dsn"] == "https://public@example.ingest.sentry.io/1"
    assert init_kwargs["environment"] == main.APP_ENV
    assert init_kwargs["release"] == "test-release"
    assert init_kwargs["traces_sample_rate"] == 0.25
    assert init_kwargs["profiles_sample_rate"] == 0.0
    assert init_kwargs["send_default_pii"] is False
    assert init_kwargs["before_send"] is main.scrub_sentry_event
    assert init_kwargs["before_send_transaction"] is main.scrub_sentry_transaction
    assert init_kwargs["trace_propagation_targets"] == []
    assert init_kwargs["include_local_variables"] is False
    for name in ("fastapi", "starlette", "asgi", "logging"):
        integration = importlib.import_module("sentry_sdk.integrations." + name)
        assert integration.sentry_sdk is sentry_sdk


def test_sentry_scrubber_filters_sensitive_fields():
    event = {
        "request": {
            "headers": {
                "Authorization": "Bearer secret-token",
                "User-Agent": "pytest",
                "Cookie": "session=secret",
            },
            "data": {
                "password": "secret",
                "nested": {"refresh_token": "secret-refresh"},
                "message": "hello",
            },
        }
    }

    scrubbed = main.scrub_sentry_event(event, {})

    assert scrubbed["request"] == {}
    assert "secret" not in json.dumps(scrubbed)


def test_monitoring_helpers_log_monitored_event_without_type_error(monkeypatch, mocked_sdk):
    captured_logs = []
    captured_messages = []

    monkeypatch.setattr(
        mocked_sdk,
        "capture_message",
        lambda event, level=None: captured_messages.append((event, level)) or "a" * 32,
    )
    monkeypatch.setattr(main, "is_testing", lambda: False)
    monkeypatch.setattr(main, "SENTRY_DSN", "https://public@example.ingest.sentry.io/1")
    monkeypatch.setattr(main, "MONITORING_WEBHOOK_URL", "https://monitoring.example.test/hook")
    monkeypatch.setattr(main, "json_http_request", lambda *args, **kwargs: (200, {}))
    monkeypatch.setattr(main.logger, "log", lambda level, message: captured_logs.append(message))

    webhook_sent = main.send_monitoring_alert("monitoring.test_alert", severity="info")
    sentry_sent = main.capture_message_for_monitoring("monitoring.test_alert", severity="info")

    assert webhook_sent is True
    assert sentry_sent is True
    assert captured_messages == [("monitoring.test_alert", "info")]
    log_payloads = [json.loads(message) for message in captured_logs]
    assert {(payload["event"], payload.get("monitored_event")) for payload in log_payloads} >= {
        ("monitoring.alert_sent", "monitoring.test_alert"),
        ("monitoring.sentry_capture_result", "monitoring.test_alert"),
    }


def test_admin_alert_test_reports_webhook_and_sentry(client, admin_headers, monkeypatch):
    monkeypatch.setattr(main, "send_monitoring_alert", lambda *args, **kwargs: True)
    monkeypatch.setattr(main, "capture_message_for_monitoring", lambda *args, **kwargs: True)

    response = client.post("/admin/alerts/test", headers=admin_headers)

    assert response.status_code == 200
    assert response.json()["message"] == "Monitoring alert sent (webhook=true, sentry=true)"


def test_structured_auth_log_contains_request_id(client, monkeypatch):
    events = []

    def capture_log(level, message):
        events.append(json.loads(message))

    monkeypatch.setattr(main.logger, "log", capture_log)

    response = client.post(
        "/login",
        data={"username": "missing@example.com", "password": "wrongpass123"},
        headers={"X-Request-ID": "login-log-test"},
    )

    assert response.status_code == 401
    assert any(
        event["event"] == "auth.login_failed"
        and event["request_id"] == "login-log-test"
        and event["reason"] == "invalid_credentials"
        for event in events
    )


def test_metrics_track_chats_no_results_and_feedback(auth_client, client, admin_headers):
    chat_response = auth_client.post(
        "/chat",
        json={"message": "show me silver rings under 10000"},
    )
    feedback_response = auth_client.post(
        "/feedback",
        json={"helpful": True, "rating": 5, "context": "chat"},
    )

    assert chat_response.status_code == 200
    assert chat_response.json()["result_count"] == 0
    assert feedback_response.status_code == 200

    metrics_response = client.get("/admin/metrics", headers=admin_headers)
    metrics = metrics_response.json()

    assert metrics_response.status_code == 200
    assert metrics["counters"]["total_chats"] == 1
    assert metrics["counters"]["no_result_searches"] == 1
    assert metrics["counters"]["feedback_total"] == 1
    assert metrics["feedback_counts"]["positive"] == 1


def test_metrics_track_failed_login(client, registered_user, admin_headers):
    response = client.post(
        "/login",
        data={
            "username": registered_user["email"],
            "password": "wrongpass123",
        },
    )

    assert response.status_code == 401

    metrics_response = client.get("/admin/metrics", headers=admin_headers)

    assert metrics_response.status_code == 200
    assert metrics_response.json()["counters"]["failed_logins"] == 1


def test_metrics_track_token_refresh(client, token_pair, admin_headers):
    response = client.post(
        "/refresh",
        json={"refresh_token": token_pair["refresh_token"]},
    )

    assert response.status_code == 200

    metrics_response = client.get("/admin/metrics", headers=admin_headers)

    assert metrics_response.status_code == 200
    assert metrics_response.json()["counters"]["token_refreshes"] == 1


def test_metrics_track_admin_actions(client, admin_headers):
    response = client.post(
        "/admin/products",
        headers=admin_headers,
        json={
            "name": "Metrics Gold Ring",
            "category": "Ring",
            "metal": "Gold",
            "price": 15999,
        },
    )

    assert response.status_code == 200

    metrics_response = client.get("/admin/metrics", headers=admin_headers)

    assert metrics_response.status_code == 200
    assert metrics_response.json()["counters"]["admin_actions"] == 1


@pytest.mark.parametrize("kind", ["message", "exception"])
@pytest.mark.parametrize("outcome", ["a" * 32, None, "", "raise"])
def test_capture_reports_sdk_acceptance_only(monkeypatch, mocked_sdk, kind, outcome):
    logs = []

    def capture(*args, **kwargs):
        if outcome == "raise":
            raise RuntimeError("secret customer data")
        return outcome

    monkeypatch.setattr(mocked_sdk, "capture_message", capture)
    monkeypatch.setattr(mocked_sdk, "capture_exception", capture)
    monkeypatch.setattr(main, "sentry_is_configured", lambda: True)
    monkeypatch.setattr(main, "log_event", lambda *args, **kwargs: logs.append(kwargs))
    result = (
        main.capture_message_for_monitoring("monitoring.test_alert")
        if kind == "message"
        else main.capture_exception_for_monitoring(RuntimeError("secret customer data"))
    )
    assert result is (outcome == "a" * 32)
    assert "secret customer data" not in json.dumps(logs)
    if outcome != "raise":
        assert logs[-1]["sentry_event_id"] == outcome
        assert logs[-1]["remote_delivery_confirmed"] is False


@pytest.mark.parametrize("event", sorted(main.PAYMENT_MONITORING_EVENTS))
def test_payment_alerts_forward_without_webhook(monkeypatch, event):
    calls = []
    monkeypatch.setattr(main, "MONITORING_WEBHOOK_URL", None)
    monkeypatch.setattr(
        main, "capture_message_for_monitoring", lambda *a, **kw: calls.append((a, kw))
    )
    assert (
        main.send_monitoring_alert(
            event,
            payload={
                "source": "webhook",
                "payment_amount": 100,
                "reason": "private error",
                "email": "private@example.com",
                "otp": "123456",
                "payment_id": "private",
                "raw_payload": {"secret": "private"},
                "currency": "INR private",
            },
        )
        is False
    )  # Return value still describes the webhook, for compatibility.
    assert calls == [
        ((event,), {"severity": "error", "payload": {"source": "webhook", "payment_amount": 100}})
    ]


def test_payment_capture_failure_does_not_escape(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("private")

    monkeypatch.setattr(main, "capture_message_for_monitoring", fail)
    monkeypatch.setattr(main, "MONITORING_WEBHOOK_URL", None)
    assert main.send_monitoring_alert("payments.razorpay_finalization_failed") is False


@pytest.mark.parametrize("fails", [False, True])
def test_diagnostic_flush_is_bounded_and_failure_safe(monkeypatch, mocked_sdk, fails):
    calls = []

    def flush(**kwargs):
        calls.append(kwargs)
        if fails:
            raise RuntimeError("private")

    monkeypatch.setattr(main, "sentry_is_configured", lambda: True)
    monkeypatch.setattr(mocked_sdk, "flush", flush)
    assert main.flush_monitoring_diagnostic() is (not fails)
    assert calls == [{"timeout": 2.0}]


@pytest.mark.parametrize(
    "query,severity,flush_count", [("", "info", 0), ("?severity=error&flush=true", "error", 1)]
)
def test_admin_diagnostic_options(client, admin_headers, monkeypatch, query, severity, flush_count):
    messages, flushes = [], []
    monkeypatch.setattr(main, "send_monitoring_alert", lambda *a, **kw: False)
    monkeypatch.setattr(
        main, "capture_message_for_monitoring", lambda *a, **kw: messages.append(kw) or True
    )
    monkeypatch.setattr(main, "flush_monitoring_diagnostic", lambda: flushes.append(True) or True)
    response = client.post("/admin/alerts/test" + query, headers=admin_headers)
    assert response.status_code == 200
    assert messages[0]["severity"] == severity
    assert len(flushes) == flush_count


def test_diagnostic_requires_authentication(client):
    assert client.post("/admin/alerts/test?severity=error&flush=true").status_code in (401, 403)


@pytest.mark.parametrize("event_type", ["error", "transaction"])
def test_sentry_privacy_on_all_envelopes(event_type):
    secret = "private@example.com OTP=123456"
    event = {
        "type": event_type,
        "request": {
            "method": "POST",
            "url": secret,
            "data": secret,
            "headers": {"X-Custom": secret},
            "query_string": secret,
            "cookies": secret,
        },
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": secret,
                    "stacktrace": {
                        "frames": [
                            {
                                "function": "checkout",
                                "lineno": 12,
                                "vars": {"x": secret},
                                "filename": secret,
                            }
                        ]
                    },
                }
            ]
        },
        "transaction": secret,
        "spans": [{"description": secret}],
        "breadcrumbs": [{"message": secret}],
        "user": {"email": secret},
        "extra": {"snchatbot": {"reason": secret}},
        "tags": {"url": secret},
        "logentry": {"message": secret},
        "contexts": {"custom": secret},
    }
    sanitizer = (
        main.scrub_sentry_transaction if event_type == "transaction" else main.scrub_sentry_event
    )
    safe = sanitizer(event, {})
    assert secret not in json.dumps(safe)
    assert safe["request"] == {"method": "POST"}
    if event_type == "error":
        assert safe["exception"]["values"][0]["stacktrace"]["frames"] == [
            {"function": "checkout", "lineno": 12}
        ]
    else:
        assert "exception" not in safe


def test_sentry_sanitizer_does_not_mark_exception_before_sdk_acceptance():
    exc = ValueError("private")
    hint = {"exc_info": (ValueError, exc, None)}
    assert main.scrub_sentry_event({}, hint) is not None
    assert main.scrub_sentry_event({}, hint) is not None
    assert not hasattr(exc, "_snchatbot_sentry_reported")
    assert (
        main.scrub_sentry_event({}, {"exc_info": (ValueError, ValueError("private"), None)})
        is not None
    )
