"""Tests for nf cluster spi."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner, Result

from pynetappfoundry.cli.main import nf
from pynetappfoundry.clients.ontap.spi import SpiDownload, SpiEntry, SpiHTTPError, SpiPathError
from pynetappfoundry.clients.trust import HostIdentityChangedError
from tests.unit.cli._assertions import assert_cli_exit


def _cfg() -> MagicMock:
    cfg = MagicMock()
    cfg.get_clusters.return_value = {"c1": {"ip": "1.1.1.1"}, "c2": {"ip": "2.2.2.2"}}
    cfg.get_user.return_value = ("admin", "pw")
    cfg.output_dir = Path("default-out")
    return cfg


@pytest.fixture
def client() -> Iterator[MagicMock]:
    with (
        patch("pynetappfoundry.cli.decorators.Config", return_value=_cfg()),
        patch("pynetappfoundry.cli.commands.cluster.spi.SpiClient") as cls,
    ):
        yield cls.from_config.return_value


def _run(*args: str) -> Result:
    return CliRunner().invoke(nf, ["cluster", "spi", *args])


class TestList:
    def test_table(self, client: MagicMock) -> None:
        client.list.return_value = [
            SpiEntry("ems", True, "etc/log/ems"),
            SpiEntry("a.log", False, "etc/log/a.log"),
        ]
        result = _run("list", "-C", "c1", "-n", "n1", "etc/log")
        assert result.exit_code == 0, result.output
        assert "ems" in result.output
        assert "a.log" in result.output
        client.list.assert_called_once_with("n1", "etc/log")

    def test_json(self, client: MagicMock) -> None:
        client.list.return_value = [SpiEntry("ems", True, "ems")]
        result = _run("list", "-C", "c1", "-n", "n1", "--format", "json")
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == [{"name": "ems", "is_dir": True, "path": "ems"}]
        client.list.assert_called_once_with("n1", "")


class TestGet:
    def test_get_with_output_dir(self, client: MagicMock, tmp_path: Path) -> None:
        client.download.return_value = SpiDownload(tmp_path / "a.log", 5)
        result = _run("get", "-C", "c1", "-n", "n1", "etc/a.log", "-o", str(tmp_path))
        assert result.exit_code == 0, result.output
        client.download.assert_called_once_with("n1", "etc/a.log", tmp_path, overwrite=False)
        assert "Saved" in result.output

    def test_force(self, client: MagicMock, tmp_path: Path) -> None:
        client.download.return_value = SpiDownload(tmp_path / "a", 1)
        _run("get", "-C", "c1", "-n", "n1", "a", "-o", str(tmp_path), "-y")
        assert client.download.call_args.kwargs["overwrite"] is True

    def test_default_output_dir(self, client: MagicMock) -> None:
        client.download.return_value = SpiDownload(Path("x"), 1)
        _run("get", "-C", "c1", "-n", "n1", "a")
        assert client.download.call_args.args[2] == Path("default-out")


class TestSelection:
    def test_all_with_two_clusters_exits_2(self, client: MagicMock) -> None:
        result = _run("get", "-a", "-n", "n1", "a")
        assert result.exit_code == 2
        assert "works on one cluster" in result.output

    def test_missing_node_exits_2(self, client: MagicMock) -> None:
        result = _run("get", "-C", "c1", "a")
        assert_cli_exit(result, 2, "Missing option '--node'")


class TestErrors:
    @pytest.mark.parametrize(
        ("status", "text"),
        [(401, "credentials"), (403, "spi web service"), (404, "node name")],
    )
    def test_http_hints(self, client: MagicMock, status: int, text: str) -> None:
        client.list.side_effect = SpiHTTPError(status, "https://x/spi/")
        result = _run("list", "-C", "c1", "-n", "n1")
        assert result.exit_code == 1
        assert f"HTTP {status}" in result.output
        assert text in result.output

    def test_path_error_exits_2(self, client: MagicMock) -> None:
        client.download.side_effect = SpiPathError("bad path")
        result = _run("get", "-C", "c1", "-n", "n1", "a")
        assert_cli_exit(result, 2, "bad path")

    def test_identity_changed_hint(self, client: MagicMock) -> None:
        client.list.side_effect = HostIdentityChangedError("h", Path("tls.json"), "RESET-STEP")
        result = _run("list", "-C", "c1", "-n", "n1")
        assert result.exit_code == 1
        assert "RESET-STEP" in result.output

    def test_file_exists_mentions_force(self, client: MagicMock) -> None:
        client.download.side_effect = FileExistsError("a exists")
        result = _run("get", "-C", "c1", "-n", "n1", "a")
        assert result.exit_code == 1
        assert "--force" in result.output

    def test_markup_in_error_text(self, client: MagicMock) -> None:
        client.list.side_effect = OSError("bad [/x] text")
        result = _run("list", "-C", "c1", "-n", "n1")
        assert result.exit_code == 1
        assert "[/x]" in result.output


class TestHelp:
    @pytest.mark.parametrize(
        "path",
        [["cluster", "spi"], ["cluster", "spi", "get"], ["cluster", "spi", "list"]],
    )
    def test_h_matches_help(self, path: list[str]) -> None:
        a = CliRunner().invoke(nf, [*path, "-h"])
        b = CliRunner().invoke(nf, [*path, "--help"])
        assert a.exit_code == 0
        assert a.output == b.output

    def test_cluster_help_lists_spi(self) -> None:
        result = CliRunner().invoke(nf, ["cluster", "--help"])
        assert "spi" in result.output
