"""Scrub a recorded JSON API response so it can be committed as a fixture.

Replaces names, hostnames, IPv4 and IPv6 addresses, MAC addresses, serial numbers, UUIDs,
e-mail addresses, WWNs and IQNs with fake values.  The same input value gives the same fake
value within one run, so references between records still line up.  Keys, nesting, value
types, nulls and list lengths are kept, so the result still exercises the same parsing.

Usage:
    uv run python tools/scripts/scrub_recording.py recorded.json -o scrubbed.json
    uv run python tools/scripts/scrub_recording.py < recorded.json > scrubbed.json

How a value is chosen for replacement:

- By key: a string (or number) under a key that names a person, host, device or serial is
  replaced whole, whatever it looks like.  See ``_key_category``.
- By content: every other string is searched for UUIDs, IPs, MACs, WWNs, IQNs and e-mail
  addresses, which are replaced inside the text (so ``/api/volumes/<uuid>`` keeps its shape).

Review the output before committing it: no scrubber finds every free-text secret.  Fake values
use reserved ranges (``example.invalid``, ``198.18.0.0/15``, ``2001:db8::/32``).
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

# One alternation, so a replacement is never scanned again.  Order matters at one position:
# the longer, more specific shapes come first (a WWN has the MAC shape plus two bytes).
_PATTERN = re.compile(
    r"(?P<email>[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+)"
    r"|(?P<iqn>\biqn\.\d{4}-\d{2}\.[A-Za-z0-9.\-]+(?::[A-Za-z0-9._:\-]+)?)"
    r"|(?P<uuid>\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b)"
    r"|(?P<wwn>(?<![0-9A-Fa-f:\-])(?:[0-9A-Fa-f]{2}:){7}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:\-]))"
    r"|(?P<mac>(?<![0-9A-Fa-f:\-])(?:[0-9A-Fa-f]{2}(?P<sep>[:\-]))(?:[0-9A-Fa-f]{2}(?P=sep)){4}"
    r"[0-9A-Fa-f]{2}(?![0-9A-Fa-f:\-]))"
    r"|(?P<ipv6>(?<![0-9A-Za-z:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Za-z:]))"
    r"|(?P<ipv4>(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.]))"
)

_NAME_SUFFIXES = ("name", "alias")
_NAME_KEYS = frozenset({"owner", "contact", "location", "comment", "user", "label", "account"})
_HOST_KEYS = frozenset({"host", "hostname", "fqdn", "dnsname", "domain", "server", "dnsdomain"})

# ``iterations`` of the fake counters: ``198.18.0.0/15`` holds 131072 addresses.
_MAX_IPV4 = 2**17 - 2


def _key_category(key: str) -> str | None:
    """Return the fake category for a response key, or ``None`` when the key is not sensitive."""
    norm = re.sub(r"[^a-z0-9]", "", key.lower())
    if not norm:
        return None
    if "serial" in norm:
        return "serial"
    if "wwn" in norm or "wwpn" in norm or "wwnn" in norm:
        return "wwn"
    if "email" in norm:
        return "email"
    if norm.endswith(("uuid", "guid")):
        return "uuid"
    if norm in _HOST_KEYS or norm.endswith(("hostname", "fqdn")):
        return "host"
    if norm in _NAME_KEYS or norm.endswith(_NAME_SUFFIXES):
        return "name"
    return None


class Scrubber:
    """Replace sensitive values with consistent fakes.

    One instance keeps the original-to-fake maps, so every occurrence of a value in the
    documents scrubbed with it gets the same fake.
    """

    def __init__(self) -> None:
        """Start with empty maps."""
        self._maps: dict[str, dict[str, str]] = {}

    def _fake(self, category: str, original: str, make: Callable[[int], str]) -> str:
        """Return the fake for ``original``, creating the next one on first sight."""
        known = self._maps.setdefault(category, {})
        if original not in known:
            known[original] = make(len(known) + 1)
        return known[original]

    @staticmethod
    def _match_case(original: str, fake: str) -> str:
        return fake.upper() if original.isupper() else fake

    def _replace_match(self, match: re.Match[str], *, in_version: bool) -> str:
        text = match.group(0)
        if match.group("mac") is not None:
            sep = match.group("sep")
            return self._match_case(
                text, self._fake("mac", text.lower().replace("-", ":"), lambda n: _make_mac(n, sep))
            )
        if match.group("email") is not None:
            return self._fake("email", text.lower(), lambda n: f"user{n:04d}@example.invalid")
        if match.group("iqn") is not None:
            return self._fake("iqn", text, lambda n: f"iqn.1993-08.invalid.example:fake-{n:04d}")
        if match.group("uuid") is not None:
            return self._match_case(
                text,
                self._fake("uuid", text.lower(), lambda n: f"00000000-0000-4000-8000-{n:012x}"),
            )
        if match.group("wwn") is not None:
            return self._match_case(text, self._fake("wwn", text.lower(), _make_wwn))
        if match.group("ipv6") is not None:
            return self._ipv6(text)
        if match.group("ipv4") is not None and not in_version:
            return self._ipv4(text)
        return text

    def _ipv4(self, text: str) -> str:
        try:
            addr = ipaddress.IPv4Address(text)
        except ValueError:
            return text
        return self._fake("ipv4", str(addr), _make_ipv4)

    def _ipv6(self, text: str) -> str:
        if not any(ch in "0123456789abcdefABCDEF" for ch in text):
            return text
        try:
            addr = ipaddress.IPv6Address(text)
        except ValueError:
            return text
        return self._fake("ipv6", addr.compressed, lambda n: f"2001:db8::{n:x}")

    def scrub_string(self, value: str, *, in_version: bool = False) -> str:
        """Replace every sensitive pattern found inside ``value``."""
        return _PATTERN.sub(lambda m: self._replace_match(m, in_version=in_version), value)

    def _scrub_by_category(self, category: str, value: str) -> str:
        if category == "name":
            return self._fake("name", value, lambda n: f"name-{n:04d}")
        if category == "host":
            scrubbed = self.scrub_string(value)
            if scrubbed != value:
                return scrubbed
            return self._fake("host", value.lower(), lambda n: f"host-{n:04d}.example.invalid")
        if category == "serial":
            return self._fake("serial", value, lambda n: f"SN{n:010d}")
        if category == "wwn":
            scrubbed = self.scrub_string(value)
            if scrubbed != value:
                return scrubbed
            return self._fake("wwnbare", value.lower(), lambda n: f"20000000000{n:05x}")
        if category == "email":
            return self._fake("email", value.lower(), lambda n: f"user{n:04d}@example.invalid")
        scrubbed = self.scrub_string(value)
        if scrubbed != value:
            return scrubbed
        return self._match_case(
            value, self._fake("uuid", value.lower(), lambda n: f"00000000-0000-4000-8000-{n:012x}")
        )

    def _scrub_number(self, category: str, value: int | float) -> int | float:
        """Replace a number under a sensitive key, keeping its type."""
        fake = self._fake("num" + category, repr(value), lambda n: str(900_000_000 + n))
        return int(fake) if isinstance(value, int) else float(fake)

    def scrub(self, value: Any, category: str | None = None, key: str = "") -> Any:
        """Return a scrubbed copy of ``value``.

        Args:
            value: Any JSON value.
            category: Fake category inherited from the enclosing key, when that key is sensitive.
            key: The enclosing key, used only to leave version strings alone.
        """
        if isinstance(value, dict):
            return {k: self.scrub(v, _key_category(k), k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.scrub(item, category, key) for item in value]
        if isinstance(value, bool) or value is None:
            return value
        if isinstance(value, str):
            if category is not None and value != "":
                return self._scrub_by_category(category, value)
            return self.scrub_string(value, in_version="version" in key.lower())
        if isinstance(value, int | float) and category is not None:
            return self._scrub_number(category, value)
        return value


def _make_ipv4(n: int) -> str:
    n = (n - 1) % _MAX_IPV4 + 1
    return f"198.{18 + (n >> 16)}.{n >> 8 & 255}.{n & 255}"


def _make_mac(n: int, sep: str) -> str:
    return sep.join(f"{b:02x}" for b in (2, 0, 0, n >> 16 & 255, n >> 8 & 255, n & 255))


def _make_wwn(n: int) -> str:
    return ":".join(f"{b:02x}" for b in (0x20, 0, 0, 0, 0, 0, n >> 8 & 255, n & 255))


def scrub_document(document: Any, scrubber: Scrubber | None = None) -> Any:
    """Scrub a parsed JSON document; pass a shared ``scrubber`` to keep fakes across files."""
    return (scrubber or Scrubber()).scrub(document)


def main(argv: list[str] | None = None) -> int:
    """Read a recorded response, write the scrubbed JSON."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("input", nargs="?", help="Recorded JSON file; stdin when omitted.")
    parser.add_argument("-o", "--output", help="Output file; stdout when omitted.")
    args = parser.parse_args(argv)

    raw = Path(args.input).read_text(encoding="utf-8") if args.input else sys.stdin.read()
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"error: input is not valid JSON: {exc}", file=sys.stderr)
        return 1
    text = json.dumps(scrub_document(document), indent=2, ensure_ascii=False) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
