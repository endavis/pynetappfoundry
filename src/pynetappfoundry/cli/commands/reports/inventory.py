"""Generate inventory spreadsheet report.

Creates an Excel workbook with a NetApps sheet containing one row per
cluster with identity, network, cloud, node, and licensing columns.
Matches the layout of the Storage Devices inventory spreadsheet.  The rows come from
``pynetappfoundry.reports.inventory_data``; this module writes the workbook.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import click

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.options import allow_partial_option, cluster_selector
lazy from pynetappfoundry.cli.errors import finish_run, incomplete_error
lazy from pynetappfoundry.cli.utils import print_info, print_success
lazy from pynetappfoundry.core.config import Config
lazy from pynetappfoundry.data.source import DataSource
lazy from pynetappfoundry.reports.cloud_source import ReportCloudSource
lazy from pynetappfoundry.reports.inventory_data import (
    HEADERS,
    build_inventory_rows,
    extra_node_headers,
)
lazy from pynetappfoundry.utils.console_links import CONSOLE_UI_BASE_URL
lazy from pynetappfoundry.utils.excel import ExcelWorkbook

# 0-based columns whose text wraps (Contacts, Notes, and the trailing free-text columns).
_WRAP_COLS = frozenset({4, 5, 28, 29, 30, 31})

# Column widths (approximate, in character units)
_COL_WIDTHS = [
    20,
    12,
    22,
    12,
    40,
    35,
    14,
    14,
    14,
    12,
    20,
    35,
    55,
    38,
    20,
    25,
    40,
    28,
    38,
    18,
    30,
    22,
    25,
    16,
    25,
    25,
    16,
    25,
    35,
    35,
    35,
    55,
    20,
    45,
    28,
    18,
    20,
    28,
]


class InventoryReport:
    """Builds the NetApp inventory Excel workbook."""

    def __init__(
        self,
        config: Config,
        clusters: dict[str, Any],
        *,
        cloud_source: ReportCloudSource | None = None,
    ) -> None:
        self.config = config
        self.clusters = clusters
        self.cloud_source = cloud_source
        self.rows: list[list[Any]] = []
        # Not known to be complete / unreadable (#1353); filled by build().
        self.problems: dict[str, list[str]] = {}
        self.failed: list[str] = []
        self.ui_base_url: str = str(
            config.get_setting("consoleapi", "general", "ui_base_url", default=CONSOLE_UI_BASE_URL)
        )

    def build(self) -> None:
        """Collect one data row per cluster."""
        self.rows = build_inventory_rows(
            self.config,
            self.clusters,
            cloud_source=self.cloud_source,
            data_source_factory=DataSource,
            problems=self.problems,
            failed=self.failed,
        )

    def save(self, path: str | Path) -> None:
        """Write the collected rows to an Excel file."""
        wb = ExcelWorkbook(path)
        sheet = wb.add_sheet("NetApps")
        ws = sheet.worksheet

        base = {"font_name": "Calibri", "valign": "top"}
        header_fmt = wb.add_format(
            {
                **base,
                "font_size": 11,
                "bold": True,
                "font_color": "#FFFFFF",
                "bg_color": "#1F4E79",
                "pattern": 1,
            }
        )
        body_fmt = wb.add_format({**base, "font_size": 10})
        body_wrap = wb.add_format({**base, "font_size": 10, "text_wrap": True})
        link_props = {**base, "font_size": 10, "font_color": "#0563C1", "underline": 1}
        link_fmt = wb.add_format(link_props)
        link_wrap = wb.add_format({**link_props, "text_wrap": True})

        extra_nodes = max((len(r) - len(HEADERS) for r in self.rows), default=0) // 3
        headers = [*HEADERS, *extra_node_headers(extra_nodes)]
        widths = [*_COL_WIDTHS, *([25] * (len(headers) - len(_COL_WIDTHS)))]
        sheet.append(headers, header_fmt)
        ws.set_row(0, 30)
        ws.freeze_panes(1, 0)
        ws.autofilter(0, 0, 0, len(headers) - 1)
        for col, width in enumerate(widths):
            ws.set_column(col, col, width)

        for row_idx, row_data in enumerate(self.rows, start=1):
            for col, value in enumerate(row_data):
                wrap = col in _WRAP_COLS
                if isinstance(value, tuple):
                    display, url = value
                    if url:
                        ws.write_url(
                            row_idx, col, url, link_wrap if wrap else link_fmt, string=display
                        )
                        continue
                    value = display
                ws.write(row_idx, col, value, body_wrap if wrap else body_fmt)

        incomplete = {n: r for n, r in self.problems.items() if n not in self.failed}
        if incomplete:
            extra = wb.add_sheet("Incomplete clusters")
            extra.append(["Cluster", "Not known to be complete"], header_fmt)
            for name, reasons in incomplete.items():
                extra.append([name, "; ".join(reasons)])
        if self.failed:
            missing = wb.add_sheet("Missing clusters")
            missing.append(["Cluster", "Reason"], header_fmt)
            for name in self.failed:
                missing.append([name, "; ".join(self.problems.get(name, []))])
        wb.close()


@click.command()
@cluster_selector()
@allow_partial_option()
@with_config("Inventory report generation failed")
def inventory(
    config: Config,
    clusters: dict[str, Any],
    allow_partial: bool = False,
) -> None:
    """Generate inventory spreadsheet of all NetApp clusters.

    Creates an Excel workbook (NetApps sheet) with one row per cluster
    containing identity, network, cloud, node, and licensing columns.
    Matches the Storage Devices inventory spreadsheet layout.

    With --allow-partial, a run in which some clusters could not be read exits 0;
    the gaps are still named on stderr. A run in which every cluster failed
    still exits 1 and writes no report.
    """
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    filename = config.output_dir / f"inventory_{timestamp}.xlsx"

    print_info(f"Building inventory report for {len(clusters)} cluster(s)...")

    with ReportCloudSource.from_config(config) as source:
        report = InventoryReport(config, clusters, cloud_source=source)
        report.build()
    if report.failed and len(report.failed) == len(clusters):
        raise incomplete_error("Inventory report", report.failed, total=len(clusters))
    report.save(filename)

    print_success(f"Report saved to {filename}")
    finish_run(
        "Inventory report",
        failed=report.failed,
        incomplete=[
            f"{n}: {'; '.join(r)}" for n, r in report.problems.items() if n not in report.failed
        ],
        total=len(clusters),
        allow_partial=allow_partial,
    )
