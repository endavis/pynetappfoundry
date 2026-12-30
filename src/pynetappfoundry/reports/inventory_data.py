"""Data-building for the inventory report: one positional row per cluster, before any sheet.

``build_inventory_rows`` reads each cluster through the data source and returns the rows in the
column order of ``HEADERS`` (nodes after the second add trailing cells, see ``extra_node_headers``).
Link cells are ``(display, url)`` tuples.  The command in
``pynetappfoundry.cli.commands.reports.inventory`` writes the workbook.  Nothing here imports the
CLI or a rendering library.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from pynetappfoundry.data.source import DataSource
from pynetappfoundry.utils.console_links import (
    CONSOLE_UI_BASE_URL,
    build_console_agent_edit_link,
)
lazy from pynetappfoundry.core.cluster_platform import cluster_platform
lazy from pynetappfoundry.core.error_summary import summarize_error
lazy from pynetappfoundry.reports.cloud_source import CloudDetails, cli_cloud_gaps

if TYPE_CHECKING:
    from pynetappfoundry.cache.occm_cloud_metadata import ConsoleWorkingEnvironmentLinks
    from pynetappfoundry.core.cluster_entry import ClusterEntry
    from pynetappfoundry.core.config import Config
    from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
    from pynetappfoundry.models.ontap.cluster.licensing.licenses import (
        OntapLicensePackageResponse,
    )
    from pynetappfoundry.models.ontap.cluster.model import OntapCluster
    from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
    from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
    from pynetappfoundry.reports.cloud_source import ReportCloudSource

# Maps cloud provider region codes to human-readable site names.
REGION_TO_SITE: dict[str, str] = {
    # Azure
    "centralus": "Central",
    "eastus": "East 1",
    "eastus2": "East 2",
    "northcentralus": "North Central",
    "southcentralus": "South Central",
    "westus": "West 1",
    "westus2": "West 2",
    "westus3": "West 3",
    "westeurope": "West Europe",
    "northeurope": "North Europe",
    "uksouth": "UK South",
    "ukwest": "UK West",
    # AWS
    "us-east-1": "East 1",
    "us-east-2": "East 2",
    "us-west-1": "West 1",
    "us-west-2": "West 2",
    "eu-west-1": "Ireland",
    "eu-west-2": "London",
    "eu-central-1": "Frankfurt",
    "ap-southeast-1": "Singapore",
    "ap-southeast-2": "Sydney",
    "ap-northeast-1": "Tokyo",
}

HEADERS = [
    "Name",
    "Division",
    "Application/ Business Unit",
    "Environment",
    "Contacts",
    "Notes",
    "Site",
    "Version",
    "Cloud Location",
    "Type",
    "License Expiration",
    "Subscription Name",
    "Resource Group Name",
    "Subscription ID",
    "Cluster Management IP",
    "System Manager",
    "BlueXP (NetApp Console) Connector IP",
    "BlueXP (NetApp Console) Name",
    "System ID",
    "Deployment Server",
    "New OCUM IP",
    "VM SKU Type",
    "Node-1 Name",
    "Node1 IP",
    "Node 1 Serial",
    "Node-2 Name",
    "Node2 IP",
    "Node 2 Serial",
    "Application Mapping",
    "Storage Account",
    "VM Names",
    "Load-Balancers",
    "Remark",
    "NetApp Console Agent",
    "Console Working Environment",
    "Console Volumes",
    "Console Aggregates",
    "Console System Manager",
]


def node_mgmt_ip(node: OntapNodeResponse) -> str:
    """Return the management IP for a node, falling back to management_interfaces list."""
    ip = node.management_interface.ip.address
    if not ip:
        for iface in node.management_interfaces:
            if iface.ip.address:
                return iface.ip.address
    return ip or ""


def license_expiration(licenses: list[OntapLicensePackageResponse]) -> str:
    """Return earliest non-empty expiry date across all license packages, or blank."""
    earliest: str = ""
    for pkg in licenses:
        for lic in pkg.licenses:
            exp = lic.expiry_time
            if exp and (not earliest or exp < earliest):
                earliest = exp
    return earliest


def short_version(ontap_version: str) -> str:
    """Extract short version like '9.16.1P3' from full ONTAP version string."""
    match = re.search(r"(\d+\.\d+\.\d+\w*)", ontap_version)
    return match.group(1) if match else ontap_version


_ONPREM_PLATFORM = re.compile(r"^(FAS|AFF|ASA)", re.IGNORECASE)
# ONTAP Select nodes report a model such as ``FDvM300`` (read from a live cluster, #1439), not the
# word "select".
_SELECT_MODEL_PREFIX = "fdvm"


def cloud_type(traits: ClusterTraits | None, nodes: list[OntapNodeResponse] | None = None) -> str:
    """Derive the system type from the traits and the node models.

    Cloud clusters are ``CVO`` or ``CVO HA``. Otherwise the type comes from what the nodes
    report: a model naming ONTAP Select, or an on-prem FAS, AFF or ASA platform. Anything
    else is ``Unknown``, never a guess.
    """
    platform = cluster_platform(nodes or [], traits)
    if platform.is_cloud:
        return platform.cluster_type
    for node in nodes or []:
        model = (node.model_ or "").strip()
        lowered = model.lower()
        if "select" in lowered or lowered.startswith(_SELECT_MODEL_PREFIX):
            return "ONTAP Select"
        match = _ONPREM_PLATFORM.match(model)
        if match:
            return f"On-prem {match.group(1).upper()}"
    return "Unknown"


def extra_node_cells(nodes: list[OntapNodeResponse]) -> list[str]:
    """Return name, IP and serial cells for every node after the second.

    They follow the fixed columns; the report writer adds a header for each (``Node-3 Name`` ...).
    """
    cells: list[str] = []
    for node in nodes[2:]:
        cells.extend([node.name or "NA", node_mgmt_ip(node) or "NA", node.serial_number or "NA"])
    return cells


def extra_node_headers(count: int) -> list[str]:
    """Headers for *count* nodes after the second, matching ``extra_node_cells``."""
    headers: list[str] = []
    for num in range(3, 3 + count):
        headers.extend([f"Node-{num} Name", f"Node{num} IP", f"Node {num} Serial"])
    return headers


def console_cells(console: ConsoleWorkingEnvironmentLinks | None) -> list[Any]:
    """Return the four Console link cells (display text, URL) or ``""`` for a missing link."""
    if console is None:
        return ["", "", "", ""]
    links = (
        ("Working environment", console.working_environment),
        ("Volumes", console.volumes),
        ("Aggregates", console.aggregates),
        ("System Manager", console.system_manager),
    )
    return [(text, url) if url else "" for text, url in links]


def collect_cloud(
    name: str,
    entry: ClusterEntry,
    traits: ClusterTraits | None,
    nodes: list[OntapNodeResponse],
    cloud_source: ReportCloudSource | None,
) -> CloudDetails:
    """Load cloud details: OCCM cache first when a source is set, else the CLI path.

    ``entry.ontap.cloud`` is read for CVO clusters only (#547).
    """
    is_cloud = cluster_platform(nodes, traits).is_cloud
    if cloud_source is not None:
        return cloud_source.details(
            name, is_cloud=is_cloud, node_names=[n.name for n in nodes], entry=entry
        )
    if not is_cloud:
        return CloudDetails("none", [], None)
    ontap = entry.ontap
    if not ontap or not ontap.cloud:
        return CloudDetails("cli", [], None, cli_cloud_gaps(entry))
    return CloudDetails("cli", list(ontap.cloud), None, cli_cloud_gaps(entry))


def build_row(
    config: Config,
    name: str,
    entry: ClusterEntry,
    cluster_info: OntapCluster | None,
    nodes: list[OntapNodeResponse],
    licenses: list[OntapLicensePackageResponse],
    cloud_meta: list[CloudMetadata],
    traits: ClusterTraits | None = None,
    console: ConsoleWorkingEnvironmentLinks | None = None,
    *,
    ui_base_url: str = CONSOLE_UI_BASE_URL,
) -> list[Any]:
    """Build a single data row for one cluster."""
    cloud_by_node: dict[str, CloudMetadata] = {cm.node: cm for cm in cloud_meta}
    first_cloud = cloud_meta[0] if cloud_meta else None

    div = entry.get("div", "")
    bu = entry.get("bu", "")
    env = entry.get("env", "")
    contacts = entry.get("contacts", "")
    cloud_cfg = entry.get("cloud", "")

    region_code = first_cloud.region if first_cloud else ""
    site = REGION_TO_SITE.get(region_code.lower(), region_code)

    version = short_version(cluster_info.version.full) if cluster_info else ""

    provider = cluster_platform(nodes, traits, cloud_meta).provider
    cloud_location = provider or (cloud_cfg.title() if cloud_cfg else "")

    ctype = cloud_type(traits, nodes) if cluster_info else ""

    lic_exp = license_expiration(licenses)

    # Azure subscription info — try cloud metadata first, then TOML config
    sub_name = ""
    rg_name = ""
    rg_link = ""
    if first_cloud:
        rg_name = first_cloud.resource_group_name
        rg_link = first_cloud.resource_group_link
    if not sub_name:
        azure_cfg = entry.get("azure", {})
        if isinstance(azure_cfg, dict):
            sub_name = azure_cfg.get("location", "")
            if not rg_name:
                rg_name = azure_cfg.get("resource_group", "")
    sub_id = first_cloud.account_id if first_cloud else ""
    rg_cell: Any = (rg_name, rg_link) if rg_name and rg_link else rg_name

    mgmt_ip = entry.get("ip", "")
    sys_mgr: Any = (f"https://{mgmt_ip}", f"https://{mgmt_ip}") if mgmt_ip else ""

    search_terms = {
        "div": div,
        "bu": bu,
        "app": entry.get("app", ""),
        "env": env,
    }
    connector = config.find_closest("connectors", search_terms)
    connector_ip: Any = ""
    connector_name = ""
    agent_cell: Any = ""
    if connector:
        agent_id = str(connector.get("agent_id", "") or "").strip()
        if agent_id:
            agent_cell = (
                agent_id,
                build_console_agent_edit_link(agent_id, base_url=ui_base_url),
            )
        ip_raw = str(connector.get("ip", "")).strip()
        url = f"https://{ip_raw}/" if ip_raw else ""
        connector_ip = (url, url) if url else ""
        conn_azure = connector.get("azure", {})
        connector_name = conn_azure.get("vmname", "") if isinstance(conn_azure, dict) else ""

    system_id = cluster_info.uuid if cluster_info else ""

    aiqum = config.find_closest("aiqums", search_terms)
    aiqum_ip: Any = ""
    if aiqum:
        ip_raw = str(aiqum.get("ip", "")).strip()
        url = f"https://{ip_raw}" if ip_raw else ""
        aiqum_ip = (url, url) if url else ""

    vm_sku = first_cloud.instance_type if first_cloud else ""

    n1 = nodes[0] if len(nodes) > 0 else None
    n2 = nodes[1] if len(nodes) > 1 else None

    n1_name = n1.name if n1 else "NA"
    n1_ip = node_mgmt_ip(n1) if n1 else "NA"
    n1_serial = n1.serial_number if n1 else "NA"
    n2_name = n2.name if n2 else "NA"
    n2_ip = node_mgmt_ip(n2) if n2 else "NA"
    n2_serial = n2.serial_number if n2 else "NA"

    vm_names_parts: list[str] = []
    for node in nodes:
        cm = cloud_by_node.get(node.name)
        if cm and cm.vm_name:
            vm_names_parts.append(cm.vm_name)
    vm_names = ", ".join(vm_names_parts)

    return [
        name,  # Name
        div,  # Division
        bu,  # Application/BU
        env,  # Environment
        contacts,  # Contacts
        "",  # Notes (blank for now)
        site,  # Site
        version,  # Version
        cloud_location,  # Cloud Location
        ctype,  # Type
        lic_exp,  # License Expiration
        sub_name,  # Subscription Name
        rg_cell,  # Resource Group Name (link)
        sub_id,  # Subscription ID
        mgmt_ip,  # Cluster Management IP
        sys_mgr,  # System Manager (link)
        connector_ip,  # BlueXP Connector IP (link)
        connector_name,  # BlueXP Connector Name
        system_id,  # System ID
        "NA",  # Deployment Server
        aiqum_ip,  # New OCUM IP (link)
        vm_sku,  # VM SKU Type
        n1_name,  # Node-1 Name
        n1_ip,  # Node1 IP
        n1_serial,  # Node 1 Serial
        n2_name,  # Node-2 Name
        n2_ip,  # Node2 IP
        n2_serial,  # Node 2 Serial
        "",  # Application Mapping (blank for now)
        "",  # Storage Account (blank for now)
        vm_names,  # VM Names
        "",  # Load-Balancers (blank for now)
        "",  # Remark
        agent_cell,  # NetApp Console Agent (link)
        *console_cells(console),  # Console Working Environment, Volumes, Aggregates, System Mgr
        *extra_node_cells(nodes),  # Nodes 3 onward, after the fixed columns
    ]


def build_inventory_rows(
    config: Config,
    clusters: Mapping[str, Any],
    *,
    cloud_source: ReportCloudSource | None = None,
    data_source_factory: Callable[[Config], Any] = DataSource,
    problems: dict[str, list[str]] | None = None,
    failed: list[str] | None = None,
) -> list[list[Any]]:
    """Return one row per cluster, positional by ``HEADERS`` plus any extra node cells.

    A cluster that cannot be read no longer stops the report (#1353): it gets no row and is
    appended to *failed* when that list is given (its reason goes in *problems*); without
    *failed* the error propagates as before.  A cluster that was read but whose data is not
    known to be complete keeps its row, and each reason is added to *problems*.

    Args:
        config: Configuration passed to the data source.
        clusters: Cluster name to its configuration entry.
        cloud_source: Picks OCCM or CLI cloud details per cluster.
        data_source_factory: Builds the data source from ``config``.
        problems: Receives, per cluster, what is not known to be complete or why it failed.
        failed: Receives the names of the clusters that could not be read.
    """
    from pynetappfoundry.models.ontap.cluster.licensing.licenses import (
        OntapLicensePackageResponse,
    )
    from pynetappfoundry.models.ontap.cluster.model import OntapCluster
    from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
    from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits

    ui_base_url = str(
        config.get_setting("consoleapi", "general", "ui_base_url", default=CONSOLE_UI_BASE_URL)
    )
    ds = data_source_factory(config)
    rows: list[list[Any]] = []
    for name, entry in clusters.items():
        try:
            cluster_info = ds.query(OntapCluster, cluster=name, source="auto").first()
            nodes = list(ds.query(OntapNodeResponse, cluster=name, source="auto"))
            licenses = list(ds.query(OntapLicensePackageResponse, cluster=name, source="auto"))
            traits = ds.query(ClusterTraits, cluster=name, source="auto").first()
            cloud = collect_cloud(name, entry, traits, nodes, cloud_source)
            row = build_row(
                config,
                name,
                entry,
                cluster_info,
                nodes,
                licenses,
                cloud.metadata,
                traits,
                cloud.console,
                ui_base_url=ui_base_url,
            )
        except Exception as exc:  # one unreadable cluster must not stop the report
            if failed is None:
                raise
            failed.append(name)
            if problems is not None:
                problems.setdefault(name, []).append(summarize_error(exc))
            continue
        rows.append(row)
        if problems is not None:
            found = [p.describe() for p in ds.problems_for(name)]
            found.extend(cloud.problems)
            if found:
                problems.setdefault(name, []).extend(dict.fromkeys(found))
    return rows
