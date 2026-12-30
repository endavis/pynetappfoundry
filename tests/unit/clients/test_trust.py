"""Unit tests for trust-on-first-use host identity records."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import ssl
import stat
import subprocess
import sys
import textwrap
import threading
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import paramiko
import pytest
import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import MaxRetryError
from urllib3.exceptions import SSLError as Urllib3SSLError
from urllib3.util.ssl_ import assert_fingerprint

from pynetappfoundry.clients import trust as trust_module
from pynetappfoundry.clients.trust import (
    FingerprintPinningAdapter,
    HostIdentityChangedError,
    HostTrustStore,
    KnownHostsStore,
    PinNotAppliedError,
    TlsFingerprintStore,
    TrustOnFirstUsePolicy,
    _atomic_write,
    _lock_for,
    _locked,
    _read_text,
    _replace_with_retry,
)

DER_A = b"certificate-a"
DER_B = b"certificate-b"


# Windows has no POSIX permission bits: chmod only toggles read-only there.
_POSIX_MODES = os.name != "nt"


def _recorded(path: Path, hostname: str, key: paramiko.PKey) -> paramiko.PKey | None:
    """Return the key of *key*'s type recorded for *hostname* in *path*."""
    sub = paramiko.HostKeys(str(path)).lookup(hostname)
    assert sub is not None
    return sub.get(key.get_name())


def _fetcher(der: bytes = DER_A) -> MagicMock:
    return MagicMock(side_effect=lambda host, port: der)


def _run_threads(target: Callable[[int], object], count: int = 16) -> list[BaseException]:
    errors: list[BaseException] = []

    def wrapper(i: int) -> None:
        try:
            target(i)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=wrapper, args=(i,)) for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors


class TestKnownHostsStore:
    """SSH host key recording."""

    def test_first_use_records_key_with_private_modes(self, tmp_path: Path) -> None:
        store = KnownHostsStore(tmp_path / ".trust" / "known_hosts")
        key = paramiko.ECDSAKey.generate()
        assert store.record("10.0.0.1", key) is True
        if _POSIX_MODES:
            assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
            assert stat.S_IMODE(store.path.parent.stat().st_mode) == 0o700
        assert _recorded(store.path, "10.0.0.1", key) == key

    def test_later_run_loads_recorded_key(self, tmp_path: Path) -> None:
        store = KnownHostsStore(tmp_path / "known_hosts")
        key = paramiko.ECDSAKey.generate()
        store.record("10.0.0.1", key)
        client = paramiko.SSHClient()
        KnownHostsStore(tmp_path / "known_hosts").load_into(client)
        loaded = client.get_host_keys().lookup("10.0.0.1")
        assert loaded is not None
        assert loaded[key.get_name()] == key

    def test_load_into_without_file_is_noop(self, tmp_path: Path) -> None:
        client = paramiko.SSHClient()
        KnownHostsStore(tmp_path / "missing").load_into(client)
        assert len(client.get_host_keys()) == 0

    def test_matching_key_leaves_file_unchanged(self, tmp_path: Path) -> None:
        store = KnownHostsStore(tmp_path / "known_hosts")
        key = paramiko.ECDSAKey.generate()
        store.record("10.0.0.1", key)
        before = store.path.read_bytes()
        assert store.record("10.0.0.1", key) is False
        assert store.path.read_bytes() == before

    def test_mismatch_raises_and_leaves_file_unchanged(self, tmp_path: Path) -> None:
        store = KnownHostsStore(tmp_path / "known_hosts")
        store.record("10.0.0.1", paramiko.ECDSAKey.generate())
        before = store.path.read_bytes()
        with pytest.raises(HostIdentityChangedError) as exc_info:
            store.record("10.0.0.1", paramiko.ECDSAKey.generate())
        message = str(exc_info.value)
        assert "10.0.0.1" in message
        assert str(store.path) in message
        assert "ssh-keygen -R" in message
        assert store.path.read_bytes() == before

    def test_different_key_type_is_refused(self, tmp_path: Path) -> None:
        store = KnownHostsStore(tmp_path / "known_hosts")
        store.record("10.0.0.1", paramiko.ECDSAKey.generate())
        with pytest.raises(HostIdentityChangedError):
            store.record("10.0.0.1", paramiko.RSAKey.generate(2048))

    def test_non_default_port_stored_bracketed(self, tmp_path: Path) -> None:
        store = KnownHostsStore(tmp_path / "known_hosts")
        key = paramiko.ECDSAKey.generate()
        store.record("[10.0.0.1]:2222", key)
        assert store.path.read_text().startswith("[10.0.0.1]:2222 ")

    def test_existing_content_without_newline_preserved(self, tmp_path: Path) -> None:
        path = tmp_path / "known_hosts"
        first = paramiko.ECDSAKey.generate()
        path.write_text(f"a {first.get_name()} {first.get_base64()}")
        KnownHostsStore(path).record("b", paramiko.ECDSAKey.generate())
        hk = paramiko.HostKeys(str(path))
        assert hk.lookup("a") is not None
        assert hk.lookup("b") is not None

    def test_concurrent_first_connections_keep_all_entries(self, tmp_path: Path) -> None:
        store = KnownHostsStore(tmp_path / "known_hosts")
        keys = [paramiko.ECDSAKey.generate() for _ in range(16)]
        errors = _run_threads(lambda i: store.record(f"host{i}", keys[i]))
        assert errors == []
        for i in range(16):
            assert _recorded(store.path, f"host{i}", keys[i]) == keys[i]


