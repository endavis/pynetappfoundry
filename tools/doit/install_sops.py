"""Project-specific install tasks for SOPS credential encryption.

- age: Encryption tool for SOPS
- sops: Secrets management

Kept separate from ``install_tools.py`` (the reusable framework synced
from the upstream pyproject-template) so template refreshes do not
overwrite these project-specific tasks.

Project-owned: this module was dropped from pyproject-template, and the
package uses SOPS through ``src/pynetappfoundry/utils/sops.py``, so
template-sync must not remove it (#938).

Both tools are installed at a pinned release with a SHA-256 per
platform and architecture, so two runs install the same bytes (#1349).
To bump a version, see "Bumping the pinned versions" in
``docs/development/install-tools-framework.md``.
"""

import platform
import shutil
import subprocess  # nosec B404  # subprocess is required for version checks
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from doit.tools import title_with_actions

from tools.doit.install_tools import (
    _get_arch,
    get_install_dir,
    verify_download,
)

AGE_VERSION = "1.4.0"
SOPS_VERSION = "3.13.3"


@dataclass(frozen=True)
class PinnedAsset:
    """One release asset: its file name, SHA-256 and the binaries to install."""

    name: str
    sha256: str
    binaries: tuple[str, ...]


_AGE_BINS = ("age", "age-keygen")
_AGE_EXE_BINS = ("age.exe", "age-keygen.exe")

# Keys are (platform.system().lower(), normalized arch). Digests come from the
# publisher's checksum file (sops) or from hashing the downloaded asset (age
# publishes none).
AGE_ASSETS: dict[tuple[str, str], PinnedAsset] = {
    ("linux", "amd64"): PinnedAsset(
        f"age-v{AGE_VERSION}-linux-amd64.tar.gz",
        "63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd",
        _AGE_BINS,
    ),
    ("linux", "arm64"): PinnedAsset(
        f"age-v{AGE_VERSION}-linux-arm64.tar.gz",
        "2d6f8a8c3eb30f365103993601a71fce71e57eeccf6a4c43c42192f899eab436",
        _AGE_BINS,
    ),
    ("darwin", "amd64"): PinnedAsset(
        f"age-v{AGE_VERSION}-darwin-amd64.tar.gz",
        "1e85787809b37cd1917f67029f47f47ee9c9940545beb1f60e08ee5feac3fade",
        _AGE_BINS,
    ),
    ("darwin", "arm64"): PinnedAsset(
        f"age-v{AGE_VERSION}-darwin-arm64.tar.gz",
        "4df1e454ac5385da12332df159e74c1c834cd59aac80dc084d0dcac3a9ce4876",
        _AGE_BINS,
    ),
    ("windows", "amd64"): PinnedAsset(
        f"age-v{AGE_VERSION}-windows-amd64.zip",
        "127128b0b996b289f83515cf623665c720260cbfbb3546fbf5954e5f50b7b45f",
        _AGE_EXE_BINS,
    ),
    ("windows", "arm64"): PinnedAsset(
        f"age-v{AGE_VERSION}-windows-arm64.zip",
        "30ba340886f9841ba92b6b53c486356ba80d6f8646894e7397cce73d7b5d22a3",
        _AGE_EXE_BINS,
    ),
}

SOPS_ASSETS: dict[tuple[str, str], PinnedAsset] = {
    ("linux", "amd64"): PinnedAsset(
        f"sops-v{SOPS_VERSION}.linux.amd64",
        "e5bec3346a873ae91d871550f3e698c1aad962aff462a080e40f25fde17fef6b",
        ("sops",),
    ),
    ("linux", "arm64"): PinnedAsset(
        f"sops-v{SOPS_VERSION}.linux.arm64",
        "53b0abacd38ef1b12a66d6c100956691b9cefce018d91f81e73ddf7438b94d77",
        ("sops",),
    ),
    ("darwin", "amd64"): PinnedAsset(
        f"sops-v{SOPS_VERSION}.darwin.amd64",
        "42162d5cef10b74fcf80a045a70e658d7ce6e63d6ea1be6f347e44015714468d",
        ("sops",),
    ),
    ("darwin", "arm64"): PinnedAsset(
        f"sops-v{SOPS_VERSION}.darwin.arm64",
        "b97c0d434aab577dc40310e8d22ff9e45eef4c80638ab978daae9b4681c59286",
        ("sops",),
    ),
    ("windows", "amd64"): PinnedAsset(
        f"sops-v{SOPS_VERSION}.amd64.exe",
        "a4a9a398858fe8b2ef72d9686d930bf7c5cece9be74ad83ac3b53cfdd70e6b1c",
        ("sops.exe",),
    ),
    ("windows", "arm64"): PinnedAsset(
        f"sops-v{SOPS_VERSION}.arm64.exe",
        "7f936a0d08edbeba3eb8f50bad1fe71eba83a140a80dfd17051f3bdb4facb08a",
        ("sops.exe",),
    ),
}

