"""Dump metrics from Data Infrastructure Insights.

Rewrites ``nf metrics dump --source dii`` to use the DII ``/lake/query/timeseries``
POST endpoint with per-volume granularity, matching the sysadmin reference
script (``dump_cluster_metrics_dii.py``).

Breaking change: ``--days`` is replaced by the required ``--date YYYY-MM-DD``
option. The SQLite database filename now includes the date (e.g.
``<cluster>_2025-04-13_metrics.db``) and each table stores data for one
SVM/volume pair. The table name is ``m_<svm>_2<volume>`` where, in each of the
two names, ``_`` becomes ``__``, ``-`` becomes ``_0``, ``.`` becomes ``_1`` and
an ASCII uppercase letter ``X`` becomes ``_x`` (see :func:`_table_name`). The
mapping is injective even case-insensitively (SQLite table names are), so two
different SVM/volume pairs never share a table, and the result is lowercase
with no hyphen or dot.
Tables written by older versions (``{vserver_name}-{volume_name}``) are left
untouched; they are never read, merged, renamed or dropped.

Exit codes follow ADR-0022: a client or window error, or any cluster or volume
that could not be dumped, exits 1 (after every cluster has been processed).
With ``--allow-partial`` a run that stored the rows of at least one volume and had
no database write fail exits 0; the failures are still named on stderr.

The aggregation interval and total window length are configurable via
``--interval`` (default ``60s``) and ``--window-days`` (default ``3``,
centered on ``--date``).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import click

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.options import allow_partial_option, cluster_selector
lazy from pynetappfoundry.cli.errors import EXIT_FAILED, CliError, raise_or_accept
lazy from pynetappfoundry.cli.utils import (
    print_debug,
    print_error,
    print_exception,
    print_info,
    print_success,
    print_warning,
)
lazy from pynetappfoundry.clients.dii.api import DIIAPIClient
lazy from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
lazy from pynetappfoundry.core.config import Config
lazy from pynetappfoundry.core.models import ClusterConfig
lazy from pynetappfoundry.db.metrics import _TABLE_NAME_PATTERN, MetricDB
lazy from pynetappfoundry.query import Query, QuerySet

logger = logging.getLogger(__name__)

#: Ordered list of DII workload_volume metrics fetched for every volume.
_METRICS: list[str] = [
    "read_ops",
    "write_ops",
    "read_throughput",
    "write_throughput",
    "read_latency",
    "write_latency",
]

_DEFAULT_INTERVAL = "60s"
_DEFAULT_WINDOW_DAYS = 3


@click.command("dump")
@cluster_selector()
@click.option(
    "--source",
    type=click.Choice(["dii"]),
    required=True,
    help="Metrics source. Only 'dii' for now.",
)
@click.option(
    "--date",
    "-d",
    "date",
    required=True,
    help=(
        "Anchor date in YYYY-MM-DD format. The retrieved window is centered "
        "on this date (see --window-days)."
    ),
)
@click.option(
    "--interval",
    default=_DEFAULT_INTERVAL,
    show_default=True,
    help="Aggregation interval passed to DII (e.g. '60s', '5m', '1h').",
)
@click.option(
    "--window-days",
    "window_days",
    type=int,
    default=_DEFAULT_WINDOW_DAYS,
    show_default=True,
    help=(
        "Total number of UTC days in the query window, centered on --date. "
        "Default 3 yields (date - 1 day) through (date + 2 days)."
    ),
)
@allow_partial_option()
@with_config("Dump DII metrics failed")
def dump(
    config: Config,
    clusters: dict[str, dict[str, Any]],
    source: str,
    date: str,
    interval: str,
    window_days: int,
    allow_partial: bool = False,
) -> None:
    """Dump per-volume metrics from Data Infrastructure Insights.

    Issues one POST per metric per volume (6 total per volume) to the DII
    ``/lake/query/timeseries`` endpoint and stores the results in a
    per-cluster SQLite database.

    Every selected cluster is processed. Exits 1 when the DII client cannot be
    created, the window is invalid, or any cluster or volume failed; the
    message names each failure and how many clusters/volumes succeeded.

    With --allow-partial, a run in which some clusters or volumes failed exits 0
    when the rows of at least one volume were stored; the failures are still named
    on stderr. A run in which nothing was stored, or in which a database write
    failed, still exits 1.
    """
    try:
        dii_client = DIIAPIClient(config)
    except Exception as e:
        raise CliError(
            f"Could not initialise DII client: {e}", exit_code=EXIT_FAILED, exc=e, stderr=True
        ) from e

    try:
        from_ms, to_ms = _compute_window(date, window_days)
    except ValueError as e:
        raise CliError(f"Invalid window: {e}", exit_code=EXIT_FAILED, stderr=True) from e

    failures: list[str] = []
    ok_clusters = 0
    tally = _DumpTally()
    for name, details in clusters.items():
        cluster_failures = _dump_cluster(
            config, name, details, dii_client, date, from_ms, to_ms, interval, tally=tally
        )
        if not cluster_failures:
            ok_clusters += 1
        failures.extend(cluster_failures)

    if not failures:
        print_success("Metrics saved to database")
        return

    if ok_clusters:
        print_success(f"Metrics saved for {ok_clusters} of {len(clusters)} cluster(s)")
    error = CliError(
        f"Metrics dump had {len(failures)} failure(s); "
        f"{ok_clusters} of {len(clusters)} cluster(s) fully succeeded. Failed: "
        + ", ".join(failures),
        exit_code=EXIT_FAILED,
        stderr=True,
    )
    raise_or_accept(error, accept=allow_partial and tally.stored > 0 and not tally.write_failed)


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


def _table_name(svm: str, vol: str) -> str:
    """Return the injective per-volume table name ``m_<svm>_2<vol>``.

    In each name ``_`` becomes ``__``, ``-`` becomes ``_0``, ``.`` becomes
    ``_1`` and an ASCII uppercase letter ``X`` becomes ``_x``; other characters
    are kept. A ``_`` is always followed by ``_``, a digit 0-2 or a letter, so
    the name parses unambiguously left to right. Distinct SVM/volume pairs
    therefore map to distinct names, also when compared case-insensitively as
    SQLite does, and the result never contains a hyphen or dot, so it can not
    equal a legacy ``{svm}-{vol}`` table. The worst case is 504 characters
    (47-character SVM and 203-character volume, all escaped), within the
    512-character table name limit.

    Args:
        svm: SVM (vserver) name.
        vol: Volume name.

    Returns:
        The table name (not yet validated against ``_TABLE_NAME_PATTERN``).
    """

    codes = {"_": "__", "-": "_0", ".": "_1"}

    def esc(name: str) -> str:
        return "".join(
            codes.get(ch) or (f"_{ch.lower()}" if "A" <= ch <= "Z" else ch) for ch in name
        )

    return f"m_{esc(svm)}_2{esc(vol)}"


def _compute_window(date_str: str, window_days: int = _DEFAULT_WINDOW_DAYS) -> tuple[int, int]:
    """Compute epoch-millisecond boundaries for a window centered on *date_str*.

    The window length is *window_days* UTC days. The anchor date sits as
    close to the middle of the window as possible; for even *window_days*
    the window leans forward by one day.

    * ``half = (window_days - 1) // 2``
    * ``start = date - half days`` (00:00:00 UTC)
    * ``end   = date + (window_days - half) days`` (00:00:00 UTC)

    For ``window_days=3`` (default) this yields ``date - 1 day`` to
    ``date + 2 days`` — three full UTC days centered on *date*.

    Args:
        date_str: Anchor date in ``YYYY-MM-DD`` format.
        window_days: Total number of UTC days in the window. Must be ≥ 1.

    Returns:
        ``(from_ms, to_ms)`` as integer epoch milliseconds.

    Raises:
        ValueError: If *window_days* is less than 1.

    Example::

        >>> _compute_window("2025-04-13")
        (1744416000000, 1744675200000)
        >>> _compute_window("2025-04-13", window_days=1)
        (1744502400000, 1744588800000)
    """
    if window_days < 1:
        raise ValueError(f"window_days must be ≥ 1, got {window_days}")
    date = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=UTC)
    half = (window_days - 1) // 2
    forward = window_days - half
    from_dt = date - timedelta(days=half)
    to_dt = date + timedelta(days=forward)
    from_ms = int(from_dt.timestamp() * 1000)
    to_ms = int(to_dt.timestamp() * 1000)
    return from_ms, to_ms


def _build_body(
    metric: str,
    svm: str,
    vol: str,
    from_ms: int,
    to_ms: int,
    interval: str = _DEFAULT_INTERVAL,
) -> dict[str, Any]:
    """Build the DII ``/lake/query/timeseries`` POST request body.

    One body is constructed per metric; the caller iterates over
    :data:`_METRICS` and calls this function for each one. The body
    contains only the fields required by the DII OpenAPI schema —
    optional fields (``maxNumberOfDataPoints``, ``detectAnomalies``,
    ``interpolationType``) are omitted to keep the request minimal and
    let the server apply its defaults.

    Args:
        metric: Metric name, e.g. ``"read_ops"``.
        svm: SVM (vserver) name.
        vol: Volume name.
        from_ms: Start of window in epoch milliseconds.
        to_ms: End of window in epoch milliseconds.
        interval: Aggregation interval, e.g. ``"60s"``.

    Returns:
        Request body dict suitable for ``Query.invoke(body=...)``.
    """
    return {
        "category": "netapp_ontap",
        "measurement": "workload_volume",
        "metric": metric,
        "filter": f'vserver_name = "{svm}" AND volume_name = "{vol}"',
        "fromTimeMs": from_ms,
        "toTimeMs": to_ms,
        "timeAggregationInterval": interval,
    }


def _parse_timeseries(
    response: Any,
    metric_name: str,
) -> dict[int, dict[str, Any]]:
    """Parse a single-metric DII timeseries response into a timestamp-keyed dict.

    Each data point becomes ``{timestamp_seconds: {metric_name: value}}``.

    Args:
        response: Raw value returned by ``Query.invoke()``; expected to be a
            list whose first element contains a ``"timeseries"`` key.
        metric_name: Name of the metric (used as the inner dict key).

    Returns:
        Mapping from integer timestamp (seconds) to
        ``{metric_name: value}``.  Returns an empty dict when *response* is
        falsy or has an unexpected shape.
    """
    result: dict[int, dict[str, Any]] = {}
    if not response:
        return result
    try:
        timeseries = response[0]["timeseries"]
    except IndexError, KeyError, TypeError:
        logger.debug("Unexpected response shape for metric %s: %r", metric_name, response)
        return result
    for data in timeseries:
        try:
            ts = int(data["time"]) // 1000
            value = data["value"]
            result[ts] = {metric_name: value}
        except (KeyError, TypeError, ValueError) as exc:
            logger.debug("Skipping bad data point for %s: %r (%s)", metric_name, data, exc)
    return result


def _validate_and_clean(
    metrics_data: dict[int, dict[str, Any]],
    metric_names: list[str],
) -> list[dict[str, Any]]:
    """Validate merged per-timestamp data and drop incomplete placeholder rows.

    * Drops timestamps whose dict contains **only** the ``"timestamp"`` key
      (placeholder rows where all metric POSTs returned no data).
    * Logs an error for timestamps that have some — but not all — expected
      metrics, then still includes them in the output so partial data is
      not silently lost.

    Args:
        metrics_data: Mapping of timestamp (seconds) → row dict that
            includes the ``"timestamp"`` key plus zero or more metric keys.
        metric_names: Ordered list of expected metric column names
            (excluding ``"timestamp"``).

    Returns:
        List of row dicts ready for ``MetricDB.upsert_many()``.
    """
    expected_keys = len(metric_names) + 1  # +1 for "timestamp"
    rows: list[dict[str, Any]] = []
    for ts, row in metrics_data.items():
        row_len = len(row)
        if row_len == 1 and "timestamp" in row:
            # Placeholder with no metric data — drop silently.
            logger.debug("Dropping placeholder-only timestamp %d", ts)
            continue
        if row_len != expected_keys:
            logger.error(
                "Timestamp %d does not have %d keys (has %d): %r",
                ts,
                expected_keys,
                row_len,
                row,
            )
        rows.append(row)
    return rows


@dataclass
class _DumpTally:
    """What a run stored and whether a database write failed (``--allow-partial``)."""

    stored: int = 0
    write_failed: bool = False

    @contextmanager
    def writing(self) -> Iterator[None]:
        """Mark the run as having a failed write when the block raises, then re-raise."""
        try:
            yield
        except Exception:
            self.write_failed = True
            raise


def _dump_volume(
    cluster: str,
    vol_name: str,
    svm_name: str,
    dii_query: Query,
    db: MetricDB,
    from_ms: int,
    to_ms: int,
    interval: str = _DEFAULT_INTERVAL,
    tally: _DumpTally | None = None,
) -> bool:
    """Fetch and store metrics for a single volume.

    Issues one ``Query.invoke()`` POST per metric (6 total), merges the
    responses into per-timestamp rows stored in the table named by :func:`_table_name`,
    validates completeness, and upserts all rows into the ``MetricDB``.

    The table name is validated against
    :data:`pynetappfoundry.db.metrics._TABLE_NAME_PATTERN` *before* any
    POSTs are issued; volumes whose names produce an invalid table name
    are skipped with a logged error so the 6 wasted requests are avoided.

    Per-volume exceptions are caught and logged so that a failure for one
    volume does not prevent sibling volumes from being processed. ``CliError``
    is re-raised first.

    Args:
        cluster: Cluster name (used in log messages only).
        vol_name: Volume name.
        svm_name: SVM (vserver) name.
        dii_query: Bound :class:`~pynetappfoundry.query.Query` instance
            for the ``/lake/query/timeseries`` endpoint.
        db: :class:`~pynetappfoundry.db.metrics.MetricDB` instance for
            this cluster+date.
        from_ms: Start of window in epoch milliseconds.
        to_ms: End of window in epoch milliseconds.
        interval: Aggregation interval forwarded to :func:`_build_body`.
        tally: Counts the volumes stored and notes a failed database write.

    Returns:
        True when the data was stored or there was legitimately none; False
        when the volume was skipped (invalid table name) or failed.
    """
    tally = tally or _DumpTally()
    table_name = _table_name(svm_name, vol_name)
    if not _TABLE_NAME_PATTERN.match(table_name):
        print_error(f"Skipping {cluster}:{svm_name}:{vol_name} — invalid table name {table_name!r}")
        return False

    logger.info("  Gathering data for %s:%s:%s", cluster, svm_name, vol_name)
    try:
        current_metrics: dict[int, dict[str, Any]] = {}
        for metric in _METRICS:
            body = _build_body(metric, svm_name, vol_name, from_ms, to_ms, interval)
            response = dii_query.invoke(body=body)
            parsed = _parse_timeseries(response, metric)
            for ts, metric_dict in parsed.items():
                if ts not in current_metrics:
                    current_metrics[ts] = {"timestamp": ts}
                current_metrics[ts].update(metric_dict)

        rows = _validate_and_clean(current_metrics, _METRICS)
        if not rows:
            logger.info("No data for %s:%s:%s", cluster, svm_name, vol_name)
            return True

        with tally.writing():
            db.create_table(table_name)
            db.upsert_many(table_name, rows)
        tally.stored += 1
        return True

    except CliError:
        raise
    except Exception as e:
        print_exception(f"Could not retrieve data for {cluster}:{svm_name}:{vol_name}: {e}", e)
        return False


def _dump_cluster(
    config: Config,
    name: str,
    details: dict[str, Any],
    dii_client: DIIAPIClient,
    date_str: str,
    from_ms: int,
    to_ms: int,
    interval: str,
    tally: _DumpTally | None = None,
) -> list[str]:
    """Dump per-volume metrics for a single cluster.

    Builds an ONTAP client for *name*, lists non-root volumes, opens the
    per-cluster ``MetricDB``, and dispatches each volume to
    :func:`_dump_volume`. Per-cluster exceptions are caught so a failure
    for one cluster does not abort the run. ``CliError`` is re-raised first.

    Args:
        config: Top-level :class:`Config` instance.
        name: Cluster name (key in the clusters dict).
        details: Cluster details dict (kwargs for :class:`ClusterConfig`).
        dii_client: Shared :class:`DIIAPIClient` for all clusters.
        date_str: Anchor date string used in the DB filename.
        from_ms: Start of window in epoch milliseconds.
        to_ms: End of window in epoch milliseconds.
        interval: Aggregation interval forwarded to :func:`_dump_volume`.
        tally: Counts the volumes stored and notes a failed database write.

    Returns:
        Failures: ``[name]`` when the cluster itself failed, otherwise one
        ``cluster:svm:vol`` entry per failed volume. Empty on success. A
        cluster with no volumes is a warning, not a failure.
    """
    from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume

    tally = tally or _DumpTally()
    print_info(f"Getting metrics for {name}...")
    try:
        cluster_config = ClusterConfig(**details)
        ontap_client = ONTAPAPIClient(cluster=cluster_config, config=config)

        volumes: list[OntapVolume] = (
            QuerySet(OntapVolume, ontap_client, config=config).filter(is_svm_root=False).all()
        )

        if not volumes:
            print_warning(f"No volumes found for {name}")
            return []

        with tally.writing():
            db = MetricDB(config, db_name=f"{name}_{date_str}_metrics.db")
        dii_query = Query(dii_client, "/lake/query/timeseries")

        failures: list[str] = []
        for volume in volumes:
            ok = _dump_volume(
                name,
                volume.name,
                volume.svm.name,
                dii_query,
                db,
                from_ms,
                to_ms,
                interval,
                tally=tally,
            )
            if not ok:
                failures.append(f"{name}:{volume.svm.name}:{volume.name}")

        if not failures:
            print_debug(f"Metrics saved for {name}")
        return failures

    except CliError:
        raise
    except Exception as e:
        print_exception(f"Could not dump metrics for {name}: {e}", e)
        return [name]