class TestTrustOnFirstUsePolicy:
    """The paramiko missing-host-key policy."""

    def test_records_and_adds_to_client(self, tmp_path: Path) -> None:
        store = KnownHostsStore(tmp_path / "known_hosts")
        client = paramiko.SSHClient()
        key = paramiko.ECDSAKey.generate()
        TrustOnFirstUsePolicy(store).missing_host_key(client, "10.0.0.1", key)
        loaded = client.get_host_keys().lookup("10.0.0.1")
        assert loaded is not None
        assert loaded[key.get_name()] == key
        assert store.path.exists()

    def test_changed_key_is_refused_and_not_added(self, tmp_path: Path) -> None:
        store = KnownHostsStore(tmp_path / "known_hosts")
        store.record("10.0.0.1", paramiko.ECDSAKey.generate())
        client = paramiko.SSHClient()
        with pytest.raises(HostIdentityChangedError):
            TrustOnFirstUsePolicy(store).missing_host_key(
                client, "10.0.0.1", paramiko.ECDSAKey.generate()
            )
        assert client.get_host_keys().lookup("10.0.0.1") is None


class TestTlsFingerprintStore:
    """TLS fingerprint recording."""

    def test_first_use_fetches_once_and_saves_lowercase_hex(self, tmp_path: Path) -> None:
        fetch = _fetcher()
        store = TlsFingerprintStore(tmp_path / ".trust" / "tls.json", fetch)
        expected = hashlib.sha256(DER_A).hexdigest()
        assert store.get_fingerprint("h", 443) == expected
        assert store.get_fingerprint("h", 443) == expected
        fetch.assert_called_once_with("h", 443)
        data = json.loads(store.path.read_text())
        assert data["version"] == 1
        assert data["hosts"]["h:443"]["sha256"] == expected
        assert "first_seen" in data["hosts"]["h:443"]
        if _POSIX_MODES:
            assert stat.S_IMODE(store.path.stat().st_mode) == 0o600

    def test_new_instance_reads_record_without_fetching(self, tmp_path: Path) -> None:
        path = tmp_path / "tls.json"
        TlsFingerprintStore(path, _fetcher()).get_fingerprint("h", 443)
        fetch = _fetcher(DER_B)
        fp = TlsFingerprintStore(path, fetch).get_fingerprint("h", 443)
        assert fp == hashlib.sha256(DER_A).hexdigest()
        fetch.assert_not_called()

    def test_ports_are_separate_records(self, tmp_path: Path) -> None:
        store = TlsFingerprintStore(tmp_path / "tls.json", _fetcher())
        store.get_fingerprint("h", 443)
        store.get_fingerprint("h", 8443)
        assert set(json.loads(store.path.read_text())["hosts"]) == {"h:443", "h:8443"}

    def test_corrupt_file_raises_value_error(self, tmp_path: Path) -> None:
        path = tmp_path / "tls.json"
        path.write_text("{not json")
        with pytest.raises(ValueError, match="Cannot read"):
            TlsFingerprintStore(path, _fetcher()).get_fingerprint("h", 443)

    def test_unexpected_format_raises_value_error(self, tmp_path: Path) -> None:
        path = tmp_path / "tls.json"
        path.write_text("[]")
        with pytest.raises(ValueError, match="Unexpected format"):
            TlsFingerprintStore(path, _fetcher()).get_fingerprint("h", 443)

    def test_concurrent_distinct_hosts_keep_all_entries(self, tmp_path: Path) -> None:
        store = TlsFingerprintStore(tmp_path / "tls.json", _fetcher())
        errors = _run_threads(lambda i: store.get_fingerprint(f"host{i}", 443))
        assert errors == []
        assert len(json.loads(store.path.read_text())["hosts"]) == 16

    def test_concurrent_same_host_fetches_once(self, tmp_path: Path) -> None:
        fetch = _fetcher()
        path = tmp_path / "tls.json"
        stores = [TlsFingerprintStore(path, fetch) for _ in range(16)]
        errors = _run_threads(lambda i: stores[i].get_fingerprint("h", 443))
        assert errors == []
        assert fetch.call_count == 1


