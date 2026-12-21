"""Every generated model accepts null for each declared field (#1311).

Feeds ``None`` into every declared scalar, list and object field of the
registered mappings' models, for ONTAP, DII and AIQUM, and checks the field
reads as if the key were missing.
"""

from __future__ import annotations

import functools

import pytest
from pydantic import BaseModel

from pynetappfoundry.cache._registry import model_registry

_APIS = ("ontap", "dii", "aiqum")


@functools.cache
def _models_by_api() -> dict[str, list[type[BaseModel]]]:
    out: dict[str, list[type[BaseModel]]] = {api: [] for api in _APIS}
    seen: set[type[BaseModel]] = set()
    for mapping in model_registry.mappings.values():
        cls = mapping.model_class
        parts = cls.__module__.split(".")
        if cls in seen or len(parts) < 3 or parts[:2] != ["pynetappfoundry", "models"]:
            continue
        if parts[2] in out:
            seen.add(cls)
            out[parts[2]].append(cls)
    return out


@pytest.mark.parametrize("api", _APIS)
def test_models_found(api: str) -> None:
    assert len(_models_by_api()[api]) > 10


@pytest.mark.parametrize("api", _APIS)
def test_null_in_every_declared_field_takes_default(api: str) -> None:
    checked = 0
    for cls in _models_by_api()[api]:
        defaults = {
            name: field
            for name, field in cls.model_fields.items()
            if field.default_factory is not None or field.get_default() is not None
        }
        payload = {(f.alias or name): None for name, f in defaults.items()}
        if not payload:
            continue
        model = cls.model_validate(payload)
        missing = cls.model_validate({})
        for name in defaults:
            assert getattr(model, name) == getattr(missing, name), f"{cls.__name__}.{name}"
            checked += 1
    assert checked > 100
