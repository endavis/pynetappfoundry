"""REST API phases of the metadata collector (#899).

``ApiPhasesMixin`` holds the cached API call, the generic model fetch and
every API-only collection phase.  Composite phases (network, storage,
relationships, protocols) fan their per-model fetches out through
:func:`~pynetappfoundry.cache._collector_runner.run_tasks`.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from functools import partial
from typing import Any, TypeVar, cast

import requests
from pydantic import BaseModel

from pynetappfoundry.cache._collector_base import _CollectorState, logger
from pynetappfoundry.cache._collector_runner import (
    NETWORK_FETCH_WORKERS,
    PROTOCOLS_FETCH_WORKERS,
    RELATIONSHIPS_FETCH_WORKERS,
    STORAGE_FETCH_WORKERS,
    CollectionError,
    run_tasks,
)
from pynetappfoundry.cache._metadata import RelationshipsInfo
from pynetappfoundry.cache.completeness import (
    FetchProblem,
    problem_from_exception,
    request_path,
)
from pynetappfoundry.cache.fetchers import (
    _check_records,
    _parent_label,
    _resolve_parent_ids,
    is_vanished_parent,
)
from pynetappfoundry.cache.fetchers import fetch as _fetch
from pynetappfoundry.cache.field_mapping import TypeMapping
from pynetappfoundry.cache.field_mapping import (
    parse_api_record as _parse_api_record_raw,
)
from pynetappfoundry.cache.field_mapping import (
    parse_api_response as _parse_api_response_raw,
)
from pynetappfoundry.cache.ontap.svm.svms.top_metrics.users.mapping import (
    ONTAPTOPMETRICSSVMUSER_MAPPING,
)
from pynetappfoundry.models.ontap.cloud.targets.model import OntapCloudTarget
from pynetappfoundry.models.ontap.cluster.licensing.licenses.model import (
    OntapLicensePackageResponse,
)
from pynetappfoundry.models.ontap.cluster.mediators.model import OntapMediatorResponse
from pynetappfoundry.models.ontap.cluster.model import OntapCluster
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
from pynetappfoundry.models.ontap.cluster.peers.model import OntapClusterPeer
from pynetappfoundry.models.ontap.cluster.schedules.model import OntapSchedule
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.models.ontap.name_services.dns.model import OntapDns
from pynetappfoundry.models.ontap.network.ethernet.broadcast_domains.model import (
    OntapBroadcastDomain,
)
from pynetappfoundry.models.ontap.network.ip.interfaces.model import OntapIpInterface
from pynetappfoundry.models.ontap.network.ip.subnets.model import OntapIpSubnet
from pynetappfoundry.models.ontap.network.model import NetworkInfo
from pynetappfoundry.models.ontap.private.cli.vserver.services.web.model import (
    OntapSvmWebService,
)
from pynetappfoundry.models.ontap.protocols.cifs.services.model import OntapCifsService
from pynetappfoundry.models.ontap.protocols.cifs.shares.model import OntapCifsShare
from pynetappfoundry.models.ontap.protocols.model import ProtocolsInfo
from pynetappfoundry.models.ontap.protocols.nfs.export_policies.model import OntapExportPolicy
from pynetappfoundry.models.ontap.protocols.nfs.services.model import OntapNfsService
from pynetappfoundry.models.ontap.protocols.s3.buckets.model import OntapS3Bucket
from pynetappfoundry.models.ontap.protocols.san.igroups.model import OntapIgroup
from pynetappfoundry.models.ontap.snapmirror.relationships.model import (
    OntapSnapmirrorRelationship,
)
from pynetappfoundry.models.ontap.storage.aggregates.model import OntapAggregate
from pynetappfoundry.models.ontap.storage.flexcache.flexcaches.model import OntapFlexcache
from pynetappfoundry.models.ontap.storage.luns.model import OntapLun
from pynetappfoundry.models.ontap.storage.model import StorageInfo
from pynetappfoundry.models.ontap.storage.qos.policies.model import OntapQosPolicy
from pynetappfoundry.models.ontap.storage.qtrees.model import OntapQtree
from pynetappfoundry.models.ontap.storage.snapshot_policies.model import OntapSnapshotPolicy
from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume
from pynetappfoundry.models.ontap.svm.peers.model import OntapSvmPeer
from pynetappfoundry.models.ontap.svm.svms.model import OntapSvm
from pynetappfoundry.models.ontap.svm.svms.top_metrics.users.model import OntapTopMetricsSvmUser

# Cache collector skips realtime fields (volatile metrics not persisted).
parse_api_record = partial(_parse_api_record_raw, skip_realtime=True)
parse_api_response = partial(_parse_api_response_raw, skip_realtime=True)

_T = TypeVar("_T")

# Storage fetches that may legitimately have no endpoint on a cluster (ADR-0021).
_OPTIONAL_MODELS: frozenset[type[BaseModel]] = frozenset({OntapCloudTarget, OntapSvmWebService})
_PERMISSION_STATUSES = frozenset({401, 403})
# ONTAP error code "User is not authorized for this operation" (documented with HTTP 400).
_PERMISSION_ERROR_CODES = frozenset({"6691623"})


def _model_path(model_class: type[BaseModel]) -> str | None:
    """Return the cache path a model class is stored under, or ``None`` when it has none."""
    return _model_paths().get(model_class)


@functools.cache
def _model_paths() -> dict[type[BaseModel], str]:
    """Map each cached model class to its cache path (first path wins)."""
    from pynetappfoundry.cache.db_schema import _ensure_registry

    paths: dict[type[BaseModel], str] = {}
    for path, spec in _ensure_registry().items():
        paths.setdefault(spec.model_class, path)
    return paths


def _http_status(error: Exception) -> int | None:
    """Return the HTTP status carried by *error*, or ``None`` if it is not an HTTP error."""
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return int(error.response.status_code)
    return None


def _is_permission_error(error: Exception) -> bool:
    """True for HTTP 401/403, or an ONTAP "not authorized" error code in the body."""
    if _http_status(error) in _PERMISSION_STATUSES:
        return True
    if not isinstance(error, requests.HTTPError) or error.response is None:
        return False
    try:
        code = str(error.response.json()["error"]["code"])
    except (ValueError, KeyError, TypeError):
        return False
    return code in _PERMISSION_ERROR_CODES


class ApiPhasesMixin(_CollectorState):
    """Cached API access and the API-only collection phases."""

    # -------------------------------------------------------------------------
    # API access
    # -------------------------------------------------------------------------

    def _cached_api_call(self, endpoint: str, method: str = "GET", *, paginate: bool = True) -> Any:
        """Make an API call with caching to avoid duplicate requests.

        Concurrent callers for the same endpoint share one request: the first
        caller fetches (outside the lock, so other endpoints stay parallel)
        and the rest wait on its in-flight future.  A failed request is
        shared with the waiting callers but never cached, so a later call
        retries.

        Args:
            endpoint: The API endpoint to call.
            method: HTTP method (default GET).
            paginate: When True (default), use ``get_all_records()`` to
                follow pagination and merge all pages.  When False, use
                ``call_endpoint()`` which returns only the first page
                (suitable for single-object endpoints like ``/cluster``).

        Returns:
            API response data (from cache if available).
        """
        if not self.api_client:
            return None

        api_client = self.api_client

        def call() -> Any:
            logger.debug("%s API call: %s %s", self._log_prefix, method, endpoint)
            if paginate:
                return api_client.get_all_records(endpoint, method=method)
            return api_client.call_endpoint(endpoint, method=method)

        return self._single_flight(f"{method}:{endpoint}", call)

    def _single_flight(self, cache_key: str, call: Callable[[], _T]) -> _T:
        """Run ``call`` once per ``cache_key``, sharing and caching its result.

        The first caller runs ``call`` outside the lock (so other keys stay
        parallel) and concurrent callers wait on its in-flight future.  A
        failure is shared with the waiting callers but never cached, so a
        later call retries.  Results live in ``_api_cache`` until
        ``_clear_cache()``.

        Args:
            cache_key: Identity of the call (e.g. ``"GET:/cluster"``).
            call: Zero-argument callable that produces the value.

        Returns:
            The value from ``call`` (from cache if available).
        """
        waiting_on: Future[Any] | None = None
        own_future: Future[Any] | None = None
        with self._cache_lock:
            if cache_key in self._api_cache:
                logger.debug("%s API cache hit: %s", self._log_prefix, cache_key)
                return cast(_T, self._api_cache[cache_key])
            waiting_on = self._inflight.get(cache_key)
            if waiting_on is None:
                own_future = Future()
                self._inflight[cache_key] = own_future

        if own_future is None:
            logger.debug("%s API call in flight, waiting: %s", self._log_prefix, cache_key)
            assert waiting_on is not None
            return cast(_T, waiting_on.result())

        try:
            response = call()
        except BaseException as e:
            with self._cache_lock:
                self._inflight.pop(cache_key, None)
            own_future.set_exception(e)
            raise

        with self._cache_lock:
            self._api_cache[cache_key] = response
            self._inflight.pop(cache_key, None)
        own_future.set_result(response)
        return response

    def _clear_cache(self) -> None:
        """Clear the API response cache."""
        with self._cache_lock:
            self._api_cache.clear()

    def _fetch_model(self, model_class: type[BaseModel]) -> Any:
        """Delegate to the generic ``fetch()`` dispatcher for one model class.

        Thin shim used by composite phase methods so that each per-model
        fetch can be submitted to a ``ThreadPoolExecutor`` (preserving
        the existing parallelism). Always supplies the collector's
        shared ``_results_cache`` so that post-collection hooks can
        short-circuit cross-model dependencies.

        A fetch that returns passes a problem sink to ``fetch()`` and records the
        model's cache path as complete or incomplete from what it reported (#1353).
        A fetch that raises records nothing here: the caller decides what that means.
        """
        problems: list[FetchProblem] = []
        result = _fetch(
            model_class,
            cluster=self._cluster_name,
            config=None,
            api_client=self.api_client,  # type: ignore[arg-type]
            cli_client=self.cli_client,
            results_cache=self._results_cache,
            log_prefix=self._log_prefix,
            problems=problems,
        )
        path = _model_path(model_class)
        if path is not None:
            self._record_status(path, problems)
        return result

    def _collect_parameterized(
        self,
        mapping: TypeMapping,
        parent_objects: Sequence[BaseModel],
    ) -> list[BaseModel]:
        """Fetch child records from a parameterized endpoint by iterating parents.

        For each parent object, substitutes the parent's identifier into the
        URL placeholder, fetches child records, and aggregates them.

        Args:
            mapping: Child TypeMapping (must have parent_mapping and parent_id_field set).
            parent_objects: List of already-collected parent model instances.

        The mapping's cache path is recorded complete, or incomplete when a parent
        was skipped or a response had no records list (#1353); a parent that
        vanished (HTTP 404) is reported but does not make it incomplete.

        Returns:
            Aggregated list of child model instances across all parents.

        Raises:
            ValueError: If mapping.parent_mapping or mapping.parent_id_field is not set.
        """
        if not mapping.parent_mapping:
            raise ValueError(
                f"{mapping.name}: parent_mapping must be set for parameterized collection"
            )
        if not mapping.effective_parent_id_fields():
            raise ValueError(
                f"{mapping.name}: parent_id_field must be set for parameterized collection"
            )

        problems: list[FetchProblem] = []
        aggregated: list[BaseModel] = []
        for parent in parent_objects:
            values, missing = _resolve_parent_ids(mapping, parent)
            if values is None:
                parent_name = getattr(parent, "name", repr(parent))
                logger.warning(
                    "%s SKIP_PARENT: %s - parent %s has no '%s'",
                    self._log_prefix,
                    mapping.name,
                    parent_name,
                    missing,
                )
                problems.append(
                    FetchProblem(
                        mapping=mapping.name,
                        reason="skipped_parent",
                        request=request_path(mapping.api_endpoint),
                        parent=_parent_label(parent),
                        detail=f"parent has no '{missing}'",
                    )
                )
                continue

            # A value that cannot be used in a path (empty, "." or "..") raises.
            url = mapping.build_parameterized_url(values[0] if len(values) == 1 else values)
            try:
                response = self._cached_api_call(url)
                _check_records(mapping, response, url, problems)
                children = parse_api_response(
                    mapping, response, self._log_prefix, self._log_missing_fields
                )
                aggregated.extend(children)
            except Exception as e:
                if not is_vanished_parent(e):
                    raise
                logger.warning(
                    "%s CHILD_PARENT_GONE: %s for parent %s - %s",
                    self._log_prefix,
                    mapping.name,
                    getattr(parent, "name", repr(parent)),
                    e,
                )
                problems.append(
                    FetchProblem(
                        mapping=mapping.name,
                        reason="parent_gone",
                        request=request_path(url),
                        parent=_parent_label(parent),
                        detail="HTTP 404",
                    )
                )

        path = _model_path(mapping.model_class)
        if path is not None:
            self._record_status(path, problems)
        return aggregated

    def _api_phase(self, label: str, via: Callable[[], _T]) -> _T:
        """Run an API-only phase: require a client, log and re-raise failures.

        Args:
            label: Human-readable phase label used in the error messages.
            via: The ``_collect_*_via_api`` method to run.

        Raises:
            CollectionError: If no API client is available.
        """
        if not self.api_client:
            raise CollectionError(
                f"{self._log_prefix} API_FAILURE: {label} - no API client available"
            )
        try:
            return via()
        except Exception as e:
            logger.error(
                "%s API_FAILURE: %s - %s: %s",
                self._log_prefix,
                label,
                type(e).__name__,
                e,
            )
            raise

    def _fetch_tasks(
        self, model_tasks: Sequence[tuple[str, type[BaseModel]]]
    ) -> list[tuple[str, Callable[[], Any]]]:
        """Bind each ``(key, model_class)`` to a ``_fetch_model`` call."""
        return [(key, partial(self._fetch_model, mc)) for key, mc in model_tasks]

    # -------------------------------------------------------------------------
    # Cluster Info / Nodes
    # -------------------------------------------------------------------------

    def collect_cluster_info(self) -> OntapCluster:
        """Collect cluster identity information (API-only).

        Returns:
            OntapCluster object.

        Raises:
            CollectionError: If no API client is available.
            Exception: If the API call fails.
        """
        return self._api_phase("Cluster info", self._collect_cluster_info_via_api)

    def _collect_cluster_info_via_api(self) -> OntapCluster:
        """Collect cluster info using REST API.

        Returns:
            OntapCluster from /cluster endpoint.
        """
        if not self.api_client:
            logger.debug("%s No API client available for cluster info collection", self._log_prefix)
            return OntapCluster()

        return cast(OntapCluster, self._fetch_model(OntapCluster))

    def collect_cluster_traits(self) -> ClusterTraits:
        """Collect the computed cluster traits (``is_ha``, ``is_cloud``).

        Returns:
            ClusterTraits derived from the collected nodes.

        Raises:
            CollectionError: If no API client is available.
            Exception: If the API call fails.
        """
        return self._api_phase("Cluster traits", self._collect_cluster_traits_via_api)

    def _collect_cluster_traits_via_api(self) -> ClusterTraits:
        """Compute cluster traits from the nodes fetched via REST API.

        Returns:
            ClusterTraits; defaults when there is no API client.
        """
        if not self.api_client:
            logger.debug("%s No API client available for cluster traits", self._log_prefix)
            return ClusterTraits()

        # Nodes first: fills _results_cache so fetch() does not fetch them again.
        self._collect_nodes_via_api()
        traits = cast(ClusterTraits, self._fetch_model(ClusterTraits))
        # Derived from the nodes: short nodes make the traits unconfirmed too.
        self._merge_status("cluster_traits", "nodes")
        return traits

    def collect_nodes(self) -> list[OntapNodeResponse]:
        """Collect node information (API-only).

        Returns:
            List of OntapNodeResponse objects.

        Raises:
            CollectionError: If no API client is available.
            Exception: If the API call fails.
        """
        return self._api_phase("Nodes", self._collect_nodes_via_api)

    def _collect_nodes_via_api(self) -> list[OntapNodeResponse]:
        """Collect nodes using REST API.

        Returns:
            List of OntapNodeResponse from /cluster/nodes endpoint.
        """
        if not self.api_client:
            logger.debug("%s No API client available for nodes collection", self._log_prefix)
            return []

        nodes = self._single_flight(
            "model:OntapNodeResponse",
            lambda: cast(list[OntapNodeResponse], self._fetch_model(OntapNodeResponse)),
        )
        # Publish for downstream phases (e.g. cluster's compute_is_ha hook).
        self._results_cache["OntapNodeResponse"] = nodes
        return nodes

    # -------------------------------------------------------------------------
    # Network
    # -------------------------------------------------------------------------

    def collect_network(self) -> NetworkInfo:
        """Collect network configuration (API-only).

        Returns:
            NetworkInfo object.

        Raises:
            CollectionError: If no API client is available.
            Exception: If the API call fails.
        """
        return self._api_phase("Network", self._collect_network_via_api)

    def _collect_network_via_api(self) -> NetworkInfo:
        """Collect network info using REST API.

        Makes parallel API calls for improved performance.

        Returns:
            NetworkInfo from various network endpoints.
        """
        if not self.api_client:
            logger.debug("%s No API client available for network collection", self._log_prefix)
            return NetworkInfo()

        # Each task fetches one model class via the generic fetch() dispatcher;
        # the IP spaces come from a cached raw call.
        ipspace_url = "/network/ipspaces?fields=*"
        model_tasks: list[tuple[str, type[BaseModel]]] = [
            ("ip_interfaces", OntapIpInterface),
            ("broadcast_domains", OntapBroadcastDomain),
            ("dns", OntapDns),
            ("subnets", OntapIpSubnet),
        ]
        tasks: list[tuple[str, Callable[[], Any]]] = [
            *self._fetch_tasks(model_tasks),
            ("ipspace_response", partial(self._cached_api_call, ipspace_url)),
        ]
        results = run_tasks(tasks, parallel=self.parallel, max_workers=NETWORK_FETCH_WORKERS)

        ipspace_response = results.get("ipspace_response") or {}
        logger.debug(
            "%s API response: %d IPspaces",
            self._log_prefix,
            len(ipspace_response.get("records", [])),
        )
        ipspaces = [r.get("name", "") for r in ipspace_response.get("records", [])]
        ipspace_problems: list[FetchProblem] = []
        if "records" not in ipspace_response:
            ipspace_problems.append(
                FetchProblem(
                    mapping="NetworkInfo",
                    reason="missing_records",
                    request=request_path(ipspace_url),
                    detail="no 'records' in the response",
                )
            )
        self._record_status("network", ipspace_problems)

        return NetworkInfo(
            ip_interfaces=cast(list[OntapIpInterface], results["ip_interfaces"]),
            ethernet_broadcast_domains=cast(
                list[OntapBroadcastDomain], results["broadcast_domains"]
            ),
            ipspaces=ipspaces,
            dns=cast(list[OntapDns], results["dns"]),
            ip_subnets=cast(list[OntapIpSubnet], results["subnets"]),
        )

    # -------------------------------------------------------------------------
    # Storage
    # -------------------------------------------------------------------------

    def collect_storage(self) -> StorageInfo:
        """Collect storage topology information (API-only).

        Returns:
            StorageInfo object.

        Raises:
            CollectionError: If no API client is available.
            Exception: If the API call fails.
        """
        return self._api_phase("Storage", self._collect_storage_via_api)

    def _collect_storage_via_api(self) -> StorageInfo:
        """Collect storage info using REST API.

        Makes parallel API calls for improved performance.

        Returns:
            StorageInfo from aggregate, SVM, and cloud target endpoints.
        """
        if not self.api_client:
            logger.debug("%s No API client available for storage collection", self._log_prefix)
            return StorageInfo()

        # OntapCloudTarget tolerates absence on older ONTAP versions and
        # OntapSvmWebService tolerates a role without private CLI access.
        model_tasks: list[tuple[str, type[BaseModel]]] = [
            ("aggregates", OntapAggregate),
            ("svms", OntapSvm),
            ("cloud_targets", OntapCloudTarget),
            ("volumes", OntapVolume),
            ("qtrees", OntapQtree),
            ("snapshot_policies", OntapSnapshotPolicy),
            ("schedules", OntapSchedule),
            ("luns", OntapLun),
            ("igroups", OntapIgroup),
            ("qos_policies", OntapQosPolicy),
            ("flexcaches", OntapFlexcache),
            ("svm_web_services", OntapSvmWebService),
        ]

        def safe_fetch_model(key: str, model_class: type[BaseModel]) -> Any:
            """Fetch a model; only "endpoint not available" is an empty optional fetch.

            HTTP 404 on an optional model is stored as an empty list. HTTP 401/403
            (a restricted role) returns an empty list too but records the field in
            ``restricted_fields`` so the refresher keeps the previous rows. Any
            other error (timeout, 5xx, validation) propagates and fails the phase.
            """
            try:
                return self._fetch_model(model_class)
            except Exception as e:
                if model_class not in _OPTIONAL_MODELS:
                    raise
                status = _http_status(e)
                if status == 404:
                    logger.debug(
                        "%s %s endpoint not available (HTTP 404): %s", self._log_prefix, key, e
                    )
                    self._record_status(f"storage.{key}", [])
                    return []
                if _is_permission_error(e):
                    logger.warning(
                        "%s %s not permitted for this role (HTTP %s); keeping previous rows: %s",
                        self._log_prefix,
                        key,
                        status,
                        e,
                    )
                    self.restricted_fields.append(f"storage.{key}")
                    self._record_status(
                        f"storage.{key}",
                        [problem_from_exception(model_class.__name__, e, reason="not_permitted")],
                        unread=True,
                    )
                    return []
                raise

        tasks = [(key, partial(safe_fetch_model, key, mc)) for key, mc in model_tasks]
        results = run_tasks(tasks, parallel=self.parallel, max_workers=STORAGE_FETCH_WORKERS)

        return StorageInfo(
            aggregates=cast(list[OntapAggregate], results["aggregates"]),
            svms=cast(list[OntapSvm], results["svms"]),
            cloud_targets=cast(list[OntapCloudTarget], results["cloud_targets"]),
            volumes=cast(list[OntapVolume], results["volumes"]),
            qtrees=cast(list[OntapQtree], results["qtrees"]),
            snapshot_policies=cast(list[OntapSnapshotPolicy], results["snapshot_policies"]),
            schedules=cast(list[OntapSchedule], results["schedules"]),
            luns=cast(list[OntapLun], results["luns"]),
            igroups=cast(list[OntapIgroup], results["igroups"]),
            qos_policies=cast(list[OntapQosPolicy], results["qos_policies"]),
            flexcaches=cast(list[OntapFlexcache], results["flexcaches"]),
            svm_web_services=cast(list[OntapSvmWebService], results["svm_web_services"]),
        )

    # -------------------------------------------------------------------------
    # Licenses / Mediator
    # -------------------------------------------------------------------------

    def collect_licenses(self) -> list[OntapLicensePackageResponse]:
        """Collect licensing information (API-only).

        Returns:
            List of OntapLicensePackageResponse objects.

        Raises:
            CollectionError: If no API client is available.
            Exception: If the API call fails.
        """
        return self._api_phase("Licenses", self._collect_licenses_via_api)

    def _collect_licenses_via_api(self) -> list[OntapLicensePackageResponse]:
        """Collect licenses using REST API.

        Returns:
            List of OntapLicensePackageResponse from /cluster/licensing/licenses endpoint.
        """
        if not self.api_client:
            logger.debug("%s No API client available for license collection", self._log_prefix)
            return []

        return cast(
            list[OntapLicensePackageResponse], self._fetch_model(OntapLicensePackageResponse)
        )

    def collect_mediator(self) -> OntapMediatorResponse:
        """Collect ONTAP Mediator information (API-only).

        Returns:
            OntapMediatorResponse object.

        Raises:
            CollectionError: If no API client is available.
        """
        return self._api_phase("Mediator", self._collect_mediator_via_api)

    def _collect_mediator_via_api(self) -> OntapMediatorResponse:
        """Collect mediator info using REST API.

        Returns:
            OntapMediatorResponse from /cluster/mediators endpoint.
        """
        if not self.api_client:
            return OntapMediatorResponse()
        try:
            parsed = cast(list[OntapMediatorResponse], self._fetch_model(OntapMediatorResponse))
            if parsed:
                return parsed[0]
        except Exception as e:
            logger.debug("%s Mediator endpoint not available: %s", self._log_prefix, e)
            if _http_status(e) == 404:
                self._record_status("mediator", [])
            else:
                # Not "no mediator": the answer is unknown, so the previous row stays.
                self._record_status(
                    "mediator",
                    [problem_from_exception("OntapMediatorResponse", e)],
                    unread=True,
                )

        return OntapMediatorResponse()

    # -------------------------------------------------------------------------
    # Relationships
    # -------------------------------------------------------------------------

    def collect_relationships(self) -> RelationshipsInfo:
        """Collect cluster relationships information (API-only).

        Returns:
            RelationshipsInfo object.

        Raises:
            CollectionError: If no API client is available.
            Exception: If the API call fails.
        """
        return self._api_phase("Relationships", self._collect_relationships_via_api)

    def _collect_relationships_via_api(self) -> RelationshipsInfo:
        """Collect relationships using REST API.

        Makes parallel API calls for improved performance.

        Returns:
            RelationshipsInfo from snapmirror and cluster peer endpoints.
        """
        if not self.api_client:
            logger.debug(
                "%s No API client available for relationships collection", self._log_prefix
            )
            return RelationshipsInfo()

        model_tasks: list[tuple[str, type[BaseModel]]] = [
            ("snapmirror_destinations", OntapSnapmirrorRelationship),
            ("cluster_peers", OntapClusterPeer),
            ("svm_peers", OntapSvmPeer),
        ]
        results = run_tasks(
            self._fetch_tasks(model_tasks),
            parallel=self.parallel,
            max_workers=RELATIONSHIPS_FETCH_WORKERS,
        )

        return RelationshipsInfo(
            snapmirror_destinations=cast(
                list[OntapSnapmirrorRelationship], results["snapmirror_destinations"]
            ),
            cluster_peers=cast(list[OntapClusterPeer], results["cluster_peers"]),
            svm_peers=cast(list[OntapSvmPeer], results["svm_peers"]),
        )

    # -------------------------------------------------------------------------
    # Parameterized Endpoint Collection
    # -------------------------------------------------------------------------

    def _with_svm_top_metrics_users(self, storage_info: StorageInfo) -> StorageInfo:
        """Return *storage_info* with ``svm_top_metrics_users`` collected for its SVMs."""
        svm_top_metrics_users = self._collect_svm_top_metrics_users(storage_info.svms)
        return storage_info.model_copy(update={"svm_top_metrics_users": svm_top_metrics_users})

    def _collect_svm_top_metrics_users(self, svms: list[OntapSvm]) -> list[OntapTopMetricsSvmUser]:
        """Collect top-metrics users per SVM using parameterized endpoint.

        Args:
            svms: List of collected SVM objects (parents).

        Returns:
            Aggregated list of OntapTopMetricsSvmUser across all SVMs.
        """
        if not self.api_client:
            return []
        users = cast(
            list[OntapTopMetricsSvmUser],
            self._collect_parameterized(ONTAPTOPMETRICSSVMUSER_MAPPING, svms),
        )
        # Per-SVM results of a short SVM list are short too.
        self._merge_status("storage.svm_top_metrics_users", "storage.svms")
        return users

    # -------------------------------------------------------------------------
    # Protocols
    # -------------------------------------------------------------------------

    def collect_protocols(self) -> ProtocolsInfo:
        """Collect protocol configuration information (API-only).

        Returns:
            ProtocolsInfo object.

        Raises:
            CollectionError: If no API client is available.
            Exception: If the API call fails.
        """
        return self._api_phase("Protocols", self._collect_protocols_via_api)

    def _collect_protocols_via_api(self) -> ProtocolsInfo:
        """Collect protocol info using REST API.

        Makes parallel API calls for improved performance.

        Returns:
            ProtocolsInfo from various protocol endpoints.
        """
        if not self.api_client:
            logger.debug("%s No API client available for protocols collection", self._log_prefix)
            return ProtocolsInfo()

        model_tasks: list[tuple[str, type[BaseModel]]] = [
            ("nfs_export_policies", OntapExportPolicy),
            ("cifs_shares", OntapCifsShare),
            ("nfs_services", OntapNfsService),
            ("cifs_services", OntapCifsService),
            ("s3_buckets", OntapS3Bucket),
        ]
        results = run_tasks(
            self._fetch_tasks(model_tasks),
            parallel=self.parallel,
            max_workers=PROTOCOLS_FETCH_WORKERS,
        )

        return ProtocolsInfo(
            nfs_export_policies=cast(list[OntapExportPolicy], results["nfs_export_policies"]),
            cifs_shares=cast(list[OntapCifsShare], results["cifs_shares"]),
            nfs_services=cast(list[OntapNfsService], results["nfs_services"]),
            cifs_services=cast(list[OntapCifsService], results["cifs_services"]),
            s3_buckets=cast(list[OntapS3Bucket], results["s3_buckets"]),
        )