class TestFingerprintPinningAdapter:
    """The requests adapter that asserts the pinned fingerprint."""

    def _adapter(self, tmp_path: Path) -> tuple[FingerprintPinningAdapter, TlsFingerprintStore]:
        store = TlsFingerprintStore(tmp_path / "tls.json", _fetcher())
        return FingerprintPinningAdapter(store), store

    def test_sets_assert_fingerprint_for_https_default_port(self, tmp_path: Path) -> None:
        adapter, _ = self._adapter(tmp_path)
        req = requests.Request("GET", "https://cluster.example/api").prepare()
        host_params, tls_params = adapter.build_connection_pool_key_attributes(req, False)
        assert host_params["host"] == "cluster.example"
        assert tls_params["assert_fingerprint"] == hashlib.sha256(DER_A).hexdigest()
        assert tls_params["cert_reqs"] == "CERT_NONE"

    def test_uses_explicit_port(self, tmp_path: Path) -> None:
        adapter, store = self._adapter(tmp_path)
        req = requests.Request("GET", "https://cluster.example:8443/api").prepare()
        adapter.build_connection_pool_key_attributes(req, False)
        assert "cluster.example:8443" in json.loads(store.path.read_text())["hosts"]

    def test_http_requests_are_not_pinned(self, tmp_path: Path) -> None:
        adapter, store = self._adapter(tmp_path)
        req = requests.Request("GET", "http://cluster.example/api").prepare()
        _, tls_params = adapter.build_connection_pool_key_attributes(req, False)
        assert "assert_fingerprint" not in tls_params
        assert not store.path.exists()

    def test_verify_true_neither_pins_nor_captures(self, tmp_path: Path) -> None:
        adapter, store = self._adapter(tmp_path)
        req = requests.Request("GET", "https://cluster.example/api").prepare()
        _, tls_params = adapter.build_connection_pool_key_attributes(req, True)
        assert "assert_fingerprint" not in tls_params
        assert tls_params["cert_reqs"] == "CERT_REQUIRED"
        assert not store.path.exists()

    def test_bundle_path_verify_neither_pins_nor_captures(self, tmp_path: Path) -> None:
        adapter, store = self._adapter(tmp_path)
        bundle = tmp_path / "ca.pem"
        bundle.write_text("placeholder")
        req = requests.Request("GET", "https://cluster.example/api").prepare()
        _, tls_params = adapter.build_connection_pool_key_attributes(req, str(bundle))
        assert "assert_fingerprint" not in tls_params
        assert tls_params["cert_reqs"] == "CERT_REQUIRED"
        assert tls_params["ca_certs"] == str(bundle)
        assert not store.path.exists()

    @pytest.mark.parametrize(
        ("failure", "expected"),
        [
            (ConnectionRefusedError("refused"), requests.exceptions.ConnectionError),
            (socket.gaierror("no such host"), requests.exceptions.ConnectionError),
            (ssl.SSLError("handshake failed"), requests.exceptions.ConnectionError),
            (TimeoutError("timed out"), requests.exceptions.ConnectTimeout),
        ],
    )
    def test_capture_failure_maps_to_requests_exception(
        self, tmp_path: Path, failure: OSError, expected: type[requests.exceptions.RequestException]
    ) -> None:
        store = TlsFingerprintStore(tmp_path / "tls.json", MagicMock(side_effect=failure))
        session = requests.Session()
        session.mount("https://", FingerprintPinningAdapter(store))
        # The fetcher raises before any connection is attempted, so no socket is opened.
        with pytest.raises(expected) as exc_info:
            session.get("https://10.255.255.1/api", verify=False)
        assert exc_info.value.__cause__ is failure
        assert exc_info.value.request is not None
        assert not store.path.exists()

    def test_request_exceptions_and_corrupt_records_are_not_remapped(self, tmp_path: Path) -> None:
        adapter = FingerprintPinningAdapter(
            TlsFingerprintStore(
                tmp_path / "tls.json",
                MagicMock(side_effect=requests.exceptions.ProxyError("proxy")),
            )
        )
        req = requests.Request("GET", "https://cluster.example/api").prepare()
        with pytest.raises(requests.exceptions.ProxyError):
            adapter.build_connection_pool_key_attributes(req, False)
        (tmp_path / "bad.json").write_text("{nope")
        corrupt = FingerprintPinningAdapter(TlsFingerprintStore(tmp_path / "bad.json", _fetcher()))
        with pytest.raises(ValueError, match="Cannot read"):
            corrupt.build_connection_pool_key_attributes(req, False)

    def _mismatch_error(self) -> requests.exceptions.SSLError:
        try:
            assert_fingerprint(DER_B, hashlib.sha256(DER_A).hexdigest())
        except Urllib3SSLError as exc:
            return requests.exceptions.SSLError(MaxRetryError(None, "/x", reason=exc))  # type: ignore[arg-type]
        raise AssertionError("urllib3 did not reject the mismatch")

    def test_mismatch_maps_to_identity_error_not_connection_error(self, tmp_path: Path) -> None:
        adapter, store = self._adapter(tmp_path)
        req = requests.Request("GET", "https://cluster.example:8443/api").prepare()
        with (
            patch.object(HTTPAdapter, "send", side_effect=self._mismatch_error()),
            pytest.raises(HostIdentityChangedError) as exc_info,
        ):
            adapter.send(req)
        assert not isinstance(exc_info.value, requests.exceptions.ConnectionError)
        assert "cluster.example:8443" in str(exc_info.value)
        assert str(store.path) in str(exc_info.value)

    def test_other_ssl_errors_pass_through(self, tmp_path: Path) -> None:
        adapter, _ = self._adapter(tmp_path)
        req = requests.Request("GET", "https://cluster.example/api").prepare()
        err = requests.exceptions.SSLError("handshake failure")
        with (
            patch.object(HTTPAdapter, "send", side_effect=err),
            pytest.raises(requests.exceptions.SSLError) as exc_info,
        ):
            adapter.send(req)
        assert exc_info.value is err

    def test_successful_send_returns_response(self, tmp_path: Path) -> None:
        adapter, _ = self._adapter(tmp_path)
        req = requests.Request("GET", "https://cluster.example/api").prepare()
        response = requests.Response()
        with patch.object(HTTPAdapter, "send", return_value=response):
            assert adapter.send(req) is response


