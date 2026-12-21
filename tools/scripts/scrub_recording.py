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
- Credentials: a key naming a token, password, secret, API or access or private key, credential,
  cookie, session or auth replaces the whole value (and everything under it).  Settings such
  as ``authentication_method`` are left alone.
- By content: every other string is searched for UUIDs, IPs, MACs, WWNs, IQNs, e-mail
  addresses, JWTs, ``Bearer`` values and long high-entropy runs,
  which are replaced inside the text (so ``/api/volumes/<uuid>`` keeps its shape).

``--strict`` (the default) exits 2 and writes nothing when a long opaque string is left,
listing key paths only.

Review the output before committing it: no scrubber finds every free-text secret.  Fake values
use reserved ranges (``example.invalid``, ``198.18.0.0/15``, ``2001:db8::/32``).
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import math
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

# One alternation, so a replacement is never scanned again.  Order matters at one position:
# the longer, more specific shapes come first (a WWN has the MAC shape plus two bytes).
_PATTERN = re.compile(
    r"(?P<jwt>\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]*)"
    r"|(?P<bearer>\b[Bb]earer\s+[A-Za-z0-9._~+/=\-]{8,})"
    r"|(?P<email>[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+)"
    r"|(?P<iqn>\biqn\.\d{4}-\d{2}\.[A-Za-z0-9.\-]+(?::[A-Za-z0-9._:\-]+)?)"
    r"|(?P<uuid>\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b)"
    r"|(?P<wwn>(?<![0-9A-Fa-f:\-])(?:[0-9A-Fa-f]{2}:){7}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:\-]))"
    r"|(?P<mac>(?<![0-9A-Fa-f:\-])(?:[0-9A-Fa-f]{2}(?P<sep>[:\-]))(?:[0-9A-Fa-f]{2}(?P=sep)){4}"
    r"[0-9A-Fa-f]{2}(?![0-9A-Fa-f:\-]))"
    r"|(?P<ipv6>(?<![0-9A-Za-z:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Za-z:]))"
    r"|(?P<ipv4>(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.]))"
    r"|(?P<opaque>(?<![A-Za-z0-9+])[A-Za-z0-9+]{32,}={0,2}(?![A-Za-z0-9+=]))"
)

# What ``--strict`` flags after scrubbing: shorter and without the entropy test, so it also
# catches what the replacement rule above missed.
_STRICT_RUN = re.compile(r"(?<![A-Za-z0-9+])[A-Za-z0-9+]{24,}={0,2}(?![A-Za-z0-9+=])")
_MIN_ENTROPY = 3.5

_SECRET_STRONG = ("password", "passwd", "secret", "privatekey", "apikey", "accesskey")
_SECRET_WEAK = ("token", "credential", "cookie", "session")
# A weak secret key naming a setting, not a credential (``authentication_method``).
_SETTING_WORDS = frozenset(
    [
        "method",
        "type",
        "mode",
        "protocol",
        "scheme",
        "enabled",
        "provider",
        "status",
        "state",
        "count",
        "timeout",
        "policy",
        "required",
        "expiry",
        "expiration",
        "lifetime",
    ]
)

_NAME_SUFFIXES = ("name", "alias")
_NAME_KEYS = frozenset({"owner", "contact", "location", "comment", "user", "label", "account"})
_HOST_KEYS = frozenset({"host", "hostname", "fqdn", "dnsname", "domain", "server", "dnsdomain"})

# ``iterations`` of the fake counters: ``198.18.0.0/15`` holds 131072 addresses.
_MAX_IPV4 = 2**17 - 2


def _is_secret_key(key: str, norm: str) -> bool:
    """Whether ``key`` names a credential, whose whole value is replaced."""
    if any(word in norm for word in _SECRET_STRONG):
        return True
    words = set(
        re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", key)
        .lower()
        .replace("_", " ")
        .replace("-", " ")
        .split()
    )
    if words & _SETTING_WORDS:
        return False
    return any(word in norm for word in _SECRET_WEAK) or bool(words & {"auth", "authorization"})


