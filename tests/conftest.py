"""Fixtures for the EcoGuard Curves tests."""

from __future__ import annotations

from typing import Any

from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
import pytest

from homeassistant.core import HomeAssistant

from .common import NOW, FakeEcoGuard


@pytest.fixture(autouse=True)
async def _environment(recorder_mock: Any, hass: HomeAssistant, freezer: Any) -> None:
    """Every test gets a recorder (set up before hass) and a fixed clock."""
    freezer.move_to(NOW)
    # The integration must use Stockholm time whatever the user's time zone is.
    await hass.config.async_set_time_zone("America/New_York")


@pytest.fixture
def api(aioclient_mock: AiohttpClientMocker) -> FakeEcoGuard:
    return FakeEcoGuard(aioclient_mock)
