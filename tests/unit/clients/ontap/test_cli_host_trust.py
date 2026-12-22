"""ONTAPCLI never sends credentials over an unverified connection or offers local keys."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from pynetappfoundry.clients.ontap.cli import ONTAPCLI
from pynetappfoundry.clients.trust import FingerprintPinningAdapter, HostTrustStore


def _store(tmp_path: Path) -> HostTrustStore:
    return HostTrustStore(tmp_path / ".trust", lambda host, port: b"der")


class TestPythonApiTrust:
    def test_unpinned_unverified_call_is_refused_before_any_connection(self) -> None:
        host_connection = MagicMock()
        with (
            patch("paramiko.SSHClient"),
            patch("pynetappfoundry.clients.ontap.cli.HostConnection", host_connection),
            patch("pynetappfoundry.clients.ontap.cli.CLI"),
            pytest.raises(ValueError, match="trust_store"),
        ):
            ONTAPCLI("c", "h", "u", "p").run_command_python_api("x")
        host_connection.assert_not_called()

    def test_store_pins_the_session(self, tmp_path: Path) -> None:
        host_connection = MagicMock()
        with (
            patch("paramiko.SSHClient"),
            patch("pynetappfoundry.clients.ontap.cli.HostConnection", host_connection),
            patch("pynetappfoundry.clients.ontap.cli.CLI") as cli_cls,
        ):
            cli_cls.return_value.execute.return_value.http_response.json.return_value = {}
            ONTAPCLI("c", "h", "u", "p", trust_store=_store(tmp_path)).run_command_python_api("x")
        conn = host_connection.return_value.__enter__.return_value
        assert isinstance(conn.session.mount.call_args.args[1], FingerprintPinningAdapter)

    @pytest.mark.parametrize("verify", [True, "/etc/ca.pem"])
    def test_verified_connection_needs_no_store(self, verify: bool | str) -> None:
        host_connection = MagicMock()
        with (
            patch("paramiko.SSHClient"),
            patch("pynetappfoundry.clients.ontap.cli.HostConnection", host_connection),
            patch("pynetappfoundry.clients.ontap.cli.CLI") as cli_cls,
        ):
            cli_cls.return_value.execute.return_value.http_response.json.return_value = {}
            ONTAPCLI("c", "h", "u", "p", tls_verify=verify).run_command_python_api("x")
        assert host_connection.call_args.kwargs["verify"] == verify


class TestSshKeyLookup:
    @pytest.mark.parametrize("with_store", [False, True])
    def test_password_login_does_not_offer_agent_or_local_keys(
        self, tmp_path: Path, with_store: bool
    ) -> None:
        with patch("paramiko.SSHClient") as ssh_cls:
            ssh = ssh_cls.return_value
            ssh.get_transport.return_value = None
            store = _store(tmp_path) if with_store else None
            ONTAPCLI("c", "h", "u", "p", trust_store=store).connect()
        kwargs = ssh.connect.call_args.kwargs
        assert kwargs["allow_agent"] is False
        assert kwargs["look_for_keys"] is False

    def test_explicit_pkey_login_does_not_offer_agent_or_local_keys(self) -> None:
        with patch("paramiko.SSHClient") as ssh_cls:
            ssh = ssh_cls.return_value
            ssh.get_transport.return_value = None
            cli = ONTAPCLI("c", "h", "u", "p")
            cli.pkey = MagicMock()
            cli.connect()
        kwargs = ssh.connect.call_args.kwargs
        assert kwargs["pkey"] is cli.pkey
        assert kwargs["allow_agent"] is False
        assert kwargs["look_for_keys"] is False

    def test_agent_and_key_lookup_can_be_enabled_explicitly(self) -> None:
        with patch("paramiko.SSHClient") as ssh_cls:
            ssh = ssh_cls.return_value
            ssh.get_transport.return_value = None
            ONTAPCLI("c", "h", "u", "p", allow_agent=True, look_for_keys=True).connect()
        kwargs = ssh.connect.call_args.kwargs
        assert kwargs["allow_agent"] is True
        assert kwargs["look_for_keys"] is True
