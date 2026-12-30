"""NetApp Foundry - ONTAP administration library and CLI tools."""

# Apply third-party perf patches before importing any Pydantic models so the
# patches are in place during every model_validate call. See _perf_patches.py
# for details. Tracked in issue #728. This import must stay eager and first: a
# lazy import would not apply the patches until something used the name. The
# imports below are lazy; see ADR-0046 (docs/decisions/).
import pynetappfoundry._perf_patches  # noqa: F401  # imported for its patching side effect
from pynetappfoundry._version import __version__
lazy from pynetappfoundry.clients.aiqum.api import AIQUMAPIClient
lazy from pynetappfoundry.clients.dii.api import DIIAPIClient
lazy from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
lazy from pynetappfoundry.clients.ontap.cli import ONTAPCLI, CLICommandError
lazy from pynetappfoundry.clients.openapi import APIWrapper
lazy from pynetappfoundry.core.config import Config, ConfigurationError
lazy from pynetappfoundry.core.logging import setup_logger
lazy from pynetappfoundry.db.azevents import AzEventsDB
lazy from pynetappfoundry.db.ems import EmsEventsDB
lazy from pynetappfoundry.db.metrics import MetricDB

__all__ = [
    "ONTAPCLI",
    "AIQUMAPIClient",
    "APIWrapper",
    "AzEventsDB",
    "CLICommandError",
    "Config",
    "ConfigurationError",
    "DIIAPIClient",
    "EmsEventsDB",
    "MetricDB",
    "ONTAPAPIClient",
    "__version__",
    "setup_logger",
]
