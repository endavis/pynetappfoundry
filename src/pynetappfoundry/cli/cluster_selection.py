"""One cluster selection rule for every multi-cluster command.

``--cluster/-C``, ``--filter/-f`` and ``--all/-a`` are declared together by
``cluster_selector()`` in ``pynetappfoundry.cli.options``. Exactly one of them
must be given. ``ClusterSelection.from_params`` enforces that, and
``resolve_clusters`` turns the selection into clusters.

See ADR-0042 (``docs/decisions/0042-one-cluster-selector-for-every-multi-cluster-command.md``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from rich.markup import escape

from pynetappfoundry.cli.errors import CliError
from pynetappfoundry.core.config import Config

USAGE_EXIT_CODE = 2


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


def _unknown_clusters_error(missing: list[str], available: list[str]) -> CliError:
    """Build the error for cluster names missing from the configuration."""
    if len(missing) == 1:
        message = f"Cluster '{missing[0]}' not found in configuration."
    else:
        quoted = ", ".join(f"'{m}'" for m in missing)
        message = f"Clusters {quoted} not found in configuration."
    hints = [f"Available clusters: {escape(', '.join(available))}"] if available else []
    return CliError(message, exit_code=USAGE_EXIT_CODE, hints=hints)


def resolve_clusters(
    config: Config,
    selection: ClusterSelection,
    *,
    cached_names: list[str] | None = None,
) -> dict[str, Any]:
    """Turn a selection into clusters.

    With ``cached_names`` (commands that read the cache) ``--all`` means every
    cached cluster and ``--cluster`` names are not checked against the
    configuration. Without it (commands that work on configured clusters) names
    are checked against the configuration and ``--all`` means every configured
    cluster. ``--filter`` always matches against the configuration.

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
        CliError: (exit 2) when a ``--cluster`` name is not configured or a
            ``--filter`` matches no configured cluster.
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
        return dict.fromkeys(selection.names)
    configured = config.get_clusters({})
    if selection.select_all:
        return configured
    missing = [n for n in selection.names if n not in configured]
    if missing:
        raise _unknown_clusters_error(missing, list(configured))
    return {n: configured[n] for n in selection.names}
