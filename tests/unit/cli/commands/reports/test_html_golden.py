"""Golden-file tests for the HTML report (#1279).

Each test renders part of the report from a realistic fixture and compares it byte for byte
with a checked-in file under ``golden/``. Regenerate them with
``UPDATE_GOLDEN=1 uv run pytest tests/unit/cli/commands/reports/test_html_golden.py`` and review
the diff like code.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from yattag import indent

from pynetappfoundry.cache.occm_cloud_metadata import ConsoleWorkingEnvironmentLinks
from pynetappfoundry.cli.commands.reports._cloud_source import CloudDetails
from pynetappfoundry.cli.commands.reports.html import ClusterData, HTMLReportBuilder
from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
from pynetappfoundry.models.ontap.cluster.model import OntapCluster, OntapClusterVersion
from pynetappfoundry.models.ontap.cluster.nodes.model import (
    OntapNodeResponse,
    OntapNodeResponseManagementInterface,
    OntapNodeResponseManagementInterface2,
    OntapNodeResponseManagementInterface2Ip,
    OntapNodeResponseManagementInterfaceIp,
    OntapNodeResponseServiceProcessor,
    OntapNodeResponseServiceProcessorIpv4Interface,
)
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.models.ontap.protocols.cifs.services.model import (
    OntapCifsService,
    OntapCifsServiceAdDomain,
    OntapCifsServiceSecurity,
    OntapCifsServiceSvm,
)
from pynetappfoundry.models.ontap.svm.svms.model import (
    OntapSvm,
    OntapSvmCifs,
    OntapSvmDns,
    OntapSvmIpInterface,
    OntapSvmIpInterfaceIp,
    OntapSvmIpInterfaceLocation,
    OntapSvmIpInterfaceLocationHomeNode,
)
from tests.unit.cli.commands.reports.conftest import assert_matches_golden


def _pretty(builder: HTMLReportBuilder) -> str:
    """Return the builder's document indented, so a golden diff stays readable."""
    pretty: str = indent(builder.doc.getvalue())
    return pretty


class StubCloudSource:
    """Stands in for ``ReportCloudSource``: returns canned details and records the call."""

    def __init__(self, details: CloudDetails) -> None:
        self._details = details
        self.calls: list[dict[str, Any]] = []

    def details(
        self, cluster_name: str, *, is_cloud: bool, node_names: list[str], entry: Any
    ) -> CloudDetails:
        self.calls.append(
            {"cluster_name": cluster_name, "is_cloud": is_cloud, "node_names": node_names}
        )
        return self._details


def _make_cluster(
    config: MagicMock,
    *,
    cloud_source: Any = None,
    cluster_entry: Any = None,
    **attrs: Any,
) -> tuple[ClusterData, HTMLReportBuilder]:
    """Build a ClusterData on a fresh builder with ``_gather_data`` switched off."""
    builder = HTMLReportBuilder("Golden", {}, config)
    kwargs: dict[str, Any] = {"div": "Div", "bu": "BU", "app": "App", "env": "Prod", "tags": []}
    kwargs.update(attrs)
    with patch.object(ClusterData, "_gather_data"):
        cluster = ClusterData(
            "cl-1", builder, cluster_entry=cluster_entry, cloud_source=cloud_source, **kwargs
        )
    return cluster, builder


def _node(
    name: str,
    ip: str = "",
    *,
    serial: str = "",
    model: str = "",
    location: str = "",
    sp_ip: str = "",
    sp_state: str = "",
    sp_firmware: str = "",
    extra_mgmt_ip: str = "",
) -> OntapNodeResponse:
    kwargs: dict[str, Any] = {
        "name": name,
        "serial_number": serial,
        "model_": model,
        "location": location,
        "management_interface": OntapNodeResponseManagementInterface(
            ip=OntapNodeResponseManagementInterfaceIp(address=ip)
        ),
        "service_processor": OntapNodeResponseServiceProcessor(
            ipv4_interface=OntapNodeResponseServiceProcessorIpv4Interface(address=sp_ip),
            state=sp_state,
            firmware_version=sp_firmware,
        ),
    }
    if extra_mgmt_ip:
        kwargs["management_interfaces"] = [
            OntapNodeResponseManagementInterface2(
                ip=OntapNodeResponseManagementInterface2Ip(address="")
            ),
            OntapNodeResponseManagementInterface2(
                ip=OntapNodeResponseManagementInterface2Ip(address=extra_mgmt_ip)
            ),
        ]
    return OntapNodeResponse(**kwargs)


