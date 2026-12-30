"""Data-building for the HTML report: what the tree shows, before any markup.

``read_html_cluster`` reads one cluster through the data source, ``html_cloud_info`` shapes its
cloud details and ``build_html_tree`` nests the clusters by location.  The command in
``pynetappfoundry.cli.commands.reports.html`` renders the result.  Nothing here imports the CLI
or a rendering library; the command passes a debug callback where a message is wanted.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pynetappfoundry.data.source import DataSource
lazy from pynetappfoundry.core.cluster_platform import cluster_platform
lazy from pynetappfoundry.reports._hierarchy import location, nest
lazy from pynetappfoundry.reports.cloud_source import cli_cloud_gaps

if TYPE_CHECKING:
    from pynetappfoundry.cache.occm_cloud_metadata import ConsoleWorkingEnvironmentLinks
    from pynetappfoundry.core.cluster_entry import ClusterEntry
    from pynetappfoundry.core.config import Config
    from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
    from pynetappfoundry.models.ontap.cluster.model import OntapCluster
    from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
    from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
    from pynetappfoundry.models.ontap.protocols.cifs.services.model import OntapCifsService
    from pynetappfoundry.models.ontap.svm.svms.model import OntapSvm
    from pynetappfoundry.reports.cloud_source import ReportCloudSource

SOURCE_LABELS: dict[str, str] = {
    "occm": "Console (OCCM cache)",
    "cli": "ONTAP CLI",
    "none": "",
}


@dataclass
class HtmlClusterRecord:
    """Everything the HTML report reads from one cluster."""

    management_ip: str
    cluster_info: OntapCluster | None = None
    cluster_traits: ClusterTraits | None = None
    nodes: list[OntapNodeResponse] = field(default_factory=list)
    svms: list[OntapSvm] = field(default_factory=list)
    cifs_services: list[OntapCifsService] = field(default_factory=list)
    lif_home_node_by_uuid: dict[str, str] = field(default_factory=dict)
    #: What the cache or a live fetch could not read or know to be complete (#1353).
    problems: list[str] = field(default_factory=list)


@dataclass
class HtmlCloudInfo:
    """One cluster's cloud section: per-node metadata plus the cluster-level fields."""

    metadata: list[CloudMetadata] = field(default_factory=list)
    by_node: dict[str, CloudMetadata] = field(default_factory=dict)
    provider: str = ""
    account_id: str = ""
    resource_group_name: str = ""
    region: str = ""
    resource_group_link: str = ""
    source_label: str = ""
    console: ConsoleWorkingEnvironmentLinks | None = None
    problems: list[str] = field(default_factory=list)


def read_html_cluster(
    config: Config,
    name: str,
    ip: str,
    *,
    data_source_factory: Callable[[Config], Any] = DataSource,
) -> HtmlClusterRecord:
    """Read one cluster's cluster, traits, nodes, SVMs, CIFS services and LIF home nodes.

    Args:
        config: Configuration passed to the data source.
        name: Cluster name.
        ip: Management IP, stored on the record.
        data_source_factory: Builds the data source from ``config``.

    Raises:
        Exception: Whatever the data source raises; the caller decides how to report it.
    """
    from pynetappfoundry.models.ontap.cluster.model import OntapCluster
    from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
    from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
    from pynetappfoundry.models.ontap.network.ip.interfaces.model import OntapIpInterface
    from pynetappfoundry.models.ontap.protocols.cifs.services.model import OntapCifsService
    from pynetappfoundry.models.ontap.svm.svms.model import OntapSvm

    ds = data_source_factory(config)
    record = HtmlClusterRecord(management_ip=ip)
    record.cluster_info = ds.query(OntapCluster, cluster=name, source="auto").first()
    record.cluster_traits = ds.query(ClusterTraits, cluster=name, source="auto").first()
    record.nodes = list(ds.query(OntapNodeResponse, cluster=name, source="auto"))
    record.svms = list(ds.query(OntapSvm, cluster=name, source="auto"))
    record.cifs_services = list(ds.query(OntapCifsService, cluster=name, source="auto"))
    for iface in list(ds.query(OntapIpInterface, cluster=name, source="auto")):
        if not iface.uuid:
            continue
        home_node_name = iface.location.home_node.name
        if not home_node_name:
            continue
        record.lif_home_node_by_uuid[iface.uuid] = home_node_name
    record.problems = list(dict.fromkeys(p.describe() for p in ds.problems_for(name)))
    return record


