"""A ``--filter`` that matches no configured cluster is a usage error (exit 2).

Covers every command that resolves clusters through ``with_config``: none may
build a client, and ``licenses check`` must not send its all-clear email.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.main import nf

FILTER = '{"env":"Prd"}'

COMMANDS = [
    pytest.param(["cluster", "exec", "-f", FILTER, "volume show"], id="cluster-exec"),
    pytest.param(["licenses", "get", "-f", FILTER], id="licenses-get"),
    pytest.param(["licenses", "check", "-f", FILTER], id="licenses-check"),
    pytest.param(["licenses", "savings", "-f", FILTER], id="licenses-savings"),
    pytest.param(["events", "get", "-f", FILTER], id="events-get"),
    pytest.param(["events", "save-azure", "-f", FILTER], id="events-save-azure"),
    pytest.param(
        ["metrics", "dump", "--source", "dii", "-d", "2026-01-01", "-f", FILTER], id="metrics-dump"
    ),
    pytest.param(["reports", "locks", "-f", FILTER], id="reports-locks"),
    pytest.param(["reports", "space-usage", "-f", FILTER], id="reports-space-usage"),
    pytest.param(["reports", "html", "-f", FILTER], id="reports-html"),
    pytest.param(["reports", "inventory", "-f", FILTER], id="reports-inventory"),
    pytest.param(["cifs", "sessions", "-f", FILTER], id="cifs-sessions"),
    pytest.param(["cluster", "spi", "list", "-n", "node1", "-f", FILTER], id="spi-list"),
    pytest.param(["cluster", "spi", "get", "-n", "node1", "-f", FILTER, "etc/x"], id="spi-get"),
]


@pytest.fixture
def built(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Create a config whose only cluster is not ``Prd``; record client construction."""
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "a.toml").write_text(
        '[settings]\ntype = "data"\n\n[clusters.alpha]\nip = "10.0.0.1"\nenv = "Dev"\n'
    )

    calls: list[str] = []

    def recorder(label: str) -> Any:
        def init(self: Any, *args: Any, **kwargs: Any) -> None:
            calls.append(label)

        return init

    from pynetappfoundry.clients.dii.api import DIIAPIClient
    from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
    from pynetappfoundry.clients.ontap.cli import ONTAPCLI
    from pynetappfoundry.clients.ontap.spi import SpiClient

    for cls in (ONTAPAPIClient, ONTAPCLI, SpiClient, DIIAPIClient):
        monkeypatch.setattr(cls, "__init__", recorder(cls.__name__))
    monkeypatch.setattr(
        sys.modules["pynetappfoundry.cli.commands.licenses.check"],
        "send_email",
        lambda *a, **k: calls.append("send_email"),
    )
    return calls


@pytest.mark.parametrize("args", COMMANDS)
def test_filter_matching_nothing_exits_2(args: list[str], built: list[str]) -> None:
    result = CliRunner().invoke(nf, ["-c", "cfg", *args])
    assert result.exit_code == 2, result.output
    assert "matches no configured cluster" in result.output
    assert "Prd" in result.output
    assert built == []
