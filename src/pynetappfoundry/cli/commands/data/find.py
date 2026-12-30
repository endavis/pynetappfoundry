"""Data find command for ad-hoc cache queries with filtering.

Exposes the SQL query engine via the CLI, allowing users to filter
cached model data with expressive ``--where`` expressions and project
specific fields.

Exit codes follow grep conventions:
- 0: no matches found, and everything that was read is complete
- 1: matches found
- 2: error, including a selected cluster that is configured but not cached
  (the cached clusters are still queried and printed), a cluster that is
  neither cached nor configured, an unknown ``--fields`` name, nothing
  selected (``--all`` on an empty cache), and a result that is not known to be
  complete (a cluster that could not be read, a skipped parent, a cache path
  that is incomplete or was never checked). 2 wins over 1.
Failures and gaps are named on stderr, so JSON and CSV on stdout still parse.

JSON (``{}``) and CSV (header only) output is written even when nothing
matches, so ``--output`` is rewritten each run.
"""

from __future__ import annotations

import csv
import io
import json
import re
import types
from pathlib import Path
from typing import TYPE_CHECKING, Any, Union, get_args, get_origin

import click
from rich.console import Console
lazy from pydantic import BaseModel
lazy from rich.markup import escape
lazy from rich.table import Table

from pynetappfoundry.cli.options import (
    ALL_HELP,
    allow_partial_option,
    cluster_selector,
    output_options,
)
lazy from pynetappfoundry.cache import ClusterMetadataDB
lazy from pynetappfoundry.cache.db_schema import _unwrap_annotation
lazy from pynetappfoundry.cache.query_engine import parse_filter
lazy from pynetappfoundry.cli.cluster_selection import ClusterSelection, resolve_cached_clusters
lazy from pynetappfoundry.cli.errors import CliError, finish_run, nothing_selected_error
lazy from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_text
lazy from pynetappfoundry.cli.utils import print_warning
lazy from pynetappfoundry.core.config import Config
lazy from pynetappfoundry.core.error_summary import summarize_error
lazy from pynetappfoundry.data._routing import SourceMode
lazy from pynetappfoundry.data.source import DataSource
lazy from pynetappfoundry.utils.dict_path import _split_path, get_nested_value

if TYPE_CHECKING:
    from pynetappfoundry.cache.completeness import CollectionGap, FetchProblem

console = Console()


def _resolve_model_class(metadata_path: str) -> type[BaseModel]:
    """Resolve a metadata path (e.g. ``"storage.volumes"``) to its Pydantic model class.

    Uses the table registry built from ``CachedClusterMetadata`` field definitions.

    Args:
        metadata_path: Dot-path from CachedClusterMetadata root.

    Returns:
        The Pydantic model class for the given path.

    Raises:
        ValueError: If the path is not found in the registry.
    """
    from pynetappfoundry.cache.db_schema import _ensure_registry

    registry = _ensure_registry()
    spec = registry.get(metadata_path)
    if spec is None:
        available = ", ".join(sorted(registry.keys()))
        msg = f"Unknown model name: '{metadata_path}'. Available models: {available}"
        raise ValueError(msg)
    return spec.model_class


def _is_model_field_path(model_class: type[BaseModel], path: str) -> bool:
    """Return True if ``path`` names a declared field of ``model_class``.

    Walks the model's declared fields. A list field needs a bracket (``[0]``,
    ``[*]`` or a filter predicate) before going deeper, a bracket on a non-list
    field is invalid, a sub-path on a scalar is invalid, and anything below a
    ``dict``, ``Any`` or union field is accepted.

    Args:
        model_class: The Pydantic model the path starts from.
        path: Dot-notation field path, as given to ``--fields``.

    Returns:
        Whether the path is valid for the model.
    """
    segments = _split_path(path)
    current: Any = model_class
    for index, segment in enumerate(segments):
        if not (isinstance(current, type) and issubclass(current, BaseModel)):
            # Any/dict below here accepts anything; a scalar does not.
            return current is Any or current is dict or get_origin(current) is dict
        name = re.split(r"\[", segment, maxsplit=1)[0]
        has_bracket = "[" in segment
        info = current.model_fields.get(name)
        if info is None:
            return False
        annotation = _unwrap_annotation(info.annotation)
        origin = get_origin(annotation)
        if (
            annotation is Any
            or annotation is dict
            or origin is dict
            or origin is Union
            or origin is types.UnionType
        ):
            return True
        if annotation is list or origin is list:
            args = get_args(annotation)
            if has_bracket:
                current = _unwrap_annotation(args[0]) if args else Any
            else:
                # An unindexed list is a whole value; going deeper needs a bracket.
                return index == len(segments) - 1
        elif has_bracket:
            return False
        else:
            current = annotation
    return True


