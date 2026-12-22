"""Tests for the golden-file helper in this directory's conftest."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.unit.cli.commands.reports.conftest import assert_matches_golden


def test_matching_golden_passes(tmp_path: Path) -> None:
    (tmp_path / "page.html").write_bytes(b"<p>hi</p>")
    assert_matches_golden("page", "<p>hi</p>", golden_dir=tmp_path)


def test_missing_golden_fails_with_regenerate_hint(tmp_path: Path) -> None:
    with pytest.raises(pytest.fail.Exception, match="UPDATE_GOLDEN=1"):
        assert_matches_golden("absent", "<p>hi</p>", golden_dir=tmp_path)


def test_changed_golden_fails_with_diff(tmp_path: Path) -> None:
    (tmp_path / "page.html").write_bytes(b"<p>old</p>\n<p>same</p>")
    with pytest.raises(pytest.fail.Exception) as excinfo:
        assert_matches_golden("page", "<p>new</p>\n<p>same</p>", golden_dir=tmp_path)
    message = str(excinfo.value)
    assert "-<p>old</p>" in message
    assert "+<p>new</p>" in message
    assert "UPDATE_GOLDEN=1" in message


def test_update_golden_writes_the_file_with_lf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UPDATE_GOLDEN", "1")
    assert_matches_golden("page", "line1\nline2", golden_dir=tmp_path / "nested")
    assert (tmp_path / "nested" / "page.html").read_bytes() == b"line1\nline2"


def test_suffix_selects_the_golden_file(tmp_path: Path) -> None:
    (tmp_path / "snap.json").write_bytes(b'{"a": 1}')
    assert_matches_golden("snap", '{"a": 1}', golden_dir=tmp_path, suffix=".json")
    with pytest.raises(pytest.fail.Exception, match=r"snap\.json"):
        assert_matches_golden("snap", '{"a": 2}', golden_dir=tmp_path, suffix=".json")
    # The default suffix still looks for .html, so the .json file is not found.
    with pytest.raises(pytest.fail.Exception, match="missing"):
        assert_matches_golden("snap", '{"a": 1}', golden_dir=tmp_path)
