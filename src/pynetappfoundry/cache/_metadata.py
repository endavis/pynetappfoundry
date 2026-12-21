"""Cross-cutting metadata models -- top-level container and relationships.

These models don't map to a single ONTAP REST API URL path.
CachedClusterMetadata is the root container.
"""

from __future__ import annotations

import warnings
from datetime import datetime
from functools import cached_property
from typing import ClassVar

from pydantic import BaseModel, Field

from pynetappfoundry.cache._base import (
    METADATA_SCHEMA_VERSION,
    CacheModel,
    HasUUID,
    _utcnow,
)
from pynetappfoundry.models.console_types import Connector, Folder, Organization, Project
from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
from pynetappfoundry.models.ontap.cluster.licensing.licenses.model import (
    OntapLicensePackageResponse,
)
from pynetappfoundry.models.ontap.cluster.mediators.model import OntapMediatorResponse
from pynetappfoundry.models.ontap.cluster.model import OntapCluster
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.models.ontap.network.model import NetworkInfo
from pynetappfoundry.models.ontap.protocols.model import ProtocolsInfo
from pynetappfoundry.models.ontap.snapmirror.relationships.model import (
    OntapSnapmirrorRelationship,
)
from pynetappfoundry.models.ontap.storage.model import StorageInfo
from pynetappfoundry.models.ontap.svm.peers.model import OntapSvmPeer


class ConsoleInfo(CacheModel):
    """Console SaaS data cached for the cluster's owning org."""

    organization: Organization | None = None
    folder: Folder | None = None
    project: Project | None = None
    connector: Connector | None = None


class RelationshipsInfo(CacheModel):
    """Cluster relationships information.

    Contains SnapMirror, cluster peering, and SVM peering info.
    """

    snapmirror_destinations: list[OntapSnapmirrorRelationship] = Field(default_factory=list)
    cluster_peers: list[OntapClusterPeer] = Field(default_factory=list)
    svm_peers: list[OntapSvmPeer] = Field(default_factory=list)


# Deferred import to avoid circular reference -- OntapClusterPeer used above in a
# forward-reference string annotation, resolved here after the class body.
from pynetappfoundry.models.ontap.cluster.peers.model import OntapClusterPeer  # noqa: E402  # deferred to avoid a circular import

RelationshipsInfo.model_rebuild()