def _write_empty(
    output: OutputSpec,
    model_class: type[BaseModel],
    where_exprs: tuple[str, ...],
    fields: list[str] | None,
) -> None:
    """Write the empty result for JSON or CSV output, rewriting ``--output``.

    Args:
        output: Output options.
        model_class: The queried model, for the default CSV header.
        where_exprs: ``--where`` expressions, for the default CSV header.
        fields: Fields from ``--fields``, or None.
    """
    if output.format is OutputFormat.JSON:
        write_text(output, "{}")
    elif output.format is OutputFormat.CSV:
        header = fields
        if header is None:
            all_fields = dict.fromkeys(model_class.model_fields)
            header = _resolve_default_fields(where_exprs, all_fields) or list(all_fields)
        write_text(output, _output_csv({}, header))


def _extract_where_fields(where_exprs: tuple[str, ...]) -> list[str]:
    """Extract field paths referenced in --where expressions.

    Args:
        where_exprs: Tuple of filter expression strings.

    Returns:
        List of unique field paths from the expressions.
    """
    fields: list[str] = []
    for expr in where_exprs:
        try:
            parsed = parse_filter(expr)
            if parsed.field_path not in fields:
                fields.append(parsed.field_path)
        except ValueError:
            # Skip malformed expressions; they'll be caught later
            pass
    return fields


def _resolve_default_fields(
    where_exprs: tuple[str, ...],
    sample_data: dict[str, Any],
) -> list[str]:
    """Determine default fields when --fields is not specified.

    Includes ``name`` and ``uuid`` if present on the model, plus
    any field paths referenced in ``--where`` expressions.

    Args:
        where_exprs: Filter expression strings.
        sample_data: A sample model dumped to dict for field detection.

    Returns:
        Ordered list of field names.
    """
    fields: list[str] = []
    for key in ("name", "uuid"):
        if key in sample_data:
            fields.append(key)

    for wf in _extract_where_fields(where_exprs):
        if wf not in fields:
            fields.append(wf)

    return fields


def _project_row(data: dict[str, Any], fields: list[str]) -> dict[str, Any]:
    """Project specific fields from a model dict.

    Args:
        data: Model dumped to dict.
        fields: Dot-separated field paths.

    Returns:
        Dict with only the requested fields.
    """
    row: dict[str, Any] = {}
    for field in fields:
        try:
            row[field] = get_nested_value(data, field)
        except Exception:
            row[field] = None
    return row


