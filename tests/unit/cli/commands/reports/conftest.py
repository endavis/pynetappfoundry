"""Shared fixtures and the golden-file helper for the report tests."""

from __future__ import annotations

import difflib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from pynetappfoundry.cli.commands.reports.html import ClusterData, HTMLReportBuilder
from pynetappfoundry.models.ontap.cluster.model import OntapCluster, OntapClusterVersion
from pynetappfoundry.models.ontap.cluster.nodes.model import (
    OntapNodeResponse,
    OntapNodeResponseManagementInterface,
    OntapNodeResponseManagementInterfaceIp,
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

GOLDEN_DIR = Path(__file__).parent / "golden"
UPDATE_HINT = "UPDATE_GOLDEN=1 uv run pytest tests/unit/cli/commands/reports/test_html_golden.py"


def assert_matches_golden(
    name: str, html: str, golden_dir: Path = GOLDEN_DIR, *, suffix: str = ".html"
) -> None:
    """Compare rendered text with ``<golden_dir>/<name><suffix>`` byte for byte.

    ``suffix`` defaults to ``.html``; pass ``.json`` for a JSON snapshot.

    With ``UPDATE_GOLDEN=1`` in the environment the file is (re)written and the check passes.
    Review a regenerated golden in the diff like code.
    """
    path = golden_dir / f"{name}{suffix}"
    if os.environ.get("UPDATE_GOLDEN") == "1":
        golden_dir.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(html)
        return
    if not path.exists():
        pytest.fail(f"Golden file {path} is missing. Generate it with: {UPDATE_HINT}")
    with path.open(encoding="utf-8", newline="") as handle:
        expected = handle.read()
    if html == expected:
        return
    diff = list(
        difflib.unified_diff(
            expected.splitlines(),
            html.splitlines(),
            fromfile=f"golden/{name}{suffix}",
            tofile="rendered",
            lineterm="",
        )
    )
    excerpt = "\n".join(diff[:60])
    pytest.fail(
        f"Rendered output differs from golden {name}{suffix}. If the change is intended, "
        f"regenerate with: {UPDATE_HINT}\n{excerpt}"
    )


@pytest.fixture
def mock_config(tmp_path: Path) -> MagicMock:
    """Create a mock Config object."""
    config = MagicMock()
    config.data = {
        "azure": {
            "test-subscription": {"id": "sub-12345-67890"},
        },
        "aiqums": {},
        "connectors": {},
        "cloudinsights": {},
    }
    config.output_dir = tmp_path
    config.count.return_value = 0
    config.find_closest.return_value = None
    config.get_user.return_value = ("admin", "password123")
    return config


@pytest.fixture
def golden_config(mock_config: MagicMock) -> MagicMock:
    """A config whose settings fall back to their defaults, so output is deterministic."""
    mock_config.get_setting.side_effect = lambda *keys, default=None: default
    return mock_config


@pytest.fixture
def comprehensive_cluster_configs() -> dict[str, dict[str, Any]]:
    """Comprehensive cluster configs with various cloud providers."""
    return {
        "AZURE-PROD-01": {
            "name": "AZURE-PROD-01",
            "ip": "10.0.1.100",
            "div": "Engineering",
            "bu": "Platform",
            "app": "DataServices",
            "env": "Prod",
            "subapp": "",
            "cloud": "azure",
            "region": "eastus",
            "tags": ["active", "cvo", "ha"],
        },
        "AZURE-DEV-01": {
            "name": "AZURE-DEV-01",
            "ip": "10.0.2.100",
            "div": "Engineering",
            "bu": "Platform",
            "app": "DataServices",
            "env": "Dev",
            "subapp": "",
            "cloud": "azure",
            "region": "westus",
            "tags": ["active", "cvo"],
        },
        "AWS-PROD-01": {
            "name": "AWS-PROD-01",
            "ip": "10.1.1.100",
            "div": "Finance",
            "bu": "Treasury",
            "app": "FinanceData",
            "env": "Prod",
            "subapp": "",
            "cloud": "aws",
            "region": "us-east-1",
            "tags": ["active", "cvo", "ha"],
        },
        "GCP-PROD-01": {
            "name": "GCP-PROD-01",
            "ip": "10.2.1.100",
            "div": "Research",
            "bu": "DataScience",
            "app": "MLPipeline",
            "env": "Prod",
            "subapp": "",
            "cloud": "gcp",
            "region": "us-central1",
            "tags": ["active", "cvo"],
        },
        "ONPREM-PROD-01": {
            "name": "ONPREM-PROD-01",
            "ip": "192.168.1.100",
            "div": "Corporate",
            "bu": "Infrastructure",
            "app": "FileServices",
            "env": "Prod",
            "subapp": "",
            "cloud": "onprem",
            "region": "DATACENTER-EAST",
            "tags": ["active", "fas", "nfs", "cifs"],
        },
        "ONPREM-DR-01": {
            "name": "ONPREM-DR-01",
            "ip": "192.168.3.100",
            "div": "Corporate",
            "bu": "Infrastructure",
            "app": "FileServices",
            "env": "DR",
            "subapp": "",
            "cloud": "onprem",
            "region": "DATACENTER-WEST",
            "tags": ["standby", "fas", "dr"],
        },
    }


@pytest.fixture
def comprehensive_ontap_models() -> dict[str, Any]:
    """Comprehensive typed model data for realistic HTML output."""
    return {
        "cluster_info": OntapCluster(
            name="test-cluster",
            version=OntapClusterVersion(full="NetApp Release 9.14.1"),
            dns_domains=["corp.example.com", "example.com"],
            name_servers=["10.0.0.10", "10.0.0.11"],
            ntp_servers=["time1.example.com", "time2.example.com"],
        ),
        "nodes": [
            OntapNodeResponse(
                name="cluster-01",
                serial_number="SN-ABC123456",
                management_interface=OntapNodeResponseManagementInterface(
                    ip=OntapNodeResponseManagementInterfaceIp(address="10.0.0.11"),
                ),
            ),
            OntapNodeResponse(
                name="cluster-02",
                serial_number="SN-ABC123457",
                management_interface=OntapNodeResponseManagementInterface(
                    ip=OntapNodeResponseManagementInterfaceIp(address="10.0.0.12"),
                ),
            ),
        ],
        "svms": [
            OntapSvm(
                name="svm-data-01",
                state="running",
                ip_interfaces=[
                    OntapSvmIpInterface(
                        name="lif-data-01",
                        ip=OntapSvmIpInterfaceIp(address="10.0.1.100", netmask="24"),
                        location=OntapSvmIpInterfaceLocation(
                            home_node=OntapSvmIpInterfaceLocationHomeNode(
                                name="cluster-01",
                            ),
                        ),
                    ),
                    OntapSvmIpInterface(
                        name="lif-data-02",
                        ip=OntapSvmIpInterfaceIp(address="10.0.1.101", netmask="24"),
                        location=OntapSvmIpInterfaceLocation(
                            home_node=OntapSvmIpInterfaceLocationHomeNode(
                                name="cluster-02",
                            ),
                        ),
                    ),
                ],
                dns=OntapSvmDns(domains=["corp.example.com"], servers=["10.0.0.10"]),
                cifs=OntapSvmCifs(name="CIFS-SVM01"),
            ),
            OntapSvm(
                name="svm-data-02",
                state="running",
                ip_interfaces=[
                    OntapSvmIpInterface(
                        name="lif-data-03",
                        ip=OntapSvmIpInterfaceIp(address="10.0.2.100", netmask="24"),
                        location=OntapSvmIpInterfaceLocation(
                            home_node=OntapSvmIpInterfaceLocationHomeNode(
                                name="cluster-01",
                            ),
                        ),
                    ),
                ],
                dns=OntapSvmDns(domains=["corp.example.com"], servers=["10.0.0.10"]),
            ),
        ],
        "cifs_services": [
            OntapCifsService(
                name="CIFS-SVM01",
                svm=OntapCifsServiceSvm(name="svm-data-01"),
                enabled=True,
                ad_domain=OntapCifsServiceAdDomain(
                    fqdn="ad.corp.example.com",
                    organizational_unit=("OU=NetApp,OU=Servers,DC=corp,DC=example,DC=com"),
                ),
                security=OntapCifsServiceSecurity(
                    smb_signing=True,
                    use_start_tls=False,
                    lm_compatibility_level="ntlm_ntlmv2_krb",
                    smb_encryption=True,
                    session_security="seal",
                    ldap_referral_enabled=True,
                    use_ldaps=True,
                    encrypt_dc_connection=True,
                    aes_netlogon_enabled=True,
                    try_ldap_channel_binding=True,
                    advertised_kdc_encryptions=["aes128", "aes256", "des3"],
                ),
            ),
        ],
    }


@pytest.fixture
def cloud_data_by_cluster() -> dict[str, list[dict[str, str]]]:
    """Cloud metadata rows per cluster for the full report."""
    return {
        "AZURE-PROD-01": [
            {
                "node": "cluster-01",
                "provider": "Azure",
                "region": "eastus",
                "account_id": "12345678-1234-1234-1234-123456789abc",
                "resource_group_name": "rg-netapp-prod",
                "resource_group_link": (
                    "https://portal.azure.com/#resource/subscriptions/"
                    "12345678-1234-1234-1234-123456789abc/"
                    "resourceGroups/rg-netapp-prod"
                ),
                "instance_id": "i-azure123",
                "instance_type": "Standard_DS4_v2",
                "primary_ip": "10.0.1.100",
                "availability_zone": "eastus-1",
                "instance_link": (
                    "https://portal.azure.com/#resource/subscriptions/"
                    "12345678-1234-1234-1234-123456789abc/"
                    "resourceGroups/rg-netapp-prod/providers/"
                    "Microsoft.Compute/virtualMachines/test-cluster-vm1"
                ),
                "instance_sso_link": "",
            },
            {
                "node": "cluster-02",
                "provider": "Azure",
                "region": "eastus",
                "account_id": "12345678-1234-1234-1234-123456789abc",
                "resource_group_name": "rg-netapp-prod",
                "resource_group_link": (
                    "https://portal.azure.com/#resource/subscriptions/"
                    "12345678-1234-1234-1234-123456789abc/"
                    "resourceGroups/rg-netapp-prod"
                ),
                "instance_id": "i-azure456",
                "instance_type": "Standard_DS4_v2",
                "primary_ip": "10.0.1.101",
                "availability_zone": "eastus-2",
                "instance_link": (
                    "https://portal.azure.com/#resource/subscriptions/"
                    "12345678-1234-1234-1234-123456789abc/"
                    "resourceGroups/rg-netapp-prod/providers/"
                    "Microsoft.Compute/virtualMachines/test-cluster-vm2"
                ),
                "instance_sso_link": "",
            },
        ],
        "AZURE-DEV-01": [
            {
                "node": "cluster-01",
                "provider": "Azure",
                "region": "westus",
                "account_id": "12345678-1234-1234-1234-123456789abc",
                "resource_group_name": "rg-netapp-dev",
                "resource_group_link": "",
                "instance_id": "",
                "instance_type": "",
                "primary_ip": "",
                "availability_zone": "",
                "instance_link": "",
                "instance_sso_link": "",
            },
        ],
        "AWS-PROD-01": [
            {
                "node": "cluster-01",
                "provider": "AWS",
                "region": "us-east-1",
                "account_id": "123456789012",
                "resource_group_name": "",
                "resource_group_link": "",
                "instance_id": "i-0abc123def456",
                "instance_type": "m5.xlarge",
                "primary_ip": "10.1.1.100",
                "availability_zone": "us-east-1a",
                "instance_link": (
                    "https://us-east-1.console.aws.amazon.com/ec2/home"
                    "?region=us-east-1#InstanceDetails:instanceId=i-0abc123def456"
                ),
                "instance_sso_link": "",
            },
            {
                "node": "cluster-02",
                "provider": "AWS",
                "region": "us-east-1",
                "account_id": "123456789012",
                "resource_group_name": "",
                "resource_group_link": "",
                "instance_id": "i-0abc123def789",
                "instance_type": "m5.xlarge",
                "primary_ip": "10.1.1.101",
                "availability_zone": "us-east-1b",
                "instance_link": (
                    "https://us-east-1.console.aws.amazon.com/ec2/home"
                    "?region=us-east-1#InstanceDetails:instanceId=i-0abc123def789"
                ),
                "instance_sso_link": "",
            },
        ],
        "GCP-PROD-01": [
            {
                "node": "cluster-01",
                "provider": "GCP",
                "region": "us-central1",
                "account_id": "my-gcp-project",
                "resource_group_name": "",
                "resource_group_link": "",
                "instance_id": "",
                "instance_type": "n1-standard-4",
                "primary_ip": "",
                "availability_zone": "us-central1-a",
                "instance_link": "",
                "instance_sso_link": "",
            },
        ],
    }


@pytest.fixture
def make_full_report_builder(
    monkeypatch: pytest.MonkeyPatch,
    comprehensive_cluster_configs: dict[str, dict[str, Any]],
    comprehensive_ontap_models: dict[str, Any],
    cloud_data_by_cluster: dict[str, list[dict[str, str]]],
) -> Callable[[Any], HTMLReportBuilder]:
    """Return a factory building the multi-cloud report without calling ONTAP."""

    def _factory(config: Any) -> HTMLReportBuilder:
        from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata

        def _make_mock_entry(cluster_name: str, data: dict[str, Any]) -> MagicMock:
            mock_entry = MagicMock()
            mock_entry.keys.return_value = data.keys()
            mock_entry.__getitem__ = lambda self, k: data[k]
            mock_entry.__iter__ = lambda self: iter(data)
            mock_entry.__contains__ = lambda self, k: k in data
            if cluster_name in cloud_data_by_cluster:
                ontap_mock = MagicMock()
                ontap_mock.cloud = [
                    CloudMetadata(**cd) for cd in cloud_data_by_cluster[cluster_name]
                ]
                mock_entry.ontap = ontap_mock
            else:
                mock_entry.ontap = None
            return mock_entry

        wrapped_configs: dict[str, Any] = {
            name: _make_mock_entry(name, data)
            for name, data in comprehensive_cluster_configs.items()
        }

        def mock_gather_data(cluster_self: Any) -> None:
            cluster_self.management_ip = getattr(cluster_self, "ip", "")
            # Use different data based on cluster name for variety
            if "ONPREM" in cluster_self.name or "DR" in cluster_self.name:
                cluster_self.cluster_info = comprehensive_ontap_models["cluster_info"]
                cluster_self.nodes = comprehensive_ontap_models["nodes"]
                cluster_self.svms = comprehensive_ontap_models["svms"]
                cluster_self.cifs_services = comprehensive_ontap_models["cifs_services"]
                cluster_self.cluster_type = "HA"
            elif "DEV" in cluster_self.name:
                cluster_self.cluster_info = comprehensive_ontap_models["cluster_info"]
                cluster_self.nodes = [comprehensive_ontap_models["nodes"][0]]
                cluster_self.svms = [comprehensive_ontap_models["svms"][1]]
                cluster_self.cifs_services = []
                cluster_self.cluster_type = "SN"
            else:
                cluster_self.cluster_info = comprehensive_ontap_models["cluster_info"]
                cluster_self.nodes = comprehensive_ontap_models["nodes"]
                cluster_self.svms = comprehensive_ontap_models["svms"]
                cluster_self.cifs_services = comprehensive_ontap_models["cifs_services"]
                cluster_self.cluster_type = "HA"
            cluster_self.cluster_traits = ClusterTraits(is_cloud=True)
            # Cloud metadata is gated on cluster_traits.is_cloud (issue #547),
            # so build it after cluster_traits is populated.
            cluster_self._build_cloud_info()

        monkeypatch.setattr(ClusterData, "_gather_data", mock_gather_data)
        return HTMLReportBuilder("NetApp Infrastructure Report", wrapped_configs, config)

    return _factory
