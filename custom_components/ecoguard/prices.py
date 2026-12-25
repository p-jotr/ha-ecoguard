"""Electricity price periods: '2025-01-01=1.5; 2026-01-01=2,5' (SEK/kWh)."""

from __future__ import annotations

from datetime import date, datetime
import re
from zoneinfo import ZoneInfo

_NUMBER = re.compile(r"^\d+(?:[.,]\d+)?$")


def parse_prices(text: str | None) -> list[tuple[date, float]]:
    """Parse price periods. Raises ValueError on anything malformed."""
    out: dict[date, float] = {}
    for part in (text or "").replace("\n", ";").split(";"):
        part = part.strip()
        if not part:
            continue
        day, sep, price = part.partition("=")
        price = price.strip()
        if not sep or not _NUMBER.match(price):
            raise ValueError(f"bad price period {part!r}")
        d = date.fromisoformat(day.strip())
        if d in out:
            raise ValueError(f"duplicate date {d}")
        out[d] = float(price.replace(",", "."))
    return sorted(out.items())


def price_at(prices: list[tuple[date, float]], ts: int, tz: ZoneInfo) -> float | None:
    """Price for the hour starting at ts, or None before the first period."""
    day = datetime.fromtimestamp(ts, tz).date()
    cur = None
    for d, p in prices:
        if d > day:
            break
        cur = p
    return cur
