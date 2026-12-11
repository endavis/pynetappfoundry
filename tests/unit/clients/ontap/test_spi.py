"""Tests for the SPI client."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from requests.adapters import HTTPAdapter

from pynetappfoundry.clients.ontap.spi import (
    SpiClient,
    SpiError,
    SpiHTTPError,
    SpiPathError,
    normalize_spi_path,
    parse_spi_listing,
    validate_node,
)
from pynetappfoundry.clients.trust import FingerprintPinningAdapter, TlsFingerprintStore

LISTING = """<html><body><h1>Index of /spi/n1/etc/log/</h1>
<a href="?C=N;O=D">Name</a>
<a href="../">Parent</a>
<a href="ems/">ems/</a>
<a href="a%20b.log">a b.log</a>
<a href="a%20b.log">dup</a>
<a href="mlog">mlog</a>
<a href="http://other/x">ext</a>
<a href="#top">top</a>
<a href="/spi/n1/etc/log/abs.txt">abs</a>
<a href="/elsewhere/x">elsewhere</a>
</body></html>"""


class _RaisingBody(io.BytesIO):
    def read(self, size: int | None = -1) -> bytes:
        raise OSError("connection reset")


class _FakeAdapter(HTTPAdapter):
    """Serve canned responses and record requests; no network."""

    def __init__(self, responses: dict[str, tuple[int, dict[str, str], bytes]]) -> None:
        super().__init__()
        self.responses = responses
        self.seen: list[requests.PreparedRequest] = []
        self.raise_mid_stream = False

    def send(self, request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:  # type: ignore[override]
        self.seen.append(request)
        status, headers, body = self.responses.get(request.url or "", (404, {}, b""))
        resp = requests.Response()
        resp.status_code = status
        resp.headers.update(headers)
        resp.url = request.url or ""
        resp.raw = _RaisingBody(body) if self.raise_mid_stream else io.BytesIO(body)
        return resp


def _client(
    responses: dict[str, tuple[int, dict[str, str], bytes]],
) -> tuple[SpiClient, _FakeAdapter]:
    adapter = _FakeAdapter(responses)
    return SpiClient("c1.example", "admin", "pw", https_adapter=adapter, name="c1"), adapter


HTML = {"Content-Type": "text/html"}
BASE = "https://c1.example/spi/n1/"


class TestPaths:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("etc/log/ems", "etc/log/ems"), ("./etc//log/", "etc/log")],
    )
    def test_normalize_accepts(self, raw: str, expected: str) -> None:
        assert normalize_spi_path(raw, allow_empty=False) == expected

    def test_normalize_empty_allowed(self) -> None:
        assert normalize_spi_path("", allow_empty=True) == ""

    @pytest.mark.parametrize("raw", ["/etc", "\\etc", "a/../b", "..", "a\\b", "a\0b", ""])
    def test_normalize_rejects(self, raw: str) -> None:
        with pytest.raises(SpiPathError):
            normalize_spi_path(raw, allow_empty=False)

    @pytest.mark.parametrize("node", ["", ".", "..", "a/b", "a\\b", "a\0"])
    def test_validate_node_rejects(self, node: str) -> None:
        with pytest.raises(SpiPathError):
            validate_node(node)

    def test_validate_node_accepts(self) -> None:
        assert validate_node("node-01") == "node-01"

    def test_url_for_quotes_and_directory_slash(self) -> None:
        client, _ = _client({})
        assert client.url_for("n1", "a b/c#d") == BASE + "a%20b/c%23d"
        assert client.url_for("n1", "etc/log", directory=True) == BASE + "etc/log/"
        assert client.url_for("n1", "", directory=True) == BASE


class TestParseListing:
    def test_entries(self) -> None:
        entries = parse_spi_listing(LISTING, "etc/log", "n1")
        assert [(e.name, e.is_dir, e.path) for e in entries] == [
            ("ems", True, "etc/log/ems"),
            ("a b.log", False, "etc/log/a b.log"),
            ("mlog", False, "etc/log/mlog"),
            ("abs.txt", False, "etc/log/abs.txt"),
        ]

    def test_root_path(self) -> None:
        (entry,) = parse_spi_listing('<a href="etc/">etc</a>', "", "n1")
        assert entry.path == "etc"

    @pytest.mark.parametrize("text", ["", "<<<not html", "<a href=", "\x00\x01"])
    def test_garbage_returns_list(self, text: str) -> None:
        assert isinstance(parse_spi_listing(text, "", "n1"), list)


class TestList:
    def test_list_sends_basic_auth_and_dir_url(self) -> None:
        client, adapter = _client({BASE + "etc/log/": (200, HTML, LISTING.encode())})
        entries = client.list("n1", "etc/log")
        assert len(entries) == 4
        (req,) = adapter.seen
        assert req.url == BASE + "etc/log/"
        assert str(req.headers["Authorization"]).startswith("Basic ")

    @pytest.mark.parametrize("status", [401, 403, 404])
    def test_http_errors(self, status: int) -> None:
        client, _ = _client({BASE: (status, {}, b"")})
        with pytest.raises(SpiHTTPError) as exc:
            client.list("n1")
        assert exc.value.status_code == status
        assert "pw" not in str(exc.value)

    def test_non_html(self) -> None:
        client, _ = _client({BASE: (200, {"Content-Type": "text/plain"}, b"x")})
        with pytest.raises(SpiError, match="not a directory listing"):
            client.list("n1")


class TestDownload:
    def test_streams_chunks(self, tmp_path: Path) -> None:
        body = b"x" * 1000
        client, _ = _client({BASE + "etc/log/ems": (200, {}, body)})
        result = client.download("n1", "etc/log/ems", tmp_path, chunk_size=64)
        assert result.path == tmp_path / "ems"
        assert result.size == 1000
        assert result.path.read_bytes() == body
        assert not list(tmp_path.glob("*.part"))

    def test_http_error_creates_no_file(self, tmp_path: Path) -> None:
        client, _ = _client({})
        with pytest.raises(SpiHTTPError):
            client.download("n1", "f.txt", tmp_path)
        assert list(tmp_path.iterdir()) == []

    def test_existing_without_overwrite(self, tmp_path: Path) -> None:
        (tmp_path / "f.txt").write_bytes(b"old")
        client, adapter = _client({BASE + "f.txt": (200, {}, b"new")})
        with pytest.raises(FileExistsError):
            client.download("n1", "f.txt", tmp_path)
        assert (tmp_path / "f.txt").read_bytes() == b"old"
        assert adapter.seen == []

    def test_overwrite(self, tmp_path: Path) -> None:
        (tmp_path / "f.txt").write_bytes(b"old")
        client, _ = _client({BASE + "f.txt": (200, {}, b"new")})
        client.download("n1", "f.txt", tmp_path, overwrite=True)
        assert (tmp_path / "f.txt").read_bytes() == b"new"

    def test_directory_path_rejected(self, tmp_path: Path) -> None:
        client, adapter = _client({})
        with pytest.raises(SpiPathError, match="use list"):
            client.download("n1", "etc/", tmp_path)
        assert adapter.seen == []

    def test_dotdot_rejected_before_request(self, tmp_path: Path) -> None:
        client, adapter = _client({})
        with pytest.raises(SpiPathError):
            client.download("n1", "a/../b", tmp_path)
        assert adapter.seen == []

    @pytest.mark.skipif(
        sys.platform == "win32", reason="symlink creation needs privileges on Windows"
    )
    def test_symlink_target_outside_rejected(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        out.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_bytes(b"keep")
        (out / "f.txt").symlink_to(outside)
        client, adapter = _client({BASE + "f.txt": (200, {}, b"new")})
        with pytest.raises(SpiPathError):
            client.download("n1", "f.txt", out, overwrite=True)
        assert outside.read_bytes() == b"keep"
        assert adapter.seen == []

    @pytest.mark.skipif(
        sys.platform == "win32", reason="symlink creation needs privileges on Windows"
    )
    def test_symlinked_part_file_is_not_followed(self, tmp_path: Path) -> None:
        out = tmp_path / "out"
        out.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_bytes(b"keep")
        (out / "f.txt.part").symlink_to(outside)
        client, _adapter = _client({BASE + "f.txt": (200, {}, b"new")})
        result = client.download("n1", "f.txt", out)
        assert outside.read_bytes() == b"keep"
        assert result.path.read_bytes() == b"new"
        assert not (out / "f.txt.part").exists()

    def test_mid_stream_failure_removes_part(self, tmp_path: Path) -> None:
        client, adapter = _client({BASE + "f.txt": (200, {}, b"data")})
        adapter.raise_mid_stream = True
        with pytest.raises(Exception, match="connection reset"):
            client.download("n1", "f.txt", tmp_path)
        assert list(tmp_path.iterdir()) == []


class TestFromConfig:
    def test_builds_from_config(self, tmp_path: Path) -> None:
        config = MagicMock()
        config.get_user.return_value = ("admin", "pw")
        config.get_trust_store.return_value.tls = TlsFingerprintStore(tmp_path / "tls.json")
        config.get_ontap_api_settings.return_value.timeout = 7
        with patch("pynetappfoundry.clients.ontap.spi.resolve_tls_verify", return_value=False):
            client = SpiClient.from_config("c1", {"ip": "10.0.0.1"}, config)
        config.get_user.assert_called_once_with("clusters", "c1")
        assert client.host == "10.0.0.1"
        assert client.timeout == 7
        assert client.session.auth == ("admin", "pw")
        assert isinstance(client.session.get_adapter("https://x"), FingerprintPinningAdapter)