class CachedClusterMetadata(CacheModel):
    """Complete cached metadata for a cluster.

    This is the top-level model containing all cached data categories.

    Schema Version History:
        3.0 - ``cluster`` is the generated ``OntapCluster`` (nested API shape)
              instead of the flat ``ClusterInfo``; ``is_ha`` / ``is_cloud``
              live only on ``cluster_traits`` (#967, ADR-0024). Breaking:
              2.x snapshots are no longer loadable
        2.2 - Added cluster_traits (computed is_ha / is_cloud, ADR-0024);
              cluster keeps its own is_ha / is_cloud fields
        2.1 - Added storage.svm_web_services (SVM web services from the
              private CLI passthrough, #866)
        2.0 - Renamed cache fields to match the ONTAP REST URL hierarchy:
              network.lifs -> network.ip_interfaces,
              network.broadcast_domains -> network.ethernet_broadcast_domains,
              network.subnets -> network.ip_subnets,
              protocols.export_policies -> protocols.nfs_export_policies
        1.0 - Initial schema with comprehensive model coverage

    Note: The cache_version field tracks the schema version of the stored data.
    When loading historical snapshots, use is_schema_compatible() to verify
    the snapshot can be safely deserialized with the current model.
    """

    # Current schema version constant for reference
    CURRENT_SCHEMA_VERSION: ClassVar[str] = METADATA_SCHEMA_VERSION

    # Cache metadata
    cluster_name: str
    cached_at: datetime = Field(default_factory=_utcnow)
    cache_version: str = METADATA_SCHEMA_VERSION

    # Data categories
    cloud: list[CloudMetadata] = Field(default_factory=list)
    cluster: OntapCluster = Field(default_factory=OntapCluster)
    cluster_traits: ClusterTraits = Field(default_factory=ClusterTraits)
    nodes: list[OntapNodeResponse] = Field(default_factory=list)
    network: NetworkInfo = Field(default_factory=NetworkInfo)
    storage: StorageInfo = Field(default_factory=StorageInfo)
    license_packages: list[OntapLicensePackageResponse] = Field(default_factory=list)
    mediator: OntapMediatorResponse = Field(default_factory=OntapMediatorResponse)
    relationships: RelationshipsInfo = Field(default_factory=RelationshipsInfo)
    protocols: ProtocolsInfo = Field(default_factory=ProtocolsInfo)
    console: ConsoleInfo = Field(default_factory=ConsoleInfo)

    def is_stale(self, ttl_days: int = 30) -> bool:
        """Check if the cache is stale based on TTL.

        Args:
            ttl_days: Number of days before cache is considered stale.

        Returns:
            True if cache is older than ttl_days.
        """
        age = _utcnow() - self.cached_at
        return age.days > ttl_days

    def to_flat_dict(self) -> dict[str, str | int | bool | None]:
        """Convert to flat dictionary for merging with cluster config.

        For cloud metadata, uses the first node's data if available.

        Returns:
            Flat dictionary with selected commonly-used fields.
        """
        # Use first node's cloud data if available
        first_cloud = self.cloud[0] if self.cloud else CloudMetadata()
        return {
            # Cloud metadata (from first node)
            "instance_id": first_cloud.instance_id,
            "provider": first_cloud.provider,
            "region": first_cloud.region or first_cloud.availability_zone,
            "instance_type": first_cloud.instance_type,
            "availability_zone": first_cloud.availability_zone,
            # Cluster info
            "cluster_uuid": self.cluster.uuid,
            "ontap_version": self.cluster.version.full,
            "version_generation": str(self.cluster.version.generation),
            # Cache metadata
            "_cached_at": self.cached_at.isoformat(),
            "_cache_version": self.cache_version,
        }

    @property
    def uuid_index(self) -> dict[str, HasUUID]:
        """Return the flat UUID -> object index.

        .. deprecated::
            Removal is tracked in #1379. Resolve cross-cache clusters with
            ``ClusterResolver`` (``cache/cluster_resolver.py``; ADR-0032,
            LINK_RULES linking table) instead.

        Returns:
            Dictionary mapping UUID strings to their corresponding model objects.
        """
        warnings.warn(
            "CachedClusterMetadata.uuid_index is deprecated and will be removed "
            "(tracked in #1379); resolve cross-cache clusters with ClusterResolver "
            "(ADR-0032, LINK_RULES linking table)",
            DeprecationWarning,
            stacklevel=2,
        )
        return self._uuid_index

    @cached_property
    def _uuid_index(self) -> dict[str, HasUUID]:
        """Build a flat UUID -> object index across all cached object types.

        Discovers UUID-bearing objects via introspection: walks all model fields
        on this instance and nested BaseModel containers, indexing any list item
        that satisfies the HasUUID protocol.

        Built lazily on first access and cached for the lifetime of this object.
        Objects with empty uuid strings are excluded.

        Returns:
            Dictionary mapping UUID strings to their corresponding model objects.
        """
        index: dict[str, HasUUID] = {}
        for field_name in type(self).model_fields:
            value = getattr(self, field_name)
            if isinstance(value, list):
                self._index_list(value, index)
            elif isinstance(value, BaseModel):
                for nested_name in type(value).model_fields:
                    nested_value = getattr(value, nested_name)
                    if isinstance(nested_value, list):
                        self._index_list(nested_value, index)
        return index

    @staticmethod
    def _index_list(items: list[object], index: dict[str, HasUUID]) -> None:
        """Add HasUUID items from a list to the index."""
        for item in items:
            if isinstance(item, HasUUID) and item.uuid:
                index[item.uuid] = item
