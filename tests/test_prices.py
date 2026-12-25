"""Price period parsing and lookup."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.ecoguard.prices import parse_prices, price_at

from .common import TZ, ts


@pytest.mark.parametrize(("text", "expected"), [
    (None, []),
    ("", []),
    (" ; \n", []),
    ("2025-01-01=1.5", [(date(2025, 1, 1), 1.5)]),
    ("2025-01-01=1,5", [(date(2025, 1, 1), 1.5)]),
    ("2026-01-01=2; 2025-01-01 = 1.5;", [(date(2025, 1, 1), 1.5), (date(2026, 1, 1), 2.0)]),
    ("2025-01-01=1.5\r\n2026-01-01=2,5", [(date(2025, 1, 1), 1.5), (date(2026, 1, 1), 2.5)]),
])
def test_parse(text: str | None, expected: list) -> None:
    assert parse_prices(text) == expected


@pytest.mark.parametrize("text", [
    "1.5", "2025-01-01", "2025-01-01=", "2025-01-01=abc", "2025-01-01=-1", "2025-01-01=nan", "2025-01-01=1.5.2",
    "2025-13-01=1.5", "01/02/2025=1.5", "2025-01-01=1.5, 2026-01-01=2.5", "2025-01-01=1; 2025-01-01=2",
])
def test_parse_rejects(text: str) -> None:
    with pytest.raises(ValueError):
        parse_prices(text)


def test_price_changes_at_stockholm_midnight() -> None:
    prices = parse_prices("2025-01-01=1.5; 2026-01-01=2.5")
    assert price_at(prices, ts(2024, 12, 31, 23), TZ) is None
    assert price_at(prices, ts(2025, 1, 1, 0), TZ) == 1.5
    assert price_at(prices, ts(2025, 12, 31, 23), TZ) == 1.5
    assert price_at(prices, ts(2026, 1, 1, 0), TZ) == 2.5
    assert price_at([], ts(2026, 1, 1, 0), TZ) is None
