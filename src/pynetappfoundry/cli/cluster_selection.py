"""One cluster selection rule for every multi-cluster command.

``--cluster/-C``, ``--filter/-f`` and ``--all/-a`` are declared together by
``cluster_selector()`` in ``pynetappfoundry.cli.options``. Exactly one of them
must be given. ``ClusterSelection.from_params`` enforces that, and
``resolve_clusters`` turns the selection into clusters. Commands that read the
cache call ``resolve_cached_clusters``, which also warns about selected clusters
that are configured but not cached.

See ADR-0042 (``docs/decisions/0042-one-cluster-selector-for-every-multi-cluster-command.md``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

lazy from rich.markup import escape

from pynetappfoundry.cli.errors import EXIT_USAGE, CliError
lazy from pynetappfoundry.cli.utils import print_warning
lazy from pynetappfoundry.core.config import Config

USAGE_EXIT_CODE = EXIT_USAGE  # alias kept for importers


@dataclass(frozen=True)
class ClusterSelection:
    """The cluster selection given on the command line.

    Attributes:
        names: Cluster names from ``--cluster``, deduplicated in order.
        filter: Parsed ``--filter`` JSON object, or ``None``.
        filter_text: The raw ``--filter`` text, or ``None``.
        select_all: Whether ``--all`` was given.
    """

    names: tuple[str, ...] = ()
    filter: dict[str, str] | None = None
    filter_text: str | None = None
    select_all: bool = False

    @classmethod
    def from_params(
        cls,
        cluster_names: tuple[str, ...] | list[str] | None,
        filter_str: str | None,
        select_all: bool,
    ) -> ClusterSelection:
        """Validate the three selector parameters.

        Args:
            cluster_names: Values of ``--cluster`` (repeatable).
            filter_str: Value of ``--filter``.
            select_all: Whether ``--all`` was given.

        Returns:
            The validated selection.

        Raises:
            CliError: (exit 2) when none or more than one selector is given, or
                the filter is not a JSON object, is empty, or has a non-string value.
        """
        names = tuple(dict.fromkeys(cluster_names or ()))
        given = sum([bool(names), filter_str is not None, select_all])
        if given == 0:
            raise CliError(
                "Select clusters with --cluster/-C, --filter/-f or --all/-a.",
                exit_code=USAGE_EXIT_CODE,
            )
        if given > 1:
            raise CliError(
                "Use only one of --cluster/-C, --filter/-f and --all/-a.",
                exit_code=USAGE_EXIT_CODE,
            )
        parsed: dict[str, str] | None = None
        if filter_str is not None:
            try:
                loaded = json.loads(filter_str)
            except json.JSONDecodeError as e:
                raise CliError(f"Invalid filter JSON: {e}", exit_code=USAGE_EXIT_CODE) from e
            if not isinstance(loaded, dict):
                raise CliError(
                    f"Invalid filter JSON: expected a JSON object, got {type(loaded).__name__}",
                    exit_code=USAGE_EXIT_CODE,
                )
            if not loaded:
                raise CliError(
                    "Invalid filter JSON: the filter object is empty and would select "
                    "every cluster; use --all/-a for that.",
                    exit_code=USAGE_EXIT_CODE,
                )
            bad = [k for k, v in loaded.items() if not isinstance(k, str) or not isinstance(v, str)]
            if bad:
                raise CliError(
                    "Invalid filter JSON: every value must be a string, "
                    f"got a non-string value for {escape(', '.join(map(repr, bad)))}.",
                    exit_code=USAGE_EXIT_CODE,
                )
            parsed = loaded
        return cls(names=names, filter=parsed, filter_text=filter_str, select_all=select_all)

    @classmethod
    def pop_from(cls, kwargs: dict[str, Any]) -> ClusterSelection:
        """Remove the selector parameters from ``kwargs`` and validate them.

        Args:
            kwargs: Command keyword arguments, modified in place.

        Returns:
            The validated selection.
        """
        return cls.from_params(
            kwargs.pop("cluster_names", ()),
            kwargs.pop("filter_str", None),
            kwargs.pop("select_all", False),
        )


@dataclass(frozen=True)
class CachedSelection:
    """The result of resolving a selection for a command that reads the cache.

    Attributes:
        names: Clusters to process, in selection order.
        uncached: Selected clusters that are configured but have no cached data.
            Empty for ``live`` resolution and for ``--all``.
    """

    names: tuple[str, ...] = ()
    uncached: tuple[str, ...] = ()


def _unknown_clusters_error(missing: list[str], available: list[str]) -> CliError:
    """Build the error for cluster names missing from the configuration."""
    if len(missing) == 1:
        message = f"Cluster '{missing[0]}' not found in configuration."
    else:
        quoted = ", ".join(f"'{m}'" for m in missing)
        message = f"Clusters {quoted} not found in configuration."
    hints = [f"Available clusters: {escape(', '.join(available))}"] if available else []
    return CliError(message, exit_code=USAGE_EXIT_CODE, hints=hints)


def _unknown_cached_error(missing: list[str], cached: list[str], configured: list[str]) -> CliError:
    """Build the error for cluster names that are neither cached nor configured."""
    if len(missing) == 1:
        message = (
            f"No cached data found for cluster '{missing[0]}', and it is not in the configuration."
        )
    else:
        quoted = ", ".join(f"'{m}'" for m in missing)
        message = (
            f"No cached data found for clusters {quoted}, and they are not in the configuration."
        )
    hints = []
    if cached:
        hints.append(f"Cached clusters: {escape(', '.join(cached))}")
    if configured:
        hints.append(f"Configured clusters: {escape(', '.join(configured))}")
    return CliError(message, exit_code=USAGE_EXIT_CODE, hints=hints)


def resolve_clusters(
    config: Config,
    selection: ClusterSelection,
    *,
    cached_names: list[str] | None = None,
) -> dict[str, Any]:
    """Turn a selection into clusters.

    With ``cached_names`` (commands that read the cache) ``--all`` means every
    cached cluster and a ``--cluster`` name must be cached or configured (a
    cached cluster that is no longer configured is accepted, so it can still be
    cleared). Without it (commands that work on configured clusters) names
    are checked against the configuration and ``--all`` means every configured
    cluster. ``--filter`` always matches against the configuration. A command
    that fetches live must not pass ``cached_names`` for ``--all``: see
    ``resolve_cached_clusters``.

    Args:
        config: Loaded configuration.
        selection: The validated selection.
        cached_names: Names of the cached clusters, for cache-reading commands.

    Returns:
        Mapping of cluster name to cluster entry (``None`` for a cached cluster
        that is not configured). Never empty for ``--filter``; it may be empty for
        ``--all`` (no configured or cached clusters) or ``--cluster``, where callers
        keep their own message.

    Raises:
        CliError: (exit 2) when a ``--cluster`` name is not configured (or, with
            ``cached_names``, neither cached nor configured) or a ``--filter``
            matches no configured cluster.
    """
    if selection.filter is not None:
        matched = config.get_clusters(selection.filter)
        if not matched:
            text = selection.filter_text if selection.filter_text is not None else ""
            raise CliError(
                f"Filter {escape(text)} matches no configured cluster.",
                exit_code=USAGE_EXIT_CODE,
            )
        return matched
    if cached_names is not None:
        if selection.select_all:
            return dict.fromkeys(cached_names)
        configured_now = config.get_clusters({})
        unknown = [n for n in selection.names if n not in cached_names and n not in configured_now]
        if unknown:
            raise _unknown_cached_error(unknown, cached_names, list(configured_now))
        return {n: configured_now.get(n) for n in selection.names}
    configured = config.get_clusters({})
    if selection.select_all:
        return configured
    missing = [n for n in selection.names if n not in configured]
    if missing:
        raise _unknown_clusters_error(missing, list(configured))
    return {n: configured[n] for n in selection.names}


def resolve_cached_clusters(
    config: Config,
    selection: ClusterSelection,
    cached_names: list[str],
    *,
    live: bool = False,
) -> CachedSelection:
    """Resolve a selection for a command that reads the cache.

    Calls ``resolve_clusters`` with ``cached_names`` and splits the result into
    clusters with cached data and selected clusters that are configured but not
    cached. A warning names each uncached cluster.

    With ``live`` and ``--all`` the target is every configured cluster, not
    every cached one, since a live fetch does not need the cache. ``--cluster``
    with ``live`` still accepts a cached or configured name.

    Args:
        config: Loaded configuration.
        selection: The validated selection.
        cached_names: Names of the cached clusters.
        live: Fetch live, so an uncached configured cluster is valid and not
            reported.

    Returns:
        The clusters to process and the uncached ones.

    Raises:
        CliError: (exit 2) as ``resolve_clusters`` does.
    """
    if live and selection.select_all:
        return CachedSelection(names=tuple(resolve_clusters(config, selection)))
    resolved = list(resolve_clusters(config, selection, cached_names=cached_names))
    if live or selection.select_all:
        return CachedSelection(names=tuple(resolved))
    cached = set(cached_names)
    names = tuple(n for n in resolved if n in cached)
    uncached = tuple(n for n in resolved if n not in cached)
    for name in uncached:
        print_warning(f"No cached data found for cluster '{name}'.")
    return CachedSelection(names=names, uncached=uncached)
