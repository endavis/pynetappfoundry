"""CLI command groups."""

# These imports stay eager. Each name is also the name of a submodule, and
# importing the submodule sets the package attribute to the module. A lazy name
# would then be replaced by the module instead of the click group. See ADR-0046.
from pynetappfoundry.cli.commands.cifs import cifs
from pynetappfoundry.cli.commands.cluster import cluster
from pynetappfoundry.cli.commands.events import events
from pynetappfoundry.cli.commands.licenses import licenses
from pynetappfoundry.cli.commands.metrics import metrics
from pynetappfoundry.cli.commands.reports import reports
from pynetappfoundry.cli.commands.utils import utils

__all__ = ["cifs", "cluster", "events", "licenses", "metrics", "reports", "utils"]
