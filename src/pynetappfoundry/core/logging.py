"""Logging configuration module."""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from pynetappfoundry.core.fs import ensure_parent


class _LazyDirFileHandler(logging.FileHandler):
    """File handler that opens the file, and creates its directory, on first record."""

    def __init__(self, filename: Path) -> None:
        super().__init__(filename, delay=True)

    def _open(self) -> Any:
        ensure_parent(self.baseFilename)
        return super()._open()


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
    # The file handler will capture DEBUG messages for pynetappfoundry
    root_logger.setLevel(logging.DEBUG)

    log_dir = Path(os.getcwd()) / "data" / script_name / "logs"

    # create a formatter
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")

    # add a file handler only - console output is handled by Rich
    log_file = log_dir / datetime.now().strftime(f"{script_name}_%Y-%m-%d_%H-%M-%S.log")
    file_handler = _LazyDirFileHandler(log_file)
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.DEBUG)
    root_logger.addHandler(file_handler)

    return root_logger, log_file
