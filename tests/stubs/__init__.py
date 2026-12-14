"""Lightweight Home Assistant and third-party test stubs for standalone test suites."""

from __future__ import annotations

import sys
import types
from unittest.mock import MagicMock

try:
    import homeassistant.core as _ha_core  # noqa: F401
except ImportError:
    from . import common, components, core, helpers

    __all__ = ["common", "components", "core", "helpers"]

try:
    import zeroconf as _zeroconf  # noqa: F401
except ImportError:
    from enum import Enum

    class _ServiceStateChange(Enum):
        Added = 1
        Removed = 2
        Updated = 3

    _zc_mod = types.ModuleType("zeroconf")
    _zc_mod.ServiceBrowser = MagicMock()  # type: ignore[attr-defined]
    _zc_mod.ServiceStateChange = _ServiceStateChange  # type: ignore[attr-defined]
    _zc_async = types.ModuleType("zeroconf.asyncio")
    _zc_async.AsyncServiceBrowser = MagicMock()  # type: ignore[attr-defined]
    _zc_mod.asyncio = _zc_async  # type: ignore[attr-defined]
    sys.modules["zeroconf"] = _zc_mod
    sys.modules["zeroconf.asyncio"] = _zc_async
