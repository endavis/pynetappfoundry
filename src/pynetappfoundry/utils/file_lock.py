"""A cross-process file lock built on the standard library only.

:class:`FileLock` serializes a read-modify-write of a shared file (the rotating
Digital Advisor tokens today, the host trust store later) between ``nf``
processes.

* **POSIX** uses ``fcntl.flock``; **Windows** uses ``msvcrt.locking`` on the
  first byte of the lock file.
* The lock belongs to the open file, so the operating system drops it when the
  holder exits, crashes or is killed. A lock file left on disk is therefore never
  a stale lock: only the file's contents are not what is locked, the kernel
  state is.
* Acquiring polls without blocking and gives up after ``timeout`` seconds with a
  :class:`FileLockTimeoutError` that names the lock file.
* Two :class:`FileLock` objects on one path exclude each other, also inside one
  process, because each opens its own descriptor.
"""

from __future__ import annotations

import errno
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import TracebackType

if sys.platform == "win32":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        """Try to lock byte 0 without blocking; return False if another holder has it."""
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EDEADLK, errno.EAGAIN):
                return False
            raise
        return True

    def _unlock(fd: int) -> None:
        """Release the byte lock."""
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        """Try to take the exclusive lock without blocking; False if another holder has it."""
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EAGAIN):
                return False
            raise
        return True

    def _unlock(fd: int) -> None:
        """Release the lock."""
        fcntl.flock(fd, fcntl.LOCK_UN)


class FileLockTimeoutError(TimeoutError):
    """The lock was not free within the timeout.

    Attributes:
        path: The lock file.
        timeout: The wait that ran out, in seconds.
    """

    def __init__(self, path: Path, timeout: float) -> None:
        super().__init__(
            f"could not lock {path} within {timeout:g} seconds; another process holds it"
        )
        self.path = path
        self.timeout = timeout


class FileLock:
    """An exclusive lock on ``path``, used as a context manager.

    The lock file is created (with its parent directories, mode 0600) if it is
    missing and is left in place on release; the file holds no data.

    Args:
        path: The lock file.
        timeout: Seconds to wait for the lock before raising :class:`FileLockTimeoutError`.
        poll_interval: Seconds between attempts.
        clock: Monotonic clock (tests inject a fake one).
        sleep: Sleep function (tests inject a fake one).
    """

    def __init__(
        self,
        path: Path,
        *,
        timeout: float = 30.0,
        poll_interval: float = 0.05,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.path = path
        self.timeout = timeout
        self._poll = poll_interval
        self._clock = clock
        self._sleep = sleep
        self._fd: int | None = None

    def acquire(self) -> None:
        """Take the lock, waiting up to ``timeout`` seconds.

        Raises:
            RuntimeError: If this object already holds the lock.
            FileLockTimeoutError: If the lock is still held elsewhere at the deadline.
            OSError: If the lock file cannot be opened or locked.
        """
        if self._fd is not None:
            raise RuntimeError(f"lock {self.path} is already held by this object")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        deadline = self._clock() + self.timeout
        try:
            while not _try_lock(fd):
                if self._clock() >= deadline:
                    raise FileLockTimeoutError(self.path, self.timeout)
                self._sleep(self._poll)
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd

    def release(self) -> None:
        """Drop the lock; a no-op when it is not held."""
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            _unlock(fd)
        finally:
            os.close(fd)

    def __enter__(self) -> FileLock:
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()
