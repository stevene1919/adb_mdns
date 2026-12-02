"""Mock stubs for third-party libraries (voluptuous, aiohttp) if not installed."""

from __future__ import annotations

import sys
import types

if "voluptuous" not in sys.modules:
    try:
        import voluptuous as vol
    except ImportError:
        vol = types.ModuleType("voluptuous")

        class Schema:
            def __init__(self, schema):
                self.schema = schema

            def __call__(self, val):
                return val

            def extend(self, schema):
                new_schema = dict(self.schema) if isinstance(self.schema, dict) else {}
                if isinstance(schema, dict):
                    new_schema.update(schema)
                return Schema(new_schema)

        class Invalid(Exception):
            pass

        class All:
            def __init__(self, *validators):
                self.validators = validators

            def __call__(self, val):
                for v in self.validators:
                    val = v(val)
                return val

        class Range:
            def __init__(self, min=None, max=None):
                self.min = min
                self.max = max

            def __call__(self, val):
                if self.min is not None and val < self.min:
                    raise Invalid(f"value {val} < {self.min}")
                if self.max is not None and val > self.max:
                    raise Invalid(f"value {val} > {self.max}")
                return val

        def Required(key, default=None):
            return key

        def Optional(key, default=None):
            return key

        def In(container):
            return lambda x: x

        def Any(*validators):
            return validators[0] if validators else None

        class Coerce:
            def __init__(self, target):
                self.type = target

            def __call__(self, value):
                return self.type(value)

        vol.Schema = Schema  # type: ignore[attr-defined]
        vol.Invalid = Invalid  # type: ignore[attr-defined]
        vol.All = All  # type: ignore[attr-defined]
        vol.Range = Range  # type: ignore[attr-defined]
        vol.Required = Required  # type: ignore[attr-defined]
        vol.Optional = Optional  # type: ignore[attr-defined]
        vol.In = In  # type: ignore[attr-defined]
        vol.Any = Any  # type: ignore[attr-defined]
        vol.Coerce = Coerce  # type: ignore[attr-defined]
        sys.modules["voluptuous"] = vol

if "aiohttp" not in sys.modules:
    try:
        import aiohttp
    except ImportError:
        aiohttp = types.ModuleType("aiohttp")

        class ClientError(Exception):
            pass

        class ClientSession:
            def __init__(self, *args, **kwargs):
                self.closed = False

            async def close(self):
                self.closed = True

        class ClientTimeout:
            def __init__(self, total=None):
                self.total = total

        aiohttp.ClientError = ClientError  # type: ignore[attr-defined]
        aiohttp.ClientSession = ClientSession  # type: ignore[attr-defined]
        aiohttp.ClientTimeout = ClientTimeout  # type: ignore[attr-defined]
        sys.modules["aiohttp"] = aiohttp