def html_cloud_info(
    name: str,
    entry: ClusterEntry | None,
    *,
    nodes: list[OntapNodeResponse],
    traits: ClusterTraits | None,
    cloud_source: ReportCloudSource | None,
    debug: Callable[[str], None] | None = None,
) -> HtmlCloudInfo | None:
    """Shape one cluster's cloud details, or ``None`` when there is no entry to ask.

    Gated on the cluster being a cloud cluster so on-prem clusters do not trigger the lazy
    ``ontap.cloud`` fetch, which falls through to ``virtual-machine instance show`` over SSH
    and takes a 10s connect timeout against on-prem clusters without an SSH management
    service (#547).

    Args:
        name: Cluster name.
        entry: The cluster's entry with lazy cache accessors.
        nodes: The cluster's nodes.
        traits: The cluster's traits, if cached.
        cloud_source: Picks OCCM or CLI details; ``None`` keeps the CLI-only path.
        debug: Receives the skip message for a non-cloud cluster on the CLI-only path.
    """
    if not entry:
        return None
    info = HtmlCloudInfo()
    is_cloud = cluster_platform(nodes, traits).is_cloud
    if cloud_source is not None:
        details = cloud_source.details(
            name,
            is_cloud=is_cloud,
            node_names=[n.name for n in nodes],
            entry=entry,
        )
        info.console = details.console
        info.problems = list(details.problems)
        cloud_metadata = details.metadata
        info.source_label = SOURCE_LABELS[details.source]
    else:
        if not is_cloud:
            if debug is not None:
                debug(f"Skipping cloud metadata for non-cloud cluster {name}")
            return info
        ontap = entry.ontap
        info.problems = list(cli_cloud_gaps(entry))
        if not ontap or not ontap.cloud:
            return info
        cloud_metadata = list(ontap.cloud)
    if not cloud_metadata:
        return info

    info.metadata = cloud_metadata
    info.by_node = {cm.node: cm for cm in cloud_metadata}
    first_cloud = cloud_metadata[0]
    info.provider = cluster_platform(nodes, traits, cloud_metadata).provider
    info.account_id = first_cloud.account_id
    info.resource_group_name = first_cloud.resource_group_name
    info.region = first_cloud.region
    info.resource_group_link = first_cloud.resource_group_link
    return info


def _field(entry: Any, key: str) -> Any:
    if isinstance(entry, Mapping):
        return entry.get(key, "")
    return getattr(entry, key, "")


def active_element_class(entry: Any) -> str:
    """Return the CSS class the "Go to Active" buttons use, or ``""`` for a non-active cluster.

    Args:
        entry: A cluster mapping or an object with ``tags`` and the location attributes.
    """
    tags = _field(entry, "tags")
    if not tags or "active" not in tags:
        return ""
    subapp = _field(entry, "subapp")
    ele_class = (
        f"{_field(entry, 'div')}-{_field(entry, 'bu')}-{_field(entry, 'app')}"
        f"-{_field(entry, 'env')}{f'-{subapp}' if subapp else ''}"
    )
    return ele_class.replace("&", "").replace("/", "")


def build_html_tree[T](clusters: Iterable[tuple[str, T]]) -> dict[str, dict[str, Any]]:
    """Nest clusters div -> bu -> app -> env -> subapp -> cloud -> region -> name.

    Args:
        clusters: ``(name, cluster)`` pairs; each cluster carries its location as attributes
            or mapping keys.
    """
    divisions: dict[str, dict[str, Any]] = {}
    for name, cluster in clusters:
        region: dict[str, T] = nest(divisions, location(cluster), dict)
        region[name] = cluster
    return divisions
