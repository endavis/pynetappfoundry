"""Generate space usage reports.

Creates Excel workbooks with 3 worksheets:
- Totals: Summary with SUMIFS formulas for licensing by cloud/cluster type/data type
- Usage Breakdown: Hierarchical breakdown with SUMIFS formulas referencing Volumes
- Volumes: Per-volume data with all metadata
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import click
import xlsxwriter
import xlsxwriter.utility

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.errors import CliError, incomplete_error, raise_if_incomplete
from pynetappfoundry.cli.options import cluster_selector
from pynetappfoundry.cli.utils import print_error, print_info, print_success
from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
from pynetappfoundry.core.config import Config
from pynetappfoundry.core.fs import ensure_parent
from pynetappfoundry.core.models import ClusterConfig
from pynetappfoundry.query import QuerySet
from pynetappfoundry.utils.size import approximate_size_specific


def _criterion(value: object) -> str:
    """Return *value* as a quoted SUMIFS criterion that matches it literally.

    ``*``, ``?`` and ``~`` are wildcard characters in a criterion and get a ``~`` escape.
    A value that starts with ``=``, ``<`` or ``>`` would read as a comparison operator, so
    it is prefixed with ``=``. Quotes are doubled for the formula string literal.
    """
    text = str(value)
    escaped = text.replace("~", "~~").replace("*", "~*").replace("?", "~?")
    if text[:1] in ("=", "<", ">"):
        escaped = f"={escaped}"
    return '"' + escaped.replace('"', '""') + '"'


_PROVIDER_LABELS = {"azure": "Azure", "aws": "AWS", "gcp": "GCP", "": "On-prem"}
_PERCENT_FORMULA = (
    '=IF(OR([@[Used TiB]]="",[@[Provisioned (Licensing) TiB]]=0),"",'
    "[@[Used TiB]]/[@[Provisioned (Licensing) TiB]] * 100)"
)
_KNOWN_COL = "Provisioned (Used Known) TiB"
_CLUSTER_TYPES = ("CVO", "CVO HA", "On-prem", "On-prem HA")
# Percent of the summed values, not the average of per-row percentages (rows differ in size).
# The denominator leaves out volumes whose used space is unknown (offline, blank).
_WEIGHTED_PERCENT_TOTAL = f"=IFERROR(SUBTOTAL(109,[Used TiB])/SUBTOTAL(109,[{_KNOWN_COL}]) * 100,0)"
_VOLUMES_PERCENT_TOTAL = (
    "=IFERROR(SUBTOTAL(109,[Used TiB])/"
    'SUMIFS(volume_table[Provisioned (Licensing) TiB],volume_table[Used TiB],"<>") * 100,0)'
)


def _cluster_type(nodes: list[Any]) -> str:
    """Return CVO or CVO HA for cloud nodes (by model or serial), else On-prem or On-prem HA."""
    # Imported here: a top-level import loads the ONTAP models at `nf --help` start-up (#960).
    from pynetappfoundry.cache.ontap.cluster.traits.mapping import compute_is_cloud
    from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits

    is_cloud = compute_is_cloud(ClusterTraits(), {"OntapNodeResponse": nodes}).is_cloud
    is_ha = len(nodes) > 1 and nodes[0].ha.enabled
    if is_cloud:
        return "CVO HA" if is_ha else "CVO"
    return "On-prem HA" if is_ha else "On-prem"


class SpaceUsageReport:
    """Builds space usage Excel report matching sysadmin script layout."""

    def __init__(self, config: Config, clusters: dict[str, dict[str, Any]]) -> None:
        """Initialize the report builder."""
        self.config = config
        self.cluster_details = clusters
        self.volume_data: list[list[Any]] = []
        self.divisions: dict[str, Any] = {}
        # Clusters that could not be read, with the reason, in the order they failed.
        self.failed: dict[str, str] = {}

        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.filename = config.output_dir / f"space_usage_{timestamp}.xlsx"

        ensure_parent(self.filename)
        self.workbook = xlsxwriter.Workbook(str(self.filename))
        self.totals_ws = self.workbook.add_worksheet("Totals")
        self.usage_ws = self.workbook.add_worksheet("Usage Breakdown")
        self.volumes_ws = self.workbook.add_worksheet("Volumes")

        self._setup_formats()
        self._build_hierarchy()

    def _setup_formats(self) -> None:
        """Set up cell formats."""
        self.cell_format = self.workbook.add_format({"font_name": "Cascadia Mono", "font_size": 10})
        self.cell_format_number = self.workbook.add_format(
            {"font_name": "Cascadia Mono", "font_size": 10}
        )
        self.cell_format_number.set_num_format("0.00000")
        self.cell_format_red = self.workbook.add_format(
            {"font_name": "Cascadia Mono", "font_size": 10}
        )
        self.cell_format_red.set_bg_color("red")
        self.cell_format_red.set_font_color("white")
        self.cell_format_percentage = self.workbook.add_format(
            {"font_name": "Cascadia Mono", "font_size": 10}
        )
        self.cell_format_percentage.set_num_format("0.00%")

    def _build_hierarchy(self) -> None:
        """Build the divisions hierarchy from cluster details."""
        for item in self.cluster_details:
            details = self.cluster_details[item]
            div = details.get("div", "")
            bu = details.get("bu", "")
            app = details.get("app", "")
            env = details.get("env", "")
            subapp = details.get("subapp", "")
            cloud = details.get("cloud", "")
            region = details.get("region", "")

            if div not in self.divisions:
                self.divisions[div] = {}
            if bu not in self.divisions[div]:
                self.divisions[div][bu] = {}
            if app not in self.divisions[div][bu]:
                self.divisions[div][bu][app] = {}
            if env not in self.divisions[div][bu][app]:
                self.divisions[div][bu][app][env] = {}
            if subapp not in self.divisions[div][bu][app][env]:
                self.divisions[div][bu][app][env][subapp] = {}
            if cloud not in self.divisions[div][bu][app][env][subapp]:
                self.divisions[div][bu][app][env][subapp][cloud] = {}
            if region not in self.divisions[div][bu][app][env][subapp][cloud]:
                self.divisions[div][bu][app][env][subapp][cloud][region] = {
                    "CVO HA": {"RW": False, "DP": False},
                    "CVO": {"RW": False, "DP": False},
                    "On-prem HA": {"RW": False, "DP": False},
                    "On-prem": {"RW": False, "DP": False},
                }

    def gather_data(self) -> None:
        """Gather data from all clusters."""
        from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
        from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume

        for name, details in self.cluster_details.items():
            print_info(f"Gathering data for {name}...")

            # A cluster's rows are kept only when the whole cluster was read.
            cluster_rows: list[list[Any]] = []
            cluster_marks: list[tuple[str, str]] = []

            try:
                cluster_config = ClusterConfig(**details)
                client = ONTAPAPIClient(cluster=cluster_config, config=self.config)

                # Detect cluster type
                nodes: list[OntapNodeResponse] = QuerySet(
                    OntapNodeResponse, client, config=self.config
                ).all()
                cluster_type = _cluster_type(nodes)

                # Get volumes (exclude SVM root volumes)
                volumes: list[OntapVolume] = (
                    QuerySet(OntapVolume, client, config=self.config)
                    .filter(is_svm_root=False)
                    .all()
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

                self.volume_data.extend(cluster_rows)
                for mark_type, mark_data in cluster_marks:
                    # Mark this combination as having data
                    self.divisions[div][bu][app][env][subapp][cloud][region][mark_type][
                        mark_data
                    ] = True

            except Exception as e:
                self.failed[name] = str(e)
                print_error(f"Could not retrieve data for {name}: {e}")
                logging.error(f"Could not retrieve data for {name}: {e}", exc_info=e)

    def build_volumes_sheet(self) -> None:
        """Build the Volumes worksheet."""
        provision_col_header = "Provisioned (Licensing) TiB"
        used_col_header = "Used TiB"
        percentused_header = "% Used"
        percentused_formula = _PERCENT_FORMULA

        columns: list[dict[str, Any]] = [
            {"header": "Division", "total_string": ""},
            {"header": "BU", "total_string": ""},
            {"header": "Cluster", "total_string": ""},
            {"header": "App", "total_string": ""},
            {"header": "Environment", "total_string": ""},
            {"header": "SubApp", "total_string": ""},
            {"header": "Cloud", "total_string": ""},
            {"header": "Region", "total_string": ""},
            {"header": "Cluster Type", "total_string": ""},
            {"header": "Data Type", "total_string": ""},
            {"header": "Volume", "total_string": ""},
            {"header": "State", "total_string": ""},
            {"header": "Tags", "total_string": ""},
            {"header": provision_col_header, "total_function": "sum"},
            {"header": used_col_header, "total_function": "sum"},
            {
                "header": percentused_header,
                "formula": percentused_formula,
                "total_function": _VOLUMES_PERCENT_TOTAL,
                "format": self.cell_format_number,
            },
        ]

        number_format = [provision_col_header, used_col_header, percentused_header]

        # Write headers
        for col_num, header in enumerate(columns):
            self.volumes_ws.write(0, col_num, header["header"], self.cell_format)

        # Write data and track max column width
        volumes_col_widths = [len(header["header"]) + 1 for header in columns]
        for row_num, row_data in enumerate(self.volume_data, start=1):
            for col_num, cell in enumerate(row_data):
                cell_format = self.cell_format
                if columns[col_num]["header"] in number_format:
                    cell_format = self.cell_format_number
                self.volumes_ws.write(row_num, col_num, cell, cell_format)
                cell_length = len(str(cell))
                if cell_length > volumes_col_widths[col_num]:
                    volumes_col_widths[col_num] = cell_length

        # Add table
        last_column = xlsxwriter.utility.xl_col_to_name(len(columns) - 1)
        table_range = f"A1:{last_column}{len(self.volume_data) + 2}"
        self.volumes_ws.add_table(
            table_range,
            {
                "columns": columns,
                "style": "Table Style Medium 9",
                "autofilter": True,
                "total_row": True,
                "name": "volume_table",
            },
        )  # pyright: ignore[reportCallIssue]

        # Auto-size columns
        for col_num, width in enumerate(volumes_col_widths):
            self.volumes_ws.set_column(col_num, col_num, width + 4)

        # Conditional formatting for high usage
        self.volumes_ws.conditional_format(
            f"{last_column}2:{last_column}{len(self.volume_data) + 1}",
            {
                "type": "cell",
                "criteria": ">=",
                "value": 90,
                "format": self.cell_format_red,
            },
        )  # pyright: ignore[reportCallIssue]

    def build_usage_sheet(self) -> None:
        """Build the Usage Breakdown worksheet with SUMIFS formulas."""
        provision_col_header = "Provisioned (Licensing) TiB"
        used_col_header = "Used TiB"
        numbers_format = [provision_col_header, used_col_header, "% Used", _KNOWN_COL]

        percentused_formula = (
            f'=IF([@[{_KNOWN_COL}]]=0,"",[@[{used_col_header}]]/[@[{_KNOWN_COL}]] * 100)'
        )
        columns: list[dict[str, Any]] = [
            {"header": "Division", "total_string": ""},
            {"header": "BU", "total_string": ""},
            {"header": "App", "total_string": ""},
            {"header": "Environment", "total_string": ""},
            {"header": "SubApp", "total_string": ""},
            {"header": "Cloud", "total_string": ""},
            {"header": "Region", "total_string": ""},
            {"header": "Cluster Type", "total_string": ""},
            {"header": "Data Type", "total_string": ""},
            {"header": provision_col_header, "total_function": "sum"},
            {"header": used_col_header, "total_function": "sum"},
            {
                "header": "% Used",
                "formula": percentused_formula,
                "total_function": _WEIGHTED_PERCENT_TOTAL,
                "format": self.cell_format_number,
            },
            {"header": _KNOWN_COL, "total_function": "sum"},
        ]

        volume_last_row = len(self.volume_data) + 1
        usage_data: list[list[Any]] = []

        # Write headers
        for col_num, header in enumerate(columns):
            self.usage_ws.write(0, col_num, header["header"], self.cell_format)

        # Build usage data with SUMIFS formulas
        for div in self.divisions:
            for bu in self.divisions[div]:
                for app in self.divisions[div][bu]:
                    for env in self.divisions[div][bu][app]:
                        for subapp in self.divisions[div][bu][app][env]:
                            for cloud in self.divisions[div][bu][app][env][subapp]:
                                for region in self.divisions[div][bu][app][env][subapp][cloud]:
                                    for cluster_type in self.divisions[div][bu][app][env][subapp][
                                        cloud
                                    ][region]:
                                        for data_type in self.divisions[div][bu][app][env][subapp][
                                            cloud
                                        ][region][cluster_type]:
                                            if self.divisions[div][bu][app][env][subapp][cloud][
                                                region
                                            ][cluster_type][data_type]:
                                                func_filter = (
                                                    f"Volumes!$A$2:$A${volume_last_row},{_criterion(div)},"
                                                    f"Volumes!$B$2:$B${volume_last_row},{_criterion(bu)},"
                                                    f"Volumes!$D$2:$D${volume_last_row},{_criterion(app)},"
                                                    f"Volumes!$E$2:$E${volume_last_row},{_criterion(env)},"
                                                    f"Volumes!$F$2:$F${volume_last_row},{_criterion(subapp)},"
                                                    f"Volumes!$G$2:$G${volume_last_row},{_criterion(cloud)},"
                                                    f"Volumes!$H$2:$H${volume_last_row},{_criterion(region)},"
                                                    f"Volumes!$I$2:$I${volume_last_row},{_criterion(cluster_type)},"
                                                    f"Volumes!$J$2:$J${volume_last_row},{_criterion(data_type)})"
                                                )
                                                usage_data.append(
                                                    [
                                                        div,
                                                        bu,
                                                        app,
                                                        env,
                                                        subapp,
                                                        cloud,
                                                        region,
                                                        cluster_type,
                                                        data_type,
                                                        f"=SUMIFS(Volumes!$N$2:$N${volume_last_row},{func_filter}",
                                                        f"=SUMIFS(Volumes!$O$2:$O${volume_last_row},{func_filter}",
                                                        "",
                                                        f'=SUMIFS(Volumes!$N$2:$N${volume_last_row},Volumes!$O$2:$O${volume_last_row},"<>",{func_filter}',
                                                    ]
                                                )

        # Write data and track max column width
        usage_col_widths = [len(header["header"]) + 1 for header in columns]
        for row_num, row_data in enumerate(usage_data, start=1):
            for col_num, cell in enumerate(row_data):
                cell_format = self.cell_format
                if columns[col_num]["header"] in numbers_format:
                    cell_format = self.cell_format_number
                self.usage_ws.write(row_num, col_num, cell, cell_format)
                cell_length = len(str(cell))
                if (not str(cell).startswith("=")) and cell_length > usage_col_widths[col_num]:
                    usage_col_widths[col_num] = cell_length

        # Add table
        last_column = xlsxwriter.utility.xl_col_to_name(len(columns) - 1)
        table_range = f"A1:{last_column}{len(usage_data) + 2}"
        self.usage_ws.add_table(
            table_range,
            {
                "columns": columns,
                "style": "Table Style Medium 9",
                "autofilter": True,
                "total_row": True,
                "name": "usage_table",
            },
        )  # pyright: ignore[reportCallIssue]

        # Auto-size columns and find % Used column
        percentused_column = ""
        for col_num, width in enumerate(usage_col_widths):
            self.usage_ws.set_column(col_num, col_num, width + 2)
            if columns[col_num]["header"] == "% Used":
                percentused_column = xlsxwriter.utility.xl_col_to_name(col_num)

        # Conditional formatting for high usage
        self.usage_ws.conditional_format(
            f"{percentused_column}2:{percentused_column}{len(usage_data) + 1}",
            {
                "type": "cell",
                "criteria": ">=",
                "value": 90,
                "format": self.cell_format_red,
            },
        )  # pyright: ignore[reportCallIssue]

    def _totals_providers(self) -> list[str]:
        """Return the lower-cased cloud values to total: Azure and AWS first, then the rest.

        Every cloud present in the collected volumes gets a block (GCP, on-prem as ``""``,
        and any other value), so no volume is left out of the totals.
        """
        seen = {str(row[6]).lower() for row in self.volume_data}
        extra = sorted(seen - {"azure", "aws"})
        return ["azure", "aws", *extra]

    def _totals_cluster_types(self, provider: str) -> list[str]:
        """Cluster types to total for *provider*: those found, plus CVO and CVO HA for Azure/AWS."""
        found = {str(r[8]) for r in self.volume_data if str(r[6]).lower() == provider}
        if provider in ("azure", "aws"):
            found |= {"CVO", "CVO HA"}
        return [t for t in _CLUSTER_TYPES if t in found] or ["CVO", "CVO HA"]

    def build_totals_sheet(self) -> None:
        """Build the Totals worksheet with SUMIFS formulas, one block per cloud."""
        ws = self.totals_ws
        ws.write("A1", "Type")  # pyright: ignore[reportArgumentType]
        ws.set_column(0, 0, 17)
        ws.write("B1", "Total Provisioned (Licensing) (TiB)")  # pyright: ignore[reportArgumentType]
        ws.set_column(1, 1, 31.5)
        ws.write("C1", "Used (TiB)")  # pyright: ignore[reportArgumentType]
        ws.set_column(2, 2, 14)
        ws.write("D1", "Percent Used")  # pyright: ignore[reportArgumentType]
        ws.set_column(3, 3, 13)
        ws.write("E1", "Provisioned, Used Known (TiB)")  # pyright: ignore[reportArgumentType]
        ws.set_column(4, 4, 30)

        row = 2  # 1-based worksheet row of the next line
        for provider in self._totals_providers():
            label = _PROVIDER_LABELS.get(provider, provider.upper() if provider else "On-prem")
            first = row
            for cluster_type in self._totals_cluster_types(provider):
                for data_type in ("RW", "DP"):
                    crit = (
                        f"usage_table[Cloud],{_criterion(provider)},"
                        f"usage_table[Cluster Type],{_criterion(cluster_type)},"
                        f"usage_table[Data Type],{_criterion(data_type)})"
                    )
                    prefix = "" if cluster_type.startswith(label) else f"{label} "
                    ws.write(f"A{row}", f"{prefix}{cluster_type} {data_type}")  # pyright: ignore[reportArgumentType]
                    ws.write_formula(  # pyright: ignore[reportCallIssue]
                        f"B{row}",
                        formula=f"=SUMIFS(usage_table[Provisioned (Licensing) TiB],{crit}",
                        cell_format=self.cell_format_number,
                    )
                    ws.write_formula(  # pyright: ignore[reportCallIssue]
                        f"C{row}",
                        formula=f"=SUMIFS(usage_table[Used TiB],{crit}",
                        cell_format=self.cell_format_number,
                    )
                    ws.write_formula(  # pyright: ignore[reportCallIssue]
                        f"E{row}",
                        formula=f"=SUMIFS(usage_table[{_KNOWN_COL}],{crit}",
                        cell_format=self.cell_format_number,
                    )
                    ws.write_formula(  # pyright: ignore[reportCallIssue]
                        f"D{row}",
                        formula=f"=IFERROR($C${row}/$E${row}, 0)",
                        cell_format=self.cell_format_percentage,
                    )
                    row += 1
            last = row - 1
            ws.write(f"A{row}", f"{label} Totals")  # pyright: ignore[reportArgumentType]
            ws.write_formula(  # pyright: ignore[reportCallIssue]
                f"B{row}", formula=f"=SUM($B{first}:$B{last})", cell_format=self.cell_format_number
            )
            ws.write_formula(  # pyright: ignore[reportCallIssue]
                f"C{row}", formula=f"=SUM($C{first}:$C{last})", cell_format=self.cell_format_number
            )
            ws.write_formula(  # pyright: ignore[reportCallIssue]
                f"E{row}", formula=f"=SUM($E{first}:$E{last})", cell_format=self.cell_format_number
            )
            ws.write_formula(  # pyright: ignore[reportCallIssue]
                f"D{row}",
                formula=f"=IFERROR($C${row}/$E${row}, 0)",
                cell_format=self.cell_format_percentage,
            )
            row += 2  # a blank spacer row between blocks

    def generate(self) -> None:
        """Generate the complete report."""
        self.gather_data()

        if not self.volume_data:
            # No empty report: close the workbook, then remove the file.
            self.workbook.close()
            self.filename.unlink(missing_ok=True)
            if self.failed:
                raise incomplete_error(
                    "Space usage report", list(self.failed), total=len(self.cluster_details)
                )
            raise CliError("No volume data collected. Check cluster connectivity.")

        self.build_volumes_sheet()
        self.build_usage_sheet()
        self.build_totals_sheet()
        self.build_missing_clusters_sheet()

        self.workbook.close()
        print_success(f"Report saved to {self.filename}")
        raise_if_incomplete(
            "Space usage report", list(self.failed), total=len(self.cluster_details)
        )

    def build_missing_clusters_sheet(self) -> None:
        """Add a Missing clusters worksheet when any cluster could not be read."""
        if not self.failed:
            return
        ws = self.workbook.add_worksheet("Missing clusters")
        ws.write(0, 0, "Cluster", self.cell_format)
        ws.write(0, 1, "Error", self.cell_format)
        width = max(len(name) for name in self.failed)
        ws.set_column(0, 0, max(width, len("Cluster")) + 2)
        for row_num, (name, error) in enumerate(self.failed.items(), start=1):
            ws.write(row_num, 0, name, self.cell_format)
            ws.write(row_num, 1, error, self.cell_format)


@click.command("space-usage")
@cluster_selector()
@with_config("Space usage report failed")
def space_usage(
    config: Config,
    clusters: dict[str, dict[str, Any]],
) -> None:
    """Generate space usage reports.

    Creates an Excel workbook with 3 worksheets:
    - Totals: Summary by cloud provider, cluster type, and data type
    - Usage Breakdown: Hierarchical breakdown with SUMIFS formulas
    - Volumes: Per-volume data with state, tags, and conditional formatting
    """
    report = SpaceUsageReport(config, clusters)
    report.generate()
