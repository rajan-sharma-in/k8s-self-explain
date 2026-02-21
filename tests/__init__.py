# Makes tests a package for unittest discovery.

from __future__ import annotations

import os
import sys
import types


default_test_mode = "1" if "unittest" in sys.modules else "0"
ENABLE_TEST_STUBS = os.getenv("BRAIN_TEST_MODE", default_test_mode) == "1"

try:
    import pydantic as _pydantic  # noqa: F401
except ModuleNotFoundError:
    if not ENABLE_TEST_STUBS:
        raise

    def _field(default=None, default_factory=None, **kwargs):  # noqa: ANN001, ANN003
        if default_factory is not None:
            return default_factory()
        return default

    class _BaseModel:
        def __init__(self, **kwargs):
            for key, value in self.__class__.__dict__.items():
                if key.startswith("_") or callable(value) or isinstance(value, property):
                    continue
                setattr(self, key, value)
            for key, value in kwargs.items():
                setattr(self, key, value)

        def model_dump(self):
            def _dump(value):
                if isinstance(value, _BaseModel):
                    return value.model_dump()
                if isinstance(value, list):
                    return [_dump(v) for v in value]
                if isinstance(value, dict):
                    return {k: _dump(v) for k, v in value.items()}
                return value

            return {k: _dump(v) for k, v in self.__dict__.items() if not k.startswith("_")}

        @classmethod
        def model_validate(cls, payload):
            return cls(**payload)

        @classmethod
        def model_json_schema(cls):
            return {}

    pydantic_stub = types.SimpleNamespace(
        BaseModel=_BaseModel,
        Field=_field,
        ConfigDict=dict,
    )
    sys.modules.setdefault("pydantic", pydantic_stub)
