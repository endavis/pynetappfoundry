"""Tests for ``nf cifs sessions`` command body and CLI invocation."""

from __future__ import annotations

import csv as csv_module
import json
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner
from rich.console import Console

from pynetappfoundry.cli.commands.cifs.sessions import (
    COLUMNS,
    _render_table,
    _scan_cluster,
    sessions,
)
from pynetappfoundry.models.ontap.protocols.cifs.sessions.model import (
    OntapCifsSession,
    OntapCifsSessionSvm,
)
from tests.unit.cli._assertions import assert_cli_exit


def _make_session(
    *,
    user: str = "jdoe",
    mapped_unix_user: str = "",
    client_ip: str = "10.1.2.45",
    server_ip: str = "10.1.2.10",
    svm_name: str = "vs1",
    protocol: str = "smb3_1",
    authentication: str = "ntlmv2",
    smb_encryption: str = "unencrypted",
    connected_duration: str = "PT1H",
    idle_duration: str = "PT5M",
    open_files: int = 3,
    open_shares: int = 1,
) -> OntapCifsSession:
    return OntapCifsSession(
        authentication=authentication,
        client_ip=client_ip,
        connected_duration=connected_duration,
        idle_duration=idle_duration,
        mapped_unix_user=mapped_unix_user,
        open_files=open_files,
        open_shares=open_shares,
        protocol=protocol,
        server_ip=server_ip,
        smb_encryption=smb_encryption,
        svm=OntapCifsSessionSvm(name=svm_name, uuid="svm-uuid"),
        user=user,
    )


@pytest.fixture
def mock_config(tmp_path: Path) -> MagicMock:
    cfg = MagicMock()
    cfg.output_dir = tmp_path
    return cfg


def _make_qb(results: list[OntapCifsSession]) -> MagicMock:
    """Build a chainable QueryBuilder mock that yields *results* on iter."""
    qb = MagicMock()
    qb.filter.return_value = qb
    qb.__iter__.side_effect = lambda: iter(results)
    return qb


class TestScanCluster:
    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    def test_no_filters_returns_all(self, ds_cls: MagicMock, mock_config: MagicMock) -> None:
        sessions = [_make_session(user="alice"), _make_session(user="bob")]
        qb = _make_qb(sessions)
        ds_cls.return_value.query.return_value = qb

        rows, scanned = _scan_cluster(mock_config, "c1", user=None, case_sensitive=False, ip=None)

        assert scanned == 2
        assert len(rows) == 2
        # No server-side filter applied when neither --user nor --ip is set.
        qb.filter.assert_not_called()

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    def test_user_substring_filters_client_side(
        self, ds_cls: MagicMock, mock_config: MagicMock
    ) -> None:
        sessions = [
            _make_session(user="DOMAIN\\jdoe"),
            _make_session(user="DOMAIN\\alice"),
            _make_session(user="", mapped_unix_user="jdoe"),
        ]
        qb = _make_qb(sessions)
        ds_cls.return_value.query.return_value = qb

        rows, scanned = _scan_cluster(mock_config, "c1", user="jdoe", case_sensitive=False, ip=None)

        assert scanned == 3
        assert len(rows) == 2  # jdoe + mapped_unix_user

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    def test_user_never_pushed_server_side(self, ds_cls: MagicMock, mock_config: MagicMock) -> None:
        """``--user`` is always client-side: server push would drop
        sessions matched only via ``mapped_unix_user``."""
        qb = _make_qb([])
        ds_cls.return_value.query.return_value = qb

        _scan_cluster(mock_config, "c1", user="jdoe", case_sensitive=True, ip=None)

        qb.filter.assert_not_called()

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    def test_user_glob_not_pushed(self, ds_cls: MagicMock, mock_config: MagicMock) -> None:
        qb = _make_qb([])
        ds_cls.return_value.query.return_value = qb

        _scan_cluster(mock_config, "c1", user="*jdoe*", case_sensitive=True, ip=None)

        qb.filter.assert_not_called()

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    def test_user_case_insensitive_not_pushed(
        self, ds_cls: MagicMock, mock_config: MagicMock
    ) -> None:
        qb = _make_qb([])
        ds_cls.return_value.query.return_value = qb

        _scan_cluster(mock_config, "c1", user="jdoe", case_sensitive=False, ip=None)

        qb.filter.assert_not_called()

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    def test_query_uses_live_source(self, ds_cls: MagicMock, mock_config: MagicMock) -> None:
        """CIFS sessions are transient — every read must be ``source='live'``."""
        qb = _make_qb([])
        ds_cls.return_value.query.return_value = qb

        _scan_cluster(mock_config, "c1", user=None, case_sensitive=False, ip=None)

        ds_cls.return_value.query.assert_called_once_with(
            OntapCifsSession, cluster="c1", source="live"
        )

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    def test_ip_plain_pushed(self, ds_cls: MagicMock, mock_config: MagicMock) -> None:
        qb = _make_qb([])
        ds_cls.return_value.query.return_value = qb

        _scan_cluster(mock_config, "c1", user=None, case_sensitive=False, ip="10.1.2.45")

        qb.filter.assert_called_once_with({"client_ip": "10.1.2.45"})

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    def test_ip_cidr_not_pushed_but_client_filtered(
        self, ds_cls: MagicMock, mock_config: MagicMock
    ) -> None:
        sessions = [
            _make_session(client_ip="10.1.2.45"),
            _make_session(client_ip="10.1.3.45"),
        ]
        qb = _make_qb(sessions)
        ds_cls.return_value.query.return_value = qb

        rows, scanned = _scan_cluster(
            mock_config, "c1", user=None, case_sensitive=False, ip="10.1.2.0/24"
        )

        qb.filter.assert_not_called()
        assert scanned == 2
        assert len(rows) == 1

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    def test_combined_user_and_ip_anded(self, ds_cls: MagicMock, mock_config: MagicMock) -> None:
        sessions = [
            _make_session(user="jdoe", client_ip="10.1.2.45"),
            _make_session(user="jdoe", client_ip="10.1.3.45"),
            _make_session(user="alice", client_ip="10.1.2.46"),
        ]
        qb = _make_qb(sessions)
        ds_cls.return_value.query.return_value = qb

        rows, scanned = _scan_cluster(
            mock_config,
            "c1",
            user="jdoe",
            case_sensitive=False,
            ip="10.1.2.0/24",
        )

        assert scanned == 3
        assert len(rows) == 1
        assert rows[0][2] == "jdoe"
        assert rows[0][4] == "10.1.2.45"


