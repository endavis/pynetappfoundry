"""Masking in ``nf config show`` is structural: every secret-bearing value, any depth."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.main import nf
from pynetappfoundry.core.cluster_entry import ClusterEntry
from pynetappfoundry.core.masking import mask_sensitive

PER_CLUSTER = "per-cluster-placeholder"
DEFAULT = "default-placeholder"
NESTED = "nested-placeholder"
SOPS_VALUE = "SOPS[placeholder-ciphertext]"

FILES = {
    "root.toml": (
        '[settings]\ntype = "data"\n\n'
        f'[clusters.c1]\nip = "10.0.0.1"\nuser = "u"\nenc = "{PER_CLUSTER}"\n'
        f'notes = "{SOPS_VALUE}"\n'
        f'[clusters.c1.extra]\napi_token = "{NESTED}"\n'
    ),
    "users.toml": f'[clusters]\nuser = "u"\nenc = "{DEFAULT}"\n',
}


def _run(tmp_path: Path, *args: str) -> str:
    config_dir = tmp_path / "cfg"
    for rel, content in FILES.items():
        (config_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (config_dir / rel).write_text(content)
    result = CliRunner().invoke(nf, ["--config-dir", str(config_dir), "config", "show", *args])
    assert result.exit_code == 0, result.output
    return result.output


@pytest.mark.parametrize("args", [(), ("-s", "clusters")])
def test_show_masks_every_secret_in_cluster_entries(tmp_path: Path, args: tuple[str, ...]) -> None:
    out = _run(tmp_path, *args)

    for secret in (PER_CLUSTER, DEFAULT, NESTED, SOPS_VALUE):
        assert secret not in out
    assert "********" in out


def test_show_unmask_still_reveals(tmp_path: Path) -> None:
    out = _run(tmp_path, "--unmask")

    assert PER_CLUSTER in out


class _Other(Mapping[str, Any]):
    """A Mapping that is neither a dict nor a ClusterEntry."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._d = data

    def __getitem__(self, key: str) -> Any:
        return self._d[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._d)

    def __len__(self) -> int:
        return len(self._d)


def test_mask_walks_any_mapping_list_and_tuple() -> None:
    data: dict[str, Any] = {
        "a": _Other({"password": "p1", "deep": [{"enc": "p2"}, ("x", SOPS_VALUE)]}),
        "plain": "keep",
        "token": {"inner": "p3", "n": 5},
        "empty": {"secret": ""},
    }

    masked = mask_sensitive(data)

    assert masked["a"]["password"] == "********"
    assert masked["a"]["deep"][0]["enc"] == "********"
    assert masked["a"]["deep"][1] == ("x", "********")
    assert masked["plain"] == "keep"
    assert masked["token"] == {"inner": "********", "n": "********"}
    assert masked["empty"] == {"secret": ""}
    assert data["a"]["password"] == "p1"  # input not mutated


def test_cluster_entry_repr_masks_nested_secret(tmp_path: Path) -> None:
    entry = ClusterEntry(
        "c1", {"enc": "p", "extra": {"api_token": "t"}, "ip": "1.1.1.1"}, tmp_path / "c.db"
    )

    text = repr(entry)

    assert "'p'" not in text
    assert "'t'" not in text
    assert "1.1.1.1" in text
