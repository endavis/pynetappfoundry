"""A module to run commands through the ONTAP CLI."""

from __future__ import annotations

import csv
import json
import logging
import re
import threading
import time
import warnings
from typing import Any, NamedTuple

lazy import paramiko
lazy from netapp_ontap import HostConnection
lazy from netapp_ontap.resources import CLI

lazy from pynetappfoundry.clients.trust import (
    FingerprintPinningAdapter,
    HostIdentityChangedError,
    HostTrustStore,
    TrustOnFirstUsePolicy,
)

CMD_KEYS: dict[str, str] = {
    "volume show": "Volume Name",
    "vol show": "Volume Name",
}

_HOST_CONNECTION_LOCK = threading.Lock()


def _open_host_connection(
    host: str, username: str, password: str, verify: bool | str = False
) -> HostConnection:
    """Build a ``HostConnection`` without leaving netapp_ontap's warning filter behind.

    ``netapp_ontap.host_connection.HostConnection.__init__`` calls
    ``urllib3.disable_warnings(InsecureRequestWarning)`` only when ``verify`` is false, which
    then silences the warning for the whole process (#983). Containment stays for every
    ``verify`` value. Construction runs inside
    ``warnings.catch_warnings()``, so the filter is dropped when the block exits. Only the
    construction is covered: ``__enter__`` and the requests run outside it.

    ``catch_warnings`` saves and restores the process-global ``warnings.filters`` on GIL builds,
    so a lock serializes our own constructions. A filter change made by another thread during
    the construction window is reverted. Construction does no I/O.

    Args:
        host: Cluster address.
        username: ONTAP user.
        password: ONTAP password.
        verify: ``False`` (default, the pinning adapter secures the connection), ``True``
            or a CA bundle path to validate the certificate chain and hostname.

    Returns:
        An unopened ``HostConnection`` with the given ``verify``.
    """
    with _HOST_CONNECTION_LOCK, warnings.catch_warnings():
        return HostConnection(host, username=username, password=password, verify=verify)


def _parse_separator_output(
    lines: list[str],
) -> tuple[list[dict[str, str]], dict[str, str]]:
    """Parse comma-separated CLI output using CSV reader.

    Uses ``csv.reader`` to correctly handle quoted values that contain
    commas or span multiple lines (RFC 4180).

    Args:
        lines: Raw output lines from ``run_command``.

    Returns:
        Tuple of (data rows as list of dicts, descriptions dict).
    """
    if not lines:
        return [], {}

    reader = csv.reader(iter(lines))

    try:
        raw_headers = next(reader)
    except StopIteration:
        return [], {}

    headers = [h for h in raw_headers if h]

    try:
        raw_descriptions = next(reader)
    except StopIteration:
        return [], {}

    descriptions = [d for d in raw_descriptions if d]
    descriptions_dict = dict(zip(headers, descriptions, strict=False))

    data: list[dict[str, str]] = []
    for row in reader:
        datadict = dict(zip(headers, row, strict=False))
        datadict.pop("", None)
        data.append(datadict)

    return data, descriptions_dict


class CLICommandError(Exception):
    """Exception raised for CLI command errors.

    Attributes:
        message: The error message.
    """

    def __init__(self, message: str) -> None:
        """Initialize the exception.

        Args:
            message: The error message.
        """
        self.message = message
        super().__init__(self.message)


class CLITimeoutError(CLICommandError):
    """Exception raised when a CLI command times out.

    Attributes:
        message: The error message.
        timeout: The timeout value that was exceeded.
    """

    def __init__(self, message: str, timeout: float) -> None:
        """Initialize the exception.

        Args:
            message: The error message.
            timeout: The timeout value in seconds.
        """
        self.timeout = timeout
        super().__init__(message)


_CONFIRMATION_PROMPT = re.compile(r"\{[a-zA-Z]\|[a-zA-Z]\}\s*:?\s*$")


