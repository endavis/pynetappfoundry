"""The output tree under data/<command>/ is created only when something writes to it."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.main import nf
from pynetappfoundry.core.config import Config
from pynetappfoundry.core.logging import setup_logger
from pynetappfoundry.db.azevents import AzEventsDB
from pynetappfoundry.db.ems import EmsEventsDB
from pynetappfoundry.db.metrics import MetricDB
from pynetappfoundry.utils.excel import ExcelWorkbook

EXAMPLE_CONFIG = Path(__file__).resolve().parents[3] / "docs" / "example-config"


@pytest.fixture
def cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return work


@pytest.fixture
def clean_root_handlers() -> Iterator[None]:
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for h in list(root.handlers):
        if h not in before:
            h.close()
            root.removeHandler(h)


def test_building_a_config_creates_nothing(cwd: Path) -> None:
    Config(config_dir=str(EXAMPLE_CONFIG), script_name="t")
    assert not (cwd / "data").exists()


def test_help_creates_nothing(cwd: Path) -> None:
    result = CliRunner().invoke(nf, ["--help"])
    assert result.exit_code == 0
    assert not (cwd / "data").exists()


def test_config_validate_creates_nothing(cwd: Path) -> None:
    CliRunner().invoke(nf, ["--config-dir", str(EXAMPLE_CONFIG), "config", "validate"])
    assert not (cwd / "data").exists()


def test_setup_logger_creates_the_directory_on_first_record(
    cwd: Path, clean_root_handlers: None
) -> None:
    _, log_file = setup_logger("lazy-log")
    assert not (cwd / "data").exists()
    logging.getLogger().debug("hello")
    assert log_file.exists()
    assert "hello" in log_file.read_text()


def test_metric_db_creates_its_directory(cwd: Path) -> None:
    cfg = Config(config_dir=str(EXAMPLE_CONFIG), script_name="t")
    db = MetricDB(cfg)
    db.conn.close()
    assert (cfg.db_dir / "metrics.db").exists()


def test_azure_events_db_creates_its_directory(cwd: Path) -> None:
    cfg = Config(config_dir=str(EXAMPLE_CONFIG), script_name="t")
    db = AzEventsDB(cfg)
    db.conn.close()
    assert (cfg.db_dir / "azevents.db").exists()


def test_ems_db_creates_its_directory(cwd: Path) -> None:
    cfg = Config(config_dir=str(EXAMPLE_CONFIG), script_name="t")
    db = EmsEventsDB(cfg)
    db.conn.close()
    assert (cfg.db_dir / "emsevents" / "ems_events.db").exists()


def test_excel_workbook_creates_its_directory(cwd: Path) -> None:
    cfg = Config(config_dir=str(EXAMPLE_CONFIG), script_name="t")
    wb = ExcelWorkbook(cfg.output_dir / "r.xlsx")
    wb.add_sheet("s")
    wb.close()
    assert (cfg.output_dir / "r.xlsx").exists()