def _key_category(key: str) -> str | None:
    """Return the fake category for a response key, or ``None`` when the key is not sensitive."""
    norm = re.sub(r"[^a-z0-9]", "", key.lower())
    if not norm:
        return None
    if _is_secret_key(key, norm):
        return "secret"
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
        if match.group("jwt") is not None:
            return self._secret(text)
        if match.group("bearer") is not None:
            return "Bearer " + self._secret(text.split(None, 1)[1])
        if match.group("opaque") is not None:
            return self._secret(text) if _entropy(text) >= _MIN_ENTROPY else text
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

    def _secret(self, value: str) -> str:
        return self._fake("secret", value, lambda n: f"REDACTED-{n:04d}")

    def _whole(self, value: str, bare: Callable[[], str]) -> str:
        """Replace all of ``value``; keep a pattern's own fake only when it is the whole value."""
        match = _PATTERN.fullmatch(value)
        if match is not None and match.lastgroup not in ("opaque", "jwt", "bearer"):
            return self.scrub_string(value)
        return bare()

    def _scrub_by_category(self, category: str, value: str) -> str:
        """Replace the whole of ``value``; nothing of the original is kept."""
        if category == "secret":
            return self._secret(value)
        if category == "name":
            return self._fake("name", value, lambda n: f"name-{n:04d}")
        if category == "host":
            return self._whole(
                value,
                lambda: self._fake(
                    "host", value.lower(), lambda n: f"host-{n:04d}.example.invalid"
                ),
            )
        if category == "serial":
            return self._fake("serial", value, lambda n: f"SN{n:010d}")
        if category == "wwn":
            return self._whole(
                value, lambda: self._fake("wwnbare", value.lower(), lambda n: f"20000000000{n:05x}")
            )
        if category == "email":
            return self._fake("email", value.lower(), lambda n: f"user{n:04d}@example.invalid")
        return self._whole(
            value,
            lambda: self._match_case(
                value,
                self._fake("uuid", value.lower(), lambda n: f"00000000-0000-4000-8000-{n:012x}"),
            ),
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
            inherited = category if category == "secret" else None
            return {k: self.scrub(v, _key_category(k) or inherited, k) for k, v in value.items()}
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


def _entropy(text: str) -> float:
    """Shannon entropy of ``text`` in bits per character."""
    counts = {ch: text.count(ch) for ch in set(text)}
    return -sum(c / len(text) * math.log2(c / len(text)) for c in counts.values())


def _is_opaque(text: str) -> bool:
    return any(c.isalpha() for c in text) and any(c.isdigit() for c in text)


def find_opaque(value: Any, path: str = "$") -> list[str]:
    """Key paths of strings (and keys) still holding a long opaque run; never the values."""
    found: list[str] = []
    if isinstance(value, dict):
        for k, v in value.items():
            if any(_is_opaque(m.group(0)) for m in _STRICT_RUN.finditer(k)):
                found.append(f"{path}.<opaque key>")
            found.extend(find_opaque(v, f"{path}.{k}"))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found.extend(find_opaque(item, f"{path}[{i}]"))
    elif isinstance(value, str) and any(
        _is_opaque(m.group(0)) for m in _STRICT_RUN.finditer(value)
    ):
        found.append(path)
    return found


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
    parser.add_argument(
        "--strict",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Fail (exit 2, nothing written) when a long opaque string is left; lists key "
        "paths only. On by default.",
    )
    args = parser.parse_args(argv)

    raw = Path(args.input).read_text(encoding="utf-8") if args.input else sys.stdin.read()
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"error: input is not valid JSON: {exc}", file=sys.stderr)
        return 1
    scrubbed = scrub_document(document)
    if args.strict:
        leftovers = find_opaque(scrubbed)
        if leftovers:
            print("error: long opaque strings remain at (values not shown):", file=sys.stderr)
            for path in leftovers:
                print(f"  {path}", file=sys.stderr)
            print("Review them, remove or edit the source, or pass --no-strict.", file=sys.stderr)
            return 2
    text = json.dumps(scrubbed, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
