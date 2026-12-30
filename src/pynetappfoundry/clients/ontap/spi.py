"""Client for the ONTAP SPI web service (node files over HTTPS).

The SPI serves files from a node, such as logs and core dumps, under
``https://<cluster>/spi/<node>/<path>``. Authentication is HTTP basic auth with a
cluster account that has access to the ``spi`` web service.

Assumptions taken from ONTAP documentation and **not yet verified against a live
cluster** in this repository:

- the URL layout is ``/spi/<node>/<path>``;
- a directory is fetched with a trailing ``/`` and answered with an
  autoindex-style HTML page, where each entry is an ``<a href="name">`` and a
  directory href ends in ``/``;
- basic auth with the cluster's stored credentials is accepted.
"""

from __future__ import annotations

import contextlib
import logging
import os
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote, unquote, urlsplit

lazy import requests

lazy from pynetappfoundry.clients.trust import FingerprintPinningAdapter
lazy from pynetappfoundry.core.config import resolve_tls_verify
lazy from pynetappfoundry.core.models import ClusterConfig

if TYPE_CHECKING:
    from typing import Any

    from requests.adapters import HTTPAdapter

    from pynetappfoundry.core.config import Config

logger = logging.getLogger(__name__)


class SpiError(Exception):
    """Base class for SPI client errors."""


class SpiPathError(SpiError, ValueError):
    """A node name or file path is not acceptable."""


class SpiHTTPError(SpiError):
    """The SPI answered with a non-2xx status.

    Attributes:
        status_code: The HTTP status code.
        url: The requested URL (never carries credentials).
    """

    def __init__(self, status_code: int, url: str) -> None:
        """Initialize the error.

        Args:
            status_code: The HTTP status code.
            url: The requested URL.
        """
        super().__init__(f"HTTP {status_code} for {url}")
        self.status_code = status_code
        self.url = url


@dataclass(frozen=True)
class SpiEntry:
    """One entry of an SPI directory listing.

    Attributes:
        name: The entry name, without a trailing slash.
        is_dir: True for a directory.
        path: The listing path joined with ``name``, ready for ``download``/``list``.
    """

    name: str
    is_dir: bool
    path: str


@dataclass(frozen=True)
class SpiDownload:
    """Result of a download.

    Attributes:
        path: The file written.
        size: The number of bytes written.
    """

    path: Path
    size: int


def validate_node(node: str) -> str:
    """Return ``node`` when it is usable as one URL path segment.

    Args:
        node: The node name.

    Returns:
        The node name unchanged.

    Raises:
        SpiPathError: When it is empty, ``.``, ``..`` or contains ``/``, ``\\`` or NUL.
    """
    if node in ("", ".", "..") or any(c in node for c in ("/", "\\", "\0")):
        raise SpiPathError(f"Invalid node name: {node!r}")
    return node


def normalize_spi_path(path: str, *, allow_empty: bool) -> str:
    """Normalize a path relative to the node root.

    Empty and ``.`` segments are dropped.

    Args:
        path: The path, such as ``etc/log/ems``.
        allow_empty: Accept an empty result (the node root).

    Returns:
        The path with ``/`` separators and no leading or trailing slash.

    Raises:
        SpiPathError: For a leading ``/`` or ``\\``, a ``\\`` or NUL anywhere, a ``..``
            segment, or an empty result when ``allow_empty`` is false.
    """
    if path.startswith(("/", "\\")) or "\\" in path or "\0" in path:
        raise SpiPathError(f"Invalid path (must be relative, use '/'): {path!r}")
    segments = [s for s in path.split("/") if s not in ("", ".")]
    if ".." in segments:
        raise SpiPathError(f"Invalid path (contains '..'): {path!r}")
    if not segments and not allow_empty:
        raise SpiPathError("A file path is required")
    return "/".join(segments)


