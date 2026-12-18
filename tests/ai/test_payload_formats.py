"""Check all four production builders with a complete synthetic chart, offline."""
import json

import pytest

from backend.ai import get_bot_config
from backend.astrology import generate_vedic_chart
from backend.guru import HOUSES


@pytest.fixture(scope="module")
def sample():
    return generate_vedic_chart("Test User", 1990, 5, 15, 10, 30, "Delhi", 28.61, 77.21,
                                include_reading=True)


@pytest.mark.parametrize("kp", [False, True])
@pytest.mark.parametrize("mode", ["lite", "pro"])
@pytest.mark.parametrize("topic", HOUSES)
def test_payload(sample, kp, mode, topic):
    prompt, builder = get_bot_config(kp, mode)
    encoded = builder(sample, topic)
    data = json.loads(encoded)
    assert data["topic"] == topic
    assert data["focus"] == list(HOUSES[topic])
    assert data["rows"] and data["periods"]
    assert ("cusps" in data) == kp
    assert "Test User" not in encoded and "Delhi" not in encoded
    assert len(encoded) < 1000
    assert ("80 words" if mode == "lite" else "140 words") in prompt
    assert json.loads(builder(sample, "tell me about myself")) == {}
