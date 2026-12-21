"""Tests for pynetappfoundry.utils.path_encoding (#1324)."""

from __future__ import annotations

import pytest

from pynetappfoundry.utils.path_encoding import encode_path_value


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("plain", "plain"),
        ("a:b", "a%3Ab"),
        ("a/b?c#d%", "a%2Fb%3Fc%23d%25"),
        ("my share", "my%20share"),
        ("a%2Fb", "a%252Fb"),
        (0, "0"),
        ("{x}", "%7Bx%7D"),
    ],
)
def test_encodes_every_reserved_character(value: object, expected: str) -> None:
    assert encode_path_value(value, label="x") == expected


@pytest.mark.parametrize("bad", ["", ".", ".."])
def test_rejects_unusable_values(bad: str) -> None:
    with pytest.raises(ValueError, match=r"my label must not be"):
        encode_path_value(bad, label="my label")


def test_dots_inside_a_value_are_fine() -> None:
    assert encode_path_value("a.b", label="x") == "a.b"
    assert encode_path_value("...", label="x") == "..."
