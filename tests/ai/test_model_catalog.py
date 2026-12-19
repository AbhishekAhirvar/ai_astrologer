from unittest.mock import Mock

import pytest
import requests

from backend import openrouter_models as catalog


@pytest.fixture
def fetch(monkeypatch):
    monkeypatch.setattr(catalog, "_catalog", [])
    monkeypatch.setattr(catalog, "_expires", 0)
    get = Mock()
    monkeypatch.setattr(catalog.requests, "get", get)
    get.return_value.json.return_value = {"data": [
        {"id": name, "name": name, "architecture": {
            "input_modalities": ["text"], "output_modalities": [kind]}}
        for name, kind in [("org/paid", "text"), ("org/basic:free", "text"),
                           ("org/image:free", "image"), ("openrouter/free", "text")]
    ]}
    return get


def test_paid_catalog_cannot_leak_between_sessions(fetch):
    choices, available = catalog.model_choices(include_paid=True)
    assert available
    assert [v for _, v in choices] == [catalog.FREE_MODEL, "org/basic:free", "org/paid"]
    free, available = catalog.model_choices()
    assert available and [v for _, v in free] == [catalog.FREE_MODEL, "org/basic:free"]
    fetch.assert_called_once()


def test_catalog_timeout_preserves_filtered_cache(fetch):
    catalog.model_choices(include_paid=True)
    fetch.side_effect = requests.Timeout()
    choices, available = catalog.model_choices(refresh=True)
    assert not available
    assert [v for _, v in choices] == [catalog.FREE_MODEL, "org/basic:free"]


def test_offline_first_load_keeps_auto_option(fetch):
    fetch.side_effect = requests.ConnectionError()
    assert catalog.model_choices() == ([catalog.AUTO_CHOICE], False)


def test_space_filters_paid_even_when_requested(fetch, monkeypatch):
    monkeypatch.setenv("SPACE_ID", "owner/space")
    choices, _ = catalog.model_choices(include_paid=True)
    assert [v for _, v in choices] == [catalog.FREE_MODEL, "org/basic:free"]
    assert catalog.space_model("org/basic:free") == "org/basic:free"
    assert catalog.space_model("unlisted/model:free") == catalog.FREE_MODEL
