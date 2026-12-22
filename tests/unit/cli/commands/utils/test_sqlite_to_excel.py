"""Tests for the sqlite-to-excel command."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import openpyxl
from click.testing import CliRunner

from pynetappfoundry.cli.commands.utils.sqlite_to_excel import sqlite_to_excel
from tests.unit.cli._assertions import assert_cli_exit


def _make_db(path: Path, tables: dict[str, str], rows: dict[str, list[tuple[object, ...]]]) -> None:
    conn = sqlite3.connect(path)
    for name, ddl in tables.items():
        quoted = name.replace('"', '""')
        conn.execute(f'CREATE TABLE "{quoted}" ({ddl})')
        for row in rows.get(name, []):
            conn.execute(f'INSERT INTO "{quoted}" VALUES ({",".join("?" * len(row))})', row)
    conn.commit()
    conn.close()


def _convert(tmp_path: Path) -> tuple[object, Path]:
    out = tmp_path / "out.xlsx"
    result = CliRunner().invoke(sqlite_to_excel, [str(tmp_path / "t.db"), "--output", str(out)])
    return result, out


def test_tables_become_sheets_with_types(tmp_path: Path) -> None:
    _make_db(
        tmp_path / "t.db",
        {"alpha": "a INTEGER, b TEXT, c REAL, d BLOB, e TEXT"},
        {"alpha": [(1, "x", 2.5, b"hi", None)]},
    )
    result, out = _convert(tmp_path)
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    ws = openpyxl.load_workbook(out)["alpha"]
    assert [c.value for c in ws[1]] == ["a", "b", "c", "d", "e"]
    row = [c.value for c in ws[2]]
    assert row[:3] == [1, "x", 2.5]
    assert row[3] in ("hi", b"hi")
    assert row[4] is None


def test_text_that_looks_like_url_stays_text(tmp_path: Path) -> None:
    _make_db(tmp_path / "t.db", {"u": "a TEXT"}, {"u": [("https://example.com",)]})
    result, out = _convert(tmp_path)
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    cell = openpyxl.load_workbook(out)["u"].cell(row=2, column=1)
    assert cell.value == "https://example.com"
    assert cell.hyperlink is None


def test_long_table_name_truncated(tmp_path: Path) -> None:
    long_name = "t" * 40
    _make_db(tmp_path / "t.db", {long_name: "a TEXT"}, {long_name: [("v",)]})
    result, out = _convert(tmp_path)
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ["t" * 31]
    assert wb["t" * 31].cell(row=2, column=1).value == "v"


def test_awkward_table_names_all_exported(tmp_path: Path) -> None:
    long_a = "a" * 35
    long_b = "a" * 40  # truncates to the same 31 characters as long_a
    # SQLite table names are case-insensitive, so the case collision comes from truncation
    long_c = "A" * 36
    names = ["svm-vol", 'we"ird', "with space", long_a, long_b, long_c, "bad[]:*?/\\name"]
    _make_db(
        tmp_path / "t.db",
        dict.fromkeys(names, "a TEXT"),
        {n: [(f"v-{i}",)] for i, n in enumerate(names)},
    )
    result, out = _convert(tmp_path)
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    wb = openpyxl.load_workbook(out)
    assert len(wb.sheetnames) == len(names)
    assert len({n.lower() for n in wb.sheetnames}) == len(names)
    for n in wb.sheetnames:
        assert len(n) <= 31
        assert not set("[]:*?/\\") & set(n)
    values = {wb[n].cell(row=2, column=1).value for n in wb.sheetnames}
    assert values == {f"v-{i}" for i in range(len(names))}
    for expected in ("svm-vol", 'we"ird', "with space"):
        assert expected in wb.sheetnames


def test_no_tables_fails(tmp_path: Path) -> None:
    sqlite3.connect(tmp_path / "t.db").close()
    result, _ = _convert(tmp_path)
    assert_cli_exit(result, 1, "No tables found in database")


def test_short_o_rejected(tmp_path: Path) -> None:
    """The short `-o` was dropped; only `--output` remains (#943)."""
    _make_db(tmp_path / "t.db", {"alpha": "a INTEGER"}, {"alpha": [(1,)]})
    result = CliRunner().invoke(
        sqlite_to_excel, [str(tmp_path / "t.db"), "-o", str(tmp_path / "o.xlsx")]
    )
    assert result.exit_code != 0
    assert "No such option" in result.output
    assert not (tmp_path / "o.xlsx").exists()


def test_long_output_writes_file(tmp_path: Path) -> None:
    """`--output` writes the workbook."""
    _make_db(tmp_path / "t.db", {"alpha": "a INTEGER"}, {"alpha": [(1,)]})
    result, out = _convert(tmp_path)
    assert result.exit_code == 0, result.output  # type: ignore[attr-defined]
    assert out.exists()


class TestSqliteToExcelExitCode:
    def test_empty_db_exits_nonzero(self, tmp_path: Path) -> None:
        db = tmp_path / "e.db"
        sqlite3.connect(db).close()
        assert_cli_exit(
            CliRunner().invoke(sqlite_to_excel, [str(db)]), 1, "No tables found in database"
        )

    def test_conversion_error_exits_nonzero(self, tmp_path: Path) -> None:
        db = tmp_path / "bad.db"
        db.write_text("not a database")
        assert_cli_exit(CliRunner().invoke(sqlite_to_excel, [str(db)]), 1, "file is not a database")

    def test_success_exits_zero(self, tmp_path: Path) -> None:
        db = tmp_path / "ok.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE t (a INTEGER)")
        conn.execute("INSERT INTO t VALUES (1)")
        conn.commit()
        conn.close()
        result = CliRunner().invoke(sqlite_to_excel, [str(db)])
        assert result.exit_code == 0, result.output
