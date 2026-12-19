"""Public OpenRouter text model catalog for the two Gradio chat tabs."""

from threading import Lock
from time import monotonic

import os
import requests

FREE_MODEL = "openrouter/free"
AUTO_CHOICE = ("Auto · OpenRouter Free", FREE_MODEL)
_HIDDEN = ("openai/gpt-5-nano", "openai/gpt-5-mini")
_lock = Lock()
_catalog = []
_expires = 0


def text_models(records):
    models = {}
    for item in records:
        model = item["id"]
        architecture = item.get("architecture") or {}
        if model.startswith(("openrouter/", *_HIDDEN)):
            continue
        if "text" not in architecture.get("input_modalities", []) or "text" not in architecture.get("output_modalities", []):
            continue
        tier = "Free" if model.endswith(":free") else "Paid"
        models[model] = f"{tier} · {item['name']} ({model})"
    return sorted(((label, model) for model, label in models.items()), key=lambda pair: pair[0].casefold())


def model_choices(include_paid=False, refresh=False):
    """Share the catalog across sessions, keeping each user's selection separate."""
    global _catalog, _expires
    with _lock:
        if refresh or monotonic() >= _expires:
            try:
                response = requests.get("https://openrouter.ai/api/v1/models", timeout=6)
                response.raise_for_status()
                models = text_models(response.json()["data"])
                if not models:
                    raise ValueError("Empty model catalog")
            except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
                _expires = monotonic() + 30
                return _choices(include_paid), False
            _catalog = models
            _expires = monotonic() + 900
        return _choices(include_paid), bool(_catalog)


def _choices(include_paid):
    include_paid = include_paid and not space_mode()
    return [AUTO_CHOICE] + [pair for pair in _catalog if include_paid or pair[1].endswith(":free")]


def space_mode():
    """Spaces supplies SPACE_ID. Local runs retain the optional paid catalog."""
    return bool(os.getenv("SPACE_ID"))


def space_model(selected):
    """Accept only a known free ID. A client-supplied suffix alone is insufficient."""
    if not selected or selected == FREE_MODEL or not selected.endswith(":free"):
        return FREE_MODEL
    choices, _ = model_choices(include_paid=False)
    return selected if selected in dict(choices).values() else FREE_MODEL
