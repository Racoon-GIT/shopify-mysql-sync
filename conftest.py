"""Shared pytest setup."""

import pytest


@pytest.fixture(autouse=True)
def _no_ambient_api_version(monkeypatch):
    # A shell that still exports the retired SHOPIFY_API_VERSION must not break the
    # suite: app.py refuses to boot on a value different from the build pin.
    monkeypatch.delenv("SHOPIFY_API_VERSION", raising=False)
