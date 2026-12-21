"""Tests for the third-party perf patches applied at project import time."""

from __future__ import annotations

import functools
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

import pydantic._internal._fields as _pydantic_fields
import pytest
from pydantic import BaseModel, Field

# Importing the project applies the perf patches; the test file
# exercises them, so the import must run before any assertions touch
# ``_pydantic_fields.takes_validated_data_argument``.
import pynetappfoundry  # noqa: F401  # import applies the perf patches under test
from pynetappfoundry import _perf_patches


def test_pydantic_takes_validated_data_argument_is_memoized() -> None:
    """The patch in ``pynetappfoundry._perf_patches`` must have wrapped
    Pydantic's ``takes_validated_data_argument`` with a memoization cache."""
    fn = _pydantic_fields.takes_validated_data_argument
    assert isinstance(fn, functools._lru_cache_wrapper), (
        "expected functools.cache wrapper applied at import time; see pynetappfoundry._perf_patches"
    )
    # ``functools.cache`` is ``functools.lru_cache(maxsize=None)``, so
    # the wrapper exposes ``cache_info()`` with ``maxsize is None``.
    info = fn.cache_info()
    assert info.maxsize is None


def test_patched_function_still_returns_correct_results() -> None:
    """The memoized function must agree with Pydantic's documented contract:
    return True iff the factory takes at least one positional argument."""
    fn = _pydantic_fields.takes_validated_data_argument

    def takes_validated_data(validated_data: dict[str, Any]) -> int:
        return len(validated_data)

    def takes_nothing() -> int:
        return 0

    assert fn(takes_validated_data) is True
    assert fn(takes_nothing) is False


def test_model_validation_unaffected_by_patch() -> None:
    """End-to-end check: a Pydantic model with default_factory fields
    still validates correctly with the patch in place."""

    class _Inner(BaseModel):
        x: int = 0

    class _Outer(BaseModel):
        name: str
        inner: _Inner = Field(default_factory=_Inner)
        items: list[int] = Field(default_factory=list)

    instance = _Outer.model_validate({"name": "ok"})
    assert instance.name == "ok"
    assert instance.inner.x == 0
    assert instance.items == []


def test_patch_is_active_with_installed_pydantic() -> None:
    assert _perf_patches.inactive_reason is None


def test_missing_module_skips_patch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "pydantic._internal._fields", None)
    reason = _perf_patches._patch_pydantic_takes_validated_data_argument()
    assert reason is not None
    assert "cannot be imported" in reason


def test_missing_attribute_skips_patch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(_pydantic_fields, "takes_validated_data_argument")
    reason = _perf_patches._patch_pydantic_takes_validated_data_argument()
    assert reason is not None
    assert "is missing" in reason


def test_unassignable_module_skips_patch(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Frozen:
        @property
        def takes_validated_data_argument(self) -> Any:
            return lambda factory: True

    monkeypatch.setitem(sys.modules, "pydantic._internal._fields", _Frozen())
    reason = _perf_patches._patch_pydantic_takes_validated_data_argument()
    assert reason is not None
    assert "cannot be wrapped" in reason


def test_apply_logs_at_debug_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(_perf_patches, "inactive_reason", None)
    monkeypatch.delattr(_pydantic_fields, "takes_validated_data_argument")
    with caplog.at_level(logging.DEBUG, logger="pynetappfoundry._perf_patches"):
        _perf_patches._apply()
    assert _perf_patches.inactive_reason is not None
    assert [r.levelno for r in caplog.records] == [logging.DEBUG]


def test_nf_help_works_without_pydantic_internal(tmp_path: Path) -> None:
    """A missing pydantic internal costs speed, not start-up (#1342)."""
    code = (
        "import importlib\n"
        "real = importlib.import_module\n"
        "def blocked(name, *a, **k):\n"
        "    if name == 'pydantic._internal._fields':\n"
        "        raise ImportError('simulated move')\n"
        "    return real(name, *a, **k)\n"
        "importlib.import_module = blocked\n"
        "from pynetappfoundry import _perf_patches\n"
        "assert _perf_patches.inactive_reason is not None\n"
        "from pynetappfoundry.cli import nf\n"
        "nf(['--help'], standalone_mode=False)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Usage" in result.stdout


@pytest.mark.parametrize(
    "factory",
    [list, dict, set, str, int, lambda: None],
)
def test_memoization_handles_common_factories(factory: Any) -> None:
    """Cache must accept the kinds of callables Pydantic actually feeds it
    (builtins, lambdas, model classes) without raising ``TypeError``, and
    the cached result must equal the freshly-computed result on second call.
    """
    fn = _pydantic_fields.takes_validated_data_argument
    first = fn(factory)
    second = fn(factory)
    assert first == second