class TestHelpers:
    """Locking, atomic writes and the combined store."""

    def test_lock_for_shares_one_lock_per_path(self, tmp_path: Path) -> None:
        assert _lock_for(tmp_path / "f") is _lock_for(tmp_path / "sub" / ".." / "f")
        assert _lock_for(tmp_path / "f") is not _lock_for(tmp_path / "g")

    def test_atomic_write_cleans_temp_on_failure(self, tmp_path: Path) -> None:
        with (
            patch("pynetappfoundry.clients.trust.os.replace", side_effect=OSError("boom")),
            pytest.raises(OSError, match="boom"),
        ):
            _atomic_write(tmp_path / "f", "data")
        assert list(tmp_path.iterdir()) == []

    def test_host_trust_store_layout_creates_nothing(self, tmp_path: Path) -> None:
        store = HostTrustStore(tmp_path / ".trust")
        assert store.ssh.path == tmp_path / ".trust" / "known_hosts"
        assert store.tls.path == tmp_path / ".trust" / "tls_fingerprints.json"
        assert not (tmp_path / ".trust").exists()


# --- inter-process locking, merge-on-write, Windows retries and the run-time pin check ---

_POSIX_ONLY = pytest.mark.skipif(
    sys.platform == "win32", reason="holds the lock with fcntl.flock semantics tested on POSIX"
)