class TestRenderTable:
    def test_no_truncation_at_narrow_width(self) -> None:
        """All cell values appear verbatim with Console(width=80) — no '…'."""
        long_user = "DOMAIN\\very-long-username-that-would-normally-truncate"
        long_duration = "P0DT12H34M56S-extra"
        rows: list[tuple[str, ...]] = [
            (
                "production-cluster-1",
                "vs-application-data",
                long_user,
                "mapped-very-long-unix-user",
                "10.255.255.255",
                "10.255.255.254",
                "smb3_1_1",
                "kerberos",
                "encrypted-aes-128-ccm",
                long_duration,
                "PT0S",
                "999",
                "888",
            )
        ]
        buf = StringIO()
        narrow = Console(file=buf, width=80, force_terminal=False)

        import sys

        session_mod = sys.modules["pynetappfoundry.cli.commands.cifs.sessions"]

        with patch.object(session_mod, "console", narrow):
            _render_table(rows, "CIFS Sessions")

        output = buf.getvalue()
        # No ellipsis character anywhere — Rich's truncation marker.
        assert "…" not in output
        # Every cell value appears verbatim.
        for cell in rows[0]:
            assert cell in output, f"missing {cell!r} in output:\n{output}"


class TestSessionCommand:
    """End-to-end CLI invocation tests via :class:`CliRunner`."""

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_no_clusters_is_nothing_selected_exit_2(
        self, mock_config_cls: MagicMock, ds_cls: MagicMock, tmp_path: Path
    ) -> None:
        cfg = MagicMock()
        cfg.get_clusters.return_value = {}
        cfg.output_dir = tmp_path
        mock_config_cls.return_value = cfg

        result = CliRunner().invoke(sessions, ["--all"], obj={})

        assert result.exit_code == 2, result.output
        assert "no clusters selected" in result.output
        ds_cls.assert_not_called()

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_lists_all_no_filter(
        self, mock_config_cls: MagicMock, ds_cls: MagicMock, tmp_path: Path
    ) -> None:
        cfg = MagicMock()
        cfg.get_clusters.return_value = {"c1": {"ip": "1.1.1.1"}}
        cfg.output_dir = tmp_path
        mock_config_cls.return_value = cfg

        qb = _make_qb([_make_session(user="jdoe"), _make_session(user="alice")])
        ds_cls.return_value.query.return_value = qb

        with patch("pynetappfoundry.cli.commands.cifs.sessions._render_table") as mock_render:
            result = CliRunner().invoke(sessions, ["--all"], obj={})

        assert result.exit_code == 0, result.output
        mock_render.assert_called_once()
        rendered_rows = mock_render.call_args[0][0]
        users = {row[2] for row in rendered_rows}
        assert users == {"jdoe", "alice"}
        # Server-side filter NOT applied without --user/--ip.
        qb.filter.assert_not_called()

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_no_matches_yellow_message(
        self, mock_config_cls: MagicMock, ds_cls: MagicMock, tmp_path: Path
    ) -> None:
        cfg = MagicMock()
        cfg.get_clusters.return_value = {"c1": {"ip": "1.1.1.1"}}
        cfg.output_dir = tmp_path
        mock_config_cls.return_value = cfg

        qb = _make_qb([_make_session(user="alice")])
        ds_cls.return_value.query.return_value = qb

        result = CliRunner().invoke(sessions, ["--all", "-u", "jdoe"], obj={})

        assert result.exit_code == 0, result.output
        assert "No CIFS sessions matched" in result.output

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_per_cluster_exception_continues_then_exits_one(
        self, mock_config_cls: MagicMock, ds_cls: MagicMock, tmp_path: Path
    ) -> None:
        cfg = MagicMock()
        cfg.get_clusters.return_value = {
            "broken": {"ip": "1.1.1.1"},
            "ok": {"ip": "2.2.2.2"},
        }
        cfg.output_dir = tmp_path
        mock_config_cls.return_value = cfg

        good_qb = _make_qb([_make_session(user="jdoe")])

        def query_side_effect(*_a: Any, **kwargs: Any) -> Any:
            if kwargs.get("cluster") == "broken":
                raise RuntimeError("boom")
            return good_qb

        ds_cls.return_value.query.side_effect = query_side_effect

        with patch("pynetappfoundry.cli.commands.cifs.sessions._render_table") as mock_render:
            result = CliRunner().invoke(sessions, ["--all"], obj={})

        # Scan continued and the working cluster was rendered, but the run exits 1 (#1320).
        assert result.exit_code == 1, result.output
        assert "CIFS sessions incomplete: could not read 1 cluster(s): broken" in result.output
        assert "boom" in result.output
        mock_render.assert_called_once()
        rendered_rows = mock_render.call_args[0][0]
        assert [row[2] for row in rendered_rows] == ["jdoe"]

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    def test_live_flag_rejected(self, ds_cls: MagicMock) -> None:
        """``--live`` is intentionally not exposed: CIFS sessions are
        always live (transient data is never cached)."""
        result = CliRunner().invoke(sessions, ["--live"], obj={})

        assert result.exit_code != 0
        assert "no such option" in result.output.lower() or "--live" in result.output

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_output_csv_writes_only_the_file(
        self,
        mock_config_cls: MagicMock,
        ds_cls: MagicMock,
        tmp_path: Path,
    ) -> None:
        cfg = MagicMock()
        cfg.get_clusters.return_value = {"c1": {"ip": "1.1.1.1"}}
        cfg.output_dir = tmp_path
        mock_config_cls.return_value = cfg

        qb = _make_qb([_make_session(user="jdoe")])
        ds_cls.return_value.query.return_value = qb

        out = tmp_path / "out.csv"
        with patch("pynetappfoundry.cli.commands.cifs.sessions._render_table") as mock_render:
            result = CliRunner().invoke(sessions, ["--all", "--output", str(out)], obj={})

        assert result.exit_code == 0, result.output
        # Machine mode writes only the data: no table.
        mock_render.assert_not_called()
        assert out.exists()
        assert "CSV written to" in result.stderr

        with out.open(encoding="utf-8") as f:
            data = list(csv_module.reader(f))
        assert data[0] == list(COLUMNS)
        assert data[1][2] == "jdoe"

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_format_json_on_stdout(
        self,
        mock_config_cls: MagicMock,
        ds_cls: MagicMock,
        tmp_path: Path,
    ) -> None:
        cfg = MagicMock()
        cfg.get_clusters.return_value = {"c1": {"ip": "1.1.1.1"}}
        cfg.output_dir = tmp_path
        mock_config_cls.return_value = cfg
        ds_cls.return_value.query.return_value = _make_qb([_make_session(user="jdoe")])

        result = CliRunner().invoke(sessions, ["--all", "--format", "json"], obj={})

        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert list(data[0]) == list(COLUMNS)
        assert data[0]["Cluster"] == "c1"
        assert "Scanning" in result.stderr

    def test_output_directory_exits_2(self, tmp_path: Path) -> None:
        """The old directory form of ``--csv PATH`` is gone."""
        result = CliRunner().invoke(sessions, ["--all", "--output", str(tmp_path)], obj={})

        assert_cli_exit(result, 2, "is a directory")

    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_invalid_ip_returns_bad_parameter(
        self, mock_config_cls: MagicMock, ds_cls: MagicMock, tmp_path: Path
    ) -> None:
        cfg = MagicMock()
        cfg.get_clusters.return_value = {"c1": {"ip": "1.1.1.1"}}
        cfg.output_dir = tmp_path
        mock_config_cls.return_value = cfg

        result = CliRunner().invoke(sessions, ["--all", "--ip", "not-an-ip"], obj={})

        assert result.exit_code != 0
        assert "Invalid IP" in result.output or "Get CIFS sessions failed" in result.output


