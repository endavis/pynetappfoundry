"""Tests for events get command."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock, patch

import pytest

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.cli.commands.events.get import (
    _get_cluster_events,
    clean_message,
)
from pynetappfoundry.models.ontap.support.ems.events import OntapEmsEventResponse
from pynetappfoundry.query import QuerySet
from tests.unit.cli._assertions import assert_cli_exit

MODULE = "pynetappfoundry.cli.commands.events.get"


class TestCleanMessage:
    """Tests for clean_message function."""

    def test_removes_event_name_prefix(self) -> None:
        """Test that event name prefix is removed."""
        result = clean_message("vsa.mlx.nic.detach: NIC detached", "vsa.mlx.nic.detach")
        assert result == "NIC detached"

    def test_replaces_commas_with_semicolons(self) -> None:
        """Test that commas are replaced with semicolons."""
        result = clean_message("Error: field1, field2, field3", "Error")
        assert ";" in result
        assert "," not in result

    def test_removes_newlines(self) -> None:
        """Test that newlines are replaced with spaces."""
        result = clean_message("Line1\nLine2\nLine3", "Event")
        assert "\n" not in result
        assert "Line1 Line2 Line3" in result

    def test_strips_whitespace(self) -> None:
        """Test that leading/trailing whitespace is stripped."""
        result = clean_message("  message with spaces  ", "Event")
        assert result == "message with spaces"

    def test_empty_message(self) -> None:
        """Test handling of empty message."""
        result = clean_message("", "Event")
        assert result == ""

    def test_message_without_prefix(self) -> None:
        """Test message that doesn't contain the event name prefix."""
        result = clean_message("Some other message", "vsa.event")
        assert result == "Some other message"


