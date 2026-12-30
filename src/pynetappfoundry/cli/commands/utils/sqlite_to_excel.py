"""Convert SQLite database to Excel."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import click

lazy from pynetappfoundry.cli.utils import print_error, print_exception, print_info, print_success
lazy from pynetappfoundry.utils.excel import ExcelWorkbook


def _quote_identifier(name: str) -> str:
    """Quote a SQLite identifier, doubling embedded double quotes."""
    return '"' + name.replace('"', '""') + '"'


@click.command("sqlite-to-excel")
@click.argument("db_path", type=click.Path(exists=True))
@click.option(
    "--output",
    type=click.Path(),
    default=None,
    help="Output Excel file path (default: same name as DB with .xlsx extension).",
)
def sqlite_to_excel(db_path: str, output: str | None) -> None:
    """Convert SQLite database to Excel.

    Each table in the database becomes a separate worksheet.

    Example: nf utils sqlite-to-excel metrics.db
    """
    db_file = Path(db_path)
    output_file = db_file.with_suffix(".xlsx") if not output else Path(output)

    print_info(f"Converting {db_file} to Excel...")

    try:
        conn = sqlite3.connect(db_file)
        cursor = conn.cursor()

        # Get all table names
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cursor.fetchall()]

        if not tables:
            print_error("No tables found in database")
            raise click.ClickException("No tables found in database")

        wb = ExcelWorkbook(output_file)

        for table in tables:
            print_info(f"  Processing table: {table}")

            # Get column names
            cursor.execute(f"PRAGMA table_info({_quote_identifier(table)})")
            columns = [row[1] for row in cursor.fetchall()]

            # Get data
            cursor.execute(f"SELECT * FROM {_quote_identifier(table)}")
            rows = cursor.fetchall()

            # Create worksheet
            ws = wb.add_sheet(table)  # helper truncates and de-duplicates names
            ws.append(columns)
            for row in rows:
                ws.append(row)

        conn.close()

        wb.close()
        print_success(f"Saved to {output_file}")

    except Exception as e:
        print_exception(f"Conversion failed: {e}", e)
        raise click.ClickException(f"Conversion failed: {e}") from e
