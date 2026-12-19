"""Keep the live service optional while testing the real async lookup and chart."""
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from geopy.exc import GeocoderTimedOut, GeocoderUnavailable

from backend import location
from backend.astrology import generate_vedic_chart


@pytest.fixture(autouse=True)
def clean_geocoder_cache():
    location._sync_geocoding_lookup.cache_clear()
    yield
    location._sync_geocoding_lookup.cache_clear()


@pytest.mark.asyncio
async def test_backend_integration(monkeypatch):
    if os.getenv("LIVE_GEOCODING") != "1":
        geocode = Mock(return_value=SimpleNamespace(
            latitude=28.61, longitude=77.21, address="New Delhi, India"))
        monkeypatch.setattr(location.Nominatim, "geocode", geocode)
    result = await location.get_location_data("New Delhi")
    assert result is not None
    lat, lon, address = result
    assert 28 < lat < 29 and 77 < lon < 78 and address
    assert await location.get_location_data("New Delhi") == result
    if os.getenv("LIVE_GEOCODING") != "1":
        geocode.assert_called_once_with("New Delhi")
    chart = generate_vedic_chart("Test", 1990, 1, 1, 12, 0, "New Delhi", lat, lon)
    assert chart.error is None and "sun" in chart.planets


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [GeocoderTimedOut, GeocoderUnavailable])
async def test_transient_outage_can_recover(monkeypatch, error):
    city = SimpleNamespace(latitude=19.08, longitude=72.88, address="Mumbai")
    geocode = Mock(side_effect=[error("offline"), city])
    monkeypatch.setattr(location.Nominatim, "geocode", geocode)
    assert await location.get_location_data("Mumbai") is None
    assert await location.get_location_data("Mumbai") == (19.08, 72.88, "Mumbai")
    assert geocode.call_count == 2


@pytest.mark.asyncio
async def test_unknown_location_is_not_a_default_city(monkeypatch):
    monkeypatch.setattr(location.Nominatim, "geocode", Mock(return_value=None))
    assert await location.get_location_data("unknown") is None
