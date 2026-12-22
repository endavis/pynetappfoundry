"""An ``NF_<OBJECT>_*`` variable is used only when it stands for one configured object."""

from __future__ import annotations

from pathlib import Path

import pytest

from pynetappfoundry.core.config import Config, ConfigurationError

DATA = """\
[settings]
type = "data"

[clusters.prod-a]
ip = "10.0.0.1"

[clusters.prod_a]
ip = "10.0.0.2"

[clusters.Mixed]
ip = "10.0.0.3"

[clusters.mixed]
ip = "10.0.0.4"

[clusters.shared]
ip = "10.0.0.5"

[clusters.console]
ip = "10.0.0.6"

[clusters.alone]
ip = "10.0.0.7"

[cloudinsights.shared]
url = "tenant.example.com"

[cloudinsights.tenant]
url = "other.example.com"
"""

SECRET = "value-that-must-not-be-shown"


@pytest.fixture
def config(tmp_path: Path) -> Config:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "inventory.toml").write_text(DATA)
    (tmp_path / "users.toml").write_text(
        '[clusters]\nuser = "root"\nenc = "ROOTPW"\n\n[cloudinsights]\nenc = "TENANTPW"\n'
    )
    return Config(config_dir=tmp_path)


@pytest.mark.parametrize(
    ("name", "variable", "listed"),
    [
        ("prod-a", "NF_PROD_A", ("[clusters.prod-a]", "[clusters.prod_a]")),
        ("prod_a", "NF_PROD_A", ("[clusters.prod-a]", "[clusters.prod_a]")),
        ("mixed", "NF_MIXED", ("[clusters.Mixed]", "[clusters.mixed]")),
        ("shared", "NF_SHARED", ("[cloudinsights.shared]", "[clusters.shared]")),
        ("console", "NF_CONSOLE", ("[clusters.console]", "[console.console]")),
    ],
)
def test_ambiguous_pair_is_refused(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    variable: str,
    listed: tuple[str, ...],
) -> None:
    monkeypatch.setenv(f"{variable}_USER", "envuser")
    monkeypatch.setenv(f"{variable}_PASSWORD", SECRET)

    with pytest.raises(ConfigurationError) as exc:
        config.get_user("clusters", name)

    message = str(exc.value)
    assert f"{variable}_USER is set" in message
    assert all(entry in message for entry in listed)
    assert SECRET not in message


def test_ambiguous_token_is_refused(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NF_SHARED_PASSWORD", SECRET)

    with pytest.raises(ConfigurationError, match="NF_SHARED_PASSWORD is set") as exc:
        config.get_secret("cloudinsights", "shared")

    assert SECRET not in str(exc.value)


def test_console_account_does_not_take_a_clusters_variable(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NF_CONSOLE_USER", "envuser")
    monkeypatch.setenv("NF_CONSOLE_PASSWORD", SECRET)

    with pytest.raises(ConfigurationError, match="NF_CONSOLE_USER is set"):
        config.get_user("console", "console")


@pytest.mark.parametrize("name", ["prod-a", "prod_a", "mixed", "shared", "console"])
def test_similar_names_work_while_the_variable_is_unset(
    config: Config, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    for prefix in ("NF_PROD_A", "NF_MIXED", "NF_SHARED", "NF_CONSOLE"):
        monkeypatch.delenv(f"{prefix}_USER", raising=False)
        monkeypatch.delenv(f"{prefix}_PASSWORD", raising=False)

    assert config.get_user("clusters", name) == ("root", "ROOTPW")


def test_unique_names_still_use_the_variable(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NF_ALONE_USER", "envuser")
    monkeypatch.setenv("NF_ALONE_PASSWORD", "envpw")
    monkeypatch.setenv("NF_TENANT_PASSWORD", "envtoken")

    assert config.get_user("clusters", "alone") == ("envuser", "envpw")
    assert config.get_secret("cloudinsights", "tenant") == "envtoken"
