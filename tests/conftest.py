"""Pytest fixtures and configuration for ADB mDNS tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Ensure repository root is in Python path for test execution
repo_root = Path(__file__).parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

# Install lightweight mock stubs when running without Home Assistant installed
from . import stubs  # noqa: F401


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    """Use asyncio backend for anyio tests."""
    return "asyncio"
