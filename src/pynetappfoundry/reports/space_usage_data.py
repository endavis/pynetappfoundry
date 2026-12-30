"""Data-building for the space-usage report: the volume rows and the hierarchy, before any sheet.

``gather_space_usage`` reads every cluster's volumes through the API client and returns the rows,
the divisions tree marking which cluster and data types have data, and the clusters that failed.
``totals_providers`` and ``totals_cluster_types`` pick the blocks the Totals sheet lists.  The
command in ``pynetappfoundry.cli.commands.reports.space_usage`` writes the workbook.  Nothing
here imports the CLI or a rendering library; the command passes callbacks where output is wanted.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
from pynetappfoundry.query import QuerySet
lazy from pynetappfoundry.core.cluster_platform import cluster_platform
lazy from pynetappfoundry.core.config import Config
lazy from pynetappfoundry.core.models import ClusterConfig
lazy from pynetappfoundry.reports._hierarchy import location, nest
lazy from pynetappfoundry.utils.size import approximate_size_specific

CLUSTER_TYPES: tuple[str, ...] = ("CVO", "CVO HA", "On-prem", "On-prem HA")


@dataclass
class SpaceUsageData:
    """What the space-usage report reads from the clusters."""

    volume_rows: list[list[Any]] = field(default_factory=list)
    divisions: dict[str, Any] = field(default_factory=dict)
    # Clusters that could not be read, with the reason, in the order they failed.
    failed: dict[str, str] = field(default_factory=dict)


def _region_leaf() -> dict[str, dict[str, bool]]:
    """Return the cluster-type / data-type flags for one region, none marked yet."""
    return {
        "CVO HA": {"RW": False, "DP": False},
        "CVO": {"RW": False, "DP": False},
        "On-prem HA": {"RW": False, "DP": False},
        "On-prem": {"RW": False, "DP": False},
    }


def new_divisions(clusters: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Build the divisions hierarchy (div, bu, app, env, subapp, cloud, region) from *clusters*."""
    divisions: dict[str, Any] = {}
    for details in clusters.values():
        nest(divisions, location(details), _region_leaf)
    return divisions


def gather_space_usage(
    config: Config,
    clusters: Mapping[str, Mapping[str, Any]],
    *,
    divisions: dict[str, Any],
    client_factory: Callable[..., Any] = ONTAPAPIClient,
    queryset_factory: Callable[..., Any] = QuerySet,
    on_cluster: Callable[[str], None] | None = None,
    on_error: Callable[[str, Exception], None] | None = None,
) -> SpaceUsageData:
    """Read every cluster's volumes (SVM root volumes excluded) into report rows.

    A cluster's rows and ``divisions`` marks are kept only when the whole cluster was read; a
    failing cluster is recorded in ``failed`` instead.

    Args:
        config: The loaded configuration, passed to the client and the queries.
        clusters: Cluster name to its details.
        divisions: The tree from ``new_divisions``; marked in place where data was found.
        client_factory: Builds the API client from ``cluster=`` and ``config=``.
        queryset_factory: Builds a query from the model, client and ``config=``.
        on_cluster: Called with the cluster name before it is read.
        on_error: Called with the cluster name and the exception when a cluster fails.
    """
    # Lazy: importing the models pulls in the model registry (#960).
    from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
    from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume

    data = SpaceUsageData(divisions=divisions)
    for name, details in clusters.items():
        if on_cluster is not None:
            on_cluster(name)

        # A cluster's rows are kept only when the whole cluster was read.
        cluster_rows: list[list[Any]] = []
        cluster_marks: list[tuple[str, str]] = []

        try:
            cluster_config = ClusterConfig(**details)
            client = client_factory(cluster=cluster_config, config=config)

            # Detect cluster type
            nodes: list[OntapNodeResponse] = queryset_factory(
                OntapNodeResponse, client, config=config
            ).all()
            cluster_type = cluster_platform(nodes).cluster_type

            # Get volumes (exclude SVM root volumes)
            volumes: list[OntapVolume] = (
                queryset_factory(OntapVolume, client, config=config).filter(is_svm_root=False).all()
            )

            div = details.get("div", "")
            bu = details.get("bu", "")
            app = details.get("app", "")
            env = details.get("env", "")
            subapp = details.get("subapp", "")
            cloud = details.get("cloud", "")
            region = details.get("region", "")
            tags = details.get("tags", [])

            for volume in volumes:
                vol_size = volume.size
                size_tib = float(
                    f"{approximate_size_specific(vol_size, 'TiB', withsuffix=False):.7f}"
                )

                used_tib: float | None
                if volume.state == "offline":
                    # Used space is unknown while offline: leave it blank, not zero.
                    used_tib = None
                else:
                    used_bytes = volume.space.used
                    size_val = approximate_size_specific(used_bytes, "TiB", withsuffix=False)
                    used_tib = float(f"{size_val:.7f}")

                data_type = volume.type_.upper()

                cluster_marks.append((cluster_type, data_type))

                # Calculate percent used
                percent_used: float | None
                if used_tib is None:
                    percent_used = None
                elif size_tib > 0:
                    percent_used = float(f"{(used_tib / size_tib) * 100:.3f}")
                else:
                    percent_used = 0.0

                cluster_rows.append(
                    [
                        div,
                        bu,
                        name,
                        app,
                        env,
                        subapp,
                        cloud,
                        region,
                        cluster_type,
                        data_type,
                        volume.name,
                        volume.state,
                        ",".join(tags) if tags else "",
                        size_tib,
                        used_tib,
                        percent_used,
                    ]
                )

            data.volume_rows.extend(cluster_rows)
            for mark_type, mark_data in cluster_marks:
                # Mark this combination as having data
                divisions[div][bu][app][env][subapp][cloud][region][mark_type][mark_data] = True

        except Exception as e:
            data.failed[name] = str(e)
            if on_error is not None:
                on_error(name, e)
    return data


def totals_providers(rows: Sequence[Sequence[Any]]) -> list[str]:
    """Return the lower-cased cloud values to total: Azure and AWS first, then the rest.

    Every cloud present in the volume rows gets a block (GCP, on-prem as ``""``, and any other
    value), so no volume is left out of the totals.
    """
    seen = {str(row[6]).lower() for row in rows}
    extra = sorted(seen - {"azure", "aws"})
    return ["azure", "aws", *extra]


def totals_cluster_types(rows: Sequence[Sequence[Any]], provider: str) -> list[str]:
    """Cluster types to total for *provider*: those found, plus CVO and CVO HA for Azure/AWS."""
    found = {str(r[8]) for r in rows if str(r[6]).lower() == provider}
    if provider in ("azure", "aws"):
        found |= {"CVO", "CVO HA"}
    return [t for t in CLUSTER_TYPES if t in found] or ["CVO", "CVO HA"]