class TestSessionAllClustersFail:
    @patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_all_clusters_fail_exits_nonzero(
        self, mock_config_cls: MagicMock, ds_cls: MagicMock, tmp_path: Path
    ) -> None:
        cfg = MagicMock()
        cfg.get_clusters.return_value = {"a": {"ip": "1.1.1.1"}, "b": {"ip": "2.2.2.2"}}
        cfg.output_dir = tmp_path
        mock_config_cls.return_value = cfg
        ds_cls.return_value.query.side_effect = RuntimeError("boom")

        result = CliRunner().invoke(sessions, ["--all"], obj={})

        assert result.exit_code != 0
        assert "boom" in result.output


class TestCommandName:
    def test_group_registers_sessions_only(self) -> None:
        from pynetappfoundry.cli.commands.cifs import cifs

        assert set(cifs.commands) == {"sessions"}

    def test_old_session_name_is_gone(self) -> None:
        from pynetappfoundry.cli.main import nf

        result = CliRunner().invoke(nf, ["cifs", "session", "--help"])

        assert result.exit_code == 2
        assert "No such command 'session'" in result.output


class TestAllowPartial:
    @staticmethod
    def _invoke(tmp_path: Path, names: dict[str, bool], *args: str) -> Any:
        """Run ``sessions --all``; clusters mapped to False raise on read."""
        cfg = MagicMock()
        cfg.get_clusters.return_value = {n: {"ip": "1.1.1.1"} for n in names}
        cfg.output_dir = tmp_path
        good_qb = _make_qb([_make_session(user="jdoe")])

        def query(*_a: Any, **kwargs: Any) -> Any:
            if not names[kwargs["cluster"]]:
                raise RuntimeError("boom")
            return good_qb

        with (
            patch("pynetappfoundry.cli.commands.cifs.sessions.DataSource") as ds_cls,
            patch("pynetappfoundry.cli.decorators.Config", return_value=cfg),
            patch("pynetappfoundry.cli.commands.cifs.sessions._render_table") as render,
        ):
            ds_cls.return_value.query.side_effect = query
            result = CliRunner().invoke(sessions, ["--all", *args], obj={})
        result.render = render  # type: ignore[attr-defined]
        return result

    def test_one_failed_cluster_goes_from_1_to_0(self, tmp_path: Path) -> None:
        names = {"broken": False, "ok": True}
        assert self._invoke(tmp_path, names).exit_code == 1
        result = self._invoke(tmp_path, names, "--allow-partial")
        assert result.exit_code == 0, result.output
        assert "Accepted with --allow-partial: CIFS sessions incomplete" in result.output
        result.render.assert_called_once()

    def test_every_cluster_failed_stays_1(self, tmp_path: Path) -> None:
        result = self._invoke(tmp_path, {"a": False, "b": False}, "--allow-partial")
        assert result.exit_code == 1, result.output
