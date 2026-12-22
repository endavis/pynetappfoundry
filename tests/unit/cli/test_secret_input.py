"""Secret input and exit codes of ``set-credential`` and ``init-sops``."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import click
import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.commands.config import credentials
from pynetappfoundry.cli.commands.config.credentials import _encrypt_password
from pynetappfoundry.cli.main import nf
from pynetappfoundry.utils.sops import SOPSError

INIT = "pynetappfoundry.cli.commands.config.init_sops"
CREDS = "pynetappfoundry.cli.commands.config.credentials"


def test_declining_plain_text_exits_nonzero() -> None:
    @click.command()
    @click.pass_context
    def cmd(ctx: click.Context) -> None:
        _encrypt_password("pw", False, ctx)

    with patch(f"{CREDS}.is_sops_installed", return_value=False):
        result = CliRunner().invoke(cmd, input="n\n")
    assert result.exit_code != 0
    assert "Nothing was stored" in result.output


def _invoke_stdin(args: list[str], stdin: str) -> tuple[int, str, list[str]]:
    seen: list[str] = []

    def fake_setting(
        _ctx: click.Context, _setting: str, _scope: str | None, value: str | None
    ) -> None:
        seen.append(credentials._prompt_secret("Value") if value is None else value)

    with patch.object(credentials, "_run_setting", fake_setting):
        result = CliRunner().invoke(
            nf,
            ["config", "set-credential", "--setting", "settings.smtp_password", *args],
            input=stdin,
        )
    return result.exit_code, result.output, seen


def test_password_stdin_reads_one_line() -> None:
    code, _out, seen = _invoke_stdin(["--password-stdin"], "s3cret-value\nignored\n")
    assert code == 0
    assert seen == ["s3cret-value"]


def test_password_stdin_empty_fails() -> None:
    code, out, seen = _invoke_stdin(["--password-stdin"], "")
    assert code != 0
    assert "no value" in out
    assert seen == []


def test_password_and_stdin_conflict() -> None:
    code, out, _seen = _invoke_stdin(["--password", "x", "--password-stdin"], "y\n")
    assert code != 0
    assert "cannot be combined" in out


def test_password_option_warns_deprecated() -> None:
    code, out, seen = _invoke_stdin(["--password", "x"], "")
    assert code == 0
    assert seen == ["x"]
    assert "deprecated" in out


def test_prompt_without_stdin_flag_does_not_warn() -> None:
    code, out, _seen = _invoke_stdin([], "v\nv\n")
    assert code == 0
    assert "deprecated" not in out


@pytest.fixture
def tools_installed():  # type: ignore[no-untyped-def]
    with (
        patch(f"{INIT}.is_sops_installed", return_value=True),
        patch(f"{INIT}.is_age_installed", return_value=True),
    ):
        yield


def test_init_sops_unreadable_existing_key_exits_nonzero(
    tmp_path: Path, tools_installed: None
) -> None:
    key = tmp_path / "keys.txt"
    key.write_text("junk\n")
    with patch(f"{INIT}.get_public_key_from_file", side_effect=SOPSError("bad")):
        result = CliRunner().invoke(nf, ["config", "init-sops", "--key-path", str(key)])
    assert result.exit_code != 0
    assert key.read_text() == "junk\n"


def test_init_sops_force_failed_generation_keeps_old_key(
    tmp_path: Path, tools_installed: None
) -> None:
    key = tmp_path / "keys.txt"
    key.write_text("OLD-KEY\n")
    with patch(f"{INIT}.generate_age_keypair", side_effect=SOPSError("boom")):
        result = CliRunner().invoke(nf, ["config", "init-sops", "--key-path", str(key), "--force"])
    assert result.exit_code != 0
    assert key.read_text() == "OLD-KEY\n"
    assert not (tmp_path / "keys.txt.replaced").exists()
