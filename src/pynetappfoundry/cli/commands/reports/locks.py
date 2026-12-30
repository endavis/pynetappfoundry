"""Generate client lock reports."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

import click

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.options import allow_partial_option, cluster_selector
lazy from pynetappfoundry.cli.errors import (
    EXIT_FAILED,
    CliError,
    all_failed,
    incomplete_error,
    raise_or_accept,
)
lazy from pynetappfoundry.cli.utils import print_debug, print_error, print_info, print_success
lazy from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
lazy from pynetappfoundry.core.config import Config
lazy from pynetappfoundry.core.models import ClusterConfig
lazy from pynetappfoundry.query import QuerySet
lazy from pynetappfoundry.utils.excel import ExcelWorkbook

if TYPE_CHECKING:
    from pynetappfoundry.models.ontap.protocols.locks.model import OntapClientLock

_HEADER = ("Volume", "Protocol", "Type", "Path", "Lock", "State", "IP Address", "Offset", "Length")


def _lock_row(lock: OntapClientLock) -> list[Any]:
    """Build one report row for a lock of any of the four specified types.

    Offset and Length apply to byte_range locks only; elsewhere they stay empty.
    Raises ValueError for a lock type the specification does not define.
    """
    lock_type = lock.type_
    offset: int | None = None
    length: int | None = None
    if lock_type == "share_level":
        detail = lock.share_lock.mode
    elif lock_type == "op_lock":
        detail = lock.oplock_level
    elif lock_type == "delegation":
        detail = lock.delegation
    elif lock_type == "byte_range":
        byte_lock = lock.byte_lock
        detail = "exclusive" if byte_lock.exclusive else "shared"
        offset = byte_lock.offset
        length = byte_lock.length
    else:
        raise ValueError(f"unknown lock type {lock_type!r}")
    return [
        lock.volume.name or "Unknown",
        lock.protocol or "Unknown",
        lock_type,
        lock.path or "Unknown",
        detail,
        lock.state or "Unknown",
        lock.client_address or "Unknown",
        offset,
        length,
    ]


@click.command()
@cluster_selector()
@allow_partial_option()
@with_config("Locks report failed")
def locks(
    config: Config,
    clusters: dict[str, dict[str, Any]],
    allow_partial: bool = False,
) -> None:
    """Generate client lock reports.

    Creates an Excel workbook with all client locks across
    matching clusters.

    With --allow-partial, a report in which some clusters could not be read, or some
    lock rows were dropped, exits 0; the gaps are still named on stderr. A run in
    which every cluster failed, or in which the workbook could not be written, still
    exits 1.
    """
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    filename = config.output_dir / f"locks_{timestamp}.xlsx"
    wb = ExcelWorkbook(filename)

    failed: list[str] = []
    dropped: list[str] = []
    for name, details in clusters.items():
        print_info(f"Gathering lock data for {name}...")
        if not _gather_lock_data(name, details, config, wb, dropped):
            failed.append(name)

    wb.close()
    print_success(f"Report saved to {filename}")

    problems: list[str] = []
    if failed:
        problems.append(incomplete_error("Locks report", failed, total=len(clusters)).message)
    if dropped:
        problems.append(
            f"{len(dropped)} lock row(s) could not be written and were dropped: "
            + "; ".join(dropped)
        )
    if problems:
        # One exit-1 error; the workbook (with an Error sheet per failed cluster) is written.
        error = CliError("; ".join(problems), exit_code=EXIT_FAILED, stderr=True)
        raise_or_accept(error, accept=allow_partial and not all_failed(failed, len(clusters)))


def _gather_lock_data(
    name: str,
    details: dict[str, Any],
    config: Config,
    wb: ExcelWorkbook,
    dropped: list[str] | None = None,
) -> bool:
    """Gather lock data from a single cluster.

    Args:
        dropped: When given, receives a label for each lock row that could not be
            rendered (unknown type or an error), so the caller can count and name them.

    Returns:
        True on success, False if the cluster could not be queried.
    """
    from pynetappfoundry.models.ontap.protocols.locks.model import OntapClientLock

    try:
        cluster_config = ClusterConfig(**details)
        client = ONTAPAPIClient(cluster=cluster_config, config=config)

        locks_data: list[OntapClientLock] = QuerySet(OntapClientLock, client, config=config).all()

        ws = wb.add_sheet(name)
        ws.append(list(_HEADER))

        print_debug(f"Locks found: {len(locks_data)}")

        for lock in locks_data:
            try:
                ws.append(_lock_row(lock))
            except Exception as e:
                label = f"{name}: {lock.type_ or 'unknown'} lock at {lock.path or 'unknown path'}"
                print_error(f"Lock row dropped ({label}): {e}")
                if dropped is not None:
                    dropped.append(label)
        return True

    except Exception as e:
        print_error(f"Could not gather lock data for {name}: {e}")
        ws = wb.add_sheet(name)
        ws.append(["Error", str(e)])
        return False
