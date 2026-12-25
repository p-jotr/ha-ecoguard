"""Parse electricity price periods: '2025-01-01=1.5; 2026-01-01=2.5' (kr/kWh)."""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo


def parse_prices(text: str | None) -> list[tuple[date, float]]:
    out: list[tuple[date, float]] = []
    for part in (text or "").replace("\n", ";").split(";"):
        part = part.strip()
        if not part:
            continue
        d, _, p = part.partition("=")
        out.append((date.fromisoformat(d.strip()), float(p.strip().replace(" ", "").replace(",", "."))))
    return sorted(out)


def price_at(prices: list[tuple[date, float]], ts: int, tz: ZoneInfo) -> float | None:
    day = datetime.fromtimestamp(ts, tz).date()
    cur = None
    for d, p in prices:
        if d <= day:
            cur = p
    return cur