def _format_csv_value(value: Any) -> str:
    """Format a value for CSV output.

    Args:
        value: Value to format.

    Returns:
        String suitable for CSV.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


def _output_csv(
    all_rows: dict[str, list[dict[str, Any]]],
    fields: list[str],
) -> str:
    """Format results as CSV.

    Args:
        all_rows: Cluster name -> list of projected row dicts.
        fields: Column names.

    Returns:
        CSV string.
    """
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["cluster", *fields])

    for cluster_name, rows in all_rows.items():
        for row in rows:
            csv_row = [cluster_name]
            for field in fields:
                csv_row.append(_format_csv_value(row.get(field)))
            writer.writerow(csv_row)

    return output.getvalue().rstrip("\r\n")


def _output_json(
    all_rows: dict[str, list[dict[str, Any]]],
) -> str:
    """Format results as JSON.

    Args:
        all_rows: Cluster name -> list of projected row dicts.

    Returns:
        JSON string.
    """
    return json.dumps(all_rows, default=str)


def _output_table(
    all_rows: dict[str, list[dict[str, Any]]],
    fields: list[str],
) -> Table:
    """Build a Rich Table from results.

    Args:
        all_rows: Cluster name -> list of projected row dicts.
        fields: Column names.

    Returns:
        Rich Table instance.
    """
    table = Table(title="Cache Check Results")
    table.add_column("Cluster", style="bold")
    for field in fields:
        table.add_column(field, style="cyan")

    for cluster_name, rows in all_rows.items():
        for row in rows:
            values = [_format_display(row.get(field)) for field in fields]
            table.add_row(escape(cluster_name), *(escape(v) for v in values))

    return table


def _format_display(value: Any) -> str:
    """Format a value for table display.

    Args:
        value: Value to format.

    Returns:
        String representation.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    return str(value)


