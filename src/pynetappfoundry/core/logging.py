"""Logging configuration module."""

from __future__ import annotations

import logging
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

lazy from pynetappfoundry.core.fs import ensure_parent

REDACTED = "***REDACTED***"
_KEEP_LOGS = 20
_POSIX = sys.platform != "win32"

# Keys whose values are credentials: stored inventory secrets (enc, rw_enc) and
# anything named like a password, secret, token or key.
_SECRET_NAMES = "password|passwd|secret|token|api_?key|authorization|private_key"  # nosec B105 # key-name regex, not a credential
_SECRET_KEY = rf"(?:rw_enc|enc|[\w-]*(?:{_SECRET_NAMES})[\w-]*)"
# 'key': 'value' / "key": "value" (dict reprs and JSON bodies)
_QUOTED_PAIR = re.compile(
    rf"""(?P<k>(?P<q>['"])(?:{_SECRET_KEY})(?P=q)\s*:\s*)(?P<v>(?P<vq>['"])(?:\\.|(?!(?P=vq)).)*(?P=vq))""",
    re.IGNORECASE,
)
# key=value / key: value, up to whitespace or a delimiter
_BARE_PAIR = re.compile(
    rf"(?P<k>\b(?:{_SECRET_KEY})\s*[=:]\s*)(?P<v>[^\s,;&'\")}}\]]+)", re.IGNORECASE
)
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+")

_verbose = False


def set_verbose_logging(enabled: bool) -> None:
    """Allow (``--debug``) or forbid (default) logging of response bodies."""
    global _verbose
    _verbose = enabled


def verbose_logging() -> bool:
    """Return True when ``--debug`` asked for response bodies in the log."""
    return _verbose


def redact(text: str) -> str:
    """Mask credential values in a log message."""
    text = _BEARER.sub(lambda m: f"{m.group(1)} {REDACTED}", text)
    text = _QUOTED_PAIR.sub(lambda m: f"{m['k']}{m['vq']}{REDACTED}{m['vq']}", text)
    return _BARE_PAIR.sub(lambda m: f"{m['k']}{REDACTED}", text)


class RedactingFilter(logging.Filter):
    """Mask credential values in every record before a handler formats it."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = redact(record.getMessage())
        record.msg = message
        record.args = None
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


class _LazyDirFileHandler(logging.FileHandler):
    """File handler that opens the file, and creates its directory, on first record.

    On POSIX the directory is 0700 and the file 0600, and only the newest
    ``_KEEP_LOGS`` files of the command are kept.
    """

    def __init__(self, filename: Path) -> None:
        super().__init__(filename, delay=True)

    def _open(self) -> Any:
        path = ensure_parent(self.baseFilename)
        if _POSIX:
            path.parent.chmod(0o700)
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600))
            path.chmod(0o600)
            self._prune(path)
        return super()._open()

    @staticmethod
    def _prune(path: Path) -> None:
        old = sorted(path.parent.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in old[_KEEP_LOGS:]:
            if stale != path:
                stale.unlink(missing_ok=True)


def setup_logger(script_name: str) -> tuple[logging.Logger, Path]:
    """Set up logging for a script with file handler only.

    Console output is handled by Rich via cli/utils.py print functions.
    This logger only writes to file for debugging and audit purposes.

    Args:
        script_name: Name of the script (used for log directory and file naming).

    Returns:
        Tuple of (configured root logger, path to log file).
    """
    root_logger = logging.getLogger()
    # Don't set root logger to DEBUG - some libraries (netapp_ontap) crash
    # The file handler is INFO unless --debug
    root_logger.setLevel(logging.DEBUG)

    log_dir = Path(os.getcwd()) / "data" / script_name / "logs"

    # create a formatter
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")

    # add a file handler only - console output is handled by Rich
    log_file = log_dir / datetime.now().strftime(f"{script_name}_%Y-%m-%d_%H-%M-%S.log")
    file_handler = _LazyDirFileHandler(log_file)
    file_handler.setFormatter(formatter)
    # INFO by default; --debug raises the handler to DEBUG (cli/decorators.py).
    file_handler.setLevel(logging.INFO)
    file_handler.addFilter(RedactingFilter())
    root_logger.addHandler(file_handler)

    return root_logger, log_file