_CHILD_LIMIT = 60.0
_WRITER_COUNT = 6

_SSH_WRITER = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    import paramiko
    from pynetappfoundry.clients.trust import KnownHostsStore
    path, worker = Path(sys.argv[1]), sys.argv[2]
    store = KnownHostsStore(path)
    print("ready", flush=True)
    sys.stdin.readline()
    for i in range(4):
        store.record(f"w{worker}h{i}", paramiko.ECDSAKey.generate())
    """
)

_TLS_WRITER = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    from pynetappfoundry.clients.trust import TlsFingerprintStore
    def fetcher(host, port):
        return f"der-{host}:{port}".encode()
    path, worker = Path(sys.argv[1]), sys.argv[2]
    store = TlsFingerprintStore(path, fetcher)
    print("ready", flush=True)
    sys.stdin.readline()
    for i in range(4):
        store.get_fingerprint(f"w{worker}h{i}", 443)
    """
)

_LOCK_HOLDER = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    from pynetappfoundry.clients.trust import _locked
    with _locked(Path(sys.argv[1])):
        print("held", flush=True)
        sys.stdin.readline()
    """
)


@contextmanager
def _child(script: str, *args: str) -> Iterator[subprocess.Popen[str]]:
    """Run *script* in a fresh interpreter; a watchdog kills it after ``_CHILD_LIMIT`` seconds.

    A killed child closes its stdout, so a ``readline`` on it returns instead of blocking. The
    child is always killed, reaped and its pipes closed on exit. It is a subprocess, not a
    ``multiprocessing`` process: mutmut runs these tests, and a spawned process imports mutmut
    again (#1451).
    """
    proc = subprocess.Popen(
        [sys.executable, "-c", script, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    watchdog = threading.Timer(_CHILD_LIMIT, proc.kill)
    watchdog.daemon = True
    watchdog.start()
    try:
        yield proc
    finally:
        watchdog.cancel()
        proc.kill()
        proc.wait(timeout=_CHILD_LIMIT)
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()


def _expect_line(proc: subprocess.Popen[str], expected: str) -> None:
    assert proc.stdout is not None
    line = proc.stdout.readline().strip()
    assert line == expected, f"child printed {line!r}, expected {expected!r}"


def _release(proc: subprocess.Popen[str]) -> None:
    """Send the line the child waits for."""
    assert proc.stdin is not None
    if proc.stdin.closed:
        return
    try:
        proc.stdin.write("\n")
        proc.stdin.flush()
        proc.stdin.close()
    except OSError:
        pass  # the child already exited; its exit code is checked by the caller


def _run_writers(script: str, path: Path) -> None:
    """Start the writers, release them once all are ready, and require every exit code 0."""
    with ExitStack() as stack:
        procs = [
            stack.enter_context(_child(script, str(path), str(w))) for w in range(_WRITER_COUNT)
        ]
        for proc in procs:
            _expect_line(proc, "ready")
        for proc in procs:
            _release(proc)
        for w, proc in enumerate(procs):
            code = proc.wait(timeout=_CHILD_LIMIT)
            assert proc.stderr is not None
            assert code == 0, f"writer {w} exited {code}: {proc.stderr.read()}"


class TestInterProcessLocking:
    """Writers in separate processes lose no entries."""

    def test_ssh_records_from_many_processes_are_all_kept(self, tmp_path: Path) -> None:
        path = tmp_path / ".trust" / "known_hosts"
        _run_writers(_SSH_WRITER, path)
        hosts = paramiko.HostKeys(str(path))
        for w in range(_WRITER_COUNT):
            for i in range(4):
                assert hosts.lookup(f"w{w}h{i}") is not None

    def test_tls_fingerprints_from_many_processes_are_all_kept(self, tmp_path: Path) -> None:
        path = tmp_path / ".trust" / "tls.json"
        _run_writers(_TLS_WRITER, path)
        hosts = json.loads(path.read_text())["hosts"]
        assert len(hosts) == 24
        expected = hashlib.sha256(b"der-w3h2:443").hexdigest()
        assert hosts["w3h2:443"]["sha256"] == expected

    def test_locked_blocks_until_released(self, tmp_path: Path) -> None:
        path = tmp_path / "f"
        with _child(_LOCK_HOLDER, str(path)) as proc:
            _expect_line(proc, "held")
            acquired = threading.Event()

            def contender() -> None:
                with _locked(path):
                    acquired.set()

            thread = threading.Thread(target=contender, daemon=True)
            thread.start()
            try:
                assert not acquired.wait(0.5)
                _release(proc)
                assert acquired.wait(10)
            finally:
                _release(proc)
                thread.join(10)
            assert not thread.is_alive()

    def test_locked_times_out_instead_of_proceeding(self, tmp_path: Path) -> None:
        path = tmp_path / "f"
        with _child(_LOCK_HOLDER, str(path)) as proc:
            _expect_line(proc, "held")
            with (
                patch.object(trust_module, "_LOCK_TIMEOUT_SECONDS", 0.2),
                pytest.raises(TimeoutError, match=r"f\.lock"),
                _locked(path),
            ):
                raise AssertionError("must not run unlocked")

    def test_locked_creates_private_lock_file(self, tmp_path: Path) -> None:
        path = tmp_path / ".trust" / "f"
        with _locked(path):
            pass
        lock = path.with_name("f.lock")
        assert lock.exists()
        if _POSIX_MODES:
            assert stat.S_IMODE(lock.stat().st_mode) == 0o600

    def test_known_entry_and_load_into_create_no_lock_file(self, tmp_path: Path) -> None:
        tls = TlsFingerprintStore(tmp_path / "t" / "tls.json", _fetcher())
        tls.get_fingerprint("h", 443)
        (tmp_path / "t" / "tls.json.lock").unlink()
        TlsFingerprintStore(tls.path, _fetcher(DER_B)).get_fingerprint("h", 443)
        assert not (tmp_path / "t" / "tls.json.lock").exists()
        ssh = KnownHostsStore(tmp_path / "s" / "known_hosts")
        ssh.record("h", paramiko.ECDSAKey.generate())
        (tmp_path / "s" / "known_hosts.lock").unlink()
        ssh.load_into(paramiko.SSHClient())
        KnownHostsStore(tmp_path / "missing" / "known_hosts").load_into(paramiko.SSHClient())
        assert not (tmp_path / "s" / "known_hosts.lock").exists()
        assert not (tmp_path / "missing").exists()

    def _rival_writes_before_lock(self, rival: TlsFingerprintStore, host: str) -> Any:
        """Patch ``_locked`` so *rival* records *host* after our lock-free read."""
        real_locked = trust_module._locked
        fired: list[bool] = []

        @contextmanager
        def locked_after_rival_write(p: Path) -> Iterator[None]:
            if not fired:
                fired.append(True)
                with patch.object(trust_module, "_locked", real_locked):
                    rival.get_fingerprint(host, 443)
            with real_locked(p):
                yield

        return patch.object(trust_module, "_locked", locked_after_rival_write)

    def test_write_rereads_under_lock_and_merges(self, tmp_path: Path) -> None:
        path = tmp_path / "tls.json"
        rival = TlsFingerprintStore(path, _fetcher(DER_B))
        with self._rival_writes_before_lock(rival, "other"):
            TlsFingerprintStore(path, _fetcher(DER_A)).get_fingerprint("mine", 443)
        data = json.loads(path.read_text())["hosts"]
        assert set(data) == {"mine:443", "other:443"}
        assert data["other:443"]["sha256"] == hashlib.sha256(DER_B).hexdigest()

    def test_entry_written_by_another_process_is_used_not_refetched(self, tmp_path: Path) -> None:
        path = tmp_path / "tls.json"
        rival = TlsFingerprintStore(path, _fetcher(DER_B))
        fetch = _fetcher(DER_A)
        with self._rival_writes_before_lock(rival, "h"):
            fp = TlsFingerprintStore(path, fetch).get_fingerprint("h", 443)
        assert fp == hashlib.sha256(DER_B).hexdigest()
        fetch.assert_not_called()

    def test_lock_free_read_still_rejects_corrupt_file(self, tmp_path: Path) -> None:
        path = tmp_path / "tls.json"
        path.write_text("{bad")
        with pytest.raises(ValueError, match="Cannot read"):
            TlsFingerprintStore(path, _fetcher()).get_fingerprint("h", 443)
        assert not path.with_name("tls.json.lock").exists()


class TestWindowsRetries:
    """PermissionError is retried on Windows only, with a bounded budget."""

    def test_replace_retries_then_succeeds_on_windows(self, tmp_path: Path) -> None:
        calls = {"n": 0}

        def flaky(src: object, dst: object) -> None:
            calls["n"] += 1
            if calls["n"] <= 2:
                raise PermissionError("busy")

        with (
            patch.object(trust_module, "_IS_WINDOWS", True),
            patch.object(trust_module.time, "sleep") as sleep,
            patch.object(trust_module.os, "replace", side_effect=flaky),
        ):
            _replace_with_retry("a", "b")
        assert calls["n"] == 3
        assert sleep.call_count == 2

    def test_replace_gives_up_after_bounded_attempts_on_windows(self) -> None:
        with (
            patch.object(trust_module, "_IS_WINDOWS", True),
            patch.object(trust_module.time, "sleep") as sleep,
            patch.object(trust_module.os, "replace", side_effect=PermissionError("busy")) as rep,
            pytest.raises(PermissionError),
        ):
            _replace_with_retry("a", "b")
        assert rep.call_count == trust_module._REPLACE_ATTEMPTS
        assert sum(c.args[0] for c in sleep.call_args_list) < 3

    def test_replace_does_not_retry_off_windows(self) -> None:
        with (
            patch.object(trust_module, "_IS_WINDOWS", False),
            patch.object(trust_module.os, "replace", side_effect=PermissionError("no")) as rep,
            pytest.raises(PermissionError),
        ):
            _replace_with_retry("a", "b")
        rep.assert_called_once()

    def test_read_text_retries_on_windows(self, tmp_path: Path) -> None:
        target = tmp_path / "f"
        target.write_text("hello", encoding="utf-8")
        real = Path.read_text
        calls = {"n": 0}

        def flaky(self: Path, *a: Any, **k: Any) -> str:
            calls["n"] += 1
            if calls["n"] <= 2:
                raise PermissionError("busy")
            return real(self, *a, **k)

        with (
            patch.object(trust_module, "_IS_WINDOWS", True),
            patch.object(trust_module.time, "sleep"),
            patch.object(Path, "read_text", flaky),
        ):
            assert _read_text(target) == "hello"
        assert calls["n"] == 3

    def test_read_text_does_not_retry_off_windows(self, tmp_path: Path) -> None:
        with (
            patch.object(trust_module, "_IS_WINDOWS", False),
            patch.object(Path, "read_text", side_effect=PermissionError("no")) as read,
            pytest.raises(PermissionError),
        ):
            _read_text(tmp_path / "f")
        read.assert_called_once()


class TestPinCheck:
    """The adapter fails closed when the pin was not applied to the connection."""

    URL = "https://cluster.example:8443/api"

    def _setup(
        self, tmp_path: Path, connection: object
    ) -> tuple[FingerprintPinningAdapter, requests.PreparedRequest, requests.Response, str]:
        store = TlsFingerprintStore(tmp_path / "tls.json", _fetcher())
        adapter = FingerprintPinningAdapter(store)
        req = requests.Request("GET", self.URL).prepare()
        response = requests.Response()
        response.raw = SimpleNamespace(connection=connection)
        return adapter, req, response, hashlib.sha256(DER_A).hexdigest()

    @pytest.mark.parametrize("kind", ["none", "unset", "other"])
    def test_unapplied_pin_fails_closed(self, tmp_path: Path, kind: str) -> None:
        connection: object = {
            "none": None,
            "unset": SimpleNamespace(assert_fingerprint=None),
            "other": SimpleNamespace(assert_fingerprint="ab" * 32),
        }[kind]
        adapter, req, response, _ = self._setup(tmp_path, connection)
        with (
            patch.object(HTTPAdapter, "send", return_value=response),
            patch.object(requests.Response, "close") as close,
            pytest.raises(PinNotAppliedError) as exc_info,
        ):
            adapter.send(req, verify=False)
        close.assert_called_once()
        assert not isinstance(exc_info.value, requests.exceptions.ConnectionError)
        assert isinstance(exc_info.value, HostIdentityChangedError)
        assert "cluster.example:8443" in str(exc_info.value)
        assert "differs" not in str(exc_info.value)

    def test_missing_connection_attribute_fails_closed(self, tmp_path: Path) -> None:
        adapter, req, response, _ = self._setup(tmp_path, None)
        response.raw = SimpleNamespace()
        with (
            patch.object(HTTPAdapter, "send", return_value=response),
            pytest.raises(PinNotAppliedError),
        ):
            adapter.send(req, verify=False)

    def test_matching_pin_returns_response_case_and_colon_insensitive(self, tmp_path: Path) -> None:
        _, _, _, fp = self._setup(tmp_path, None)
        pairs = ":".join(fp[i : i + 2] for i in range(0, len(fp), 2)).upper()
        adapter, req, response, _ = self._setup(tmp_path, SimpleNamespace(assert_fingerprint=pairs))
        with patch.object(HTTPAdapter, "send", return_value=response):
            assert adapter.send(req, verify=False) is response

    def test_positional_verify_is_checked(self, tmp_path: Path) -> None:
        adapter, req, response, _ = self._setup(tmp_path, None)
        with (
            patch.object(HTTPAdapter, "send", return_value=response),
            pytest.raises(PinNotAppliedError),
        ):
            adapter.send(req, False, None, False)

    def test_verify_true_and_http_are_untouched(self, tmp_path: Path) -> None:
        adapter, req, response, _ = self._setup(tmp_path, None)
        http_req = requests.Request("GET", "http://cluster.example/api").prepare()
        with patch.object(HTTPAdapter, "send", return_value=response):
            assert adapter.send(req, verify=True) is response
            assert adapter.send(req, False, None, "/ca.pem") is response
            assert adapter.send(req) is response
            assert adapter.send(http_req, verify=False) is response

    def test_bypassed_pool_key_attributes_is_detected(self, tmp_path: Path) -> None:
        """An HTTP stack that never applies the pin (older requests) is refused."""
        adapter, req, response, _ = self._setup(tmp_path, SimpleNamespace(assert_fingerprint=None))
        unpinned = HTTPAdapter.build_connection_pool_key_attributes
        with (
            patch.object(
                FingerprintPinningAdapter, "build_connection_pool_key_attributes", unpinned
            ),
            patch.object(HTTPAdapter, "send", return_value=response),
            pytest.raises(PinNotAppliedError),
        ):
            adapter.send(req, verify=False)
