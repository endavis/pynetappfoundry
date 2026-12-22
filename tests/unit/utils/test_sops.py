"""Tests for SOPS encryption utilities."""

from __future__ import annotations

import logging
import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from pynetappfoundry.utils.sops import (
    SOPS_PREFIX,
    SOPS_SUFFIX,
    AgeNotInstalledError,
    SOPSError,
    SOPSNotInstalledError,
    create_sops_config,
    generate_age_keypair,
    get_age_key_path,
    get_public_key_from_file,
    is_age_installed,
    is_encrypted,
    is_sops_installed,
)


class TestIsSOPSInstalled:
    """Tests for is_sops_installed."""

    def test_returns_true_when_installed(self) -> None:
        """Test returns True when sops is in PATH."""
        with patch("shutil.which", return_value="/usr/bin/sops"):
            assert is_sops_installed() is True

    def test_returns_false_when_not_installed(self) -> None:
        """Test returns False when sops is not in PATH."""
        with patch("shutil.which", return_value=None):
            assert is_sops_installed() is False


class TestIsAgeInstalled:
    """Tests for is_age_installed."""

    def test_returns_true_when_both_installed(self) -> None:
        """Test returns True when both age and age-keygen are in PATH."""
        with patch("shutil.which", side_effect=lambda x: f"/usr/bin/{x}"):
            assert is_age_installed() is True

    def test_returns_false_when_age_missing(self) -> None:
        """Test returns False when age is not in PATH."""
        with patch("shutil.which", side_effect=lambda x: None if x == "age" else f"/usr/bin/{x}"):
            assert is_age_installed() is False

    def test_returns_false_when_keygen_missing(self) -> None:
        """Test returns False when age-keygen is not in PATH."""
        with patch(
            "shutil.which",
            side_effect=lambda x: None if x == "age-keygen" else f"/usr/bin/{x}",
        ):
            assert is_age_installed() is False


class TestGetAgeKeyPath:
    """Tests for get_age_key_path."""

    def test_uses_env_var_when_set(self) -> None:
        """Test uses SOPS_AGE_KEY_FILE env var when set."""
        with patch.dict("os.environ", {"SOPS_AGE_KEY_FILE": "/custom/path/key.txt"}):
            result = get_age_key_path()
            assert result == Path("/custom/path/key.txt")

    def test_uses_default_when_no_env_var(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test uses default path when env var not set."""
        monkeypatch.delenv("SOPS_AGE_KEY_FILE", raising=False)
        result = get_age_key_path()
        assert result.name == "keys.txt"
        assert "age" in str(result)


class TestIsEncrypted:
    """Tests for is_encrypted."""

    def test_encrypted_value(self) -> None:
        """Test detects encrypted value."""
        encrypted = f"{SOPS_PREFIX}base64encodeddata{SOPS_SUFFIX}"
        assert is_encrypted(encrypted) is True

    def test_plain_value(self) -> None:
        """Test detects plain value."""
        assert is_encrypted("plaintext") is False

    def test_partial_prefix(self) -> None:
        """Test partial prefix not detected."""
        assert is_encrypted("SOPS[abc") is False

    def test_empty_string(self) -> None:
        """Test empty string not detected."""
        assert is_encrypted("") is False


class TestGetPublicKeyFromFile:
    """Tests for get_public_key_from_file."""

    def test_extracts_public_key(self, tmp_path: Path) -> None:
        """Test extracts public key from file."""
        key_file = tmp_path / "keys.txt"
        key_file.write_text(
            "# created: 2024-01-01T00:00:00Z\n"
            "# public key: age1abc123def456\n"
            "AGE-SECRET-KEY-1ABCDEF\n"
        )
        result = get_public_key_from_file(key_file)
        assert result == "age1abc123def456"

    def test_raises_when_file_missing(self, tmp_path: Path) -> None:
        """Test raises when file doesn't exist."""
        key_file = tmp_path / "missing.txt"
        with pytest.raises(SOPSError, match="not found"):
            get_public_key_from_file(key_file)

    def test_raises_when_no_public_key(self, tmp_path: Path) -> None:
        """Test raises when no public key in file."""
        key_file = tmp_path / "keys.txt"
        key_file.write_text("AGE-SECRET-KEY-1ABCDEF\n")
        with pytest.raises(SOPSError, match="Could not find public key"):
            get_public_key_from_file(key_file)


class TestEncryptValue:
    """Tests for encrypt_value."""

    def test_raises_when_sops_not_installed(self) -> None:
        """Test raises SOPSNotInstalledError when sops not available."""
        with patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=False):
            from pynetappfoundry.utils.sops import encrypt_value

            with pytest.raises(SOPSNotInstalledError):
                encrypt_value("secret", "age1abc")


