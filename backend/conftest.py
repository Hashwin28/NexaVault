"""
Root pytest configuration for NexaVault backend tests.
Ensures BUILDING_MODE and RATE_LIMIT_ENABLED default to disabled for functional tests
unless explicitly enabled by a dedicated test.
"""
import os
import sys
import pytest

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

os.environ.setdefault("BUILDING_MODE", "false")

from app.core.config import settings
from app.core.rate_limit import limiter


@pytest.fixture(autouse=True)
def _disable_building_mode_by_default(monkeypatch):
    monkeypatch.setattr(settings, "BUILDING_MODE", False)


@pytest.fixture(autouse=True)
def _disable_rate_limit_by_default(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    monkeypatch.setattr(limiter, "enabled", False)
    try:
        limiter._storage.reset()
    except Exception:
        pass
