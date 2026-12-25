"""Fixtures for tests that run real processes."""

import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from tests.pretend import PretendServer, install_apps


@pytest.fixture
def home() -> Path:
    """The home folder of the virtual desktop, with a few pretend apps installed."""
    if not os.environ.get("THERA_VIRTUAL_DESKTOP"):
        pytest.fail("this test presses keys; run it with scripts/check desktop")
    home = Path(os.environ["HOME"])
    install_apps(home)
    return home


@pytest.fixture
async def server() -> AsyncIterator[PretendServer]:
    server = PretendServer()
    yield server
    server.stop()
