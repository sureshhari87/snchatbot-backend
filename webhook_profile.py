"""Bounded, best-effort timings for the synchronous webhook; never retains bodies or SQL."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from threading import Lock
from time import perf_counter

_active = ContextVar("sona_webhook_profile", default=None)
_install_lock = Lock()
_SQL_MARK = "_sona_webhook_profile_measurement"
EVENT = "payments.razorpay_webhook_profile"


def _now():
    try:
        return perf_counter()
    except Exception:
        return None


def _duration(start):
    end = _now()
    return max(0.0, (end - start) * 1000) if start is not None and end is not None else 0.0


def _bucket(mapping, key, duration, failed=False):
    item = mapping.setdefault(key, {"count": 0, "total_ms": 0.0, "max_ms": 0.0, "errors": 0})
    item["count"] += 1
    item["total_ms"] = round(item["total_ms"] + duration, 3)
    item["max_ms"] = round(max(item["max_ms"], duration), 3)
    item["errors"] += int(failed)


def route_kind(path):
    if not isinstance(path, str):
        return "other"
    parts = path.partition("?")[0].strip("/").split("/")
    if len(parts) == 1 and parts[0] in {"orders", "payments", "refunds", "disputes"}:
        return parts[0]
    if len(parts) == 2 and parts[0] in {"orders", "payments", "refunds", "disputes"}:
        return parts[0]
    if len(parts) == 3 and parts[0] == "orders" and parts[2] == "payments":
        return "order_payments"
    if len(parts) == 3 and parts[0] == "payments" and parts[2] == "refunds":
        return "payment_refunds"
    return "other"


def provider_timing(function):
    @wraps(function)
    def measured(*args, **kwargs):
        current = _active.get()
        if current is None:
            return function(*args, **kwargs)
        method = args[0] if args else kwargs.get("method")
        path = args[1] if len(args) > 1 else kwargs.get("path")
        method = method if method in ("GET", "POST", "PATCH", "PUT", "DELETE") else "OTHER"
        label = method + ":" + route_kind(path)
        started = _now()
        failed = True
        try:
            result = function(*args, **kwargs)
            failed = (
                isinstance(result, tuple)
                and bool(result)
                and type(result[0]) is int
                and result[0] >= 400
            )
            return result
        finally:
            try:
                _bucket(current["provider"], label, _duration(started), failed)
            except Exception:
                if current is not None:
                    current["collection_errors"] += 1

    return measured


@contextmanager
def phase(name):
    current = _active.get()
    started = _now()
    try:
        yield
    finally:
        if current is not None and name in {"handler", "commit"}:
            try:
                current["phases_ms"][name] = round(_duration(started), 3)
            except Exception:
                if current is not None:
                    current["collection_errors"] += 1


@contextmanager
def capture(emit, request, *, sql_timing_available):
    current = {"provider": {}, "sql": {}, "phases_ms": {}, "collection_errors": 0}
    token = _active.set(current)
    started = _now()
    complete = False
    try:
        yield
        complete = True
    finally:
        _active.reset(token)
        try:
            emit(
                EVENT,
                request,
                profile_scope="synchronous_webhook_handler",
                profile_complete=complete,
                handler_elapsed_ms=round(_duration(started), 3),
                phases_ms=current["phases_ms"],
                provider_timings=current["provider"],
                sql_timings=current["sql"],
                sql_timing_available=bool(sql_timing_available),
                collection_errors=current["collection_errors"],
                durations_overlap=True,
            )
        except Exception:
            # Diagnostics must not change the original return value or exception.
            if current is not None:
                current["collection_errors"] += 1


def _before_sql(conn, cursor, statement, parameters, context, executemany):
    current = None
    try:
        current = _active.get()
        if current is None:
            return
        kind = statement.lstrip().partition(" ")[0].upper() if isinstance(statement, str) else ""
        kind = kind if kind in {"SELECT", "INSERT", "UPDATE", "DELETE"} else "OTHER"
        setattr(context, _SQL_MARK, (current, kind, _now()))
    except Exception:
        if current is not None:
            current["collection_errors"] += 1


def _finish_sql(context, failed=False):
    current = None
    try:
        measurement = getattr(context, _SQL_MARK, None)
        if measurement is None:
            return
        delattr(context, _SQL_MARK)
        current, kind, started = measurement
        _bucket(current["sql"], kind, _duration(started), failed)
    except Exception:
        if current is not None:
            current["collection_errors"] += 1


def _after_sql(conn, cursor, statement, parameters, context, executemany):
    _finish_sql(context)


def _sql_error(error_context):
    _finish_sql(error_context.execution_context, failed=True)


def install_sql_timing(engine):
    try:
        from sqlalchemy import event

        with _install_lock:
            for name, callback in (
                ("before_cursor_execute", _before_sql),
                ("after_cursor_execute", _after_sql),
                ("handle_error", _sql_error),
            ):
                if not event.contains(engine, name, callback):
                    event.listen(engine, name, callback)
        return True
    except Exception:
        # A missing diagnostic listener must not make payment handling unavailable.
        return False
