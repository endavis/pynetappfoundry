"""A user name and a password are taken from one source, never mixed."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from pynetappfoundry.core.config import Config, ConfigurationError

FILES = {
    "data/inventory.toml": """\
[settings]
type = "data"

[clusters.full]
ip = "10.0.0.1"
user = "fulluser"
enc = "FULLPW"

[clusters.c1]
ip = "10.0.0.2"
enc = "C1PW"

[clusters.c2]
ip = "10.0.0.3"
user = "c2user"

[clusters.plain]
ip = "10.0.0.4"
""",
    "users.toml": '[clusters]\nuser = "rootadmin"\nenc = "ROOTPW"\n',
    "S1/scope.toml": 'description = "scope one"\n',
    "S1/inv.toml": '[settings]\ntype = "data"\n\n[clusters.s1c]\nip = "10.1.0.1"\n',
    "S1/users.toml": '[clusters]\nuser = "scopeadmin"\n',
    "S2/scope.toml": 'description = "scope two"\n',
    "S2/inv.toml": '[settings]\ntype = "data"\n\n[clusters.s2c]\nip = "10.2.0.1"\n',
    "S2/users.toml": '[clusters]\nuser = "s2admin"\nenc = "S2PW"\n',
}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in ("FULL", "C1", "C2", "PLAIN", "S1C", "S2C"):
        monkeypatch.delenv(f"NF_{name}_USER", raising=False)
        monkeypatch.delenv(f"NF_{name}_PASSWORD", raising=False)
    yield


@pytest.fixture
def config(tmp_path: Path) -> Config:
    for rel, text in FILES.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return Config(config_dir=tmp_path)


def test_entry_with_both_keys_wins(config: Config) -> None:
    assert config.get_user("clusters", "full") == ("fulluser", "FULLPW")


def test_entry_enc_only_is_not_paired_with_root_default(config: Config) -> None:
    with pytest.raises(ConfigurationError, match="sets no 'user'"):
        config.get_user("clusters", "c1")


def test_entry_user_only_is_not_paired_with_root_password(config: Config) -> None:
    with pytest.raises(ConfigurationError, match="sets no 'enc'"):
        config.get_user("clusters", "c2")


def test_scope_user_only_is_not_paired_with_root_password(config: Config) -> None:
    with pytest.raises(ConfigurationError, match=r"S1/users\.toml"):
        config.get_user("clusters", "s1c")


def test_complete_scope_default_is_used(config: Config) -> None:
    assert config.get_user("clusters", "s2c") == ("s2admin", "S2PW")


def test_root_default_pair_still_applies(config: Config) -> None:
    assert config.get_user("clusters", "plain") == ("rootadmin", "ROOTPW")


def test_error_never_includes_a_secret(config: Config) -> None:
    with pytest.raises(ConfigurationError) as exc:
        config.get_user("clusters", "c1")
    assert "C1PW" not in str(exc.value)
    assert "ROOTPW" not in str(exc.value)


def test_env_pair_overrides_every_level(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NF_FULL_USER", "envuser")
    monkeypatch.setenv("NF_FULL_PASSWORD", "ENVPW")
    assert config.get_user("clusters", "full") == ("envuser", "ENVPW")


def test_env_password_alone_is_not_paired_with_config_user(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NF_FULL_PASSWORD", "ENVPW")
    with pytest.raises(ConfigurationError, match="NF_FULL_PASSWORD is set without NF_FULL_USER"):
        config.get_user("clusters", "full")


def test_env_user_alone_is_not_paired_with_config_password(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NF_PLAIN_USER", "envuser")
    with pytest.raises(ConfigurationError, match="NF_PLAIN_USER is set without NF_PLAIN_PASSWORD"):
        config.get_user("clusters", "plain")
