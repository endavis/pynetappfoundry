"""Tests for the pinned age/sops installer (network mocked)."""

import hashlib
import io
import tarfile
import zipfile
from pathlib import Path
from typing import Any

import pytest

from tools.doit import install_sops
from tools.doit.install_sops import AGE_ASSETS, SOPS_ASSETS, PinnedAsset, install_pinned
from tools.doit.install_tools import IntegrityError


def _tar_bytes(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _zip_bytes(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _setup(
    monkeypatch: pytest.MonkeyPatch,
    table_name: str,
    asset: PinnedAsset,
    payload: bytes,
    system: str = "linux",
) -> list[str]:
    urls: list[str] = []
    monkeypatch.setattr(install_sops.platform, "system", lambda: system.capitalize())
    monkeypatch.setattr(install_sops, "_get_arch", lambda: "amd64")
    monkeypatch.setitem(getattr(install_sops, table_name), (system, "amd64"), asset)

    def fake_retrieve(url: str, dest: Any) -> None:
        urls.append(url)
        Path(dest).write_bytes(payload)

    monkeypatch.setattr(install_sops.urllib.request, "urlretrieve", fake_retrieve)
    return urls


def test_tables_cover_every_platform_with_valid_digests() -> None:
    for table in (AGE_ASSETS, SOPS_ASSETS):
        assert {k[0] for k in table} == {"linux", "darwin", "windows"}
        assert {k[1] for k in table} == {"amd64", "arm64"}
        for asset in table.values():
            assert len(asset.sha256) == 64
            int(asset.sha256, 16)


def test_install_age_tar_verifies_and_installs_only_expected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    payload = _tar_bytes({"age/age": b"A", "age/age-keygen": b"K", "age/LICENSE": b"L"})
    asset = PinnedAsset("age-x.tar.gz", hashlib.sha256(payload).hexdigest(), ("age", "age-keygen"))
    urls = _setup(monkeypatch, "AGE_ASSETS", asset, payload)
    dest = tmp_path / "bin"
    dest.mkdir()
    install_pinned("age", dest)
    assert sorted(p.name for p in dest.iterdir()) == ["age", "age-keygen"]
    assert (dest / "age").read_bytes() == b"A"
    assert urls == [
        f"https://github.com/FiloSottile/age/releases/download/v{install_sops.AGE_VERSION}/age-x.tar.gz"
    ]


def test_install_age_zip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    payload = _zip_bytes({"age/age.exe": b"A", "age/age-keygen.exe": b"K", "../evil.exe": b"X"})
    asset = PinnedAsset(
        "age-x.zip", hashlib.sha256(payload).hexdigest(), ("age.exe", "age-keygen.exe")
    )
    _setup(monkeypatch, "AGE_ASSETS", asset, payload, system="windows")
    install_pinned("age", tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["age-keygen.exe", "age.exe"]
    assert not (tmp_path.parent / "evil.exe").exists()


def test_install_sops_single_binary(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    payload = b"sops-binary"
    asset = PinnedAsset("sops-x", hashlib.sha256(payload).hexdigest(), ("sops",))
    _setup(monkeypatch, "SOPS_ASSETS", asset, payload)
    install_pinned("sops", tmp_path)
    assert (tmp_path / "sops").read_bytes() == payload


def test_checksum_mismatch_fails_and_installs_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    asset = PinnedAsset("sops-x", "0" * 64, ("sops",))
    _setup(monkeypatch, "SOPS_ASSETS", asset, b"tampered")
    with pytest.raises(IntegrityError):
        install_pinned("sops", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_missing_binary_in_archive_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    payload = _tar_bytes({"age/age": b"A"})
    asset = PinnedAsset("age-x.tar.gz", hashlib.sha256(payload).hexdigest(), ("age", "age-keygen"))
    _setup(monkeypatch, "AGE_ASSETS", asset, payload)
    with pytest.raises(RuntimeError, match="age-keygen"):
        install_pinned("age", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_unsupported_platform_exits(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(install_sops.platform, "system", lambda: "Plan9")
    with pytest.raises(SystemExit):
        install_pinned("age", tmp_path)
