"""One answer to "what kind of cluster is this" and "what kind of license is this".

The reports, the Azure events collector and the license commands each used to work this
out for themselves and disagreed (#945). This module is the single source.

The ONTAP models are imported lazily: a top-level import would load them at `nf --help`
start-up (#960).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
    from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
    from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits

LICENSE_BYOL = "ONTAP BYOL"
LICENSE_CLOUD_CAPACITY = "ONTAP Cloud Capacity"
LICENSE_DATA_TIERING = "Data Tiering"
LICENSE_SELECT = "ONTAP Select"

# Licenses that expire on a short cycle, so `licenses check` looks at them sooner.
SHORT_CHECK_LICENSE_TYPES = frozenset({LICENSE_CLOUD_CAPACITY, LICENSE_DATA_TIERING})

_SERIAL_PREFIX_TYPES: tuple[tuple[str, str], ...] = (
    ("9092", LICENSE_CLOUD_CAPACITY),
    ("2265", LICENSE_DATA_TIERING),
    ("3200", LICENSE_SELECT),
)


def license_type(serial_number: str) -> str:
    """Return the license type label for a license serial number."""
    for prefix, label in _SERIAL_PREFIX_TYPES:
        if serial_number.startswith(prefix):
            return label
    return LICENSE_BYOL


@dataclass(frozen=True)
class ClusterPlatform:
    """Whether a cluster is cloud or on-prem, and whether it is an HA pair."""

    is_cloud: bool
    is_ha: bool
    node_count: int
    provider: str

    @property
    def cluster_type(self) -> str:
        """Return ``CVO``, ``CVO HA``, ``On-prem`` or ``On-prem HA``."""
        if self.is_cloud:
            return "CVO HA" if self.is_ha else "CVO"
        return "On-prem HA" if self.is_ha else "On-prem"


def cluster_platform(
    nodes: Sequence[OntapNodeResponse],
    traits: ClusterTraits | None = None,
    cloud: Sequence[CloudMetadata] = (),
) -> ClusterPlatform:
    """Answer cloud/HA/node count/provider for one cluster.

    ``is_cloud`` is the cached trait when *traits* is given, else it is computed from the
    nodes. ``is_ha`` is whether there is more than one node, falling back to the trait
    when no nodes were collected. ``provider`` is the first cloud record's provider.
    """
    if traits is not None:
        is_cloud = traits.is_cloud
    else:
        from pynetappfoundry.cache.ontap.cluster.traits.mapping import compute_is_cloud
        from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits

        is_cloud = compute_is_cloud(ClusterTraits(), {"OntapNodeResponse": list(nodes)}).is_cloud
    fallback_ha = traits.is_ha if traits is not None else False
    is_ha = len(nodes) > 1 if nodes else fallback_ha
    return ClusterPlatform(
        is_cloud=is_cloud,
        is_ha=is_ha,
        node_count=len(nodes),
        provider=cloud[0].provider if cloud else "",
    )
