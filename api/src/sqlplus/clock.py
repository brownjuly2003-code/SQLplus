"""Application clock (decision D1): every auth timestamp comes from here.

SQL never computes these values (`now()`, column defaults); the clock value
goes in as a parameter, so a frozen clock in tests is deterministic.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """Production clock: aware UTC with microseconds."""
    return datetime.now(timezone.utc)


def rfc3339(moment: datetime) -> str:
    """Wire timestamp: RFC 3339 UTC, `Z`, exactly six fractional digits."""
    utc = moment.astimezone(timezone.utc)
    return f"{utc.strftime('%Y-%m-%dT%H:%M:%S')}.{utc.microsecond:06d}Z"
