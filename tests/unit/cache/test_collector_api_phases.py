"""Behavior tests for the API phases of ``MetadataCollector`` (``_collector_api``, #1282)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from pydantic import BaseModel

from pynetappfoundry.cache._collector_runner import CollectionError
from pynetappfoundry.cache._metadata import RelationshipsInfo
from pynetappfoundry.cache.collector import MetadataCollector
from pynetappfoundry.models.ontap.cloud.targets.model import OntapCloudTarget
from pynetappfoundry.models.ontap.cluster.mediators.model import OntapMediatorResponse
from pynetappfoundry.models.ontap.cluster.model import OntapCluster
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.models.ontap.network.model import NetworkInfo
from pynetappfoundry.models.ontap.private.cli.vserver.services.web.model import (
    OntapSvmWebService,
)
from pynetappfoundry.models.ontap.protocols.model import ProtocolsInfo
from pynetappfoundry.models.ontap.storage.aggregates.model import OntapAggregate
from pynetappfoundry.models.ontap.storage.luns.model import OntapLun
from pynetappfoundry.models.ontap.storage.model import StorageInfo
from pynetappfoundry.models.ontap.svm.svms.model import OntapSvm

LOGGER = "pynetappfoundry.cache.collector"


def _messages(caplog: pytest.LogCaptureFixture, level: int, logger: str = LOGGER) -> list[str]:
    """Messages of the records ``logger`` logged at exactly ``level``."""
    return [r.getMessage() for r in caplog.records if r.name == logger and r.levelno == level]


def _collector(*, api_client: Any = None, cluster_name: str = "") -> MetadataCollector:
    collector = MetadataCollector(api_client=api_client, parallel=False)
    collector._cluster_name = cluster_name
    return collector


def _fake_fetch(
    model_tasks: list[type[BaseModel]],
    fail: dict[type[BaseModel], Exception] | None = None,
) -> tuple[dict[type[BaseModel], list[BaseModel]], Callable[[type[BaseModel]], Any]]:
    """A ``_fetch_model`` fake giving the n-th class n+1 models, or raising for ``fail``."""
    lists = {mc: [mc() for _ in range(i + 1)] for i, mc in enumerate(model_tasks)}
    failures = fail or {}

    def fake(model_class: type[BaseModel]) -> Any:
        if model_class in failures:
            raise failures[model_class]
        return lists[model_class]

    return lists, fake


_PHASE_LABELS = [
    ("collect_cluster_info", "Cluster info"),
    ("collect_cluster_traits", "Cluster traits"),
    ("collect_nodes", "Nodes"),
    ("collect_network", "Network"),
    ("collect_storage", "Storage"),
    ("collect_licenses", "Licenses"),
    ("collect_mediator", "Mediator"),
    ("collect_relationships", "Relationships"),
    ("collect_protocols", "Protocols"),
]


class TestApiPhase:
    @pytest.mark.parametrize(("method", "label"), _PHASE_LABELS)
    def test_public_phase_without_client_raises_labelled_error(
        self, method: str, label: str
    ) -> None:
        with pytest.raises(CollectionError) as exc:
            getattr(_collector(), method)()
        assert str(exc.value) == f"[collector] API_FAILURE: {label} - no API client available"

    def test_no_client_error_carries_the_cluster_prefix(self) -> None:
        with pytest.raises(CollectionError) as exc:
            _collector(cluster_name="c1").collect_nodes()
        assert str(exc.value) == "[c1:collector] API_FAILURE: Nodes - no API client available"

    def test_failure_is_logged_and_reraised(self, caplog: pytest.LogCaptureFixture) -> None:
        def fail() -> None:
            raise RuntimeError("boom")

        caplog.set_level(logging.DEBUG, logger=LOGGER)
        with pytest.raises(RuntimeError, match="boom"):
            _collector(api_client=MagicMock())._api_phase("Storage", fail)
        assert _messages(caplog, logging.ERROR) == [
            "[collector] API_FAILURE: Storage - RuntimeError: boom"
        ]

    def test_success_returns_value_without_logging(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.DEBUG, logger=LOGGER)
        assert _collector(api_client=MagicMock())._api_phase("Storage", lambda: [1]) == [1]
        assert _messages(caplog, logging.ERROR) == []


class TestFetchModel:
    def test_delegates_to_fetch_with_the_collector_state(self) -> None:
        api, cli = MagicMock(), MagicMock()
        collector = MetadataCollector(api_client=api, cli_client=cli, parallel=False)
        collector._cluster_name = "c1"
        with patch("pynetappfoundry.cache._collector_api._fetch") as fetch:
            result = collector._fetch_model(OntapLun)
        assert result is fetch.return_value
        fetch.assert_called_once_with(
            OntapLun,
            cluster="c1",
            config=None,
            api_client=api,
            cli_client=cli,
            results_cache=collector._results_cache,
            log_prefix="[c1:collector]",
            problems=[],
        )
        assert fetch.call_args.kwargs["results_cache"] is collector._results_cache


class TestNoClientBranches:
    @pytest.mark.parametrize(
        ("method", "default", "suffix"),
        [
            ("_collect_cluster_info_via_api", OntapCluster(), "cluster info collection"),
            ("_collect_cluster_traits_via_api", ClusterTraits(), "cluster traits"),
            ("_collect_nodes_via_api", [], "nodes collection"),
            ("_collect_network_via_api", NetworkInfo(), "network collection"),
            ("_collect_storage_via_api", StorageInfo(), "storage collection"),
            ("_collect_licenses_via_api", [], "license collection"),
            ("_collect_relationships_via_api", RelationshipsInfo(), "relationships collection"),
            ("_collect_protocols_via_api", ProtocolsInfo(), "protocols collection"),
        ],
    )
    def test_returns_default_and_logs(
        self, caplog: pytest.LogCaptureFixture, method: str, default: Any, suffix: str
    ) -> None:
        caplog.set_level(logging.DEBUG, logger=LOGGER)
        assert getattr(_collector(), method)() == default
        assert _messages(caplog, logging.DEBUG) == [
            f"[collector] No API client available for {suffix}"
        ]

    def test_mediator_returns_default(self) -> None:
        assert _collector()._collect_mediator_via_api() == OntapMediatorResponse()


class TestNetworkComposite:
    @staticmethod
    def _classes() -> list[type[BaseModel]]:
        from pynetappfoundry.models.ontap.name_services.dns.model import OntapDns
        from pynetappfoundry.models.ontap.network.ethernet.broadcast_domains.model import (
            OntapBroadcastDomain,
        )
        from pynetappfoundry.models.ontap.network.ip.interfaces.model import OntapIpInterface
        from pynetappfoundry.models.ontap.network.ip.subnets.model import OntapIpSubnet

        return [OntapIpInterface, OntapBroadcastDomain, OntapDns, OntapIpSubnet]

    def _run(
        self, ipspace_payload: Any, caplog: pytest.LogCaptureFixture
    ) -> tuple[NetworkInfo, dict[type[BaseModel], list[BaseModel]]]:
        client = MagicMock()

        def get_all_records(url: str, method: str = "GET") -> Any:
            assert url == "/network/ipspaces?fields=*"
            return ipspace_payload

        client.get_all_records.side_effect = get_all_records
        collector = _collector(api_client=client)
        lists, fake = _fake_fetch(self._classes())
        caplog.set_level(logging.DEBUG, logger=LOGGER)
        with patch.object(collector, "_fetch_model", side_effect=fake):
            return collector._collect_network_via_api(), lists

    def test_full_output(self, caplog: pytest.LogCaptureFixture) -> None:
        result, lists = self._run({"records": [{"name": "Default"}, {}]}, caplog)
        ip, bd, dns, subnets = (lists[c] for c in self._classes())
        assert result == NetworkInfo(
            ip_interfaces=ip,  # type: ignore[arg-type]
            ethernet_broadcast_domains=bd,  # type: ignore[arg-type]
            ipspaces=["Default", ""],
            dns=dns,  # type: ignore[arg-type]
            ip_subnets=subnets,  # type: ignore[arg-type]
        )
        assert _messages(caplog, logging.DEBUG) == [
            "[collector] API call: GET /network/ipspaces?fields=*",
            "[collector] API response: 2 IPspaces",
        ]

    def test_ipspaces_response_without_records(self, caplog: pytest.LogCaptureFixture) -> None:
        result, _ = self._run({}, caplog)
        assert result.ipspaces == []
        assert _messages(caplog, logging.DEBUG)[-1] == "[collector] API response: 0 IPspaces"


class TestStorageComposite:
    @staticmethod
    def _classes() -> list[type[BaseModel]]:
        from pynetappfoundry.models.ontap.cluster.schedules.model import OntapSchedule
        from pynetappfoundry.models.ontap.protocols.san.igroups.model import OntapIgroup
        from pynetappfoundry.models.ontap.storage.flexcache.flexcaches.model import (
            OntapFlexcache,
        )
        from pynetappfoundry.models.ontap.storage.qos.policies.model import OntapQosPolicy
        from pynetappfoundry.models.ontap.storage.qtrees.model import OntapQtree
        from pynetappfoundry.models.ontap.storage.snapshot_policies.model import (
            OntapSnapshotPolicy,
        )
        from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume

        return [
            OntapAggregate,
            OntapSvm,
            OntapCloudTarget,
            OntapVolume,
            OntapQtree,
            OntapSnapshotPolicy,
            OntapSchedule,
            OntapLun,
            OntapIgroup,
            OntapQosPolicy,
            OntapFlexcache,
            OntapSvmWebService,
        ]

    def test_full_output(self) -> None:
        collector = _collector(api_client=MagicMock())
        lists, fake = _fake_fetch(self._classes())
        with patch.object(collector, "_fetch_model", side_effect=fake):
            result = collector._collect_storage_via_api()
        agg, svms, cloud, vols, qtrees, snaps, scheds, luns, igroups, qos, flex, web = (
            lists[c] for c in self._classes()
        )
        assert result == StorageInfo(
            aggregates=agg,  # type: ignore[arg-type]
            svms=svms,  # type: ignore[arg-type]
            cloud_targets=cloud,  # type: ignore[arg-type]
            volumes=vols,  # type: ignore[arg-type]
            qtrees=qtrees,  # type: ignore[arg-type]
            snapshot_policies=snaps,  # type: ignore[arg-type]
            schedules=scheds,  # type: ignore[arg-type]
            luns=luns,  # type: ignore[arg-type]
            igroups=igroups,  # type: ignore[arg-type]
            qos_policies=qos,  # type: ignore[arg-type]
            flexcaches=flex,  # type: ignore[arg-type]
            svm_web_services=web,  # type: ignore[arg-type]
        )

    @staticmethod
    def _http_error(status: int) -> requests.HTTPError:
        response = requests.Response()
        response.status_code = status
        return requests.HTTPError(f"HTTP {status}", response=response)

    @pytest.mark.parametrize(
        ("model", "field"),
        [(OntapCloudTarget, "cloud_targets"), (OntapSvmWebService, "svm_web_services")],
    )
    def test_endpoint_not_available_is_empty(
        self, model: type[BaseModel], field: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        collector = _collector(api_client=MagicMock())
        _, fake = _fake_fetch(self._classes(), {model: self._http_error(404)})
        caplog.set_level(logging.DEBUG, logger=LOGGER)
        with patch.object(collector, "_fetch_model", side_effect=fake):
            result = collector._collect_storage_via_api()
        assert getattr(result, field) == []
        assert collector.restricted_fields == []
        assert len(result.aggregates) == 1

    @pytest.mark.parametrize("status", [401, 403])
    def test_permission_error_is_flagged_restricted(
        self, status: int, caplog: pytest.LogCaptureFixture
    ) -> None:
        collector = _collector(api_client=MagicMock())
        _, fake = _fake_fetch(self._classes(), {OntapSvmWebService: self._http_error(status)})
        caplog.set_level(logging.WARNING, logger=LOGGER)
        with patch.object(collector, "_fetch_model", side_effect=fake):
            result = collector._collect_storage_via_api()
        assert result.svm_web_services == []
        assert collector.restricted_fields == ["storage.svm_web_services"]
        assert any("keeping previous rows" in m for m in _messages(caplog, logging.WARNING))

    def test_ontap_not_authorized_code_is_flagged_restricted(self) -> None:
        response = requests.Response()
        response.status_code = 400
        response._content = b'{"error": {"code": "6691623", "message": "not authorized"}}'
        collector = _collector(api_client=MagicMock())
        _, fake = _fake_fetch(
            self._classes(), {OntapSvmWebService: requests.HTTPError("400", response=response)}
        )
        with patch.object(collector, "_fetch_model", side_effect=fake):
            collector._collect_storage_via_api()
        assert collector.restricted_fields == ["storage.svm_web_services"]

    @pytest.mark.parametrize(
        "error",
        [
            requests.ReadTimeout("timed out"),
            RuntimeError("boom"),
            ValueError("validation"),
            requests.HTTPError("HTTP 500"),
        ],
    )
    @pytest.mark.parametrize("model", [OntapCloudTarget, OntapSvmWebService])
    def test_other_errors_fail_the_phase(self, model: type[BaseModel], error: Exception) -> None:
        collector = _collector(api_client=MagicMock())
        _, fake = _fake_fetch(self._classes(), {model: error})
        with (
            patch.object(collector, "_fetch_model", side_effect=fake),
            pytest.raises(type(error)),
        ):
            collector._collect_storage_via_api()

    def test_server_error_status_fails_the_phase(self) -> None:
        collector = _collector(api_client=MagicMock())
        _, fake = _fake_fetch(self._classes(), {OntapCloudTarget: self._http_error(503)})
        with (
            patch.object(collector, "_fetch_model", side_effect=fake),
            pytest.raises(requests.HTTPError),
        ):
            collector._collect_storage_via_api()

    def test_required_model_failure_propagates(self) -> None:
        collector = _collector(api_client=MagicMock())
        _, fake = _fake_fetch(self._classes(), {OntapAggregate: RuntimeError("agg down")})
        with (
            patch.object(collector, "_fetch_model", side_effect=fake),
            pytest.raises(RuntimeError, match="agg down"),
        ):
            collector._collect_storage_via_api()


class TestLicensesAndMediator:
    def test_licenses_returns_the_fetched_list(self) -> None:
        from pynetappfoundry.models.ontap.cluster.licensing.licenses.model import (
            OntapLicensePackageResponse,
        )

        collector = _collector(api_client=MagicMock())
        lists, fake = _fake_fetch([OntapLicensePackageResponse])
        with patch.object(collector, "_fetch_model", side_effect=fake):
            result = collector._collect_licenses_via_api()
        assert result is lists[OntapLicensePackageResponse]

    def test_mediator_returns_first_item(self) -> None:
        first = OntapMediatorResponse(ip_address="10.0.0.1")
        second = OntapMediatorResponse(ip_address="10.0.0.2")
        collector = _collector(api_client=MagicMock())

        def fake(model_class: type[BaseModel]) -> Any:
            assert model_class is OntapMediatorResponse
            return [first, second]

        with patch.object(collector, "_fetch_model", side_effect=fake):
            assert collector._collect_mediator_via_api() is first

    def test_mediator_empty_result_gives_default(self) -> None:
        collector = _collector(api_client=MagicMock())
        with patch.object(collector, "_fetch_model", return_value=[]):
            assert collector._collect_mediator_via_api() == OntapMediatorResponse()

    def test_mediator_fetch_failure_gives_default_and_logs(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        collector = _collector(api_client=MagicMock())
        caplog.set_level(logging.DEBUG, logger=LOGGER)
        with patch.object(collector, "_fetch_model", side_effect=RuntimeError("no mediator")):
            result = collector._collect_mediator_via_api()
        assert result == OntapMediatorResponse()
        assert _messages(caplog, logging.DEBUG) == [
            "[collector] Mediator endpoint not available: no mediator"
        ]


class TestRelationshipsAndProtocols:
    def test_relationships_full_output(self) -> None:
        from pynetappfoundry.models.ontap.cluster.peers.model import OntapClusterPeer
        from pynetappfoundry.models.ontap.snapmirror.relationships.model import (
            OntapSnapmirrorRelationship,
        )
        from pynetappfoundry.models.ontap.svm.peers.model import OntapSvmPeer

        classes: list[type[BaseModel]] = [
            OntapSnapmirrorRelationship,
            OntapClusterPeer,
            OntapSvmPeer,
        ]
        collector = _collector(api_client=MagicMock())
        lists, fake = _fake_fetch(classes)
        with patch.object(collector, "_fetch_model", side_effect=fake):
            result = collector._collect_relationships_via_api()
        assert result == RelationshipsInfo(
            snapmirror_destinations=lists[OntapSnapmirrorRelationship],  # type: ignore[arg-type]
            cluster_peers=lists[OntapClusterPeer],  # type: ignore[arg-type]
            svm_peers=lists[OntapSvmPeer],  # type: ignore[arg-type]
        )

    def test_protocols_full_output(self) -> None:
        from pynetappfoundry.models.ontap.protocols.cifs.services.model import OntapCifsService
        from pynetappfoundry.models.ontap.protocols.cifs.shares.model import OntapCifsShare
        from pynetappfoundry.models.ontap.protocols.nfs.export_policies.model import (
            OntapExportPolicy,
        )
        from pynetappfoundry.models.ontap.protocols.nfs.services.model import OntapNfsService
        from pynetappfoundry.models.ontap.protocols.s3.buckets.model import OntapS3Bucket

        classes: list[type[BaseModel]] = [
            OntapExportPolicy,
            OntapCifsShare,
            OntapNfsService,
            OntapCifsService,
            OntapS3Bucket,
        ]
        collector = _collector(api_client=MagicMock())
        lists, fake = _fake_fetch(classes)
        with patch.object(collector, "_fetch_model", side_effect=fake):
            result = collector._collect_protocols_via_api()
        assert result == ProtocolsInfo(
            nfs_export_policies=lists[OntapExportPolicy],  # type: ignore[arg-type]
            cifs_shares=lists[OntapCifsShare],  # type: ignore[arg-type]
            nfs_services=lists[OntapNfsService],  # type: ignore[arg-type]
            cifs_services=lists[OntapCifsService],  # type: ignore[arg-type]
            s3_buckets=lists[OntapS3Bucket],  # type: ignore[arg-type]
        )


class TestWithSvmTopMetricsUsers:
    def test_keeps_storage_and_sets_users(self) -> None:
        from pynetappfoundry.models.ontap.svm.svms.top_metrics.users.model import (
            OntapTopMetricsSvmUser,
        )

        svm = OntapSvm(name="svm1", uuid="uuid-1")
        users = [OntapTopMetricsSvmUser(), OntapTopMetricsSvmUser()]
        collector = _collector(api_client=MagicMock())
        with patch.object(
            collector, "_collect_svm_top_metrics_users", return_value=users
        ) as collect:
            result = collector._with_svm_top_metrics_users(StorageInfo(svms=[svm]))
        collect.assert_called_once_with([svm])
        assert result == StorageInfo(svms=[svm], svm_top_metrics_users=users)


class TestRecordedCompleteness:
    """The collector records what each fetch reported, per cache path (#1353)."""

    @staticmethod
    def _http_error(status: int) -> requests.HTTPError:
        response = requests.Response()
        response.status_code = status
        return requests.HTTPError(f"HTTP {status}", response=response)

    def test_mediator_404_is_complete(self) -> None:
        collector = _collector(api_client=MagicMock())
        with patch.object(collector, "_fetch_model", side_effect=self._http_error(404)):
            collector._collect_mediator_via_api()
        assert collector._statuses["mediator"].state == "complete"
        assert collector.unread_paths == []

    def test_mediator_500_is_unread_and_not_fatal(self) -> None:
        collector = _collector(api_client=MagicMock())
        with patch.object(collector, "_fetch_model", side_effect=self._http_error(500)):
            result = collector._collect_mediator_via_api()
        assert result == OntapMediatorResponse()
        status = collector._statuses["mediator"]
        assert status.state == "incomplete"
        assert status.problems[0].detail == "HTTPError (HTTP 500)"
        assert collector.unread_paths == ["mediator"]

    def test_refused_role_is_unread_with_a_not_permitted_problem(self) -> None:
        collector = _collector(api_client=MagicMock())
        _, fake = _fake_fetch(
            TestStorageComposite._classes(), {OntapSvmWebService: self._http_error(403)}
        )
        with patch.object(collector, "_fetch_model", side_effect=fake):
            collector._collect_storage_via_api()
        status = collector._statuses["storage.svm_web_services"]
        assert status.state == "incomplete"
        assert status.problems[0].reason == "not_permitted"
        assert collector.unread_paths == ["storage.svm_web_services"]

    def test_optional_404_is_complete(self) -> None:
        collector = _collector(api_client=MagicMock())
        _, fake = _fake_fetch(
            TestStorageComposite._classes(), {OntapCloudTarget: self._http_error(404)}
        )
        with patch.object(collector, "_fetch_model", side_effect=fake):
            collector._collect_storage_via_api()
        assert collector._statuses["storage.cloud_targets"].state == "complete"
        assert collector.unread_paths == []

    def test_fetch_model_records_complete_for_its_path(self) -> None:
        collector = _collector(api_client=MagicMock())
        with patch("pynetappfoundry.cache._collector_api._fetch", return_value=[]):
            collector._fetch_model(OntapLun)
        assert collector._statuses["storage.luns"].state == "complete"

    def test_fetch_model_records_what_the_fetch_reports(self) -> None:
        from pynetappfoundry.cache.completeness import FetchProblem

        collector = _collector(api_client=MagicMock())

        def fake_fetch(model_class: Any, **kwargs: Any) -> list[Any]:
            kwargs["problems"].append(FetchProblem("OntapLun", "skipped_parent", parent="svm1"))
            return []

        with patch("pynetappfoundry.cache._collector_api._fetch", side_effect=fake_fetch):
            collector._fetch_model(OntapLun)
        status = collector._statuses["storage.luns"]
        assert status.state == "incomplete"
        assert status.problems[0].parent == "svm1"
        assert collector.unread_paths == []

    def test_failed_fetch_records_nothing(self) -> None:
        collector = _collector(api_client=MagicMock())
        with (
            patch("pynetappfoundry.cache._collector_api._fetch", side_effect=RuntimeError("x")),
            pytest.raises(RuntimeError),
        ):
            collector._fetch_model(OntapLun)
        assert collector._statuses == {}

    def test_traits_follow_incomplete_nodes(self) -> None:
        collector = _collector(api_client=MagicMock())
        collector._record_status("nodes", [], unread=True)
        collector._record_status("cluster_traits", [])
        collector._merge_status("cluster_traits", "nodes")
        assert collector._statuses["cluster_traits"].state == "incomplete"

    def test_svm_top_metrics_follow_incomplete_svms(self) -> None:
        collector = _collector(api_client=MagicMock())
        collector._record_status("storage.svms", [], unread=True)
        collector._record_status("storage.svm_top_metrics_users", [])
        collector._merge_status("storage.svm_top_metrics_users", "storage.svms")
        assert collector._statuses["storage.svm_top_metrics_users"].state == "incomplete"

    def test_complete_origin_leaves_derived_status_alone(self) -> None:
        collector = _collector(api_client=MagicMock())
        collector._record_status("storage.svms", [])
        collector._record_status("storage.svm_top_metrics_users", [])
        collector._merge_status("storage.svm_top_metrics_users", "storage.svms")
        assert collector._statuses["storage.svm_top_metrics_users"].state == "complete"

    def test_parameterized_skipped_parent_makes_the_path_incomplete(self) -> None:
        from pynetappfoundry.cache.ontap.svm.svms.top_metrics.users.mapping import (
            ONTAPTOPMETRICSSVMUSER_MAPPING,
        )

        collector = _collector(api_client=MagicMock())
        collector._api_cache.clear()
        svm = OntapSvm(name="svm-no-uuid")
        with patch.object(collector, "_cached_api_call", return_value={"records": []}):
            collector._collect_parameterized(ONTAPTOPMETRICSSVMUSER_MAPPING, [svm])
        status = collector._statuses["storage.svm_top_metrics_users"]
        assert status.state == "incomplete"
        assert status.problems[0].reason == "skipped_parent"
        assert status.problems[0].parent == "svm-no-uuid"
