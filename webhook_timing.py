"""Measure checkout webhook responses without inspecting payment payloads."""

import logging
import re
import time
from collections.abc import Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

PATH = "/payments/razorpay/webhook"
DEADLINE_MS = 5000
EVENT = "payments.razorpay_webhook_response"


def correlation_id(value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value):
        return value
    return None


def header_id(headers: list, name: bytes) -> str | None:
    for key, value in headers:
        if key.lower() == name:
            try:
                return correlation_id(value.decode("ascii"))
            except UnicodeDecodeError:
                return None
    return None


class WebhookTimingMiddleware:
    def __init__(self, app: ASGIApp, emit: Callable):
        self.app = app
        self.emit = emit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") != "POST" or scope.get("path") != PATH:
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status_code = None
        response_request_id = None
        emitted = False

        def finish(complete: bool) -> None:
            nonlocal emitted
            if emitted:
                return
            emitted = True
            duration_ms = max(0.0, (time.perf_counter() - started) * 1000)
            is_2xx = status_code is not None and 200 <= status_code < 300
            within_deadline = complete and is_2xx and duration_ms < DEADLINE_MS
            state = scope.get("state")
            request_id = response_request_id or correlation_id(
                state.get("request_id") if isinstance(state, dict) else None
            )
            try:
                self.emit(
                    EVENT,
                    level=logging.INFO if within_deadline else logging.WARNING,
                    method="POST",
                    path=PATH,
                    request_id=request_id,
                    render_request_id=header_id(scope.get("headers", []), b"rndr-id"),
                    status_code=status_code,
                    duration_ms=round(duration_ms, 2),
                    response_complete=complete,
                    application_ack_within_deadline=within_deadline,
                    deadline_ms=DEADLINE_MS,
                    timing_scope="application_response_send",
                )
            except Exception:
                # Logging must not turn a payment response into a processing failure.
                return

        async def timed_send(message: Message) -> None:
            nonlocal status_code, response_request_id
            if message["type"] == "http.response.start":
                candidate = message.get("status")
                if type(candidate) is int and 100 <= candidate <= 599:
                    status_code = candidate
                response_request_id = header_id(message.get("headers", []), b"x-request-id")
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                # Freeze the measurement at the final send, before background tasks.
                finish(True)

        try:
            await self.app(scope, receive, timed_send)
        finally:
            if not emitted:
                finish(False)