class _SpiListingParser(HTMLParser):
    """Collect the ``href`` of every ``<a>`` tag."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        for key, value in attrs:
            if key == "href" and value:
                self.hrefs.append(value)


def parse_spi_listing(html_text: str, base_path: str, node: str = "") -> list[SpiEntry]:
    """Parse an autoindex-style HTML listing into entries.

    Parent, sort (``?``), fragment and external links are skipped. Absolute
    hrefs are kept only when they sit under ``/spi/<node>/<base_path>/``.
    Malformed HTML never raises.

    Args:
        html_text: The listing page.
        base_path: The listed directory, relative to the node root.
        node: The node name, used to resolve absolute hrefs.

    Returns:
        The entries in page order, without duplicates.
    """
    parser = _SpiListingParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:  # lenient by design: a bad page yields what was parsed
        logger.debug("SPI listing parse stopped early", exc_info=True)

    prefix = "/spi/" + quote(node, safe="") + "/"
    if base_path:
        prefix += "/".join(quote(s, safe="") for s in base_path.split("/")) + "/"

    entries: list[SpiEntry] = []
    seen: set[str] = set()
    for href in parser.hrefs:
        href = href.strip()
        if not href or href[0] in ("?", "#") or href.startswith(("./", "../")) or href == ".":
            continue
        if href.startswith("."):
            continue
        parts = urlsplit(href)
        if parts.scheme or parts.netloc:
            continue
        raw = parts.path
        if raw.startswith("/"):
            if not raw.startswith(prefix):
                continue
            raw = raw[len(prefix) :]
        is_dir = raw.endswith("/")
        name = unquote(raw.rstrip("/"))
        if name in ("", ".", "..") or "/" in name or "\\" in name or "\0" in name:
            continue
        if name in seen:
            continue
        seen.add(name)
        entries.append(
            SpiEntry(name=name, is_dir=is_dir, path=f"{base_path}/{name}" if base_path else name)
        )
    return entries


class SpiClient:
    """List and download node files through the SPI web service."""

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        *,
        verify: bool | str = False,
        timeout: float = 30.0,
        session: requests.Session | None = None,
        https_adapter: HTTPAdapter | None = None,
        name: str = "",
    ) -> None:
        """Initialize the client.

        Args:
            host: Cluster management address.
            username: Account name for basic auth.
            password: Account password (never logged).
            verify: ``requests`` TLS verify value (bool or CA bundle path).
            timeout: Per-request timeout in seconds.
            session: Session to use; a new one by default.
            https_adapter: Adapter mounted on ``https://`` (for example TLS pinning).
            name: Cluster name for log messages.
        """
        self.host = host
        self.name = name
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.auth = (username, password)
        self.session.verify = verify
        if https_adapter is not None:
            self.session.mount("https://", https_adapter)
        self._log_prefix = f"[{name}:spi]"

    @classmethod
    def from_config(
        cls,
        name: str,
        details: dict[str, Any],
        config: Config,
        *,
        session: requests.Session | None = None,
    ) -> SpiClient:
        """Build a client for a configured cluster.

        Uses the stored credentials, ``resolve_tls_verify`` and the fingerprint
        pinning adapter, like ``ONTAPAPIClient``.

        Args:
            name: Cluster name.
            details: The cluster's configuration entry (needs ``ip``).
            config: Configuration object.
            session: Optional session, mainly for tests.

        Returns:
            A configured client.
        """
        cluster = ClusterConfig(**details)
        user, password = config.get_user("clusters", name)
        return cls(
            cluster.ip,
            user,
            password,
            verify=resolve_tls_verify(config, name),
            timeout=config.get_ontap_api_settings().timeout,
            session=session,
            https_adapter=FingerprintPinningAdapter(config.get_trust_store().tls),
            name=name,
        )

    def url_for(self, node: str, path: str, *, directory: bool = False) -> str:
        """Build the SPI URL for ``path`` on ``node``.

        Args:
            node: The node name.
            path: The path relative to the node root (already normalized).
            directory: Add a trailing ``/``.

        Returns:
            The URL, with every segment percent-encoded.
        """
        url = f"https://{self.host}/spi/{quote(node, safe='')}/"
        segments = [s for s in path.split("/") if s]
        url += "/".join(quote(s, safe="") for s in segments)
        if directory and segments:
            url += "/"
        return url

    def list(self, node: str, path: str = "") -> list[SpiEntry]:
        """List a directory.

        Args:
            node: The node name.
            path: The directory relative to the node root; empty for the root.

        Returns:
            The directory entries.

        Raises:
            SpiPathError: For a bad node or path.
            SpiHTTPError: For a non-2xx answer.
            SpiError: When the answer is not an HTML listing.
        """
        validate_node(node)
        normalized = normalize_spi_path(path, allow_empty=True)
        url = self.url_for(node, normalized, directory=True)
        logger.debug("%s GET %s", self._log_prefix, url)
        with self.session.get(url, timeout=self.timeout) as resp:
            if not resp.ok:
                raise SpiHTTPError(resp.status_code, url)
            content_type = resp.headers.get("Content-Type")
            if content_type is not None and "html" not in content_type.lower():
                raise SpiError(f"{url} is not a directory listing")
            return parse_spi_listing(resp.text, normalized, node)

    def download(
        self,
        node: str,
        path: str,
        dest_dir: Path,
        *,
        overwrite: bool = False,
        chunk_size: int = 1 << 20,
    ) -> SpiDownload:
        """Stream one file into ``dest_dir``.

        The body goes to ``<name>.part`` and is renamed on success; the partial
        file is removed on any failure.

        Args:
            node: The node name.
            path: The file path relative to the node root.
            dest_dir: Directory to write into (created when missing).
            overwrite: Replace an existing file.
            chunk_size: Streaming chunk size in bytes.

        Returns:
            The written path and size.

        Raises:
            SpiPathError: For a bad node or path, or a target outside ``dest_dir``.
            FileExistsError: When the target exists and ``overwrite`` is false.
            SpiHTTPError: For a non-2xx answer.
        """
        validate_node(node)
        if path.endswith("/"):
            raise SpiPathError(f"{path!r} names a directory; use list")
        normalized = normalize_spi_path(path, allow_empty=False)
        filename = normalized.rsplit("/", 1)[-1]
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / filename
        if target.resolve().parent != dest_dir.resolve():
            raise SpiPathError(f"{filename!r} would be written outside {dest_dir}")
        if target.exists() and not overwrite:
            raise FileExistsError(f"{target} already exists")

        url = self.url_for(node, normalized)
        logger.debug("%s GET %s", self._log_prefix, url)
        part = target.with_name(filename + ".part")
        size = 0
        with self.session.get(url, stream=True, timeout=self.timeout) as resp:
            if not resp.ok:
                raise SpiHTTPError(resp.status_code, url)
            try:
                # Drop a leftover .part (unlink removes a symlink, not what it points
                # at), then create it exclusively so a link planted there is never
                # followed out of dest_dir.
                part.unlink(missing_ok=True)
                with part.open("xb") as handle:
                    for chunk in resp.iter_content(chunk_size):
                        handle.write(chunk)
                        size += len(chunk)
                os.replace(part, target)
            except BaseException:
                with contextlib.suppress(OSError):
                    part.unlink()
                raise
        return SpiDownload(path=target, size=size)
