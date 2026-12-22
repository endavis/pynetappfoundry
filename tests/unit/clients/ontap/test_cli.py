"""Unit tests for ONTAP CLI client."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from pynetappfoundry.clients.ontap.cli import (
    ONTAPCLI,
    CLICommandError,
    CLITimeoutError,
    _parse_separator_output,
)
from pynetappfoundry.clients.trust import (
    FingerprintPinningAdapter,
    HostIdentityChangedError,
    HostTrustStore,
    TrustOnFirstUsePolicy,
)

if TYPE_CHECKING:
    pass


class TestCLITimeoutError:
    """Tests for CLITimeoutError exception."""

    def test_inherits_from_cli_command_error(self) -> None:
        """CLITimeoutError should inherit from CLICommandError."""
        error = CLITimeoutError("Test timeout", timeout=30.0)
        assert isinstance(error, CLICommandError)

    def test_stores_timeout_value(self) -> None:
        """CLITimeoutError should store the timeout value."""
        error = CLITimeoutError("Test timeout", timeout=45.5)
        assert error.timeout == 45.5
        assert error.message == "Test timeout"

    def test_can_be_caught_as_cli_command_error(self) -> None:
        """CLITimeoutError can be caught as CLICommandError."""
        with pytest.raises(CLICommandError):
            raise CLITimeoutError("Timeout occurred", timeout=60.0)


class TestONTAPCLILogPrefix:
    """Tests for ONTAPCLI log prefix functionality."""

    def test_log_prefix_format(self) -> None:
        """ONTAPCLI should have log_prefix in [name:ssh] format."""
        with patch("paramiko.SSHClient"):
            cli = ONTAPCLI(
                name="cluster1",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )
            assert cli.log_prefix == "[cluster1:ssh]"

    def test_log_prefix_with_special_characters(self) -> None:
        """ONTAPCLI should handle cluster names with special characters."""
        with patch("paramiko.SSHClient"):
            cli = ONTAPCLI(
                name="cluster-prod-01",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )
            assert cli.log_prefix == "[cluster-prod-01:ssh]"

    def test_log_prefix_empty_name(self) -> None:
        """ONTAPCLI should handle empty cluster name."""
        with patch("paramiko.SSHClient"):
            cli = ONTAPCLI(
                name="",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )
            assert cli.log_prefix == "[:ssh]"


class TestONTAPCLIConnect:
    """Tests for ONTAPCLI connect functionality."""

    def test_connect_lock_exists(self) -> None:
        """ONTAPCLI should have a connect lock for thread safety."""
        with patch("paramiko.SSHClient"):
            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )
            assert hasattr(cli, "_connect_lock")
            import threading

            assert isinstance(cli._connect_lock, type(threading.Lock()))

    def test_connect_is_thread_safe(self) -> None:
        """Multiple threads calling connect should only create one connection."""
        import threading
        import time

        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            # First call: no transport, second+ calls: active transport
            mock_transport = MagicMock()
            mock_transport.is_active.return_value = True
            # Start with no transport, then return the mock after connect
            transport_state: dict[str, MagicMock | None] = {"transport": None}

            def get_transport_side_effect() -> MagicMock | None:
                if transport_state["transport"] is None:
                    # Simulate connection delay
                    time.sleep(0.05)
                    transport_state["transport"] = mock_transport
                    return None
                return transport_state["transport"]

            mock_ssh.get_transport.side_effect = get_transport_side_effect

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )

            # Reset to track actual connect calls
            mock_ssh.connect.reset_mock()
            transport_state["transport"] = None

            # Launch multiple threads that all try to connect
            threads = []
            for _ in range(5):
                t = threading.Thread(target=cli.connect)
                threads.append(t)

            for t in threads:
                t.start()
            for t in threads:
                t.join()

            # Only one connect call should have been made due to locking
            assert mock_ssh.connect.call_count == 1


class TestONTAPCLITimeout:
    """Tests for ONTAPCLI timeout functionality."""

    def test_default_timeout(self) -> None:
        """ONTAPCLI should have a default timeout of 10 seconds."""
        with patch("paramiko.SSHClient"):
            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )
            assert cli.timeout == 10.0

    def test_custom_timeout_in_init(self) -> None:
        """ONTAPCLI should accept custom timeout in __init__."""
        with patch("paramiko.SSHClient"):
            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
                timeout=120.0,
            )
            assert cli.timeout == 120.0

    def test_zero_timeout_is_valid(self) -> None:
        """Zero timeout should be accepted (though not practical)."""
        with patch("paramiko.SSHClient"):
            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
                timeout=0,
            )
            assert cli.timeout == 0

    def test_run_command_uses_instance_timeout(self) -> None:
        """run_command should use the instance timeout by default."""
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_transport = MagicMock()
            mock_channel = MagicMock()
            mock_ssh.get_transport.return_value = mock_transport
            mock_transport.open_session.return_value = mock_channel
            mock_transport.is_active.return_value = True
            # First recv_ready returns True with data, second returns True with EOF
            mock_channel.recv_ready.side_effect = [True, True]
            mock_channel.recv_stderr_ready.return_value = False
            mock_channel.recv_exit_status.return_value = 0
            mock_channel.recv.side_effect = [b"output\n", b""]

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
                timeout=90.0,
            )

            cli.run_command("test command")

            mock_channel.settimeout.assert_called_once_with(90.0)

    def test_run_command_timeout_override(self) -> None:
        """run_command should allow timeout override per-call."""
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_transport = MagicMock()
            mock_channel = MagicMock()
            mock_ssh.get_transport.return_value = mock_transport
            mock_transport.open_session.return_value = mock_channel
            mock_transport.is_active.return_value = True
            mock_channel.recv_ready.side_effect = [True, True]
            mock_channel.recv_stderr_ready.return_value = False
            mock_channel.recv_exit_status.return_value = 0
            mock_channel.recv.side_effect = [b"output\n", b""]

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
                timeout=60.0,
            )

            cli.run_command("test command", timeout=30.0)

            mock_channel.settimeout.assert_called_once_with(30.0)

    def test_timeout_raises_cli_timeout_error(self) -> None:
        """run_command should raise CLITimeoutError when elapsed time exceeds timeout."""
        with (
            patch("paramiko.SSHClient") as mock_ssh_class,
            patch("pynetappfoundry.clients.ontap.cli.time.monotonic") as mock_time,
        ):
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_transport = MagicMock()
            mock_channel = MagicMock()
            mock_ssh.get_transport.return_value = mock_transport
            mock_transport.open_session.return_value = mock_channel
            mock_transport.is_active.return_value = True
            # No data ready, command not finished
            mock_channel.recv_ready.return_value = False
            mock_channel.recv_stderr_ready.return_value = False
            mock_channel.recv_exit_status.return_value = 0
            mock_channel.exit_status_ready.return_value = False
            # Simulate time passing: start at 0, then jump past timeout
            mock_time.side_effect = [0.0, 6.0]

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
                timeout=5.0,
            )

            with pytest.raises(CLITimeoutError) as exc_info:
                cli.run_command("slow command")

            assert exc_info.value.timeout == 5.0
            assert "slow command" in str(exc_info.value)
            assert "5.0 seconds" in str(exc_info.value)
            mock_channel.close.assert_called()

    def test_timeout_error_includes_command_name(self) -> None:
        """CLITimeoutError message should include the command name."""
        with (
            patch("paramiko.SSHClient") as mock_ssh_class,
            patch("pynetappfoundry.clients.ontap.cli.time.monotonic") as mock_time,
        ):
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_transport = MagicMock()
            mock_channel = MagicMock()
            mock_ssh.get_transport.return_value = mock_transport
            mock_transport.open_session.return_value = mock_channel
            mock_transport.is_active.return_value = True
            mock_channel.recv_ready.return_value = False
            mock_channel.recv_stderr_ready.return_value = False
            mock_channel.recv_exit_status.return_value = 0
            mock_channel.exit_status_ready.return_value = False
            # Simulate time passing past timeout
            mock_time.side_effect = [0.0, 11.0]

            cli = ONTAPCLI(
                name="test-cluster",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
                timeout=10.0,
            )

            with pytest.raises(CLITimeoutError) as exc_info:
                cli.run_command("virtual-machine instance show")

            assert "virtual-machine instance show" in str(exc_info.value)

    def test_channel_closed_on_timeout(self) -> None:
        """Channel should be closed when timeout occurs."""
        with (
            patch("paramiko.SSHClient") as mock_ssh_class,
            patch("pynetappfoundry.clients.ontap.cli.time.monotonic") as mock_time,
        ):
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_transport = MagicMock()
            mock_channel = MagicMock()
            mock_ssh.get_transport.return_value = mock_transport
            mock_transport.open_session.return_value = mock_channel
            mock_transport.is_active.return_value = True
            mock_channel.recv_ready.return_value = False
            mock_channel.recv_stderr_ready.return_value = False
            mock_channel.recv_exit_status.return_value = 0
            mock_channel.exit_status_ready.return_value = False
            # Simulate time passing past timeout (default is 10s)
            mock_time.side_effect = [0.0, 11.0]

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )

            with pytest.raises(CLITimeoutError):
                cli.run_command("test")

            # Channel should be closed (called in finally block)
            assert mock_channel.close.call_count >= 1


class TestONTAPCLIRunCommand:
    """Tests for ONTAPCLI.run_command method."""

    def test_successful_command_returns_output(self) -> None:
        """run_command should return parsed output lines."""
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_transport = MagicMock()
            mock_channel = MagicMock()
            mock_ssh.get_transport.return_value = mock_transport
            mock_transport.open_session.return_value = mock_channel
            mock_transport.is_active.return_value = True
            # recv_ready returns True for both reads
            mock_channel.recv_ready.side_effect = [True, True]
            mock_channel.recv_stderr_ready.return_value = False
            mock_channel.recv_exit_status.return_value = 0
            # Return output then empty to signal end
            mock_channel.recv.side_effect = [b"Node: node1\nStatus: up\n", b""]

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )

            result = cli.run_command("system node show")

            assert "Node: node1" in result
            assert "Status: up" in result

    def test_error_in_output_raises_cli_command_error(self) -> None:
        """run_command should raise CLICommandError if output contains Error:."""
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_transport = MagicMock()
            mock_channel = MagicMock()
            mock_ssh.get_transport.return_value = mock_transport
            mock_transport.open_session.return_value = mock_channel
            mock_transport.is_active.return_value = True
            mock_channel.recv_ready.side_effect = [True, True]
            mock_channel.recv_stderr_ready.return_value = False
            mock_channel.recv_exit_status.return_value = 0
            mock_channel.recv.side_effect = [b"Error: command not found\n", b""]

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )

            with pytest.raises(CLICommandError) as exc_info:
                cli.run_command("invalid command")

            assert "Error:" in str(exc_info.value)

    def test_no_transport_raises_error(self) -> None:
        """run_command should raise CLICommandError if transport is unavailable."""
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_ssh.get_transport.return_value = None

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )

            with pytest.raises(CLICommandError) as exc_info:
                cli.run_command("test")

            assert "transport not available" in str(exc_info.value)

    def test_skips_login_messages(self) -> None:
        """run_command should skip login-related messages."""
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_transport = MagicMock()
            mock_channel = MagicMock()
            mock_ssh.get_transport.return_value = mock_transport
            mock_transport.open_session.return_value = mock_channel
            mock_transport.is_active.return_value = True
            mock_channel.recv_ready.side_effect = [True, True]
            mock_channel.recv_stderr_ready.return_value = False
            mock_channel.recv_exit_status.return_value = 0
            mock_channel.recv.side_effect = [
                b"Last login time: 2024-01-01\nNode: node1\nStatus: up\n",
                b"",
            ]

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )

            result = cli.run_command("system node show")

            assert "Last login time" not in " ".join(result)
            assert "Node: node1" in result


class TestParseSeparatorOutput:
    """Tests for the _parse_separator_output helper function."""

    def test_empty_input(self) -> None:
        """Empty list returns empty data and descriptions."""
        data, descriptions = _parse_separator_output([])
        assert data == []
        assert descriptions == {}

    def test_headers_only(self) -> None:
        """Single header line with no description/data returns empty."""
        data, descriptions = _parse_separator_output(["node,aggr,status"])
        assert data == []
        assert descriptions == {}

    def test_headers_and_descriptions_only(self) -> None:
        """Headers + descriptions but no data returns empty data with descriptions."""
        lines = [
            "node,aggr,status",
            "Node Name,Aggregate,Status",
        ]
        data, descriptions = _parse_separator_output(lines)
        assert data == []
        assert descriptions == {
            "node": "Node Name",
            "aggr": "Aggregate",
            "status": "Status",
        }

    def test_simple_data(self) -> None:
        """Standard unquoted rows parse correctly."""
        lines = [
            "node,aggr,status",
            "Node Name,Aggregate,Status",
            "node1,aggr0,online",
            "node2,aggr1,offline",
        ]
        data, descriptions = _parse_separator_output(lines)
        assert len(data) == 2
        assert data[0] == {"node": "node1", "aggr": "aggr0", "status": "online"}
        assert data[1] == {"node": "node2", "aggr": "aggr1", "status": "offline"}
        assert descriptions == {
            "node": "Node Name",
            "aggr": "Aggregate",
            "status": "Status",
        }

    def test_quoted_value_with_comma(self) -> None:
        """Quoted value containing a comma is kept intact."""
        lines = [
            "node,raidstatus,state",
            "Node Name,RAID Status,State",
            'node1,"raid0, normal",online',
        ]
        data, _ = _parse_separator_output(lines)
        assert len(data) == 1
        assert data[0]["raidstatus"] == "raid0, normal"
        assert data[0]["node"] == "node1"
        assert data[0]["state"] == "online"

    def test_multiline_quoted_value(self) -> None:
        """Value spanning multiple input lines is reassembled by csv.reader.

        When run_command splits SSH output by lines, a quoted value like
        ``"raid0\\nnormal"`` arrives as two separate strings. csv.reader
        reassembles them into a single field (joining without newline).
        """
        lines = [
            "node,raidstatus,state",
            "Node Name,RAID Status,State",
            'node1,"raid0',
            'normal",online',
        ]
        data, _ = _parse_separator_output(lines)
        assert len(data) == 1
        assert data[0]["raidstatus"] == "raid0normal"
        assert data[0]["state"] == "online"

    def test_trailing_comma_in_headers(self) -> None:
        """Trailing comma produces empty header that is filtered out."""
        lines = [
            "node,aggr,",
            "Node Name,Aggregate,",
            "node1,aggr0,",
        ]
        data, _ = _parse_separator_output(lines)
        assert "" not in data[0]
        assert data[0] == {"node": "node1", "aggr": "aggr0"}

    def test_empty_field_values(self) -> None:
        """Empty fields between commas are preserved as empty strings."""
        lines = [
            "node,aggr,status",
            "Node Name,Aggregate,Status",
            "node1,,online",
        ]
        data, _ = _parse_separator_output(lines)
        assert data[0]["aggr"] == ""

    def test_backward_compat_unquoted(self) -> None:
        """Unquoted values produce identical results to old str.split behavior."""
        lines = [
            "node,aggr,status",
            "Node Name,Aggregate,Status",
            "node1,aggr0,online",
        ]
        data, descriptions = _parse_separator_output(lines)

        # Simulate old str.split behavior
        headers = lines[0].split(",")
        old_desc = dict(zip(headers, lines[1].split(","), strict=False))
        old_data = dict(zip(headers, lines[2].split(","), strict=False))

        assert data[0] == old_data
        assert descriptions == old_desc


class TestSeparatorParserMethod:
    """Tests for ONTAPCLI.run_a_show_command_and_parse_seperator."""

    def test_delegates_to_helper(self) -> None:
        """Method returns correct data and command includes set -showseparator."""
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_transport = MagicMock()
            mock_channel = MagicMock()
            mock_ssh.get_transport.return_value = mock_transport
            mock_transport.open_session.return_value = mock_channel
            mock_transport.is_active.return_value = True
            mock_channel.recv_ready.side_effect = [True, True]
            mock_channel.recv_stderr_ready.return_value = False
            mock_channel.recv_exit_status.return_value = 0
            mock_channel.recv.side_effect = [
                b"node,aggr,status\nNode Name,Aggregate,Status\nnode1,aggr0,online\n",
                b"",
            ]

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )

            data, _ = cli.run_a_show_command_and_parse_seperator("aggr show")

            assert len(data) == 1
            assert data[0]["node"] == "node1"

            # Verify command includes separator config
            executed_cmd = mock_channel.exec_command.call_args[0][0]
            assert 'set -showseparator ","' in executed_cmd
            assert "aggr show" in executed_cmd

    def test_empty_output_returns_empty(self) -> None:
        """Empty output from run_command returns empty data and descriptions."""
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_transport = MagicMock()
            mock_channel = MagicMock()
            mock_ssh.get_transport.return_value = mock_transport
            mock_transport.open_session.return_value = mock_channel
            mock_transport.is_active.return_value = True
            # Command produces no output lines
            mock_channel.recv_ready.side_effect = [True, True]
            mock_channel.recv_stderr_ready.return_value = False
            mock_channel.recv_exit_status.return_value = 0
            mock_channel.recv.side_effect = [b"\n", b""]

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )

            data, desc = cli.run_a_show_command_and_parse_seperator("aggr show")

            assert data == []
            assert desc == {}

    def test_quoted_commas_end_to_end(self) -> None:
        """Quoted values with commas are parsed without corruption end-to-end."""
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = MagicMock()
            mock_ssh_class.return_value = mock_ssh
            mock_transport = MagicMock()
            mock_channel = MagicMock()
            mock_ssh.get_transport.return_value = mock_transport
            mock_transport.open_session.return_value = mock_channel
            mock_transport.is_active.return_value = True
            mock_channel.recv_ready.side_effect = [True, True]
            mock_channel.recv_stderr_ready.return_value = False
            mock_channel.recv_exit_status.return_value = 0
            mock_channel.recv.side_effect = [
                b"node,raidstatus,state\n"
                b"Node Name,RAID Status,State\n"
                b'node1,"raid0, normal",online\n',
                b"",
            ]

            cli = ONTAPCLI(
                name="test",
                host_or_ip="192.168.1.1",
                username="admin",
                password="password",
            )

            data, _ = cli.run_a_show_command_and_parse_seperator("aggr show")

            assert len(data) == 1
            assert data[0]["raidstatus"] == "raid0, normal"
            assert data[0]["state"] == "online"


class TestONTAPCLITrustStore:
    """Tests for host identity pinning in ONTAPCLI."""

    @staticmethod
    def _store(tmp_path: Path) -> HostTrustStore:
        return HostTrustStore(tmp_path / ".trust", lambda host, port: b"der")

    def test_installs_trust_on_first_use_policy_with_store(self, tmp_path: Path) -> None:
        with patch("paramiko.SSHClient") as mock_ssh_class:
            ONTAPCLI("c", "h", "u", "p", trust_store=self._store(tmp_path))
            policy = mock_ssh_class.return_value.set_missing_host_key_policy.call_args.args[0]
            assert isinstance(policy, TrustOnFirstUsePolicy)

    def test_installs_reject_policy_without_store(self) -> None:
        import paramiko

        with patch("paramiko.SSHClient") as mock_ssh_class:
            ONTAPCLI("c", "h", "u", "p")
            policy = mock_ssh_class.return_value.set_missing_host_key_policy.call_args.args[0]
            assert isinstance(policy, paramiko.RejectPolicy)

    def test_connect_loads_recorded_keys(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = mock_ssh_class.return_value
            mock_ssh.get_transport.return_value = None
            store.ssh.path.parent.mkdir()
            store.ssh.path.write_text("")
            ONTAPCLI("c", "h", "u", "p", trust_store=store).connect()
            mock_ssh.load_host_keys.assert_called_once_with(str(store.ssh.path))

    def test_connect_maps_bad_host_key_and_closes_client(self, tmp_path: Path) -> None:
        import paramiko

        store = self._store(tmp_path)
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = mock_ssh_class.return_value
            mock_ssh.get_transport.return_value = None
            key = MagicMock(spec=paramiko.PKey)
            mock_ssh.connect.side_effect = paramiko.BadHostKeyException("h", key, key)
            cli = ONTAPCLI("c", "h", "u", "p", trust_store=store)
            with pytest.raises(HostIdentityChangedError) as exc_info:
                cli.connect()
            assert str(store.ssh.path) in str(exc_info.value)
            mock_ssh.close.assert_called_once()

    def test_connect_closes_client_on_policy_refusal(self, tmp_path: Path) -> None:
        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = mock_ssh_class.return_value
            mock_ssh.get_transport.return_value = None
            mock_ssh.connect.side_effect = HostIdentityChangedError("h", tmp_path, "reset")
            cli = ONTAPCLI("c", "h", "u", "p", trust_store=self._store(tmp_path))
            with pytest.raises(HostIdentityChangedError):
                cli.connect()
            mock_ssh.close.assert_called_once()

    def test_connect_without_store_propagates_bad_host_key(self) -> None:
        import paramiko

        with patch("paramiko.SSHClient") as mock_ssh_class:
            mock_ssh = mock_ssh_class.return_value
            mock_ssh.get_transport.return_value = None
            key = MagicMock(spec=paramiko.PKey)
            mock_ssh.connect.side_effect = paramiko.BadHostKeyException("h", key, key)
            with pytest.raises(paramiko.BadHostKeyException):
                ONTAPCLI("c", "h", "u", "p").connect()

    def test_python_api_mounts_pinning_adapter_and_keeps_retries(self, tmp_path: Path) -> None:
        retries = Retry(total=3)
        conn = MagicMock()
        conn.origin = "https://h"
        conn.session.adapters = {"https://h": HTTPAdapter(max_retries=retries)}
        host_connection = MagicMock()
        host_connection.return_value.__enter__.return_value = conn
        with (
            patch("paramiko.SSHClient"),
            patch("pynetappfoundry.clients.ontap.cli.HostConnection", host_connection),
            patch("pynetappfoundry.clients.ontap.cli.CLI") as cli_cls,
        ):
            cli_cls.return_value.execute.return_value.http_response.json.return_value = {}
            ONTAPCLI("c", "h", "u", "p", trust_store=self._store(tmp_path)).run_command_python_api(
                "volume show"
            )
        origin, adapter = conn.session.mount.call_args.args
        assert origin == "https://h"
        assert isinstance(adapter, FingerprintPinningAdapter)
        assert adapter.max_retries is retries

    def test_verified_python_api_without_store_mounts_nothing(self) -> None:
        conn = MagicMock()
        host_connection = MagicMock()
        host_connection.return_value.__enter__.return_value = conn
        with (
            patch("paramiko.SSHClient"),
            patch("pynetappfoundry.clients.ontap.cli.HostConnection", host_connection),
            patch("pynetappfoundry.clients.ontap.cli.CLI") as cli_cls,
        ):
            cli_cls.return_value.execute.return_value.http_response.json.return_value = {}
            ONTAPCLI("c", "h", "u", "p", tls_verify=True).run_command_python_api("volume show")
        conn.session.mount.assert_not_called()


def _make_cli() -> ONTAPCLI:
    with patch("paramiko.SSHClient"):
        return ONTAPCLI("c", "h", "u", "p")


class TestParseGenericOutput:
    """Tests for ONTAPCLI.parse_generic_output."""

    def test_primary_key_equals_first_key(self) -> None:
        output = [
            "Node: n1",
            "Model: A1",
            "Uptime: 5",
            "Node: n2",
            "Model: B2",
        ]
        result = _make_cli().parse_generic_output(output, primary_key="Node")
        assert result == {
            "n1": {"Model": "A1", "Uptime": "5"},
            "n2": {"Model": "B2"},
        }

    def test_primary_key_inferred_from_first_line(self) -> None:
        output = ["Name: a", "Size: 1", "Name: b", "Size: 2"]
        result = _make_cli().parse_generic_output(output)
        assert result == {"a": {"Size": "1"}, "b": {"Size": "2"}}

    def test_repeated_primary_key_does_not_overwrite_existing_object(self) -> None:
        output = ["Name: a", "Size: 1", "Name: a", "Other: 2"]
        result = _make_cli().parse_generic_output(output, primary_key="Name")
        assert result == {"a": {"Size": "1", "Other": "2"}}

    def test_primary_key_differs_from_first_key_hands_off_temp_data(self) -> None:
        output = [
            "Vserver: svm1",
            "Volume Name: v1",
            "Size: 10",
            "Vserver: svm2",
            "Volume Name: v2",
            "Size: 20",
        ]
        result = _make_cli().parse_generic_output(output, primary_key="Volume Name")
        assert result == {
            "v1": {"Vserver": "svm1", "Volume Name": "v1", "Size": "10"},
            "v2": {"Vserver": "svm2", "Volume Name": "v2", "Size": "20"},
        }

    def test_differing_key_after_first_key_without_primary_yet(self) -> None:
        output = ["Vserver: svm1", "Volume Name: v1"]
        result = _make_cli().parse_generic_output(output, primary_key="Volume Name")
        assert result == {"v1": {"Vserver": "svm1", "Volume Name": "v1"}}

    def test_data_before_primary_key_is_dropped_when_no_primary_follows(self) -> None:
        result = _make_cli().parse_generic_output(
            ["Vserver: svm1", "Size: 1"], primary_key="Volume Name"
        )
        assert result == {}

    def test_blank_lines_ignored(self) -> None:
        output = ["", "   ", "Name: a", "", "Size: 1", "\t"]
        assert _make_cli().parse_generic_output(output) == {"a": {"Size": "1"}}

    def test_lines_without_colon_ignored(self) -> None:
        output = ["Name: a", "no separator here", "Size: 1", "-----"]
        assert _make_cli().parse_generic_output(output) == {"a": {"Size": "1"}}

    def test_skip_listed_lines_ignored(self) -> None:
        cli = _make_cli()
        output = [
            "Last login time: 1/1/2024",
            "Unsuccessful login attempts since last login: 3",
            "Your privilege has changed since last login.: x",
            "This is your first recorded login.: y",
            "Name: a",
            "Size: 1",
        ]
        assert cli.parse_generic_output(output) == {"a": {"Size": "1"}}

    def test_each_skip_phrase_is_skipped_alone(self) -> None:
        cli = _make_cli()
        for phrase in cli.lines_to_skip:
            result = cli.parse_generic_output([f"{phrase}: v", "Name: a"])
            assert result == {"a": {}}, phrase

    def test_values_containing_colon_are_preserved(self) -> None:
        output = ["Name: a", "Time: 10:20:30", "Url: http://x:80/p"]
        assert _make_cli().parse_generic_output(output) == {
            "a": {"Time": "10:20:30", "Url": "http://x:80/p"}
        }

    def test_keys_and_values_are_stripped(self) -> None:
        output = ["  Name  :   a  ", "  Size :  1 "]
        assert _make_cli().parse_generic_output(output) == {"a": {"Size": "1"}}

    def test_empty_output(self) -> None:
        assert _make_cli().parse_generic_output([]) == {}

    def test_logs_primary_and_first_key(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level("INFO"):
            _make_cli().parse_generic_output(["Name: a"])
        assert any("setting primary_key to Name" in m for m in caplog.messages)
        assert any("setting first_key to Name" in m for m in caplog.messages)


class TestRunCommandAndParse:
    """Tests for ONTAPCLI.run_command_and_parse."""

    def test_known_command_uses_cmd_keys(self) -> None:
        cli = _make_cli()
        output = ["Vserver: svm1", "Volume Name: v1", "Size: 10"]
        with patch.object(cli, "run_command", return_value=output) as run:
            result = cli.run_command_and_parse("volume show")
        run.assert_called_once_with("volume show", "")
        assert result == {"v1": {"Vserver": "svm1", "Volume Name": "v1", "Size": "10"}}

    def test_vol_show_alias_uses_cmd_keys(self) -> None:
        cli = _make_cli()
        output = ["Vserver: svm1", "Volume Name: v1"]
        with patch.object(cli, "run_command", return_value=output):
            result = cli.run_command_and_parse("vol show")
        assert result == {"v1": {"Vserver": "svm1", "Volume Name": "v1"}}

    def test_unknown_command_infers_primary_key(self) -> None:
        cli = _make_cli()
        output = ["Node: n1", "Model: A1"]
        with patch.object(cli, "run_command", return_value=output):
            result = cli.run_command_and_parse("system node show")
        assert result == {"n1": {"Model": "A1"}}

    def test_forwards_arguments(self) -> None:
        cli = _make_cli()
        with patch.object(cli, "run_command", return_value=[]) as run:
            result = cli.run_command_and_parse("x", "-a")
        run.assert_called_once_with("x", "-a")
        assert result == {}


class _FakeChannel:
    """Minimal paramiko channel: stdout/stderr chunks, an exit status, optional hang."""

    def __init__(
        self,
        out: list[bytes],
        err: list[bytes] | None = None,
        status: int | None = 0,
        hangs: bool = False,
    ) -> None:
        self.out = list(out)
        self.err = list(err or [])
        self.status = status
        self.hangs = hangs
        self.sent: list[bytes] = []
        self.closed = False

    def settimeout(self, _t: float) -> None:
        pass

    def exec_command(self, _c: str) -> None:
        pass

    def recv_ready(self) -> bool:
        return bool(self.out)

    def recv(self, _n: int) -> bytes:
        return self.out.pop(0) if self.out else b""

    def recv_stderr_ready(self) -> bool:
        return bool(self.err)

    def recv_stderr(self, _n: int) -> bytes:
        return self.err.pop(0)

    def exit_status_ready(self) -> bool:
        return not self.hangs

    def recv_exit_status(self) -> int:
        return -1 if self.status is None else self.status

    def send(self, data: bytes) -> None:
        self.sent.append(data)

    def close(self) -> None:
        self.closed = True


def _run_with(channel: _FakeChannel, **kw: Any) -> list[str]:
    with patch("paramiko.SSHClient") as ssh_cls:
        transport = ssh_cls.return_value.get_transport.return_value
        transport.open_session.return_value = channel
        transport.is_active.return_value = True
        cli = ONTAPCLI("c", "h", "u", "p")
        return cli.run_command("cmd", **kw)


class TestRunCommandOutcome:
    """Exit status, stderr, Error: lines and confirmation prompts decide the outcome."""

    def test_zero_status_succeeds(self) -> None:
        assert _run_with(_FakeChannel([b"a\nb\n"])) == ["a", "b"]

    def test_nonzero_status_without_error_text_fails_with_stderr(self) -> None:
        ch = _FakeChannel([b"partial\n"], err=[b"boom happened\n"], status=3)
        with pytest.raises(CLICommandError, match=r"exit status 3.*boom happened"):
            _run_with(ch)

    def test_missing_exit_status_is_not_success(self) -> None:
        with pytest.raises(CLICommandError, match="did not report an exit status"):
            _run_with(_FakeChannel([b"ok\n"], status=None))

    def test_error_line_at_start_fails_even_with_zero_status(self) -> None:
        with pytest.raises(CLICommandError, match="Error: bad"):
            _run_with(_FakeChannel([b"Error: bad\n"]))

    def test_error_text_inside_data_is_not_a_failure(self) -> None:
        out = _run_with(_FakeChannel([b"Comment: Error: seen earlier\n"]))
        assert out == ["Comment: Error: seen earlier"]

    @pytest.mark.parametrize(
        "raw",
        [
            b"\x07Error: bell first\n",
            b"   Error: indented\n",
            b"\r\x07 \tError: mixed\n",
            b"ok\n\x07\x07Error: later line\n",
        ],
    )
    def test_error_line_after_control_chars_or_whitespace_fails(self, raw: bytes) -> None:
        with pytest.raises(CLICommandError, match=r"^Error: "):
            _run_with(_FakeChannel([raw]))

    @pytest.mark.parametrize("raw", [b"\x07Error: on stderr\n", b"  Error: on stderr\n"])
    def test_stderr_error_line_after_noise_fails(self, raw: bytes) -> None:
        with pytest.raises(CLICommandError, match=r"^Error: on stderr"):
            _run_with(_FakeChannel([b"x\n"], err=[raw]))

    def test_error_line_containing_a_skipped_text_is_still_an_error(self) -> None:
        raw = b"Error: Last login time: failed to read\n"
        with pytest.raises(CLICommandError, match="Last login time"):
            _run_with(_FakeChannel([raw]))

    def test_skipped_and_bell_lines_still_dropped(self) -> None:
        raw = b"Last login time: yesterday\n\x07\nData: 1\n"
        assert _run_with(_FakeChannel([raw])) == ["Data: 1"]

    def test_stderr_returned_to_caller_with_output_list_unchanged(self) -> None:
        ch = _FakeChannel([b"x\n"], err=[b"\x07warning text\n"])
        with patch("paramiko.SSHClient") as ssh_cls:
            transport = ssh_cls.return_value.get_transport.return_value
            transport.open_session.return_value = ch
            cli = ONTAPCLI("c", "h", "u", "p")
            result = cli.run_command_with_stderr("cmd")
        assert result.output == ["x"]
        assert result.stderr == ["warning text"]

    def test_error_line_on_stderr_fails_with_zero_status(self) -> None:
        with pytest.raises(CLICommandError, match="Error: on stderr"):
            _run_with(_FakeChannel([b"x\n"], err=[b"Error: on stderr\n"]))

    def test_other_stderr_with_zero_status_is_logged_not_fatal(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("WARNING"):
            assert _run_with(_FakeChannel([b"x\n"], err=[b"warning text\n"])) == ["x"]
        assert any("stderr: warning text" in m for m in caplog.messages)

    def test_waiting_for_confirmation_fails_and_is_never_answered(self) -> None:
        ch = _FakeChannel(
            [b"Warning: this deletes it.\nDo you want to continue? {y|n}: "], hangs=True
        )
        with pytest.raises(CLICommandError, match="waiting for confirmation"):
            _run_with(ch)
        assert ch.sent == []
        assert ch.closed

    def test_respondto_and_response_are_removed(self) -> None:
        with pytest.raises(TypeError):
            _make_cli().run_command("x", respondto="y")  # type: ignore[call-arg]
        with pytest.raises(TypeError):
            _make_cli().run_command_and_parse("x", "", "p", "y\n")  # type: ignore[call-arg]


class TestParseGenericOutputBranchLogging:
    """Branch-specific INFO logs and the non-first-key hand-off."""

    def test_extra_field_before_primary_key_is_kept(self) -> None:
        output = ["Vserver: svm1", "Extra: e", "Volume Name: v1"]
        result = _make_cli().parse_generic_output(output, primary_key="Volume Name")
        assert result == {"v1": {"Vserver": "svm1", "Extra": "e", "Volume Name": "v1"}}

    def test_primary_equals_first_logs_object(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level("INFO"):
            _make_cli().parse_generic_output(["Name: a1"])
        assert any("primary == first, setting current object to a1" in m for m in caplog.messages)

    def test_differing_keys_log_each_branch(self, caplog: pytest.LogCaptureFixture) -> None:
        output = ["Vserver: svm1", "Volume Name: v1"]
        with caplog.at_level("INFO"):
            _make_cli().parse_generic_output(output, primary_key="Volume Name")
        assert any(
            "primary_key != first_key, found first key, "
            "setting current_object to None, updating temp_data" in m
            for m in caplog.messages
        )
        assert any(
            "primary_key != first_key, found primary key, setting current object to v1" in m
            for m in caplog.messages
        )
        assert any("have temp_data" in m for m in caplog.messages)