def _cloud(node: str, **fields: str) -> CloudMetadata:
    return CloudMetadata(node=node, **fields)


# ---------------------------------------------------------------- full report


def test_full_report(
    golden_config: MagicMock,
    make_full_report_builder: Callable[[Any], HTMLReportBuilder],
) -> None:
    html = make_full_report_builder(golden_config).generate_html()
    assert_matches_golden("full_report", html)


# ---------------------------------------------------------------- cluster info


def _cluster_info(**fields: Any) -> OntapCluster:
    return OntapCluster(
        name="cl-1", version=OntapClusterVersion(full="NetApp Release 9.14.1"), **fields
    )


def test_cluster_info_with_management_ip(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster.management_ip = "10.0.0.100"
    cluster.cluster_info = _cluster_info(
        dns_domains=["corp.example.com", "example.com"],
        name_servers=["10.0.0.10", "10.0.0.11"],
        ntp_servers=["time1.example.com", "time2.example.com"],
    )
    cluster._format_netapp_cluster_info()
    assert_matches_golden("cluster_info_with_management_ip", _pretty(builder))


def test_cluster_info_without_management_ip_dns_or_ntp(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster.cluster_info = OntapCluster(name="cl-1")
    cluster._format_netapp_cluster_info()
    assert_matches_golden("cluster_info_minimal", _pretty(builder))


def test_cluster_info_missing_renders_nothing(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster._format_netapp_cluster_info()
    assert builder.doc.getvalue() == ""


# ---------------------------------------------------------------- vservers


def _svm_fixture() -> list[OntapSvm]:
    def lif(name: str, uuid: str, address: str, netmask: str, home: str) -> OntapSvmIpInterface:
        return OntapSvmIpInterface(
            name=name,
            uuid=uuid,
            ip=OntapSvmIpInterfaceIp(address=address, netmask=netmask),
            location=OntapSvmIpInterfaceLocation(
                home_node=OntapSvmIpInterfaceLocationHomeNode(name=home)
            ),
        )

    return [
        OntapSvm(
            name="svm-b",
            state="running",
            ip_interfaces=[
                lif("lif-lookup", "uuid-1", "10.0.1.10", "24", ""),
                lif("lif-embedded", "uuid-2", "10.0.1.11", "", "node-embedded"),
                lif("lif-unknown", "uuid-3", "", "", ""),
            ],
            dns=OntapSvmDns(
                domains=["corp.example.com", "example.com"], servers=["10.0.0.10", "10.0.0.11"]
            ),
            cifs=OntapSvmCifs(name="CIFS-B"),
        ),
        OntapSvm(name="svm-a", state="stopped"),
        OntapSvm(
            name="svm-c",
            state="running",
            dns=OntapSvmDns(),
            cifs=OntapSvmCifs(name="CIFS-NOT-CONFIGURED"),
        ),
    ]


def _cifs_services(*, security: OntapCifsServiceSecurity) -> list[OntapCifsService]:
    return [
        OntapCifsService(name="CIFS-OTHER", enabled=False),
        OntapCifsService(
            name="CIFS-B",
            svm=OntapCifsServiceSvm(name="svm-b"),
            enabled=True,
            ad_domain=OntapCifsServiceAdDomain(
                fqdn="ad.corp.example.com",
                organizational_unit="OU=NetApp,OU=Servers,DC=corp,DC=example,DC=com",
            ),
            security=security,
        ),
    ]


_SECURITY_ON = OntapCifsServiceSecurity(
    smb_signing=True,
    use_start_tls=False,
    lm_compatibility_level="ntlm_ntlmv2_krb",
    smb_encryption=True,
    session_security="seal",
    ldap_referral_enabled=True,
    use_ldaps=True,
    encrypt_dc_connection=True,
    aes_netlogon_enabled=False,
    try_ldap_channel_binding=True,
    advertised_kdc_encryptions=["aes128", "aes256"],
)


def test_vservers_info(golden_config: MagicMock) -> None:
    """All SVM branches: stopped state, interface fallbacks, DNS, SMB found and not found."""
    cluster, builder = _make_cluster(golden_config)
    cluster.svms = _svm_fixture()
    cluster.cifs_services = _cifs_services(security=_SECURITY_ON)
    cluster.lif_home_node_by_uuid = {"uuid-1": "node-lookup"}
    cluster._format_netapp_vservers_info()
    assert_matches_golden("vservers_info", _pretty(builder))


def test_vservers_info_empty_renders_nothing(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster._format_netapp_vservers_info()
    assert builder.doc.getvalue() == ""


def test_smb_server_info_default_security(golden_config: MagicMock) -> None:
    """Defaults render False/empty and an empty list as an empty string."""
    cluster, builder = _make_cluster(golden_config)
    svm = OntapSvm(name="svm-b", cifs=OntapSvmCifs(name="CIFS-B"))
    cluster.cifs_services = _cifs_services(security=OntapCifsServiceSecurity())
    cluster._format_netapp_vserver_smb_server_info(svm)
    assert_matches_golden("smb_server_default_security", _pretty(builder))


def test_smb_server_info_without_cifs_name_renders_nothing(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster.cifs_services = _cifs_services(security=_SECURITY_ON)
    cluster._format_netapp_vserver_smb_server_info(OntapSvm(name="svm-x"))
    assert builder.doc.getvalue() == ""


# ---------------------------------------------------------------- nodes


def test_nodes(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster.nodes = [
        _node(
            "node-b",
            "10.0.0.12",
            serial="SN-2",
            model="AFF-A400",
            location="Rack 7",
            sp_ip="10.0.9.12",
            sp_state="online",
            sp_firmware="5.12",
        ),
        _node("node-a", "10.0.0.11", serial="SN-1"),
        _node("node-c", "", extra_mgmt_ip="10.0.0.13"),
        _node(""),
    ]
    cluster._format_netapp_nodes()
    assert_matches_golden("nodes", _pretty(builder))


def test_service_processor_without_details(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster._format_node_service_processor(_node("node-a", sp_ip="10.0.9.11"))
    assert_matches_golden("service_processor_ip_only", _pretty(builder))


def test_service_processor_without_ip(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster._format_node_service_processor(_node("node-a", sp_state="online"))
    assert_matches_golden("service_processor_no_ip", _pretty(builder))


def test_nodes_empty_renders_nothing(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster._format_netapp_nodes()
    assert builder.doc.getvalue() == ""


# ---------------------------------------------------------------- cloud info


def _build_cloud(
    config: MagicMock,
    *,
    source: str,
    metadata: list[CloudMetadata],
    nodes: list[OntapNodeResponse],
    console: ConsoleWorkingEnvironmentLinks | None = None,
) -> tuple[ClusterData, HTMLReportBuilder, StubCloudSource]:
    stub = StubCloudSource(CloudDetails(source, metadata, console))  # type: ignore[arg-type]
    cluster, builder = _make_cluster(config, cloud_source=stub, cluster_entry=MagicMock())
    cluster.cluster_traits = ClusterTraits(is_cloud=True)
    cluster.nodes = nodes
    cluster._build_cloud_info()
    return cluster, builder, stub


def test_cloud_info_azure(golden_config: MagicMock) -> None:
    rg_link = "https://portal.azure.com/#resource/rg"
    meta = [
        _cloud(
            "n1",
            provider="Azure",
            region="eastus",
            account_id="sub-123",
            resource_group_name="rg-prod",
            resource_group_link=rg_link,
            instance_id="i-1",
            instance_type="Standard_DS4_v2",
            availability_zone="eastus-1",
            vm_name="cl-1-vm1",
            instance_link="https://portal.azure.com/#vm1",
        ),
        _cloud(
            "n2", provider="Azure", instance_id="i-2", instance_link="https://portal.azure.com/#vm2"
        ),
        _cloud("n3", provider="Azure", instance_id="i-3"),
    ]
    nodes = [
        OntapNodeResponse(name="n0"),
        OntapNodeResponse(name="n1"),
        OntapNodeResponse(name="n2"),
        OntapNodeResponse(name="n3"),
        OntapNodeResponse(name="n4"),
    ]
    cluster, builder, _ = _build_cloud(golden_config, source="occm", metadata=meta, nodes=nodes)
    cluster._format_netapp_cloud_info()
    assert_matches_golden("cloud_info_azure", _pretty(builder))


def test_cloud_info_azure_single_node(golden_config: MagicMock) -> None:
    meta = [_cloud("n1", provider="Azure", instance_id="i-1", resource_group_name="rg-only")]
    cluster, builder, _ = _build_cloud(
        golden_config, source="cli", metadata=meta, nodes=[OntapNodeResponse(name="n1")]
    )
    cluster._format_netapp_cloud_info()
    assert_matches_golden("cloud_info_azure_single_node", _pretty(builder))


def test_cloud_info_aws(golden_config: MagicMock) -> None:
    meta = [
        _cloud(
            "n1",
            provider="AWS",
            region="us-east-1",
            account_id="123456789012",
            instance_id="i-aws1",
            instance_type="m5.xlarge",
            availability_zone="us-east-1a",
            instance_link="https://console.aws/i-aws1",
            instance_sso_link="https://sso.aws/i-aws1",
        ),
        _cloud(
            "n2", provider="AWS", instance_id="i-aws2", instance_link="https://console.aws/i-aws2"
        ),
        _cloud("n3", provider="AWS", instance_id="i-aws3"),
    ]
    nodes = [
        OntapNodeResponse(name="n1"),
        OntapNodeResponse(name="n2"),
        OntapNodeResponse(name="n3"),
    ]
    cluster, builder, _ = _build_cloud(golden_config, source="occm", metadata=meta, nodes=nodes)
    cluster._format_netapp_cloud_info()
    assert_matches_golden("cloud_info_aws", _pretty(builder))


def test_cloud_info_gcp(golden_config: MagicMock) -> None:
    meta = [
        _cloud(
            "n1",
            provider="GCP",
            region="us-central1",
            account_id="my-project",
            instance_type="n1-standard-4",
        ),
        _cloud("", provider="GCP", instance_link="https://console.gcp/unnamed"),
    ]
    nodes = [OntapNodeResponse(name="n1"), OntapNodeResponse(name="")]
    cluster, builder, _ = _build_cloud(golden_config, source="none", metadata=meta, nodes=nodes)
    cluster._format_netapp_cloud_info()
    assert_matches_golden("cloud_info_gcp", _pretty(builder))


def test_cloud_info_without_provider_renders_nothing(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster._format_netapp_cloud_info()
    assert builder.doc.getvalue() == ""


# ---------------------------------------------------------------- console info


def _console(**fields: Any) -> ConsoleWorkingEnvironmentLinks:
    base: dict[str, Any] = {
        "public_id": "we-1",
        "agent_id": "agent-1",
        "agent_name": "agent",
        "scopes": (None, "account-2"),
        "working_environment": "https://console.example/we-1",
        "volumes": "https://console.example/we-1/volumes",
        "aggregates": "https://console.example/we-1/aggregates",
        "system_manager": "https://sm.example/",
    }
    base.update(fields)
    return ConsoleWorkingEnvironmentLinks(**base)


def test_console_info_all_links(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster.console_links = _console()
    cluster._format_netapp_console_info()
    assert_matches_golden("console_info_all_links", _pretty(builder))


def test_console_info_some_links_without_scopes(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster.console_links = _console(aggregates="", system_manager="", scopes=())
    cluster._format_netapp_console_info()
    assert_matches_golden("console_info_some_links", _pretty(builder))


def test_console_info_without_agent_or_links_renders_nothing(golden_config: MagicMock) -> None:
    cluster, builder = _make_cluster(golden_config)
    cluster._format_netapp_console_info()
    cluster.console_links = _console(
        working_environment="", volumes="", aggregates="", system_manager=""
    )
    cluster._format_netapp_console_info()
    assert builder.doc.getvalue() == ""


# ---------------------------------------------------------------- cluster format()


def test_format_active_and_inactive_cluster(golden_config: MagicMock) -> None:
    active, builder = _make_cluster(
        golden_config, tags=["active"], subapp="Sub", env="Prod/Test&Co"
    )
    active.management_ip = "10.0.0.100"
    active.cluster_info = _cluster_info()
    active.nodes = [_node("n1", "10.0.0.11")]
    active.format()
    inactive, _ = _make_cluster(golden_config, tags=["standby"])
    inactive.name = "cl-2"
    inactive.app_instance = builder
    inactive.format()
    assert_matches_golden("format_active_and_inactive", _pretty(builder))


# ---------------------------------------------------------------- builder pieces


def _builder(config: MagicMock) -> HTMLReportBuilder:
    return HTMLReportBuilder("Golden", {}, config)


def test_format_azure_info(golden_config: MagicMock) -> None:
    golden_config.data = {"azure": {"sub-name": {"id": "sub-id-1"}}}
    builder = _builder(golden_config)
    builder.format_azure_info({"location": "sub-name", "resource_group": "rg-1", "vmname": "vm-1"})
    builder.format_azure_info({"location": "unknown-sub", "resource_group": "rg-2"})
    assert_matches_golden("azure_info", _pretty(builder))


def test_format_generic_cloud_item(golden_config: MagicMock) -> None:
    golden_config.data = {"azure": {"sub-name": {"id": "sub-id-1"}}}
    builder = _builder(golden_config)
    builder.format_generic_cloud_item("AIQUM", {"ip": "10.0.5.5", "agent_id": "ignored"})
    builder.format_generic_cloud_item(
        "Connector",
        {
            "ip": "10.0.5.6",
            "agent_id": " agent-xyz ",
            "azure": {"location": "sub-name", "resource_group": "rg-1", "vmname": "vm-1"},
        },
        console_agent=True,
    )
    builder.format_generic_cloud_item(
        "Connector", {"ip": "10.0.5.7", "agent_id": "  "}, console_agent=True
    )
    builder.format_generic_cloud_item("Connector", {"ip": "10.0.5.8"}, console_agent=True)
    assert_matches_golden("generic_cloud_item", _pretty(builder))


def test_format_ci_and_table_rows(golden_config: MagicMock) -> None:
    builder = _builder(golden_config)
    builder.format_ci({"url": "https://ci.example/tenant"})
    with builder.tag("table"):
        builder.format_table_row_text("Plain", "Row", 3)  # type: ignore[arg-type]
        builder.format_table_row_text("Head", "Er", header=True)
        builder.format_table_row_text("Bad", error=True)
        builder.format_table_row_link("With link", "text", "https://x.example/")
        builder.format_table_row_link("Without link", "just text")
    assert_matches_golden("ci_and_table_rows", _pretty(builder))


def test_console_link_uses_configured_ui_base_url(golden_config: MagicMock) -> None:
    golden_config.get_setting.side_effect = lambda *keys, default=None: (
        "https://ui.custom.example" if keys == ("consoleapi", "general", "ui_base_url") else default
    )
    builder = _builder(golden_config)
    builder.format_generic_cloud_item(
        "Connector", {"ip": "10.0.5.6", "agent_id": "agent-xyz"}, console_agent=True
    )
    assert_matches_golden("console_link_custom_base_url", _pretty(builder))


# ---------------------------------------------------------------- hierarchy


def _hierarchy_configs() -> dict[str, dict[str, Any]]:
    def c(
        name: str,
        div: str,
        bu: str,
        app: str,
        env: str,
        subapp: str,
        cloud: str,
        region: str,
        tags: list[str],
    ) -> dict[str, Any]:
        return {
            "name": name,
            "ip": "10.9.0." + str(len(name)),
            "div": div,
            "bu": bu,
            "app": app,
            "env": env,
            "subapp": subapp,
            "cloud": cloud,
            "region": region,
            "tags": tags,
        }

    return {
        "c-onprem": c("c-onprem", "Corp", "Infra", "", "Prod", "", "", "", ["active"]),
        "c-onprem-dr": c("c-onprem-dr", "Corp", "Infra", "", "DR", "", "", "dc-west", ["standby"]),
        "c-web-prod": c(
            "c-web-prod", "Corp", "Apps", "Web", "Prod", "", "azure", "eastus", ["active"]
        ),
        "c-web-dev": c(
            "c-web-dev", "Corp", "Apps", "Web", "Dev/Test&Co", "api", "aws", "us-east-1", ["active"]
        ),
        "c-web-dev-ui": c(
            "c-web-dev-ui",
            "Corp",
            "Apps",
            "Web",
            "Dev/Test&Co",
            "ui",
            "aws",
            "us-east-1",
            ["standby"],
        ),
        "c-core": c("c-core", "Corp", "Apps", "Core", "Prod", "", "gcp", "us-central1", ["active"]),
        "c-core-prod": c(
            "c-core-prod", "Corp", "Apps", "Core-Prod", "Stage", "", "gcp", "us-central1", []
        ),
        "c-solo": c("c-solo", "Corp", "Apps", "Solo", "Prod", "only", "", "dc-east", ["active"]),
        "c-mixed": c("c-mixed", "Corp", "Apps", "Mixed", "Prod", "", "", "dc-east", []),
        "c-mixed-sub": c(
            "c-mixed-sub", "Corp", "Apps", "Mixed", "Prod", "extra", "", "dc-east", []
        ),
        "c-fin": c(
            "c-fin", "Finance", "Treasury", "Ledger", "Prod", "", "azure", "westus", ["active"]
        ),
        "c-nobody": c("c-nobody", "Finance", "Treasury", "", "Prod", "", "", "", []),
        "c-nobody2": c(
            "c-nobody2", "Finance", "Treasury", "Ledger", "Prod", "", "azure", "westus", []
        ),
    }


def test_hierarchy(golden_config: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every level of the tree, with utilities that echo the search terms they were found by."""

    def find_closest(section: str, terms: dict[str, str]) -> dict[str, Any]:
        path = "/".join(f"{k}={v}" for k, v in terms.items())
        item: dict[str, Any] = {
            "ip": f"{section}.example/{path}",
            "url": f"https://{section}.example/{path}",
        }
        item["agent_id"] = f"agent-{path}"
        return item

    golden_config.find_closest.side_effect = find_closest
    golden_config.count.side_effect = lambda section, key: {
        ("aiqums", "ip"): 2,
        ("connectors", "ip"): 3,
    }[(section, key)]

    def gather(cluster_self: Any) -> None:
        cluster_self.management_ip = cluster_self.ip
        if "web" in cluster_self.name:
            cluster_self.nodes = [OntapNodeResponse(name="a"), OntapNodeResponse(name="b")]
        else:
            cluster_self.nodes = [OntapNodeResponse(name="a")]

    monkeypatch.setattr(ClusterData, "_gather_data", gather)
    builder = HTMLReportBuilder("Golden", _hierarchy_configs(), golden_config)
    html = builder.generate_html()
    assert_matches_golden("hierarchy", html)
    assert builder.counts == {"ha": 3, "sn": 10, "aiqums": 2, "connectors": 3}


def test_cloud_info_azure_vm_name_falls_back_to_instance_id(golden_config: MagicMock) -> None:
    """A cluster with no name cannot derive an Azure VM name, so the instance id stands in."""
    meta = [_cloud("n1", provider="Azure", instance_id="i-fallback")]
    cluster, builder, _ = _build_cloud(
        golden_config, source="cli", metadata=meta, nodes=[OntapNodeResponse(name="n1")]
    )
    cluster.name = ""
    cluster._format_netapp_cloud_info()
    assert_matches_golden("cloud_info_azure_instance_id_fallback", _pretty(builder))


def test_smb_server_matches_on_svm_and_server_name(golden_config: MagicMock) -> None:
    """Two SVMs may reuse one CIFS server name; each gets its own service (#1340)."""
    cluster, builder = _make_cluster(golden_config)
    cluster.cifs_services = [
        OntapCifsService(
            name="CIFS-SHARED",
            svm=OntapCifsServiceSvm(name="svm-a"),
            ad_domain=OntapCifsServiceAdDomain(fqdn="DOMAIN-OF-SVM-A"),
        ),
        OntapCifsService(
            name="CIFS-SHARED",
            svm=OntapCifsServiceSvm(name="svm-b"),
            ad_domain=OntapCifsServiceAdDomain(fqdn="DOMAIN-OF-SVM-B"),
        ),
    ]
    cluster._format_netapp_vserver_smb_server_info(
        OntapSvm(name="svm-b", cifs=OntapSvmCifs(name="CIFS-SHARED"))
    )
    html = builder.doc.getvalue()
    assert "DOMAIN-OF-SVM-B" in html
    assert "DOMAIN-OF-SVM-A" not in html