_REPOS = {"age": ("FiloSottile/age", AGE_VERSION), "sops": ("getsops/sops", SOPS_VERSION)}
_TABLES = {"age": AGE_ASSETS, "sops": SOPS_ASSETS}


def _asset_url(tool: str, asset: PinnedAsset) -> str:
    repo, version = _REPOS[tool]
    return f"https://github.com/{repo}/releases/download/v{version}/{asset.name}"


def _extract_tar(archive: Path, wanted: tuple[str, ...], out_dir: Path) -> None:
    with tarfile.open(archive, "r:gz") as tar:
        if hasattr(tarfile, "data_filter"):
            tar.extraction_filter = tarfile.data_filter
        for member in tar.getmembers():
            base = Path(member.name).name
            if not member.isfile() or base not in wanted or (out_dir / base).exists():
                continue
            src = tar.extractfile(member)
            if src is None:
                continue
            with src, (out_dir / base).open("wb") as out:
                shutil.copyfileobj(src, out)


def _extract_zip(archive: Path, wanted: tuple[str, ...], out_dir: Path) -> None:
    with zipfile.ZipFile(archive) as zf:
        for entry in zf.namelist():
            base = Path(entry).name
            if entry.endswith("/") or base not in wanted or (out_dir / base).exists():
                continue
            # Only the basename is ever written, so a crafted member name
            # cannot land outside out_dir.
            (out_dir / base).write_bytes(zf.read(entry))


def install_pinned(tool: str, install_dir: Path | None = None) -> None:
    """Install *tool* ("age" or "sops") at its pinned version, verified by SHA-256.

    The download and extraction happen in a fresh temporary directory. The
    digest is checked before the file is opened, and only the expected
    binaries are copied into the install directory.

    Raises:
        IntegrityError: If the download does not match the pinned digest.
    """
    system = platform.system().lower()
    arch = _get_arch()
    asset = _TABLES[tool].get((system, arch))
    if asset is None:
        print(f"Unsupported platform for {tool}: {system}/{arch}")
        sys.exit(1)

    url = _asset_url(tool, asset)
    dest_dir = install_dir if install_dir is not None else get_install_dir()
    print(f"Installing {tool} {_REPOS[tool][1]}...")
    with tempfile.TemporaryDirectory(prefix=f"install-{tool}-") as tmp:
        work = Path(tmp)
        download = work / asset.name
        print(f"Downloading {url}...")
        urllib.request.urlretrieve(url, download)  # nosec B310  # fixed GitHub release URL; digest checked by verify_download below
        verify_download(download, url, asset.sha256)

        out_dir = work / "out"
        out_dir.mkdir()
        if asset.name.endswith(".tar.gz"):
            _extract_tar(download, asset.binaries, out_dir)
        elif asset.name.endswith(".zip"):
            _extract_zip(download, asset.binaries, out_dir)
        else:
            shutil.copyfile(download, out_dir / asset.binaries[0])

        missing = [b for b in asset.binaries if not (out_dir / b).is_file()]
        if missing:
            raise RuntimeError(f"Binary {missing[0]} not found in {asset.name}")
        for binary in asset.binaries:
            dst = dest_dir / binary
            shutil.move(str(out_dir / binary), str(dst))
            dst.chmod(0o755)  # executable bit required
    print(f"OK: {tool} installed to {dest_dir}")


def _install_tool_if_missing(tool: str) -> None:
    if shutil.which(tool):
        result = subprocess.run(
            [tool, "--version"],
            capture_output=True,
            text=True,
            check=True,
        )
        print(f"OK: {tool} already installed: {result.stdout.strip() or result.stderr.strip()}")
        return
    install_pinned(tool)


def _install_age() -> None:
    """Install age at the pinned version."""
    _install_tool_if_missing("age")


def _install_sops() -> None:
    """Install sops at the pinned version."""
    _install_tool_if_missing("sops")


def task_install_age() -> dict[str, Any]:
    """Install age encryption tool."""
    return {
        "actions": [_install_age],
        "title": title_with_actions,
        "verbosity": 2,
    }


def task_install_sops() -> dict[str, Any]:
    """Install SOPS secrets manager."""
    return {
        "actions": [_install_sops],
        "title": title_with_actions,
        "verbosity": 2,
    }


def task_install_tools() -> dict[str, Any]:
    """Install all tools for SOPS credential encryption (age + sops)."""
    return {
        "actions": [lambda: print("All tools installed successfully!")],
        "task_dep": [
            "install_age",
            "install_sops",
        ],
        "title": title_with_actions,
        "verbosity": 2,
    }
