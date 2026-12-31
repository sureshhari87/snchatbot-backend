"""Default-off admission rule for new online checkout requests, not settlement."""

import os
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

IST = timezone(timedelta(hours=5, minutes=30), "IST")
WINDOWS = ((12 * 60, 14 * 60), (17 * 60, 21 * 60))
CLOSED_MESSAGE = "Online checkout is available weekdays 12-2 pm and 5-9 pm IST."
PAUSED_MESSAGE = "Online checkout is temporarily paused. Please contact the store."


def _flag(name):
    value = os.getenv(name, "0").strip().lower()
    if value in {"0", "false", "no", "off"}:
        return False
    if value in {"1", "true", "yes", "on"}:
        return True
    raise HTTPException(503, "Checkout availability configuration requires review")


def _utc_now():
    return datetime.now(timezone.utc)


def require_checkout_open():
    if not _flag("CHECKOUT_COVERED_HOURS_ENABLED"):
        return
    if _flag("CHECKOUT_COVERED_HOURS_PAUSED"):
        raise HTTPException(409, PAUSED_MESSAGE)
    now = _utc_now()
    if now.tzinfo is None or now.utcoffset() is None:
        raise HTTPException(503, "Checkout clock requires review")
    local = now.astimezone(IST)
    minute = local.hour * 60 + local.minute
    if local.weekday() >= 5 or not any(start <= minute < end for start, end in WINDOWS):
        raise HTTPException(409, CLOSED_MESSAGE)