class TestGetClusterEvents:
    """Tests for _get_cluster_events function."""

    @pytest.fixture
    def mock_config(self) -> MagicMock:
        """Create a mock Config object."""
        config = MagicMock()
        config.get_user.return_value = ("admin", "password123")
        return config

    @pytest.fixture
    def sample_cluster_details(self) -> dict[str, Any]:
        """Sample cluster details."""
        return {
            "ip": "10.0.0.1",
            "div": "Engineering",
            "bu": "Platform",
        }

    @pytest.fixture
    def ems_event(self) -> OntapEmsEventResponse:
        """Create an EMS event as the API returns it."""
        return OntapEmsEventResponse.model_validate(
            {
                "node": {"name": "node-01"},
                "time": "2024-01-15T10:00:00Z",
                "message": {"name": "vsa.mlx.nic.detach", "severity": "error"},
                "log_message": "vsa.mlx.nic.detach: NIC 0 has been detached",
            }
        )

    def _run(
        self,
        config: MagicMock,
        details: dict[str, Any],
        events: list[OntapEmsEventResponse],
        **kwargs: Any,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Run _get_cluster_events with the live fetch stubbed out.

        Returns:
            The events it returned, and the query params it sent to the API.
        """
        sent: dict[str, Any] = {}

        def fake_all(qs: QuerySet) -> list[OntapEmsEventResponse]:
            sent.update(qs._build_merged_filter_dict())
            return events

        args: dict[str, Any] = {"severity": None, "event_names": (), "sort": "time", "limit": 50}
        args.update(kwargs)
        with (
            patch(f"{MODULE}.ONTAPAPIClient"),
            patch.object(QuerySet, "_all_via_data_source", autospec=True, side_effect=fake_all),
        ):
            result = _get_cluster_events("cluster1", details, config, **args)
        assert result is not None
        return result, sent

    def test_returns_events_list_for_file_output(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
        ems_event: OntapEmsEventResponse,
    ) -> None:
        """Test that file output returns events list."""
        result, _ = self._run(mock_config, sample_cluster_details, [ems_event])

        assert len(result) == 1
        assert result[0]["cluster"] == "cluster1"
        assert result[0]["node"] == "node-01"
        assert result[0]["severity"] == "error"
        assert result[0]["name"] == "vsa.mlx.nic.detach"

    def test_time_formatted_as_before_migration(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
        ems_event: OntapEmsEventResponse,
    ) -> None:
        """Test that time keeps the format the netapp_ontap SDK's datetime produced."""
        result, _ = self._run(mock_config, sample_cluster_details, [ems_event])

        assert result[0]["time"] == "2024-01-15 10:00:00+00:00"

    def test_message_is_cleaned_for_file_output(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
        ems_event: OntapEmsEventResponse,
    ) -> None:
        """Test that message is cleaned when outputting to file."""
        result, _ = self._run(mock_config, sample_cluster_details, [ems_event])

        assert "vsa.mlx.nic.detach:" not in result[0]["message"]
        assert "NIC 0 has been detached" in result[0]["message"]

    def test_severity_filter_passed_to_api(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
    ) -> None:
        """Test that severity filter is passed as message.severity to API."""
        _, sent = self._run(mock_config, sample_cluster_details, [], severity="error")

        assert sent["message.severity"] == "error"

    def test_default_severity_wildcard_passed_to_api(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
    ) -> None:
        """Test that message.severity defaults to '*' to include debug events."""
        _, sent = self._run(mock_config, sample_cluster_details, [])

        assert sent["message.severity"] == "*"

    def test_event_names_filter_passed_to_api(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
    ) -> None:
        """Test that event names filter is passed to API."""
        _, sent = self._run(
            mock_config,
            sample_cluster_details,
            [],
            event_names=("vsa.mlx.nic.detach", "vsa.mlx.nic.attach"),
        )

        assert sent["message.name"] == "vsa.mlx.nic.detach|vsa.mlx.nic.attach"

    def test_no_event_names_filter_by_default(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
    ) -> None:
        """Test that message.name is not sent when no event names are given."""
        _, sent = self._run(mock_config, sample_cluster_details, [])

        assert "message.name" not in sent

    def test_sort_ascending_passed_to_api(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
    ) -> None:
        """Test that ascending sort is passed to API."""
        _, sent = self._run(mock_config, sample_cluster_details, [], sort="time")

        assert sent["order_by"] == "time asc"

    def test_sort_descending_passed_to_api(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
    ) -> None:
        """Test that descending sort is passed to API."""
        _, sent = self._run(mock_config, sample_cluster_details, [], sort="-time")

        assert sent["order_by"] == "time desc"

    def test_handles_connection_error(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
    ) -> None:
        """Test that connection errors are handled gracefully."""
        with (
            patch(f"{MODULE}.ONTAPAPIClient", side_effect=Exception("Connection failed")),
            patch(f"{MODULE}.print_error") as mock_print,
        ):
            result = _get_cluster_events(
                "cluster1",
                sample_cluster_details,
                mock_config,
                severity=None,
                event_names=(),
                sort="time",
                limit=50,
            )

        # Should print error but not raise; None marks the cluster as unreadable
        mock_print.assert_called()
        assert result is None

    def test_limit_passed_to_api(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
    ) -> None:
        """Test that limit is passed to API."""
        _, sent = self._run(mock_config, sample_cluster_details, [], limit=100)

        assert sent["max_records"] == "100"

    def test_requests_all_fields(self) -> None:
        """Test that the EMS event query asks the API for every field."""
        mapping = model_registry.get_mapping("OntapEmsEventResponse")

        assert mapping is not None
        assert mapping.api_endpoint.endswith("?fields=*")

    def test_node_included_in_csv_output(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
        ems_event: OntapEmsEventResponse,
    ) -> None:
        """Test that node is included in CSV output."""
        result, _ = self._run(mock_config, sample_cluster_details, [ems_event])

        assert result[0]["node"] == "node-01"

    def test_message_uses_log_message(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
        ems_event: OntapEmsEventResponse,
    ) -> None:
        """Test that message comes from log_message field."""
        result, _ = self._run(mock_config, sample_cluster_details, [ems_event])

        # Message should come from log_message (prefix stripped)
        assert "NIC 0 has been detached" in result[0]["message"]

    def test_severity_from_message_object(
        self,
        mock_config: MagicMock,
        sample_cluster_details: dict[str, Any],
        ems_event: OntapEmsEventResponse,
    ) -> None:
        """Test that severity comes from message.severity, not top-level."""
        result, _ = self._run(mock_config, sample_cluster_details, [ems_event])

        assert result[0]["severity"] == "error"


class TestOutputOption:
    """`--output` is the only spelling; the short `-o` was dropped (#943)."""

    def test_short_o_rejected(self, tmp_path: Path) -> None:
        """`-o` is not an option of `events get`."""
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.events.get import get

        result = CliRunner().invoke(get, ["-o", str(tmp_path / "e.csv")])
        assert result.exit_code != 0
        assert "No such option" in result.output

    def test_long_output_accepted(self, tmp_path: Path) -> None:
        """`--output` is declared and `-o` is not."""
        from pynetappfoundry.cli.commands.events.get import get

        opt = next(p for p in get.params if p.name == "output_path")
        assert opt.opts == ["--output"]
        assert opt.secondary_opts == []


class TestHelpText:
    """The command help examples must use real options."""

    def test_example_uses_output_not_short_o(self) -> None:
        """-o is the global --output-dir, so the CSV example must use --output."""
        from pynetappfoundry.cli.commands.events.get import get

        doc = get.help or ""
        assert "-o events.csv" not in doc
        assert "--output events.csv" in doc


class TestGetExitCode:
    """`events get` exits non-zero when a cluster cannot be read (#1214)."""

    @staticmethod
    def _invoke(per_cluster: dict[str, Any], tmp_path: Path) -> Any:
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.events.get import get

        config = MagicMock()
        config.get_clusters.return_value = {name: {"ip": "10.0.0.1"} for name in per_cluster}
        out = tmp_path / "e.csv"
        with (
            patch("pynetappfoundry.cli.decorators.Config", return_value=config),
            patch("pynetappfoundry.cli.decorators.setup_logger"),
            patch(
                f"{MODULE}._get_cluster_events",
                side_effect=lambda name, *a, **k: per_cluster[name],
            ),
        ):
            result = CliRunner().invoke(get, ["--all", "--output", str(out)], obj={})
        return result, out

    def test_unreadable_cluster_exits_nonzero(self, tmp_path: Path) -> None:
        """An unreadable cluster fails the command and names the cluster."""
        result, out = self._invoke({"bad": None}, tmp_path)
        assert result.exit_code == 1
        assert "bad" in result.output
        assert not out.exists()

    def test_partial_failure_still_writes_csv_and_exits_nonzero(self, tmp_path: Path) -> None:
        """Events from readable clusters are written, yet the exit is non-zero."""
        event = {
            "cluster": "good",
            "node": "n1",
            "time": "t",
            "name": "x",
            "severity": "error",
            "message": "m",
        }
        result, out = self._invoke({"good": [event], "bad": None}, tmp_path)
        assert result.exit_code == 1
        assert out.exists()

    def test_no_events_is_success(self, tmp_path: Path) -> None:
        """A readable cluster with no events still exits 0."""
        result, _ = self._invoke({"good": []}, tmp_path)
        assert result.exit_code == 0


class TestFormats:
    """CSV on stdout by default; `--format json` and `--output` pick others."""

    EVENT: ClassVar[dict[str, str]] = {
        "cluster": "c1",
        "node": "n1",
        "time": "t",
        "name": "x",
        "severity": "error",
        "message": "m",
    }

    def _invoke(self, args: list[str]) -> Any:
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.events.get import get

        config = MagicMock()
        config.get_clusters.return_value = {"c1": {"ip": "10.0.0.1"}}
        with (
            patch("pynetappfoundry.cli.decorators.Config", return_value=config),
            patch("pynetappfoundry.cli.decorators.setup_logger"),
            patch(f"{MODULE}._get_cluster_events", return_value=[self.EVENT]),
        ):
            return CliRunner().invoke(get, ["--all", *args], obj={})

    def test_default_is_csv_on_stdout(self) -> None:
        """With no options the CSV goes to stdout and messages to stderr."""
        result = self._invoke([])
        assert result.exit_code == 0, result.output
        lines = result.stdout.splitlines()
        assert lines[0] == "cluster,node,time,name,severity,message"
        assert lines[1] == "c1,n1,t,x,error,m"
        assert "Getting events" in result.stderr

    def test_json_to_file_by_extension(self, tmp_path: Path) -> None:
        """`--output e.json` writes the event dicts as JSON."""
        import json

        target = tmp_path / "e.json"
        result = self._invoke(["--output", str(target)])
        assert result.exit_code == 0, result.output
        assert json.loads(target.read_text(encoding="utf-8")) == [self.EVENT]
        assert result.stdout.strip() == ""

    def test_table_is_not_offered(self) -> None:
        """`events get` has no table format."""
        result = self._invoke(["--format", "table"])
        assert_cli_exit(result, 2, "'table' is not one of")


class TestGetAllowPartial:
    """``--allow-partial`` on ``events get`` (#1461)."""

    EVENT: ClassVar[dict[str, str]] = {
        "cluster": "good",
        "node": "n1",
        "time": "t",
        "name": "x",
        "severity": "error",
        "message": "m",
    }

    @staticmethod
    def _invoke(per_cluster: dict[str, Any], args: list[str], write_error: bool = False) -> Any:
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.events.get import get

        config = MagicMock()
        config.get_clusters.return_value = {name: {"ip": "10.0.0.1"} for name in per_cluster}
        write_error_effect = OSError("disk full") if write_error else None
        with (
            patch("pynetappfoundry.cli.decorators.Config", return_value=config),
            patch("pynetappfoundry.cli.decorators.setup_logger"),
            patch(
                f"{MODULE}._get_cluster_events",
                side_effect=lambda name, *a, **k: per_cluster[name],
            ),
            patch(f"{MODULE}.write_csv", side_effect=write_error_effect) as write_csv,
        ):
            if not write_error:
                from pynetappfoundry.cli.output import write_csv as real_write_csv

                write_csv.side_effect = real_write_csv
            return CliRunner().invoke(get, args, obj={})

    @pytest.mark.parametrize("fmt", ["csv", "json"])
    def test_partial_failure_is_accepted_with_same_stdout(self, fmt: str) -> None:
        import json

        data = {"good": [self.EVENT], "bad": None}
        args = ["--all", "--format", fmt]
        without = self._invoke(data, args)
        with_flag = self._invoke(data, [*args, "--allow-partial"])
        assert without.exit_code == 1
        assert with_flag.exit_code == 0, with_flag.output
        assert without.stdout == with_flag.stdout
        if fmt == "json":
            assert json.loads(with_flag.stdout) == [self.EVENT]
        assert "Accepted with --allow-partial" in with_flag.stderr
        assert "bad" in with_flag.stderr

    def test_all_failed_still_exits_one(self) -> None:
        result = self._invoke({"a": None, "b": None}, ["--all", "--allow-partial"])
        assert_cli_exit(result, 1)
        assert "Accepted" not in result.output

    def test_failed_output_write_exits_one(self) -> None:
        result = self._invoke(
            {"good": [self.EVENT], "bad": None}, ["--all", "--allow-partial"], write_error=True
        )
        assert result.exit_code == 1, result.output
        assert "Accepted" not in result.output
