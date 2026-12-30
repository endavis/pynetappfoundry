"""Data compliance command for running compliance checks against cached data.

Evaluates compliance rules defined in TOML configuration against cached
cluster metadata and reports violations.

Exit codes:
- 0: no violations found, and everything that was read is complete
- 1: violations found
- 2: error, including any compliance rule that was invalid or failed, or ran on
  data not known to be complete (stage ``completeness``)
  (reported on stderr with its reason; violations are still printed), a
  selected cluster that is configured but not cached (the cached clusters are
  still checked), a cluster that is neither cached nor configured, and an
  unknown ``-k`` rule

JSON (``[]``) and CSV (header only) output is written even when there are no
violations, so ``--output`` is rewritten each run.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import click
from rich.console import Console
lazy from rich.markup import escape
lazy from rich.table import Table

from pynetappfoundry.cli.options import allow_partial_option, cluster_selector, output_options
lazy from pynetappfoundry.cache import ClusterMetadataDB
lazy from pynetappfoundry.cli.cluster_selection import ClusterSelection, resolve_cached_clusters
lazy from pynetappfoundry.cli.errors import CliError, finish_run, nothing_selected_error
lazy from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_text
lazy from pynetappfoundry.cli.utils import print_warning
lazy from pynetappfoundry.compliance.config import (
    get_cluster_overrides,
    load_global_compliance_rules,
    merge_rules,
)
lazy from pynetappfoundry.compliance.engine import run_compliance_checks
lazy from pynetappfoundry.compliance.models import (
    ComplianceResult,
    ComplianceRule,
    ComplianceRuleError,
)
lazy from pynetappfoundry.core.config import Config

console = Console()
err_console = Console(stderr=True)

# Severity ordering for --severity filtering
_SEVERITY_LEVELS = {"info": 0, "warning": 1, "error": 2}


def _severity_at_least(result_severity: str, min_severity: str) -> bool:
    """Check if a result severity meets the minimum threshold.

    Args:
        result_severity: The severity of the result.
        min_severity: The minimum severity to include.

    Returns:
        True if the result severity is at or above the minimum.
    """
    result_level = _SEVERITY_LEVELS.get(result_severity, 0)
    min_level = _SEVERITY_LEVELS.get(min_severity, 0)
    return result_level >= min_level


def _effective_rules(
    config: Config,
    name: str,
    global_rules: dict[str, ComplianceRule],
    errors: list[ComplianceRuleError],
) -> dict[str, ComplianceRule]:
    """Merge the global rules with a cluster's overrides.

    Args:
        config: Loaded configuration.
        name: Cluster name.
        global_rules: Global compliance rules.
        errors: Collects override and merge errors.

    Returns:
        The rules in effect for the cluster. A cluster that is not configured
        gets a copy of the global rules.
    """
    cluster_entry = config.data.get("clusters", {}).get(name)
    if cluster_entry is None:
        return {k: v.model_copy() for k, v in global_rules.items()}
    overrides = get_cluster_overrides(cluster_entry, errors=errors, cluster_name=name)
    return merge_rules(global_rules, overrides, errors=errors, cluster_name=name)


def _report_rule_errors(errors: list[ComplianceRuleError], *, allow_partial: bool = False) -> None:
    """Print compliance rule errors to stderr, one line each.

    Args:
        errors: Rule errors to report.
        allow_partial: Print ``completeness`` errors (data gaps) in yellow, since
            ``--allow-partial`` accepts them. Other stages stay red.
    """
    for err in errors:
        where = f" (cluster {escape(err.cluster_name)})" if err.cluster_name else ""
        style = "yellow" if allow_partial and err.stage == "completeness" else "red"
        err_console.print(
            f"[{style}]Compliance rule '{escape(err.rule_name)}'{where} "
            f"{escape(f'[{err.stage}]')}: {escape(err.message)}[/{style}]",
            soft_wrap=True,
            markup=True,
            highlight=False,
        )


def _output_table(results: list[ComplianceResult]) -> Table:
    """Build a Rich Table from compliance results.

    Args:
        results: List of ComplianceResult instances.

    Returns:
        Rich Table instance.
    """
    table = Table(title="Compliance Check Results")
    table.add_column("Cluster", style="bold")
    table.add_column("Rule", style="cyan")
    table.add_column("Severity", style="magenta")
    table.add_column("Matches", style="red")
    table.add_column("Description")

    for result in results:
        table.add_row(
            escape(result.cluster_name),
            escape(result.rule_name),
            escape(result.severity),
            str(result.match_count),
            escape(result.description),
        )

    return table


def _output_json(results: list[ComplianceResult]) -> str:
    """Format results as JSON.

    Args:
        results: List of ComplianceResult instances.

    Returns:
        JSON string.
    """
    return json.dumps([r.model_dump() for r in results], default=str)


def _output_csv(results: list[ComplianceResult]) -> str:
    """Format results as CSV.

    Args:
        results: List of ComplianceResult instances.

    Returns:
        CSV string.
    """
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["cluster", "rule", "severity", "match_count", "description"])

    for result in results:
        writer.writerow(
            [
                result.cluster_name,
                result.rule_name,
                result.severity,
                result.match_count,
                result.description,
            ]
        )

    return output.getvalue().rstrip("\r\n")


@click.command()
@cluster_selector(all_help="Check all cached clusters.")
@click.option(
    "--check",
    "-k",
    "check_name",
    help="Run only the named compliance rule.",
)
@click.option(
    "--severity",
    "-s",
    "min_severity",
    type=click.Choice(["info", "warning", "error"], case_sensitive=False),
    help="Minimum severity to report.",
)
@output_options("table", "json", "csv")
@allow_partial_option()
@click.pass_context
def compliance(
    ctx: click.Context,
    cluster_names: tuple[str, ...],
    filter_str: str | None,
    select_all: bool,
    check_name: str | None,
    min_severity: str | None,
    output: OutputSpec,
    allow_partial: bool = False,
) -> None:
    """Run compliance checks against cached cluster metadata.

    Evaluates compliance rules from TOML configuration against cached data.
    Rules define a model and filter expression — any matching records are
    violations.

    Exit codes: 0 = no violations, 1 = violations found, 2 = error (including
    invalid or failing rules, reported on stderr, a rule that ran on data not
    known to be complete, a selected cluster with no cached data, nothing
    selected, and an unknown -k rule).

    With --allow-partial, a rule that ran on data not known to be complete, or a
    selected cluster with no cached data, no longer exits 2: the exit code is 0,
    or 1 when there are violations, and the gaps are still named on stderr.
    Invalid or failing rules, no cached clusters, and a run in which every
    cluster failed still exit 2.

    \b
    Examples:
        # Check a single cluster
        nf data compliance -C cluster1

        # Check all cached clusters
        nf data compliance --all

        # Filter clusters and run a specific check
        nf data compliance -f '{"env":"Prod"}' -k vol_autosize

        # Only show errors
        nf data compliance --all -s error

        # JSON output for scripting
        nf data compliance --all --format json
    """
    selection = ClusterSelection.from_params(cluster_names, filter_str, select_all)
    config_dir = ctx.obj.get("config_dir", "config")

    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}", exit_code=2)

    try:
        config = Config(config_dir=config_dir, script_name="cache-compliance")
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exit_code=2) from e

    # Load global compliance rules
    rule_errors: list[ComplianceRuleError] = []
    global_rules = load_global_compliance_rules(config, errors=rule_errors)
    # A -k rule whose definition failed to load is known, so keep every error.
    known_error_names = {e.rule_name for e in rule_errors}
    if check_name is not None:
        rule_errors = [e for e in rule_errors if e.rule_name == check_name]
    _report_rule_errors(rule_errors, allow_partial=allow_partial)

    db = ClusterMetadataDB(config=config)
    cached_names = [str(c["cluster_name"]) for c in db.list_clusters()]
    try:
        picked = resolve_cached_clusters(config, selection, cached_names)
    except CliError:
        db.close()
        raise

    # Effective rules per selected cluster, uncached ones included.
    effective_by_cluster: dict[str, dict[str, ComplianceRule]] = {}
    for name in (*picked.names, *picked.uncached):
        cluster_errors: list[ComplianceRuleError] = []
        effective_by_cluster[name] = _effective_rules(config, name, global_rules, cluster_errors)
        known_error_names.update(e.rule_name for e in cluster_errors)
        if check_name is not None:
            cluster_errors = [e for e in cluster_errors if e.rule_name == check_name]
        _report_rule_errors(cluster_errors)
        rule_errors.extend(cluster_errors)

    known_rules: set[str] = set()
    for rules in effective_by_cluster.values():
        known_rules.update(rules)
    if not effective_by_cluster:
        # No cluster selected (--all, empty cache): check -k against every
        # configured cluster, without reporting their override errors.
        known_rules.update(global_rules)
        for name in config.data.get("clusters", {}):
            quiet_errors: list[ComplianceRuleError] = []
            known_rules.update(_effective_rules(config, name, global_rules, quiet_errors))
            known_error_names.update(e.rule_name for e in quiet_errors)

    if check_name is not None and check_name not in known_rules | known_error_names:
        db.close()
        available = ", ".join(sorted(known_rules))
        raise CliError(
            f"Compliance rule '{check_name}' is not defined.",
            exit_code=2,
            hints=[f"Available rules: {escape(available)}"] if available else [],
        )

    if not known_rules and not known_error_names:
        print_warning("No compliance rules defined in configuration.")
    nothing_cached = not picked.names and not picked.uncached

    # Run checks for each cluster that has cached data
    all_results: list[ComplianceResult] = []

    for name in picked.names:
        query_errors: list[ComplianceRuleError] = []
        results = run_compliance_checks(
            db, name, effective_by_cluster[name], check_filter=check_name, errors=query_errors
        )
        _report_rule_errors(query_errors, allow_partial=allow_partial)
        rule_errors.extend(query_errors)
        all_results.extend(results)

    db.close()

    # Filter by minimum severity
    if min_severity:
        all_results = [r for r in all_results if _severity_at_least(r.severity, min_severity)]

    # Output: JSON and CSV are always written, the table only when there are results.
    if output.format is OutputFormat.JSON:
        write_text(output, _output_json(all_results))
    elif output.format is OutputFormat.CSV:
        write_text(output, _output_csv(all_results))
    elif all_results:
        console.print(_output_table(all_results))

    if nothing_cached:
        raise nothing_selected_error(
            "No cached clusters found. Use 'nf cache cluster refresh' to populate."
        )

    # Violations are printed above; a rule error, a gap or an uncached cluster
    # takes precedence over them (finish_run: 2 wins over 1).  Rule errors are
    # already on stderr, so the exit message only names the clusters.
    # A broken rule (any stage but "completeness") is never a known data gap.
    hard_errors = any(e.stage != "completeness" for e in rule_errors)
    if not rule_errors:
        detail: list[str] = []
    elif allow_partial and not hard_errors:
        detail = ["data gaps reported above"]
    else:
        detail = ["rule errors reported above"]
    finish_run(
        "Compliance check",
        failed=list(picked.uncached),
        incomplete=detail,
        total=len(picked.names) + len(picked.uncached),
        matched=len(all_results),
        allow_partial=allow_partial and not hard_errors,
    )
