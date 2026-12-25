"""The current time, in one place so that tests and the evaluation can stop it."""

from datetime import datetime, timezone


def utc_now() -> datetime:
    """Call it as ``clock.utc_now()``: an imported name would keep the real clock."""
    return datetime.now(timezone.utc)