def _ends_with_confirmation_prompt(raw: bytes) -> bool:
    """Return True if the output ends in an ONTAP confirmation prompt such as ``{y|n}:``."""
    tail = raw[-200:].decode("utf-8", errors="replace")
    last_line = tail.rsplit("\n", 1)[-1]
    return bool(_CONFIRMATION_PROMPT.search(last_line))


_LEADING_NOISE = re.compile(r"^[\x00-\x20\x7f]+")


def _strip_leading_noise(line: str) -> str:
    """Drop leading control characters (such as a bell) and whitespace."""
    return _LEADING_NOISE.sub("", line)


class CommandResult(NamedTuple):
    """Outcome of a successful command: its output lines and its standard error lines."""

    output: list[str]
    stderr: list[str]


def _stderr_suffix(stderr_lines: list[str]) -> str:
    """Format standard error for a failure message."""
    if not stderr_lines:
        return ""
    return "; stderr: " + " | ".join(stderr_lines)


class ONTAPCLI:
    """Class to run commands through the ONTAP CLI."""

    # Default timeout for CLI commands in seconds
    DEFAULT_TIMEOUT: float = 10.0

    def __init__(
        self,
        name: str,
        host_or_ip: str,
        username: str,
        password: str,
        timeout: float | None = None,
        *,
        trust_store: HostTrustStore | None = None,
        tls_verify: bool | str = False,
        allow_agent: bool = False,
        look_for_keys: bool = False,
    ) -> None:
        """Initialize the ONTAP CLI client.

        Args:
            name: Name of the host.
            host_or_ip: IP address or hostname to connect to.
            username: SSH username.
            password: SSH password.
            timeout: Default timeout for commands in seconds. Defaults to 10s.
            trust_store: Records SSH host keys and TLS certificate fingerprints on
                first use and requires them to match afterwards. When omitted,
                only hosts already in the system ``known_hosts`` are accepted.
            tls_verify: TLS ``verify`` value for ``run_command_python_api``: ``False``
                (default, fingerprint pinning), ``True`` or a CA bundle path. Pass
                ``config.get_tls_verify(name)`` to honour the cluster's ``verify_ssl`` /
                ``ca_bundle`` settings. With ``False``, ``run_command_python_api``
                requires ``trust_store`` and refuses to run without it.
            allow_agent: Let SSH offer keys from the user's SSH agent. Off by default
                so those keys are never offered to a cluster.
            look_for_keys: Let SSH offer keys found in ``~/.ssh``. Off by default.
        """
        self.name = name
        self._allow_agent = allow_agent
        self._look_for_keys = look_for_keys
        self._tls_verify = tls_verify
        self.host = host_or_ip
        self.username = username
        self.password = password
        self.timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT

        self.ssh: paramiko.SSHClient = paramiko.SSHClient()
        self.ssh.load_system_host_keys()
        self._trust_store = trust_store
        if trust_store is not None:
            self.ssh.set_missing_host_key_policy(TrustOnFirstUsePolicy(trust_store.ssh))
        else:
            self.ssh.set_missing_host_key_policy(paramiko.RejectPolicy())
        self.cli = self.ssh

        self.lines_to_skip = [
            "Unsuccessful login attempts since last login",
            "Last login time:",
            "Your privilege has changed since last login.",
            "This is your first recorded login.",
        ]

        self.pkey: paramiko.RSAKey | None = None
        self.log_prefix = f"[{name}:ssh]"
        self._connect_lock = threading.Lock()

    def connect(self) -> None:
        """Connect to the server via SSH.

        Thread-safe: uses a lock to prevent race conditions when multiple
        threads attempt to connect simultaneously.
        """
        with self._connect_lock:
            transport = self.ssh.get_transport()
            if not transport or not transport.is_active():
                logging.debug(f"{self.log_prefix} Connect: creating connection")
                if self._trust_store is not None:
                    self._trust_store.ssh.load_into(self.ssh)
                try:
                    if self.pkey:
                        self.ssh.connect(
                            self.host,
                            username=self.username,
                            pkey=self.pkey,
                            timeout=self.timeout,
                            allow_agent=self._allow_agent,
                            look_for_keys=self._look_for_keys,
                        )
                    else:
                        self.ssh.connect(
                            self.host,
                            username=self.username,
                            password=self.password,
                            timeout=self.timeout,
                            allow_agent=self._allow_agent,
                            look_for_keys=self._look_for_keys,
                        )
                except paramiko.BadHostKeyException as exc:
                    self.ssh.close()
                    if self._trust_store is None:
                        raise
                    record_path = self._trust_store.ssh.path
                    raise HostIdentityChangedError(
                        self.host,
                        record_path,
                        f"ssh-keygen -R {self.host} -f {record_path}",
                        detail="The presented SSH host key does not match the recorded key.",
                    ) from exc
                except HostIdentityChangedError:
                    self.ssh.close()
                    raise
                transport = self.ssh.get_transport()
                if transport:
                    transport.set_keepalive(5)

    def run_command_and_parse(
        self,
        cmd: str,
        arguments: str = "",
    ) -> dict[str, dict[str, str]]:
        """Run and parse a command.

        Args:
            cmd: The command to run.
            arguments: Arguments to the command.

        Returns:
            Parsed command output as dictionary.
        """
        output = self.run_command(cmd, arguments)

        primary_key: str | None = None
        if cmd in CMD_KEYS:
            primary_key = CMD_KEYS[cmd]

        return self.parse_generic_output(output, primary_key=primary_key)

    def run_a_show_command_and_parse_seperator(
        self,
        cmd: str,
        arguments: str = "",
    ) -> tuple[list[dict[str, str]], dict[str, str]]:
        """Parse a show command with separators.

        Args:
            cmd: The command to run.
            arguments: Arguments to the command.

        Returns:
            Tuple of (data list, descriptions dict).
        """
        cmd = f'set d -confirmations off;set -showallfields true;set -showseparator ",";{cmd}'

        output = self.run_command(cmd, arguments)

        if not output:
            logging.info(f"{self.log_prefix} {cmd} returned no output")
            return [], {}

        return _parse_separator_output(output)

    def run_command(
        self,
        cmd: str,
        arguments: str = "",
        timeout: float | None = None,
    ) -> list[str]:
        """Run a command through the CLI and return the output lines.

        See :meth:`run_command_with_stderr` for the failure rules; this returns only
        the output lines.

        Args:
            cmd: The command to run.
            arguments: Arguments to the command.
            timeout: Command timeout in seconds. Uses instance default if not specified.

        Returns:
            List of output lines.
        """
        return self.run_command_with_stderr(cmd, arguments, timeout).output

    def run_command_with_stderr(
        self,
        cmd: str,
        arguments: str = "",
        timeout: float | None = None,
    ) -> CommandResult:
        """Run a command through the CLI and return its output and standard error.

        The outcome is decided by the SSH exit status, not by the output text. A
        non-zero or missing exit status is a failure. Because how ONTAP sets the
        status is unmeasured, a line starting with ``Error:`` on standard output
        or standard error is also a failure. Standard error is logged and included
        in the failure message. A command that stops to ask for confirmation
        (``{y|n}:``) is never answered: it fails with a message saying so.

        Args:
            cmd: The command to run.
            arguments: Arguments to the command.
            timeout: Command timeout in seconds. Uses instance default if not specified.

        Returns:
            The output lines and the (non-empty) standard error lines of a command
            that succeeded.

        Raises:
            CLICommandError: If the command fails, reports an error line, has no
                exit status, or waits for confirmation.
            CLITimeoutError: If the command times out.
        """
        output: list[str] = []
        effective_timeout = timeout if timeout is not None else self.timeout

        self.connect()
        logging.info(f"{self.log_prefix} running '{cmd}'")

        full_command = f"{cmd} {arguments}"

        # Get transport and open a channel with timeout
        transport = self.ssh.get_transport()
        if not transport:
            raise CLICommandError("SSH transport not available")

        channel = transport.open_session()
        channel.settimeout(effective_timeout)

        try:
            channel.exec_command(full_command)  # nosec B601  # ONTAP CLI line, not a local shell; callers pass fixed mapping commands or the operator's own `cluster exec` input run under their own login

            # Read output with application-level timeout tracking
            # Use recv_ready() instead of select() because select doesn't work
            # reliably with paramiko channels (may return ready when no data available)
            raw_output = b""
            raw_stderr = b""
            start_time = time.monotonic()

            def _timed_out() -> CLITimeoutError:
                channel.close()
                return CLITimeoutError(
                    f"Command '{cmd}' timed out after {effective_timeout} seconds",
                    timeout=effective_timeout,
                )

            while True:
                # Check total elapsed time
                elapsed = time.monotonic() - start_time
                if elapsed >= effective_timeout:
                    raise _timed_out()

                # Check if data is available to read (non-blocking)
                if channel.recv_stderr_ready():
                    raw_stderr += channel.recv_stderr(4096)
                if channel.recv_ready():
                    chunk = channel.recv(4096)
                    if not chunk:
                        break
                    raw_output += chunk
                    if _ends_with_confirmation_prompt(raw_output):
                        raise self._confirmation_error(cmd)
                elif channel.exit_status_ready():
                    # Command completed, drain any remaining output
                    while channel.recv_ready():
                        chunk = channel.recv(4096)
                        if not chunk:
                            break
                        raw_output += chunk
                    while channel.recv_stderr_ready():
                        chunk = channel.recv_stderr(4096)
                        if not chunk:
                            break
                        raw_stderr += chunk
                    break
                else:
                    # No data ready and command not finished, wait briefly
                    time.sleep(0.1)

            # Output ended; the exit status can arrive a moment later.
            while not channel.exit_status_ready():
                if time.monotonic() - start_time >= effective_timeout:
                    raise _timed_out()
                time.sleep(0.1)
            while channel.recv_stderr_ready():
                chunk = channel.recv_stderr(4096)
                if not chunk:
                    break
                raw_stderr += chunk

            status = channel.recv_exit_status()

            decoded_output = raw_output.decode("utf-8", errors="replace")
            decoded_stderr = raw_stderr.decode("utf-8", errors="replace")
            stderr_lines = [
                _strip_leading_noise(ln).rstrip()
                for ln in decoded_stderr.splitlines()
                if _strip_leading_noise(ln).strip()
            ]
            for ln in stderr_lines:
                logging.warning(f"{self.log_prefix} stderr: {ln}")

            if _ends_with_confirmation_prompt(raw_output):
                raise self._confirmation_error(cmd)

            for line in decoded_output.splitlines():
                line = line.rstrip()
                logging.info(f"{self.log_prefix} {line}")
                # An error line is detected first, so no filter below can hide it.
                if _strip_leading_noise(line).startswith("Error:"):
                    raise CLICommandError(_strip_leading_noise(line))

                if not line or line == "\x07":
                    continue

                if any(line_to_skip in line for line_to_skip in self.lines_to_skip):
                    continue

                output.append(line)

            for ln in stderr_lines:
                if ln.startswith("Error:"):
                    raise CLICommandError(ln)

            if not isinstance(status, int) or status < 0:
                raise CLICommandError(
                    f"Command '{cmd}' did not report an exit status; "
                    "the connection closed before the command finished"
                    + _stderr_suffix(stderr_lines)
                )
            if status != 0:
                raise CLICommandError(
                    f"Command '{cmd}' failed with exit status {status}"
                    + _stderr_suffix(stderr_lines)
                )

        finally:
            channel.close()

        return CommandResult(output, stderr_lines)

    def _confirmation_error(self, cmd: str) -> CLICommandError:
        """Build the error for a command that waits for confirmation."""
        logging.error(f"{self.log_prefix} '{cmd}' is waiting for confirmation; not answering")
        return CLICommandError(
            f"Command '{cmd}' is waiting for confirmation ({{y|n}}); "
            "it was not answered and the command was not completed"
        )

    def disconnect(self) -> None:
        """Disconnect the SSH session."""
        self.ssh.close()

    def parse_generic_output(
        self,
        output: list[str],
        primary_key: str | None = None,
    ) -> dict[str, dict[str, str]]:
        """Parse generic output from a CLI command.

        Args:
            output: The output lines from the command.
            primary_key: The primary key field for the command.

        Returns:
            Parsed data as nested dictionary.
        """
        data: dict[str, dict[str, str]] = {}
        current_object: str | None = None
        first_key: str | None = None
        temp_data: dict[str, str] = {}

        for line in output:
            line = line.strip()

            if not line:
                continue
            if ":" not in line:
                continue
            if any(line_to_skip in line for line_to_skip in self.lines_to_skip):
                continue

            key, _, value = line.partition(":")
            key = key.strip()
            value = value.strip()

            if not primary_key:
                logging.info(f"{self.log_prefix} setting primary_key to {key}")
                primary_key = key
            if not first_key:
                logging.info(f"{self.log_prefix} setting first_key to {key}")
                first_key = key

            if primary_key == first_key and key == primary_key:
                logging.info(
                    f"{self.log_prefix} primary == first, setting current object to {value}"
                )
                current_object = value
                if current_object not in data:
                    data[current_object] = {}
                continue

            if key == primary_key:
                logging.info(
                    f"{self.log_prefix} primary_key != first_key, found primary key,"
                    f" setting current object to {value}"
                )
                current_object = value
                if temp_data:
                    logging.info(f"{self.log_prefix} have temp_data")
                    data[current_object] = temp_data
                    temp_data = {}

            if key == first_key:
                logging.info(
                    f"{self.log_prefix} primary_key != first_key, found first key, "
                    "setting current_object to None, updating temp_data"
                )
                current_object = None
                temp_data = {}
                temp_data[key] = value

            if current_object:
                data[current_object][key] = value
            else:
                temp_data[key] = value

        return data

    def run_command_python_api(
        self,
        command: str,
        privilege_level: str = "admin",
        **kwargs: Any,
    ) -> None:
        """Run a command through the Python API.

        Note: The fields that are returned must be specified in the fields argument.

        Args:
            command: The CLI command to run.
            privilege_level: Privilege level for the command.
            **kwargs: Additional arguments for the CLI execute call.

        Raises:
            ValueError: If the connection would be unverified (``tls_verify`` is
                ``False``) and no ``trust_store`` was given to pin the certificate.
        """
        if self._trust_store is None and self._tls_verify is False:
            raise ValueError(
                "run_command_python_api needs a trust_store (for example "
                "config.get_trust_store()) or tls_verify=True / a CA bundle path; "
                "refusing to send credentials over an unverified connection"
            )
        logging.info(
            f'{self.log_prefix} running "{command}" with arguments'
            f" {kwargs} and privilege: {privilege_level}"
        )
        with _open_host_connection(
            self.host, self.username, self.password, verify=self._tls_verify
        ) as conn:
            if self._trust_store is not None:
                session = conn.session
                existing = session.adapters.get(conn.origin)
                session.mount(
                    conn.origin,
                    FingerprintPinningAdapter(
                        self._trust_store.tls,
                        max_retries=getattr(existing, "max_retries", 0),
                    ),
                )
            response = CLI().execute(command, privilege_level=privilege_level, **kwargs)
            print(json.dumps(response.http_response.json(), indent=4))
