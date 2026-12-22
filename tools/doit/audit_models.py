"""Audit doit tasks for model-to-mapping coverage."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table

# Project root (tools/doit/ -> project root)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_PACKAGE_ROOT = _PROJECT_ROOT / "src" / "pynetappfoundry"
# APIs whose models/<api>/**/model.py pair with cache/<api>/**/mapping.py (#1346).
# Not audited, because the layout has no such pairing:
# - console: models are generated per spec into models/console/ with no
#   model.py/mapping.py files; the cache is driven by the OpenAPI spec.
# - digitaladvisor: models are flat modules (cluster.py, volume.py, system.py),
#   while the mappings sit in cache/digitaladvisor/<name>/mapping.py.
# - occm: cache-only, its models are the Console models.
AUDITED_APIS: tuple[str, ...] = ("ontap", "aiqum", "dii")


def _find_dirs_with_file(root: Path, filename: str) -> set[str]:
    """Find all directories under *root* containing *filename*.

    Returns relative POSIX paths (e.g. ``storage/volumes``).
    """
    dirs: set[str] = set()
    for path in root.rglob(filename):
        rel = path.parent.relative_to(root)
        dirs.add(rel.as_posix())
    return dirs


def _check_unmapped_reason(models_root: Path, model_rel: str) -> str | None:
    """Return the ``_UNMAPPED_REASON`` value from a model.py, or ``None``."""
    model_file = models_root / model_rel / "model.py"
    if not model_file.exists():
        return None
    text = model_file.read_text()
    for line in text.splitlines():
        if line.startswith("_UNMAPPED_REASON"):
            # Extract the string value after '='
            _, _, value = line.partition("=")
            return value.strip().strip("\"'")
    return None


@dataclass(frozen=True)
class ApiAudit:
    """Audit result for one API: mapped, intentionally unmapped, and gaps."""

    api: str
    mapped: frozenset[str]
    intentional: dict[str, str]
    gaps: frozenset[str]


def audit_api(api: str, package_root: Path = _PACKAGE_ROOT) -> ApiAudit:
    """Compare ``models/<api>`` model.py directories with ``cache/<api>`` mapping.py ones."""
    models_root = package_root / "models" / api
    model_dirs = _find_dirs_with_file(models_root, "model.py")
    mapping_dirs = _find_dirs_with_file(package_root / "cache" / api, "mapping.py")

    intentional: dict[str, str] = {}
    gaps: set[str] = set()
    for rel in sorted(model_dirs - mapping_dirs):
        reason = _check_unmapped_reason(models_root, rel)
        if reason:
            intentional[rel] = reason
        else:
            gaps.add(rel)
    return ApiAudit(api, frozenset(model_dirs & mapping_dirs), intentional, frozenset(gaps))


def audit_all(package_root: Path = _PACKAGE_ROOT) -> list[ApiAudit]:
    """Audit every API in ``AUDITED_APIS``."""
    return [audit_api(api, package_root) for api in AUDITED_APIS]


def _run_mapping_audit() -> bool:
    """Walk model and mapping directories of every audited API; return success."""
    console = Console()
    audits = audit_all()
    gap_count = sum(len(a.gaps) for a in audits)

    table = Table(title="Model-to-Mapping Audit", show_lines=True)
    table.add_column("API", style="bold")
    table.add_column("Mapped", justify="right")
    table.add_column("Intentionally unmapped")
    table.add_column("Gaps (missing mapping)")
    for audit in audits:
        table.add_row(
            audit.api,
            str(len(audit.mapped)),
            "\n".join(f"{k}: {v}" for k, v in sorted(audit.intentional.items())),
            "\n".join(f"[red]{g}[/red]" for g in sorted(audit.gaps)) or "[green]None[/green]",
        )

    console.print()
    console.print(table)
    console.print()

    if gap_count:
        console.print(
            f"[bold red]FAIL:[/bold red] {gap_count} model director(ies) "
            "lack a mapping.py and have no _UNMAPPED_REASON.",
        )
        return False

    console.print(
        "[bold green]All model directories are mapped or explicitly excluded.[/bold green]"
    )
    return True


def task_mapping_audit() -> dict[str, Any]:
    """Audit model directories for missing cache mappings."""
    return {
        "actions": [_run_mapping_audit],
        "verbosity": 2,
    }
