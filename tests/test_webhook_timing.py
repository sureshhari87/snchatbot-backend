"""Offline ASGI timing tests; no database, payment provider or network access."""

import ast
import asyncio
import copy
import logging
import unittest
from pathlib import Path
from unittest.mock import patch

from webhook_timing import EVENT, PATH, WebhookTimingMiddleware


class Clock:
    def __init__(self):
        self.now = 10.0

    def __call__(self):
        return self.now


class TimingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = Clock()
        self.events = []
        self.messages = []
        self.scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "https",
            "path": PATH,
            "raw_path": PATH.encode(),
            "root_path": "",
            "query_string": b"",
            "server": ("staging.example.test", 443),
            "client": ("127.0.0.1", 1234),
            "headers": [(b"rndr-id", b"synthetic-render-id")],
            "state": {},
        }

    def emit(self, event, **fields):
        self.events.append({"event": event, **fields})

    async def receive(self):
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(self, message):
        self.messages.append(copy.deepcopy(message))

    async def run_response(self, status=200, elapsed=0.25, headers=None):
        async def app(scope, receive, send):
            scope["state"]["request_id"] = "synthetic-application-id"
            await send({"type": "http.response.start", "status": status, "headers": headers or []})
            self.clock.now += elapsed
            await send({"type": "http.response.body", "body": b'{"message":"ok"}'})

        with patch("webhook_timing.time.perf_counter", self.clock):
            await WebhookTimingMiddleware(app, self.emit)(self.scope, self.receive, self.send)
        return self.events[0]

    async def test_fast_2xx_complete_response(self):
        event = await self.run_response()
        self.assertEqual(event["event"], EVENT)
        self.assertEqual(event["status_code"], 200)
        self.assertEqual(event["duration_ms"], 250.0)
        self.assertTrue(event["response_complete"])
        self.assertTrue(event["application_ack_within_deadline"])
        self.assertEqual(event["level"], logging.INFO)
        self.assertEqual(event["request_id"], "synthetic-application-id")
        self.assertEqual(event["render_request_id"], "synthetic-render-id")
        self.assertEqual(event["timing_scope"], "application_response_send")

    async def test_deadline_and_non_2xx_responses_are_not_success(self):
        for status, elapsed in [
            (200, 5.0),
            (200, 8.0),
            (401, 0.1),
            (413, 0.1),
            (500, 0.1),
            (302, 0.1),
        ]:
            with self.subTest(status=status, elapsed=elapsed):
                self.events.clear()
                event = await self.run_response(status, elapsed)
                self.assertFalse(event["application_ack_within_deadline"])
                self.assertEqual(event["level"], logging.WARNING)

    async def test_other_success_statuses_and_under_budget_boundary(self):
        event = await self.run_response(204, 4.999)
        self.assertTrue(event["application_ack_within_deadline"])

    async def test_streaming_is_measured_at_final_body_send_only(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            self.clock.now += 2
            await send({"type": "http.response.body", "body": b"first", "more_body": True})
            self.assertEqual(self.events, [])
            self.clock.now += 4
            await send({"type": "http.response.body", "body": b"last", "more_body": False})
            self.clock.now += 30

        with patch("webhook_timing.time.perf_counter", self.clock):
            await WebhookTimingMiddleware(app, self.emit)(self.scope, self.receive, self.send)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0]["duration_ms"], 6000.0)
        self.assertFalse(self.events[0]["application_ack_within_deadline"])
        self.assertEqual([row.get("body") for row in self.messages[1:]], [b"first", b"last"])

    async def test_receive_and_response_messages_are_not_altered(self):
        payload = b'{"payment":"synthetic-private-value"}'
        request_message = {"type": "http.request", "body": payload, "more_body": False}
        response_messages = [
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"x-request-id", b"response-id")],
            },
            {"type": "http.response.body", "body": b"exact-bytes"},
        ]
        self.scope["headers"].extend(
            [
                (b"authorization", b"synthetic-private-token"),
                (b"x-razorpay-signature", b"synthetic-private-signature"),
                (b"cookie", b"synthetic-private-cookie"),
            ]
        )
        original_headers = copy.deepcopy(self.scope["headers"])

        async def receive():
            return request_message

        async def app(scope, inner_receive, send):
            self.assertIs(inner_receive, receive)
            self.assertIs(await inner_receive(), request_message)
            for message in response_messages:
                await send(message)

        await WebhookTimingMiddleware(app, self.emit)(self.scope, receive, self.send)
        self.assertEqual(self.messages, response_messages)
        self.assertEqual(self.scope["headers"], original_headers)
        self.assertEqual(self.events[0]["request_id"], "response-id")
        self.assertNotIn("synthetic-private", str(self.events))

    async def test_unrelated_routes_methods_and_protocols_are_untouched(self):
        for change in [
            {"path": "/health"},
            {"path": PATH + "/"},
            {"method": "GET"},
            {"method": "OPTIONS"},
            {"type": "websocket"},
            {"type": "lifespan"},
            {"path": "/custom-designs" + PATH},
        ]:
            with self.subTest(change=change):
                scope = {**self.scope, **change}
                seen = []

                async def app(inner_scope, receive, send, seen=seen):
                    seen.append(inner_scope)

                with patch("webhook_timing.time.perf_counter") as clock:
                    await WebhookTimingMiddleware(app, self.emit)(scope, self.receive, self.send)
                clock.assert_not_called()
                self.assertEqual(seen, [scope])
        self.assertEqual(self.events, [])

    async def test_exception_before_response_is_propagated_and_not_acknowledged(self):
        error = RuntimeError("synthetic-private-error")

        async def app(scope, receive, send):
            raise error

        with self.assertRaises(RuntimeError) as captured:
            await WebhookTimingMiddleware(app, self.emit)(self.scope, self.receive, self.send)
        self.assertIs(captured.exception, error)
        self.assertIsNone(self.events[0]["status_code"])
        self.assertFalse(self.events[0]["response_complete"])
        self.assertFalse(self.events[0]["application_ack_within_deadline"])
        self.assertNotIn("synthetic-private-error", str(self.events))

    async def test_broken_send_and_incomplete_body_are_not_acknowledged(self):
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"partial", "more_body": True})

        await WebhookTimingMiddleware(app, self.emit)(self.scope, self.receive, self.send)
        self.assertFalse(self.events[0]["response_complete"])
        self.assertFalse(self.events[0]["application_ack_within_deadline"])
        self.events.clear()

        async def broken_send(message):
            if message["type"] == "http.response.body":
                raise OSError("synthetic-private-error")

        with self.assertRaises(OSError):
            await WebhookTimingMiddleware(app, self.emit)(self.scope, self.receive, broken_send)
        self.assertFalse(self.events[0]["response_complete"])
        self.assertEqual(len(self.events), 1)

    async def test_log_failure_does_not_change_response_or_retry_app(self):
        calls = []

        def failing_emit(*args, **kwargs):
            raise RuntimeError("synthetic logger failure")

        async def app(scope, receive, send):
            calls.append(True)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"unchanged"})

        await WebhookTimingMiddleware(app, failing_emit)(self.scope, self.receive, self.send)
        self.assertEqual(calls, [True])
        self.assertEqual(self.messages[-1]["body"], b"unchanged")

    async def test_unsafe_correlation_headers_are_omitted(self):
        for header in [b"Bearer private.token.value", b"bad\r\nvalue", b"x" * 101, b"\xff"]:
            with self.subTest(header=header):
                self.events.clear()
                self.scope["headers"] = [(b"rndr-id", header)]
                event = await self.run_response(headers=[(b"x-request-id", header)])
                self.assertIsNone(event["render_request_id"])
                self.assertEqual(event["request_id"], "synthetic-application-id")

    async def test_concurrent_requests_do_not_share_request_state(self):
        async def app(scope, receive, send):
            await asyncio.sleep(0)
            await send(
                {"type": "http.response.start", "status": scope["test_status"], "headers": []}
            )
            await send({"type": "http.response.body", "body": b"ok"})

        middleware = WebhookTimingMiddleware(app, self.emit)
        await asyncio.gather(
            *[
                middleware(
                    {
                        **self.scope,
                        "test_status": status,
                        "state": {"request_id": f"request-{status}"},
                    },
                    self.receive,
                    self.send,
                )
                for status in (200, 401, 500)
            ]
        )
        self.assertEqual(
            {(event["request_id"], event["status_code"]) for event in self.events},
            {("request-200", 200), ("request-401", 401), ("request-500", 500)},
        )

    async def test_starlette_streaming_and_request_id_middleware_integration(self):
        from starlette.applications import Starlette
        from starlette.middleware.base import BaseHTTPMiddleware
        from starlette.responses import JSONResponse
        from starlette.routing import Route

        async def endpoint(request):
            return JSONResponse({"message": "ok"})

        app = Starlette(routes=[Route(PATH, endpoint, methods=["POST"])])

        async def request_id(request, call_next):
            request.state.request_id = "integration-request-id"
            response = await call_next(request)
            response.headers["X-Request-ID"] = "integration-request-id"
            return response

        app.add_middleware(BaseHTTPMiddleware, dispatch=request_id)
        app.add_middleware(WebhookTimingMiddleware, emit=self.emit)
        received = False

        async def receive():
            nonlocal received
            if not received:
                received = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await asyncio.Event().wait()

        await app(self.scope, receive, self.send)
        self.assertEqual(len(self.events), 1)
        self.assertTrue(self.events[0]["response_complete"])
        self.assertEqual(self.events[0]["request_id"], "integration-request-id")
        self.assertEqual(self.messages[0]["status"], 200)
        self.assertIn((b"x-request-id", b"integration-request-id"), self.messages[0]["headers"])


class WiringTests(unittest.TestCase):
    def test_main_registers_timing_outside_request_id_middleware(self):
        source = Path(__file__).resolve().parents[1] / "main.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        request_line = next(
            node.lineno
            for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "request_id_middleware"
        )
        calls = [
            node
            for node in tree.body
            if isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and node.value.func.attr == "add_middleware"
            and node.value.args
            and isinstance(node.value.args[0], ast.Name)
            and node.value.args[0].id == "WebhookTimingMiddleware"
        ]
        self.assertEqual(len(calls), 1)
        self.assertGreater(calls[0].lineno, request_line)
        self.assertTrue(
            any(
                keyword.arg == "emit"
                and isinstance(keyword.value, ast.Name)
                and keyword.value.id == "log_event"
                for keyword in calls[0].value.keywords
            )
        )


if __name__ == "__main__":
    unittest.main()