class TestDecryptValue:
    """Tests for decrypt_value."""

    def test_raises_when_sops_not_installed(self) -> None:
        """Test raises SOPSNotInstalledError when sops not available."""
        with patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=False):
            from pynetappfoundry.utils.sops import decrypt_value

            with pytest.raises(SOPSNotInstalledError):
                decrypt_value("SOPS[base64data]")

    @staticmethod
    def _run_decrypt(env_overrides: dict[str, str] | None = None) -> dict[str, str]:
        """Run decrypt_value with subprocess mocked and return the env passed."""
        import base64
        import json

        from pynetappfoundry.utils.sops import decrypt_value

        completed = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=json.dumps({"value": "plain"}), stderr=""
        )
        encrypted = "SOPS[" + base64.b64encode(b"{}").decode() + "]"
        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", return_value=completed) as run,
        ):
            assert decrypt_value(encrypted) == "plain"
        env: dict[str, str] = run.call_args.kwargs["env"]
        return env

    def test_unset_var_uses_existing_default_key(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Unset SOPS_AGE_KEY_FILE plus an existing default key points sops at it."""
        key_path = tmp_path / ".sops" / "age" / "keys.txt"
        key_path.parent.mkdir(parents=True)
        key_path.write_text("AGE-SECRET-KEY-1\n", encoding="utf-8")
        monkeypatch.delenv("SOPS_AGE_KEY_FILE", raising=False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        monkeypatch.setenv("PNAF_SENTINEL", "kept")

        env = self._run_decrypt()

        assert env["SOPS_AGE_KEY_FILE"] == str(key_path)
        assert env["PNAF_SENTINEL"] == "kept"

    def test_unset_var_and_missing_default_key_adds_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without a default key file the env does not gain SOPS_AGE_KEY_FILE."""
        monkeypatch.delenv("SOPS_AGE_KEY_FILE", raising=False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        env = self._run_decrypt()

        assert "SOPS_AGE_KEY_FILE" not in env

    def test_set_var_is_left_unchanged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An already-set SOPS_AGE_KEY_FILE is passed through untouched."""
        default_key = tmp_path / ".sops" / "age" / "keys.txt"
        default_key.parent.mkdir(parents=True)
        default_key.write_text("AGE-SECRET-KEY-1\n", encoding="utf-8")
        custom = tmp_path / "custom" / "key.txt"
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        monkeypatch.setenv("SOPS_AGE_KEY_FILE", str(custom))

        env = self._run_decrypt()

        assert env["SOPS_AGE_KEY_FILE"] == str(custom)


def _sops_blob(payload: bytes = b"{}") -> str:
    import base64

    return "SOPS[" + base64.b64encode(payload).decode() + "]"


class TestDecryptValueChecks:
    """decrypt_value validates the decrypted document and hides sops output."""

    @staticmethod
    def _decrypt(stdout: str) -> str:
        from pynetappfoundry.utils.sops import decrypt_value

        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")
        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", return_value=completed),
        ):
            return decrypt_value(_sops_blob())

    @pytest.mark.parametrize(
        "stdout",
        [
            "{}",
            '{"value": null}',
            '{"value": 123}',
            '{"value": ""}',
            '{"value": ["a"]}',
            '{"password": "hunter2"}',
            "[]",
            '["value"]',
            '"value"',
            "null",
        ],
    )
    def test_rejects_document_without_nonempty_string_value(self, stdout: str) -> None:
        with pytest.raises(SOPSError) as exc:
            self._decrypt(stdout)
        assert "hunter2" not in str(exc.value)

    def test_accepts_nonempty_string_value(self) -> None:
        assert self._decrypt('{"value": "s3cret"}') == "s3cret"

    def test_invalid_json_output_raises_sops_error(self) -> None:
        with pytest.raises(SOPSError):
            self._decrypt("not json")

    def test_invalid_base64_raises_sops_error(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            pytest.raises(SOPSError),
        ):
            decrypt_value("SOPS[!!!not-base64!!!]")

    def test_unknown_format_raises_sops_error(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            pytest.raises(SOPSError),
        ):
            decrypt_value("plain")

    def test_command_line_and_cleanup(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        seen: dict[str, object] = {}

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            seen["cmd"] = cmd
            seen["kwargs"] = kwargs
            seen["exists"] = Path(cmd[-1]).exists()
            return subprocess.CompletedProcess(cmd, 0, stdout='{"value": "x"}', stderr="")

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", side_effect=fake_run),
        ):
            assert decrypt_value(_sops_blob()) == "x"
        cmd = seen["cmd"]
        assert isinstance(cmd, list)
        assert cmd[:6] == ["sops", "--decrypt", "--input-type", "json", "--output-type", "json"]
        assert "shell" not in seen["kwargs"]  # type: ignore[operator]
        assert seen["kwargs"]["check"] is True  # type: ignore[index]
        assert seen["exists"] is True
        assert not Path(cmd[-1]).exists()

    def test_failure_hides_sops_output_and_cleans_up(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        paths: list[str] = []

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            paths.append(cmd[-1])
            raise subprocess.CalledProcessError(
                7, cmd, output="PLAINTEXT-LEAK", stderr="AGE-SECRET-KEY-LEAK"
            )

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", side_effect=fake_run),
            pytest.raises(SOPSError) as exc,
        ):
            decrypt_value(_sops_blob())
        assert "LEAK" not in str(exc.value)
        assert "7" in str(exc.value)
        assert not Path(paths[0]).exists()

    def test_encrypt_failure_hides_sops_output(self) -> None:
        from pynetappfoundry.utils.sops import encrypt_value

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            raise subprocess.CalledProcessError(3, cmd, output="LEAK", stderr="LEAK-KEY")

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", side_effect=fake_run),
            pytest.raises(SOPSError) as exc,
        ):
            encrypt_value("secret", "age1abc")
        assert "LEAK" not in str(exc.value)
        assert "3" in str(exc.value)

    def test_keygen_failure_hides_output(self, tmp_path: Path) -> None:
        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            raise subprocess.CalledProcessError(2, cmd, output="LEAK", stderr="LEAK-KEY")

        with (
            patch("pynetappfoundry.utils.sops.is_age_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", side_effect=fake_run),
            pytest.raises(SOPSError) as exc,
        ):
            generate_age_keypair(tmp_path / "k.txt")
        assert "LEAK" not in str(exc.value)
        assert "2" in str(exc.value)


class TestGenerateAgeKeypair:
    """Tests for generate_age_keypair with subprocess and shutil mocked.

    These run on every OS without age installed; the real round-trip is
    covered by TestSOPSIntegration.
    """

    PUBKEY = "age1abcdefghijklmnopqrstuvwxyz0123456789"

    @staticmethod
    def _completed(stderr: str) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["age-keygen"], returncode=0, stdout="", stderr=stderr
        )

    def test_raises_when_age_not_installed(self, tmp_path: Path) -> None:
        """Raises AgeNotInstalledError and never runs age-keygen."""
        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value=None),
            patch("pynetappfoundry.utils.sops.subprocess.run") as run,
            pytest.raises(AgeNotInstalledError) as exc,
        ):
            generate_age_keypair(tmp_path / "key.txt")
        assert str(exc.value) == (
            "age is not installed. Install it with: brew install age (macOS) "
            "or see https://github.com/FiloSottile/age#installation"
        )
        run.assert_not_called()

    def test_checks_both_age_binaries(self, tmp_path: Path) -> None:
        """Looks up both age and age-keygen before generating."""
        key_path = tmp_path / "key.txt"
        with (
            patch(
                "pynetappfoundry.utils.sops.shutil.which", side_effect=lambda x: f"/usr/bin/{x}"
            ) as which,
            patch(
                "pynetappfoundry.utils.sops.subprocess.run",
                return_value=self._completed(f"Public key: {self.PUBKEY}\n"),
            ),
        ):
            key_path.write_text("x", encoding="utf-8")
            generate_age_keypair(key_path)
        looked_up = [c.args[0] for c in which.call_args_list]
        assert "age" in looked_up
        assert "age-keygen" in looked_up

    def test_runs_age_keygen_with_expected_argv(self, tmp_path: Path) -> None:
        """Builds the exact argv and subprocess options."""
        key_path = tmp_path / "key.txt"
        key_path.write_text("x", encoding="utf-8")
        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch(
                "pynetappfoundry.utils.sops.subprocess.run",
                return_value=self._completed(f"Public key: {self.PUBKEY}\n"),
            ) as run,
        ):
            generate_age_keypair(key_path)
        run.assert_called_once()
        assert run.call_args.args[0] == ["age-keygen", "-o", str(key_path)]
        assert run.call_args.kwargs == {
            "capture_output": True,
            "text": True,
            "check": True,
        }

    def test_returns_public_key_from_stderr_and_path(self, tmp_path: Path) -> None:
        """Parses the public key from stderr and returns the key path string."""
        key_path = tmp_path / "key.txt"
        key_path.write_text("x", encoding="utf-8")
        stderr = f"some preamble\nPublic key: {self.PUBKEY}\ntrailing\n"
        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch(
                "pynetappfoundry.utils.sops.subprocess.run",
                return_value=self._completed(stderr),
            ),
        ):
            public_key, returned_path = generate_age_keypair(key_path)
        assert public_key == self.PUBKEY
        assert Path(returned_path) == key_path

    def test_stderr_key_wins_over_file_content(self, tmp_path: Path) -> None:
        """The stderr key is used without consulting the key file."""
        key_path = tmp_path / "key.txt"
        key_path.write_text("# public key: age1fromfile\n", encoding="utf-8")
        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch(
                "pynetappfoundry.utils.sops.subprocess.run",
                return_value=self._completed(f"Public key: {self.PUBKEY}\n"),
            ),
            patch("pynetappfoundry.utils.sops.get_public_key_from_file") as from_file,
        ):
            public_key, _ = generate_age_keypair(key_path)
        assert public_key == self.PUBKEY
        from_file.assert_not_called()

    def test_falls_back_to_key_file_when_stderr_has_no_key(self, tmp_path: Path) -> None:
        """Reads the public key from the key file when stderr lacks it."""
        key_path = tmp_path / "key.txt"
        key_path.write_text(
            f"# created: now\n# public key: {self.PUBKEY}\nAGE-SECRET-KEY-1XYZ\n",
            encoding="utf-8",
        )
        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch(
                "pynetappfoundry.utils.sops.subprocess.run",
                return_value=self._completed("nothing useful\n"),
            ),
        ):
            public_key, _ = generate_age_keypair(key_path)
        assert public_key == self.PUBKEY

    def test_fallback_raises_when_key_file_missing(self, tmp_path: Path) -> None:
        """Raises SOPSError when neither stderr nor the key file has the key."""
        key_path = tmp_path / "key.txt"
        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch(
                "pynetappfoundry.utils.sops.subprocess.run",
                return_value=self._completed(""),
            ),
            pytest.raises(SOPSError, match="not found"),
        ):
            generate_age_keypair(key_path)

    def test_wraps_called_process_error(self, tmp_path: Path) -> None:
        """A failing age-keygen becomes SOPSError with the exit code, not its stderr."""
        err = subprocess.CalledProcessError(1, ["age-keygen"], stderr="boom: no such dir")
        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch("pynetappfoundry.utils.sops.subprocess.run", side_effect=err),
            pytest.raises(SOPSError, match=r"age-keygen failed \(exit code 1\)") as exc,
        ):
            generate_age_keypair(tmp_path / "key.txt")
        assert "boom" not in str(exc.value)
        assert exc.value.__cause__ is err

    def test_creates_missing_parent_directories(self, tmp_path: Path) -> None:
        """Creates the key file's parent directories before running age-keygen."""
        key_path = tmp_path / "a" / "b" / "key.txt"
        parent_existed: list[bool] = []

        def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            parent_existed.append(key_path.parent.is_dir())
            key_path.write_text("x", encoding="utf-8")
            return self._completed(f"Public key: {self.PUBKEY}\n")

        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch("pynetappfoundry.utils.sops.subprocess.run", side_effect=fake_run),
        ):
            generate_age_keypair(key_path)
        assert parent_existed == [True]

    def test_existing_parent_directory_is_fine(self, tmp_path: Path) -> None:
        """An existing parent directory does not raise."""
        key_path = tmp_path / "key.txt"
        key_path.write_text("x", encoding="utf-8")
        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch(
                "pynetappfoundry.utils.sops.subprocess.run",
                return_value=self._completed(f"Public key: {self.PUBKEY}\n"),
            ),
        ):
            generate_age_keypair(key_path)

    def test_default_key_path_from_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With no key_path, uses get_age_key_path (SOPS_AGE_KEY_FILE)."""
        key_path = tmp_path / "sub" / "env-key.txt"
        monkeypatch.setenv("SOPS_AGE_KEY_FILE", str(key_path))

        def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            key_path.write_text("x", encoding="utf-8")
            return self._completed(f"Public key: {self.PUBKEY}\n")

        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch("pynetappfoundry.utils.sops.subprocess.run", side_effect=fake_run) as run,
        ):
            _, returned_path = generate_age_keypair()
        assert Path(returned_path) == key_path
        assert run.call_args.args[0] == ["age-keygen", "-o", str(key_path)]

    @pytest.mark.skipif(
        sys.platform == "win32", reason="POSIX file mode bits are not enforced on Windows"
    )
    def test_sets_restrictive_permissions(self, tmp_path: Path) -> None:
        """The key file ends up with mode 0o600."""
        key_path = tmp_path / "key.txt"
        key_path.write_text("x", encoding="utf-8")
        key_path.chmod(0o644)
        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch(
                "pynetappfoundry.utils.sops.subprocess.run",
                return_value=self._completed(f"Public key: {self.PUBKEY}\n"),
            ),
        ):
            generate_age_keypair(key_path)
        assert stat.S_IMODE(key_path.stat().st_mode) == 0o600

    def test_logs_generated_path(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """Logs an info message naming the key path."""
        key_path = tmp_path / "key.txt"
        key_path.write_text("x", encoding="utf-8")
        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch(
                "pynetappfoundry.utils.sops.subprocess.run",
                return_value=self._completed(f"Public key: {self.PUBKEY}\n"),
            ),
            caplog.at_level(logging.INFO, logger="pynetappfoundry.utils.sops"),
        ):
            generate_age_keypair(key_path)
        assert f"Generated age keypair at {key_path}" in caplog.messages


class TestCreateSopsConfig:
    """Tests for create_sops_config."""

    def test_writes_rule_with_defaults(self, tmp_path: Path) -> None:
        """Default path_regex targets .toml files."""
        config_path = tmp_path / ".sops.yaml"
        create_sops_config(config_path, ["age1aaa"])
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        assert data == {"creation_rules": [{"path_regex": r".*\.toml$", "age": "age1aaa"}]}

    def test_joins_multiple_keys_with_comma(self, tmp_path: Path) -> None:
        """Multiple public keys are joined with a bare comma."""
        config_path = tmp_path / ".sops.yaml"
        create_sops_config(config_path, ["age1aaa", "age1bbb", "age1ccc"])
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        assert data["creation_rules"][0]["age"] == "age1aaa,age1bbb,age1ccc"

    def test_custom_path_regex(self, tmp_path: Path) -> None:
        """A custom path_regex is written verbatim."""
        config_path = tmp_path / ".sops.yaml"
        create_sops_config(config_path, ["age1aaa"], path_regex=r"secrets/.*\.yaml$")
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        assert data["creation_rules"][0]["path_regex"] == r"secrets/.*\.yaml$"

    def test_creates_parent_directories(self, tmp_path: Path) -> None:
        """Missing parent directories are created."""
        config_path = tmp_path / "x" / "y" / ".sops.yaml"
        create_sops_config(config_path, ["age1aaa"])
        assert config_path.is_file()

    def test_existing_parent_directory_is_fine(self, tmp_path: Path) -> None:
        """An existing parent directory does not raise."""
        config_path = tmp_path / ".sops.yaml"
        create_sops_config(config_path, ["age1aaa"])
        create_sops_config(config_path, ["age1bbb"])
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        assert data["creation_rules"][0]["age"] == "age1bbb"

    def test_opens_config_file_as_utf8(self, tmp_path: Path) -> None:
        """The config file is opened for writing with an explicit utf-8 encoding."""
        config_path = tmp_path / ".sops.yaml"
        with patch("pynetappfoundry.utils.sops.open", create=True, wraps=open) as spy:
            create_sops_config(config_path, ["age1aaa"])
        spy.assert_called_once_with(config_path, "w", encoding="utf-8")

    def test_uses_block_style_yaml(self, tmp_path: Path) -> None:
        """Output is block style, not flow style."""
        config_path = tmp_path / ".sops.yaml"
        create_sops_config(config_path, ["age1aaa"])
        text = config_path.read_text(encoding="utf-8")
        assert "{" not in text
        assert "[" not in text
        assert "creation_rules:" in text

    def test_logs_created_path(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """Logs an info message naming the config path."""
        config_path = tmp_path / ".sops.yaml"
        with caplog.at_level(logging.INFO, logger="pynetappfoundry.utils.sops"):
            create_sops_config(config_path, ["age1aaa"])
        assert f"Created SOPS config at {config_path}" in caplog.messages


class TestSOPSIntegration:
    """Integration tests for SOPS encryption/decryption.

    These tests require age and sops to be installed.
    """

    @pytest.fixture(scope="class")
    def age_keypair(self, tmp_path_factory: pytest.TempPathFactory) -> tuple[str, Path]:
        """Generate a temporary age keypair once per test class."""
        from pynetappfoundry.utils.sops import generate_age_keypair, is_age_installed

        if not is_age_installed():
            pytest.skip("age is not installed")

        key_path = tmp_path_factory.mktemp("sops") / "age-key.txt"
        public_key, _ = generate_age_keypair(key_path)
        return public_key, key_path

    @pytest.fixture
    def age_env(
        self, age_keypair: tuple[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> tuple[str, Path]:
        """Point sops at the generated key; monkeypatch restores any real value afterwards."""
        from pynetappfoundry.utils.sops import is_sops_installed

        if not is_sops_installed():
            pytest.skip("sops is not installed")
        public_key, key_path = age_keypair
        monkeypatch.setenv("SOPS_AGE_KEY_FILE", str(key_path))
        return public_key, key_path

    def test_encrypt_decrypt_roundtrip(self, age_env: tuple[str, Path]) -> None:
        """Test that encrypt and decrypt work together."""
        from pynetappfoundry.utils.sops import decrypt_value, encrypt_value

        public_key, _ = age_env
        secret = "my-secret-password-123"
        encrypted = encrypt_value(secret, public_key)

        assert encrypted.startswith("SOPS[")
        assert encrypted.endswith("]")
        assert decrypt_value(encrypted) == secret

    def test_encrypt_decrypt_special_characters(self, age_env: tuple[str, Path]) -> None:
        """Test encryption/decryption with special characters."""
        from pynetappfoundry.utils.sops import decrypt_value, encrypt_value

        public_key, _ = age_env
        secret = "p@ssw0rd!#$%^&*()_+-=[]{}|;':\",./<>?"
        assert decrypt_value(encrypt_value(secret, public_key)) == secret

    def test_encrypt_decrypt_unicode(self, age_env: tuple[str, Path]) -> None:
        """Test encryption/decryption with unicode characters."""
        from pynetappfoundry.utils.sops import decrypt_value, encrypt_value

        public_key, _ = age_env
        secret = "密码🔐пароль"
        assert decrypt_value(encrypt_value(secret, public_key)) == secret

    def test_is_encrypted_with_real_encrypted_value(self, age_keypair: tuple[str, Path]) -> None:
        """Test is_encrypted with a real encrypted value."""
        from pynetappfoundry.utils.sops import (
            encrypt_value,
            is_encrypted,
            is_sops_installed,
        )

        if not is_sops_installed():
            pytest.skip("sops is not installed")

        public_key, _ = age_keypair
        encrypted = encrypt_value("test", public_key)
        assert is_encrypted(encrypted) is True


class TestSopsBehaviourContracts:
    """Behaviour of the sops wrappers that callers and users rely on."""

    def test_is_sops_installed_looks_for_sops(self) -> None:
        def which(name: str) -> str | None:
            return "/usr/bin/sops" if name == "sops" else None

        with patch("pynetappfoundry.utils.sops.shutil.which", side_effect=which):
            assert is_sops_installed() is True

    @pytest.mark.parametrize("func", ["encrypt_value", "decrypt_value"])
    def test_not_installed_message_guides_the_user(self, func: str) -> None:
        from pynetappfoundry.utils import sops

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=False),
            pytest.raises(SOPSNotInstalledError) as exc,
        ):
            getattr(sops, func)(*(["x", "age1abc"] if func == "encrypt_value" else ["x"]))
        text = str(exc.value)
        assert text.startswith("sops is not installed. Install it with: brew install sops (macOS)")
        assert text.endswith("or see https://github.com/getsops/sops#installation")

    def test_unknown_format_message_shows_a_short_prefix(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            pytest.raises(SOPSError) as exc,
        ):
            decrypt_value("abcdefghijklmnopqrstuvwxyz")
        assert str(exc.value).endswith("got: abcdefghijklmnopqrst...")

    def test_prefix_without_suffix_is_an_unknown_format(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            pytest.raises(SOPSError, match="Unknown encrypted value format"),
        ):
            decrypt_value("SOPS[abcd")

    def test_suffix_without_prefix_is_an_unknown_format(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            pytest.raises(SOPSError, match="Unknown encrypted value format"),
        ):
            decrypt_value("abcd]")

    def test_bad_base64_message(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            pytest.raises(SOPSError, match="Failed to decode SOPS value"),
        ):
            decrypt_value("SOPS[abcde]")

    def test_decrypt_bad_json_message(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        completed = subprocess.CompletedProcess([], 0, stdout="nope", stderr="")
        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", return_value=completed),
            pytest.raises(SOPSError) as exc,
        ):
            decrypt_value(_sops_blob())
        assert str(exc.value) == "Failed to parse SOPS output"

    def test_decrypt_wrong_shape_message(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        completed = subprocess.CompletedProcess([], 0, stdout="{}", stderr="")
        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", return_value=completed),
            pytest.raises(SOPSError) as exc,
        ):
            decrypt_value(_sops_blob())
        assert str(exc.value) == "Decrypted SOPS document does not hold a non-empty string 'value'"

    def test_encrypt_bad_json_message(self) -> None:
        from pynetappfoundry.utils.sops import encrypt_value

        completed = subprocess.CompletedProcess([], 0, stdout="nope", stderr="")
        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", return_value=completed),
            pytest.raises(SOPSError, match="Failed to parse SOPS output"),
        ):
            encrypt_value("secret", "age1abc")

    def test_encrypt_command_and_cleanup(self) -> None:
        import base64
        import json

        from pynetappfoundry.utils.sops import encrypt_value

        seen: dict[str, object] = {}

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            seen["cmd"] = cmd
            seen["kwargs"] = kwargs
            seen["input"] = Path(cmd[-1]).read_text(encoding="utf-8")
            Path(cmd[-1]).unlink()  # the file may already be gone when cleanup runs
            return subprocess.CompletedProcess(cmd, 0, stdout='{"sops": {}}', stderr="")

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", side_effect=fake_run),
        ):
            out = encrypt_value("sécret", "age1abc")
        cmd = seen["cmd"]
        assert isinstance(cmd, list)
        assert cmd[:-1] == [
            "sops",
            "--encrypt",
            "--input-type",
            "json",
            "--output-type",
            "json",
            "--age",
            "age1abc",
        ]
        assert json.loads(str(seen["input"])) == {"value": "sécret"}
        kwargs = seen["kwargs"]
        assert isinstance(kwargs, dict)
        assert kwargs["capture_output"] is True
        assert kwargs["text"] is True
        assert kwargs["check"] is True
        assert kwargs["encoding"] == "utf-8"
        assert out.startswith(SOPS_PREFIX)
        assert base64.b64decode(out[len(SOPS_PREFIX) : -len(SOPS_SUFFIX)]) == b'{"sops": {}}'

    def test_decrypt_call_options_and_cleanup_of_missing_file(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        seen: dict[str, object] = {}

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            seen["kwargs"] = kwargs
            Path(cmd[-1]).unlink()  # the file may already be gone when cleanup runs
            return subprocess.CompletedProcess(cmd, 0, stdout='{"value": "x"}', stderr="")

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", side_effect=fake_run),
        ):
            assert decrypt_value(_sops_blob()) == "x"
        kwargs = seen["kwargs"]
        assert isinstance(kwargs, dict)
        assert kwargs["capture_output"] is True
        assert kwargs["text"] is True
        assert kwargs["encoding"] == "utf-8"

    def test_decrypt_passes_utf8_input_to_sops(self) -> None:
        from pynetappfoundry.utils.sops import decrypt_value

        seen: list[str] = []

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            seen.append(Path(cmd[-1]).read_text(encoding="utf-8"))
            return subprocess.CompletedProcess(cmd, 0, stdout='{"value": "x"}', stderr="")

        with (
            patch("pynetappfoundry.utils.sops.is_sops_installed", return_value=True),
            patch("pynetappfoundry.utils.sops.subprocess.run", side_effect=fake_run),
        ):
            decrypt_value(_sops_blob('{"k": "é"}'.encode()))
        assert seen == ['{"k": "é"}']

    def test_public_key_keeps_everything_after_first_colon(self, tmp_path: Path) -> None:
        key = tmp_path / "keys.txt"
        key.write_text("# public key: age1abc:def:ghi\nAGE-SECRET-KEY-1\n", encoding="utf-8")
        assert get_public_key_from_file(key) == "age1abc:def:ghi"

    def test_generate_keypair_key_keeps_everything_after_first_colon(self, tmp_path: Path) -> None:
        stderr = "Public key: age1abc:def:ghi\n"
        completed = subprocess.CompletedProcess(["age-keygen"], 0, stdout="", stderr=stderr)
        key_path = tmp_path / "key.txt"
        key_path.write_text("x", encoding="utf-8")
        with (
            patch("pynetappfoundry.utils.sops.shutil.which", return_value="/usr/bin/x"),
            patch("pynetappfoundry.utils.sops.subprocess.run", return_value=completed),
        ):
            public_key, _ = generate_age_keypair(key_path)
        assert public_key == "age1abc:def:ghi"

    def test_sops_config_is_written_in_block_style(self, tmp_path: Path) -> None:
        path = tmp_path / ".sops.yaml"
        create_sops_config(path, ["age1abc"])
        assert "- age: age1abc\n" in path.read_text(encoding="utf-8")
