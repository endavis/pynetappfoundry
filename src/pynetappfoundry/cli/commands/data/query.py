"""Data query command for querying specific fields from cached metadata."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import click
from rich.console import Console
lazy from rich.markup import escape

from pynetappfoundry.cli.options import (
    ALL_HELP,
    allow_partial_option,
    cluster_selector,
    output_options,
)
lazy from pynetappfoundry.cache import ClusterMetadataDB
lazy from pynetappfoundry.cache._registry import model_registry
lazy from pynetappfoundry.cache.completeness import paths_for_field
lazy from pynetappfoundry.cli.cluster_selection import ClusterSelection, resolve_cached_clusters
lazy from pynetappfoundry.cli.errors import CliError, finish_run, nothing_selected_error
lazy from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_text
lazy from pynetappfoundry.cli.utils import (
    format_value_markup,
    print_warning,
)
lazy from pynetappfoundry.core.config import Config
lazy from pynetappfoundry.core.error_summary import summarize_error
lazy from pynetappfoundry.data.source import DataSource
lazy from pynetappfoundry.utils.dict_path import (
    DEFAULT_IDENTIFIER_KEYS,
    PathNotFoundError,
    get_nested_value,
    get_nested_value_with_identity,
    set_nested_value,
)

if TYPE_CHECKING:
    from pynetappfoundry.cache.completeness import CollectionGap, FetchProblem

console = Console()

# Matches a wildcard array-access segment like "nodes[*]"
_WILDCARD_SEGMENT = re.compile(r"\[\*\]")

# Matches a filter predicate segment like nodes["name=vol1"] or nodes['name=vol1']
_FILTER_SEGMENT = re.compile(r"""\[["'].+?["']\]""")


def _is_wildcard_path(field: str) -> bool:
    """Return True if *field* contains a wildcard [*] or filter predicate segment.

    Args:
        field: Dot-notation field path.

    Returns:
        True if the path should be resolved with identifiers (via
        ``get_nested_value_with_identifiers``) rather than plain
        ``get_nested_value``.
    """
    return bool(_WILDCARD_SEGMENT.search(field) or _FILTER_SEGMENT.search(field))


def _get_field_value(data: dict[str, Any], field: str) -> tuple[Any, str | None]:
    """Get a field value from data, returning value and error message if any.

    Args:
        data: Dictionary to query.
        field: Dot-notation path to the field.

    Returns:
        Tuple of (value, error_message). If successful, error_message is None.
    """
    try:
        return get_nested_value(data, field), None
    except PathNotFoundError as e:
        return None, str(e)


Identity = tuple[tuple[str, int], ...]
# cluster -> field -> item identities, parallel to that field's records
Identities = dict[str, dict[str, list[Identity]]]


def _get_field_value_with_identifiers(
    data: dict[str, Any],
    field: str,
    identifier_keys: tuple[str, ...],
) -> tuple[list[dict[str, Any]] | None, list[Identity], str | None]:
    """Get a wildcard/filter field's results labelled by identifier.

    Args:
        data: Dictionary to query.
        field: Dot-notation path containing a wildcard or filter segment.
        identifier_keys: Dot-notation key paths tried, in order, to label
            each array item.

    Returns:
        Tuple of (records, identities, error_message). ``records`` is a
        list of ``{"key": identifier, "value": value}`` dicts and
        ``identities`` the parallel list of item identities. If successful,
        error_message is None.
    """
    try:
        triples = get_nested_value_with_identity(data, field, identifier_keys)
    except PathNotFoundError as e:
        return None, [], str(e)
    records = [{"key": key, "value": value} for key, _identity, value in triples]
    return records, [identity for _key, identity, _value in triples], None


def _has_value(cluster_result: dict[str, Any]) -> bool:
    """Return True if any field of a cluster's results is non-empty.

    Args:
        cluster_result: One cluster's field -> value mapping.

    Returns:
        False when every field is an empty list (nothing matched).
    """
    return any(not (isinstance(v, list) and not v) for v in cluster_result.values())


def _format_value(value: Any) -> str:
    """Format a value for display.

    Args:
        value: Value to format.

    Returns:
        String representation of the value.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


def _format_display_value(value: Any) -> str:
    """Format a value for default display output with Rich markup.

    Uses shared ``format_value_markup`` for scalar types and adds
    indented JSON formatting for dicts/lists.

    Args:
        value: Value to format.

    Returns:
        String with Rich markup for colored display.
    """
    result = format_value_markup(value)
    if result is not None:
        return result
    if isinstance(value, (dict, list)):
        return escape(json.dumps(value, indent=2, default=str))
    return escape(str(value))


def _format_csv_value(value: Any) -> str:
    """Format a value for CSV output.

    Args:
        value: Value to format.

    Returns:
        String representation suitable for CSV.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, dict):
        return json.dumps(value)
    return str(value)


def _field_identities(
    records: list[dict[str, Any]],
    given: list[Identity] | None,
) -> list[Identity]:
    """Return one identity per record, falling back to key + nth occurrence.

    Args:
        records: A wildcard field's ``{"key", "value"}`` records.
        given: Identities recorded at query time, or None.

    Returns:
        A list parallel to *records*.
    """
    if given is not None and len(given) == len(records):
        return given
    seen: dict[str, int] = {}
    fallback: list[Identity] = []
    for record in records:
        key = str(record["key"])
        fallback.append(((key, seen.get(key, 0)),))
        seen[key] = seen.get(key, 0) + 1
    return fallback


def _output_csv(
    results: dict[str, dict[str, Any]],
    fields: tuple[str, ...],
    identities: Identities | None = None,
) -> str:
    """Format results as CSV.

    When any field is a wildcard or filter predicate path, a ``key`` column
    is added after ``cluster`` and there is one row per distinct item
    identity across all wildcard fields, ordered by first appearance
    (field order, then list order). The ``key`` column is the key of the
    first field that matched the item; each wildcard cell is that field's
    value for the item, or empty when the field did not match it. Items
    are joined by identity (which array and position they came from), not
    by displayed key or list index, so same-named items stay distinct and
    no matched item is dropped. A cluster whose wildcard fields all matched
    nothing gets one row with an empty key and empty wildcard cells.

    Fields without a wildcard/filter path keep the legacy behavior: a
    field whose value happens to be a plain list also expands rows, aligned
    by index (and drives the row count when no field is a wildcard/filter
    path). Non-wildcard fields repeat their value on every row.

    Args:
        results: Query results keyed by cluster name. Wildcard/filter field
            values are lists of ``{"key", "value"}`` dicts; other field
            values are plain.
        fields: Field names in order.
        identities: Item identities parallel to each wildcard field's
            records, as ``identities[cluster][field]``. When None (or
            missing for a field), the identity is the key plus its nth
            occurrence within that field's list.

    Returns:
        CSV formatted string.
    """
    output = io.StringIO()
    writer = csv.writer(output)

    wildcard_fields = [f for f in fields if _is_wildcard_path(f)]
    include_key_column = bool(wildcard_fields)

    # Write header
    header = ["cluster"]
    if include_key_column:
        header.append("key")
    header.extend(fields)
    writer.writerow(header)

    # Write data rows
    for cluster_name, cluster_result in results.items():
        if include_key_column:
            # identity -> (key, {field: value}), in first-appearance order
            rows: dict[Identity, tuple[str, dict[str, Any]]] = {}
            for wfield in wildcard_fields:
                records = cluster_result.get(wfield) or []
                given = (identities or {}).get(cluster_name, {}).get(wfield)
                for identity, record in zip(
                    _field_identities(records, given), records, strict=True
                ):
                    entry = rows.setdefault(identity, (str(record["key"]), {}))
                    entry[1].setdefault(wfield, record["value"])

            if rows:
                for key, values in rows.values():
                    row = [cluster_name, key]
                    for field in fields:
                        if field in wildcard_fields:
                            row.append(_format_csv_value(values.get(field)))
                        else:
                            row.append(_format_csv_value(cluster_result.get(field)))
                    writer.writerow(row)
            else:
                row = [cluster_name, ""]
                for field in fields:
                    if field in wildcard_fields:
                        row.append("")
                    else:
                        row.append(_format_csv_value(cluster_result.get(field)))
                writer.writerow(row)
            continue

        # Legacy behavior: no wildcard/filter field present. A plain list
        # value (e.g. a field group returned whole) still expands rows.
        list_length = 0
        for field in fields:
            value = cluster_result.get(field)
            if isinstance(value, list) and list_length == 0:
                list_length = len(value)
                # If lists have different lengths, use the first one found

        if list_length > 0:
            for i in range(list_length):
                row = [cluster_name]
                for field in fields:
                    value = cluster_result.get(field)
                    if isinstance(value, list):
                        row.append(_format_csv_value(value[i] if i < len(value) else None))
                    else:
                        row.append(_format_csv_value(value))
                writer.writerow(row)
        else:
            row = [cluster_name]
            for field in fields:
                value = cluster_result.get(field)
                row.append(_format_csv_value(value))
            writer.writerow(row)

    return output.getvalue().rstrip("\r\n")


def _extract_field_groups(fields: tuple[str, ...]) -> set[str]:
    """Extract the top-level field group from each field path.

    The first path segment (before ``.`` or ``[``) identifies the field
    group on ``CachedClusterMetadata``.

    Args:
        fields: Field path strings (e.g. ``"nodes[0].name"``).

    Returns:
        Set of unique top-level group names.
    """
    groups: set[str] = set()
    for field in fields:
        head = re.split(r"[.\[]", field, maxsplit=1)[0]
        groups.add(head)
    return groups


def _fetch_live_groups(
    config: Config,
    cluster: str,
    field_groups: set[str],
    problems: list[FetchProblem | CollectionGap] | None = None,
) -> dict[str, Any]:
    """Fetch field groups live via DataSource and assemble a dict.

    Each group is resolved via the table registry. Groups with a
    ``TypeMapping`` are fetched through ``DataSource.query(source="live")``;
    groups without one are skipped with a warning.

    Args:
        config: Application config.
        cluster: Cluster name.
        field_groups: Set of top-level field group names to fetch.
        problems: Optional sink. A group that was skipped, and whatever the live
            fetches could not read, is appended so the caller can end the run
            with an exit code that says the result is incomplete (#1353).

    Returns:
        Dict compatible with ``get_nested_value()`` walking (mirrors
        the shape of ``CachedClusterMetadata.model_dump()``).
    """
    from pynetappfoundry.cache.completeness import FetchProblem
    from pynetappfoundry.cache.db_schema import _ensure_registry

    registry = _ensure_registry()
    ds = DataSource(config)
    data: dict[str, Any] = {
        "cluster_name": cluster,
        "cached_at": datetime.now(tz=UTC).isoformat(),
    }

    for group in field_groups:
        # Find all registry entries belonging to this group
        group_entries = [
            (path, spec)
            for path, spec in registry.items()
            if path == group or path.startswith(f"{group}.")
        ]
        if not group_entries:
            # Envelope/non-data field — skip silently
            continue

        group_data: dict[str, Any] = {}
        for path, spec in group_entries:
            mapping = model_registry.get_mapping_by_model_class(spec.model_class)
            if mapping is None:
                print_warning(
                    f"Field group '{path}' cannot be fetched live (no TypeMapping); skipping."
                )
                if problems is not None:
                    problems.append(
                        FetchProblem(
                            path, "failed", detail="cannot be fetched live (no TypeMapping)"
                        )
                    )
                continue

            try:
                results = list(ds.query(spec.model_class, cluster=cluster, source="live"))
            except ValueError as e:
                print_warning(f"Cannot fetch '{path}' live: {e}")
                if problems is not None:
                    problems.append(FetchProblem(path, "failed", detail=summarize_error(e)))
                continue

            # Build nested structure under group_data
            relative = path[len(group) :].lstrip(".")
            dumped: Any
            if spec.is_list:
                dumped = [r.model_dump() for r in results]
            else:
                dumped = results[0].model_dump() if results else {}

            if relative:
                set_nested_value(group_data, relative, dumped)
            else:
                group_data = dumped

        data[group] = group_data

    if problems is not None:
        problems.extend(ds.problems_for(cluster))
    return data


def _gap_hints(problems: list[FetchProblem | CollectionGap]) -> list[str]:
    """Return one escaped line per problem, for the hints of an error."""
    return [escape(p.describe()) for p in problems]


def _write_empty(output: OutputSpec, fields: tuple[str, ...]) -> None:
    """Write the empty result for JSON or CSV output, rewriting ``--output``.

    Args:
        output: Output options.
        fields: Field names, used for the CSV header.
    """
    if output.format is OutputFormat.JSON:
        write_text(output, "{}")
    elif output.format is OutputFormat.CSV:
        write_text(output, _output_csv({}, fields))


@click.command()
@click.argument("fields", nargs=-1)
@cluster_selector(all_help=ALL_HELP)
@output_options("table", "json", "csv")
@click.option(
    "--raw",
    is_flag=True,
    help=(
        "Output values only, no field names (single cluster only). "
        "Wildcard [*] and filter-predicate fields print key<TAB>value lines."
    ),
)
@click.option(
    "--live",
    "live",
    is_flag=True,
    default=False,
    help=(
        "Bypass the cache and fetch data live from each cluster. "
        "Only the requested field groups are fetched."
    ),
)
@click.option(
    "--key",
    "identifier_key",
    default=None,
    help=(
        "Identifier field path used to label wildcard/filter results "
        "(e.g. svm.name). Overrides the default identifier order "
        "(name, svm.name, uuid, then array index) for every wildcard or "
        "filter field in the query."
    ),
)
@allow_partial_option()
@click.pass_context
def query(
    ctx: click.Context,
    fields: tuple[str, ...],
    cluster_names: tuple[str, ...],
    filter_str: str | None,
    select_all: bool,
    output: OutputSpec,
    raw: bool,
    live: bool = False,
    identifier_key: str | None = None,
    allow_partial: bool = False,
) -> None:
    """Query specific fields from cached cluster metadata.

    Use dot notation to access nested fields (e.g., cloud.instance_type).
    Use bracket notation for array access (e.g., nodes[0].name).
    Use wildcard [*] to access all items in an array (e.g., nodes[*].name).
    Wildcard and filter predicate results are labelled with an identifier
    for the array item they came from (name, svm.name, uuid, or the array
    index as a fallback); override with --key.

    Exit codes: 0 = complete, 1 = error, no results, or anything failed or not
    known to be complete (a selected cluster that is configured but not cached,
    a cluster whose cached data of a queried field group is incomplete or was
    never checked, a field that does not exist); the results that could be read
    are still printed. 2 = usage error, or nothing selected (for example
    ``--all`` on an empty cache). JSON and CSV output is written even when there
    are no results; failures and gaps are named on stderr.

    With --allow-partial, a run in which some clusters could not be read or are
    incomplete exits 0; the gaps are still named on stderr and stdout is the
    same. A run in which every cluster failed (including a field that exists in
    none of them), no results, and usage errors still fail.

    \b
    Examples:
        # Single cluster, single field
        nf data query -C cluster1 cloud.instance_type

        # Single cluster, multiple fields
        nf data query -C cluster1 cloud.instance_type cluster.version.full

        # All cached clusters
        nf data query --all cloud.instance_type

        # Filtered clusters
        nf data query -f '{"bu":"Business"}' cloud.provider cloud.region

        # JSON output
        nf data query -C cluster1 cloud.instance_type --format json

        # Raw output (single cluster only, for scripting)
        nf data query -C cluster1 cluster.version.full --raw

        # Array access
        nf data query -C cluster1 nodes[0].name

        # Wildcard array access (get field from all items)
        nf data query -C cluster1 nodes[*].name

        # Wildcard with --raw (one key<TAB>value line per item, for scripting)
        nf data query -C cluster1 nodes[*].name --raw

        # Choose the identifier field explicitly (default: name, svm.name, uuid)
        nf data query -C cluster1 nodes[*].serial_number --key name

        # CSV output
        nf data query --all cloud.provider cloud.region --format csv

        # CSV with wildcards (expands to multiple rows, labelled by a key column)
        nf data query -C cluster1 nodes[*].name nodes[*].serial_number --format csv

        # Filter predicate (select items by field value)
        nf data query -C cluster1 'volumes["name=vol1"].size'

        # OR filter (match multiple values)
        nf data query -C cluster1 'volumes["name=vol1 || name=vol2"].size'

        # Single-quoted predicate (alternative syntax)
        nf data query -C cluster1 "volumes['state=online'].name"

        # Dotted field in a filter predicate (resolves a nested field inside each item)
        nf data query -C cluster1 'volumes["svm.name=svm1"].name'
    """
    selection = ClusterSelection.from_params(cluster_names, filter_str, select_all)
    if raw:
        output.reject_with("--raw")
    config_dir = ctx.obj.get("config_dir", "config")

    # Check if config directory exists
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}")

    effective_fields = fields
    if not effective_fields:
        raise CliError("Must specify at least one FIELD to query")

    # Raw output only valid with single cluster
    if raw and len(selection.names) != 1:
        raise CliError("--raw is only valid when querying a single cluster")

    try:
        config = Config(config_dir=config_dir, script_name="cache-query")
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exc=e) from e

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
        _write_empty(output, effective_fields)
        raise nothing_selected_error(
            "No cached clusters found. Use 'nf cache cluster refresh' to populate."
        )

    # Warn if --live requests many field groups
    if live:
        field_groups = _extract_field_groups(effective_fields)
        if len(field_groups) > 3:
            print_warning(
                f"--live is fetching {len(field_groups)} field groups "
                f"({', '.join(sorted(field_groups))}); this may be slow."
            )

    identifier_keys: tuple[str, ...] = (
        (identifier_key,) if identifier_key else DEFAULT_IDENTIFIER_KEYS
    )

    # Query each cluster
    results: dict[str, dict[str, Any]] = {}
    identities: Identities = {}
    errors: list[str] = []
    failed: list[str] = list(picked.uncached)
    incomplete: list[FetchProblem | CollectionGap] = []
    groups = _extract_field_groups(effective_fields)

    for name in target_names:
        if live:
            try:
                data = _fetch_live_groups(config, name, groups, incomplete)
            except Exception as e:  # one cluster must not stop the rest
                print_warning(f"Cannot fetch live data for '{name}': {summarize_error(e)}")
                failed.append(name)
                continue
        else:
            metadata = db.get_lazy(name)
            if not metadata:
                print_warning(f"No cached data for cluster '{name}', skipping.")
                failed.append(name)
                continue
            data = metadata.model_dump()
            # Only the paths of the field groups this query reads count.
            read_paths = [p for g in sorted(groups) for p in paths_for_field(g)]
            incomplete.extend(db.collection_gaps(name, read_paths))

        cluster_results: dict[str, Any] = {}
        cluster_identities: dict[str, list[Identity]] = {}

        for field in effective_fields:
            if _is_wildcard_path(field):
                records, field_identities, error = _get_field_value_with_identifiers(
                    data, field, identifier_keys
                )
                if error:
                    errors.append(f"{name}: {error}")
                    if name not in failed:
                        failed.append(name)
                else:
                    # An empty list is kept: the cluster was queried and
                    # matched nothing, unlike a cluster that is absent.
                    cluster_results[field] = records
                    cluster_identities[field] = field_identities
            else:
                value, error = _get_field_value(data, field)
                if error:
                    errors.append(f"{name}: {error}")
                    if name not in failed:
                        failed.append(name)
                elif isinstance(value, list) and not value:
                    continue
                else:
                    cluster_results[field] = value

        if cluster_results:
            results[name] = cluster_results
            identities[name] = cluster_identities

    db.close()

    # Handle errors
    if errors and not results:
        _write_empty(output, effective_fields)
        raise CliError("\n".join(errors), hints=_gap_hints(incomplete), stderr=True)

    if not any(_has_value(cluster_result) for cluster_result in results.values()):
        _write_empty(output, effective_fields)
        raise CliError("No results found.", hints=_gap_hints(incomplete), stderr=True)

    # Print warnings for any errors that occurred but we still have some results
    for err in errors:
        print_warning(err)

    # Output results
    if output.format is OutputFormat.JSON:
        write_text(output, json.dumps(results, default=str))
    elif output.format is OutputFormat.CSV:
        write_text(output, _output_csv(results, effective_fields, identities))
    elif raw:
        # Raw output: only values, one per line
        # Only valid for single cluster (already validated above)
        # Wildcard/filter results print one "key<TAB>value" line per item
        cluster_result = next(iter(results.values()))
        for field in effective_fields:
            if field in cluster_result:
                value = cluster_result[field]
                if _is_wildcard_path(field):
                    # Empty list (no matches): print nothing.
                    # Write the tab directly: console.print() expands tabs
                    # to spaces, which would break key<TAB>value scripting.
                    for record in value:
                        console.file.write(f"{record['key']}\t{_format_value(record['value'])}\n")
                elif isinstance(value, list):
                    # Non-wildcard list results: one value per line
                    for item in value:
                        console.print(_format_value(item), markup=False)
                else:
                    console.print(_format_value(value), markup=False)
    else:
        # Default output: grouped by cluster
        for name, cluster_result in results.items():
            console.print(f"[bold]{escape(name)}:[/bold]")
            for field in effective_fields:
                if field in cluster_result:
                    if _is_wildcard_path(field):
                        console.print(f"  [cyan]{escape(field)}[/cyan]:")
                        if not cluster_result[field]:
                            console.print("    (no matches)")
                        for record in cluster_result[field]:
                            formatted = _format_display_value(record["value"])
                            if "\n" in formatted:
                                console.print(f"    {escape(str(record['key']))}:")
                                for line in formatted.split("\n"):
                                    console.print(f"      {line}")
                            else:
                                console.print(f"    {escape(str(record['key']))}: {formatted}")
                    else:
                        formatted = _format_display_value(cluster_result[field])
                        if "\n" in formatted:
                            console.print(f"  [cyan]{escape(field)}[/cyan]:")
                            for line in formatted.split("\n"):
                                console.print(f"    {line}")
                        else:
                            console.print(f"  [cyan]{escape(field)}[/cyan]: {formatted}")

    finish_run(
        "Data query",
        failed=failed,
        incomplete=incomplete,
        total=len(target_names) + len(picked.uncached),
        allow_partial=allow_partial,
    )
