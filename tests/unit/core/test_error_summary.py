"""Tests for summarize_error (#1331)."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

from pynetappfoundry.core.error_summary import summarize_error


class _Inner(BaseModel):
    name: str


class _Outer(BaseModel):
    flag: bool
    inner: _Inner


def test_validation_error_lists_field_paths_and_no_values() -> None:
    with pytest.raises(ValidationError) as info:
        _Outer.model_validate({"flag": "secret-not-a-bool", "inner": {"name": 5}})
    summary = summarize_error(info.value)
    assert summary == "ValidationError: flag, inner.name"
    assert "secret" not in summary


def test_other_exception_is_the_type_only() -> None:
    assert summarize_error(ValueError("token=abc")) == "ValueError"
