import os
import socket
import sys
from pathlib import Path

import pytest

os.environ["CREWAI_TRACING_ENABLED"] = "false"
os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ.setdefault("OPENROUTER_API_KEY", "test-not-used")

sys.path.insert(0, str(Path(__file__).parent))

from deal_finder.config import Assumptions  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic_30318"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests pass with no network access: any real socket connection fails."""
    def guard(*args, **kwargs):
        raise RuntimeError("network access is not allowed in tests")
    monkeypatch.setattr(socket.socket, "connect", guard)


@pytest.fixture
def a() -> Assumptions:
    return Assumptions.load()