@click.command("find")
@click.argument("model")
@click.option(
    "--where",
    "-w",
    "where_exprs",
    multiple=True,
    help="Filter expression (repeatable, AND-joined). E.g. -w \"autosize.mode != 'grow_shrink'\"",
)
@click.option(
    "--fields",
    "-F",
    "fields_str",
    help="Comma-separated field paths for projection.",
)
@cluster_selector(all_help=ALL_HELP)
@output_options("table", "json", "csv")
@click.option(
    "--count",
    "output_count",
    is_flag=True,
    help="Only print match count per cluster.",
)
@click.option(
    "--live",
    "live",
    is_flag=True,
    default=False,
    help=(
        "Bypass the cache and fetch data live from each cluster. Cannot be combined with --where."
    ),
)
@allow_partial_option()
@click.pass_context
def find(
    ctx: click.Context,
    model: str,
    where_exprs: tuple[str, ...],
    fields_str: str | None,
    cluster_names: tuple[str, ...],
    filter_str: str | None,
    select_all: bool,
    output: OutputSpec,
    output_count: bool,
    live: bool = False,
    allow_partial: bool = False,
) -> None:
    """Query cached model data with filtering.

    Filter cached cluster metadata using expressive --where expressions
    and project specific fields. Useful for ad-hoc checks and CI scripts.

    Exit codes follow grep conventions: 0 = no matches, 1 = matches found,
    2 = error, nothing selected, or a result that is not known to be complete.
    With --allow-partial, a result that is not known to be complete no longer
    exits 2: it exits 0, or 1 when there are matches. The gaps are still named on
    stderr. A run in which every cluster failed, and errors, still exit 2.

    \b
    Examples:
        # Find volumes where autosize mode is not grow_shrink
        nf data find -C cluster1 storage.volumes \\
            -w "autosize.mode != 'grow_shrink'" \\
            -F name,svm.name,autosize.mode

        # Check all clusters
        nf data find --all storage.volumes \\
            -w "autosize.mode != 'grow_shrink'"

        # Filtered cluster selection + data filter
        nf data find -f '{"env":"Prod"}' storage.volumes \\
            -w "autosize.mode != 'grow_shrink'" \\
            -F name,svm.name,autosize.mode

        # Count matches only
        nf data find --all storage.volumes \\
            -w "size > 1073741824" --count

        # JSON output for scripting
        nf data find --all nodes -w "model = 'FAS8200'" --format json

        # CSV output
        nf data find --all storage.volumes \\
            -w "state = 'online'" --format csv
    """
    selection = ClusterSelection.from_params(cluster_names, filter_str, select_all)
    if output_count:
        output.reject_with("--count")
    config_dir = ctx.obj.get("config_dir", "config")

    # Check if config directory exists
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}", exit_code=2)

    # --live and --where are mutually exclusive
    if live and where_exprs:
        raise CliError(
            "--live and --where cannot be used together. "
            "SQL-like filter expressions are only supported on cached data.",
            exit_code=2,
        )

    effective_model = model

    try:
        config = Config(config_dir=config_dir, script_name="cache-check")
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exit_code=2, exc=e) from e

    # Parse field list
    fields: list[str] | None = None
    if fields_str:
        fields = [f.strip() for f in fields_str.split(",") if f.strip()]

    # Resolve model class from metadata path
    try:
        model_class = _resolve_model_class(effective_model)
    except ValueError as e:
        raise CliError(str(e), exit_code=2) from e

    if fields:
        unknown_fields = [f for f in fields if not _is_model_field_path(model_class, f)]
        if unknown_fields:
            raise CliError(
                f"Unknown field(s) for model '{effective_model}': {', '.join(unknown_fields)}",
                exit_code=2,
                hints=["List the valid fields with: nf cache schema --flat"],
            )

    db = ClusterMetadataDB(config=config)

    # Determine which clusters to query
    cached_names = [c["cluster_name"] for c in db.list_clusters()]
    try:
        picked = resolve_cached_clusters(config, selection, cached_names, live=live)
    except CliError:
        db.close()
        raise
    target_names = list(picked.names)
    if not target_names and not picked.uncached:
        db.close()
        _write_empty(output, model_class, where_exprs, fields)
        raise nothing_selected_error(
            "No cached clusters found. Use 'nf cache cluster refresh' to populate."
        )

    # Build DataSource for query routing
    source: SourceMode = "live" if live else "cache"
    ds = DataSource(config)

    # Query each cluster
    all_rows: dict[str, list[dict[str, Any]]] = {}
    total_matches = 0
    failed: list[str] = list(picked.uncached)
    incomplete: list[FetchProblem | CollectionGap] = []

    for name in target_names:
        try:
            builder = ds.query(model_class, cluster=name, source=source)
            if where_exprs:
                builder = builder.where(*where_exprs)
            results = list(builder)
        except ValueError as e:
            error_msg = str(e)
            db.close()
            raise CliError(error_msg, exit_code=2) from e
        except Exception as e:  # one cluster must not stop the rest
            print_warning(f"Cannot read '{name}': {summarize_error(e)}")
            failed.append(name)
            continue
        incomplete.extend(builder.problems)

        if not results:
            continue

        # Determine effective fields
        effective_fields = fields
        if effective_fields is None:
            # Default: name + uuid (if present) + where field paths
            sample = results[0].model_dump()
            effective_fields = _resolve_default_fields(where_exprs, sample)
            # If still empty (no name/uuid, no where), show all top-level keys
            if not effective_fields:
                effective_fields = list(sample.keys())

        # Project fields
        rows: list[dict[str, Any]] = []
        for result in results:
            dumped = result.model_dump()
            row = _project_row(dumped, effective_fields)
            rows.append(row)

        all_rows[name] = rows
        total_matches += len(rows)

    db.close()

    # If fields were not set yet (no results at all), set for output
    if fields is None and not all_rows:
        effective_fields_for_output: list[str] = []
    elif fields is not None:
        effective_fields_for_output = fields
    else:
        # Use the fields from the first cluster that had results
        first_rows = next(iter(all_rows.values()))
        effective_fields_for_output = list(first_rows[0].keys()) if first_rows else []

    # Output
    def _finish() -> None:
        finish_run(
            "Data find",
            failed=failed,
            incomplete=incomplete,
            total=len(target_names) + len(picked.uncached),
            matched=total_matches,
            allow_partial=allow_partial,
        )

    if output_count:
        for name in target_names:
            count = len(all_rows.get(name, []))
            console.print(f"{escape(name)}: {count}")
        _finish()
        return

    if not all_rows:
        _write_empty(output, model_class, where_exprs, fields)
        _finish()
        return

    if output.format is OutputFormat.JSON:
        write_text(output, _output_json(all_rows))
    elif output.format is OutputFormat.CSV:
        write_text(output, _output_csv(all_rows, effective_fields_for_output))
    else:
        table = _output_table(all_rows, effective_fields_for_output)
        console.print(table)

    _finish()
