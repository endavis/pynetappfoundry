"""ONTAP client modules."""

lazy from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
lazy from pynetappfoundry.clients.ontap.cli import ONTAPCLI, CLICommandError, CLITimeoutError
lazy from pynetappfoundry.clients.ontap.spi import (
    SpiClient,
    SpiDownload,
    SpiEntry,
    SpiError,
    SpiHTTPError,
    SpiPathError,
)

__all__ = [
    "ONTAPCLI",
    "CLICommandError",
    "CLITimeoutError",
    "ONTAPAPIClient",
    "SpiClient",
    "SpiDownload",
    "SpiEntry",
    "SpiError",
    "SpiHTTPError",
    "SpiPathError",
]
