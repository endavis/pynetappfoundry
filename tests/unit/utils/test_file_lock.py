"""Tests for the cross-process FileLock (#1326)."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from pynetappfoundry.utils.file_lock import FileLock, FileLockTimeoutError


class _FakeTime:
    """A clock whose sleep advances it, so a timeout takes no real time."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps = 0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps += 1
        self.now += seconds


def _fake_lock(path: Path, fake: _FakeTime, timeout: float = 1.0) -> FileLock:
    return FileLock(path, timeout=timeout, poll_interval=0.25, clock=fake.clock, sleep=fake.sleep)


def test_second_lock_on_one_path_times_out_naming_the_path(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    fake = _FakeTime()
    with FileLock(path), pytest.raises(FileLockTimeoutError) as excinfo:
        _fake_lock(path, fake).acquire()
    assert str(path) in str(excinfo.value)
    assert excinfo.value.path == path
    assert excinfo.value.timeout == 1.0
    assert fake.sleeps >= 1
    assert isinstance(excinfo.value, TimeoutError)


def test_release_lets_the_next_acquire(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    first = FileLock(path)
    first.acquire()
    first.release()
    with _fake_lock(path, _FakeTime()):
        pass


def test_reuse_after_release(tmp_path: Path) -> None:
    lock = FileLock(tmp_path / "x.lock")
    with lock:
        pass
    with lock:
        pass
    lock.release()  # releasing a released lock is a no-op


def test_double_acquire_raises(tmp_path: Path) -> None:
    lock = FileLock(tmp_path / "x.lock")
    with lock, pytest.raises(RuntimeError, match="already held"):
        lock.acquire()


def test_creates_parent_directories(tmp_path: Path) -> None:
    path = tmp_path / "a" / "b" / "x.lock"
    with FileLock(path):
        assert path.is_file()


def test_failed_acquire_leaves_holder_intact(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    with FileLock(path):
        with pytest.raises(FileLockTimeoutError):
            _fake_lock(path, _FakeTime()).acquire()
        with pytest.raises(FileLockTimeoutError):
            _fake_lock(path, _FakeTime()).acquire()


_HOLDER_CRASH = textwrap.dedent(
    """
    import os, sys
    from pathlib import Path
    from pynetappfoundry.utils.file_lock import FileLock
    FileLock(Path(sys.argv[1])).acquire()
    os._exit(1)
    """
)

_HOLDER_WAIT = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    from pynetappfoundry.utils.file_lock import FileLock
    FileLock(Path(sys.argv[1])).acquire()
    print("held", flush=True)
    sys.stdin.readline()
    """
)


def test_lock_is_free_after_the_holder_crashes(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    proc = subprocess.run([sys.executable, "-c", _HOLDER_CRASH, str(path)], check=False, timeout=60)
    assert proc.returncode == 1
    assert path.exists()  # the file is left behind, and is not a stale lock
    with _fake_lock(path, _FakeTime(), timeout=0.0):
        pass


def test_lock_held_by_another_process_times_out(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    proc = subprocess.Popen(
        [sys.executable, "-c", _HOLDER_WAIT, str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "held"
        with pytest.raises(FileLockTimeoutError):
            _fake_lock(path, _FakeTime()).acquire()
    finally:
        assert proc.stdin is not None
        proc.stdin.write("\n")
        proc.stdin.close()
        proc.wait(timeout=60)
        assert proc.stdout is not None
        proc.stdout.close()
    with _fake_lock(path, _FakeTime(), timeout=0.0):
        pass
