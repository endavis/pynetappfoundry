"""Tests for ``tools/scripts/scrub_recording.py`` (#1354)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tools.scripts.scrub_recording import Scrubber, main, scrub_document

SENSITIVE_VALUES: dict[str, Any] = {
    "name": "prod-vol-7",
    "svm_name": "svm-finance",
    "user_name": "alice",
    "displayName": "Alice Example",
    "hostname": "filer01.corp.example.com",
    "fqdn": "filer02.corp.example.com",
    "host": "filer03",
    "serial_number": "951234567890",
    "serialNumber": 123456789,
    "uuid": "5f1c3a2e-9b7d-4c1a-8e2f-0a1b2c3d4e5f",
    "svm_uuid": "a1b2c3d4-0000-4000-8000-123456789abc",
    "email": "alice@corp.example.com",
    "wwpn": "20:00:00:25:b5:aa:bb:cc",
    "contact": "ops team",
    "location": "rack 12, site Paris",
    "alias": "myalias",
}


def _all_strings(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [s for v in value.values() for s in _all_strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _all_strings(v)]
    return [value] if isinstance(value, str) else []


@pytest.mark.parametrize("key", sorted(SENSITIVE_VALUES))
def test_no_input_value_survives_for_sensitive_keys(key: str) -> None:
    original = SENSITIVE_VALUES[key]
    out = scrub_document({key: original, "nested": {"items": [{key: original}]}})
    dumped = json.dumps(out)
    assert str(original) not in dumped
    assert type(out[key]) is type(original)
    assert out[key] == out["nested"]["items"][0][key]


@pytest.mark.parametrize(
    "text",
    [
        "10.1.2.3",
        "2001:0db8:85a3::8a2e:370:7334",
        "fe80::1",
        "00:a0:98:12:34:56",
        "00-A0-98-12-34-56",
        "20:00:00:25:b5:aa:bb:cc",
        "iqn.1992-08.com.netapp:sn.abc123:vs.4",
        "5f1c3a2e-9b7d-4c1a-8e2f-0a1b2c3d4e5f",
        "bob@example.org",
    ],
)
def test_patterns_are_replaced_in_any_string(text: str) -> None:
    out = Scrubber().scrub_string(f"see {text} here")
    assert text not in out
    assert out.startswith("see ")
    assert out.endswith(" here")


def test_same_input_same_fake_and_distinct_inputs_differ() -> None:
    s = Scrubber()
    a = s.scrub_string("10.0.0.1")
    assert s.scrub_string("x 10.0.0.1 y") == f"x {a} y"
    assert s.scrub_string("10.0.0.2") != a
    doc = {"a": {"name": "x"}, "b": [{"name": "x"}, {"name": "y"}]}
    out = s.scrub(doc)
    assert out["a"]["name"] == out["b"][0]["name"] != out["b"][1]["name"]


def test_fakes_use_reserved_ranges_and_are_not_rescanned() -> None:
    s = Scrubber()
    assert s.scrub_string("1.2.3.4").startswith("198.18.")
    assert s.scrub_string("2001:db9::5").startswith("2001:db8::")
    assert s.scrub_string("a@b.com").endswith("@example.invalid")
    wwn = s.scrub_string("20:00:00:25:b5:aa:bb:cc")
    assert wwn == "20:00:00:00:00:00:00:01"


def test_structure_types_nulls_and_list_lengths_are_kept() -> None:
    doc: dict[str, Any] = {
        "records": [
            {"name": "a", "count": 3, "ratio": 1.5, "ok": True, "gone": None, "tags": []},
            {"name": None, "count": 0, "ratio": 0.0, "ok": False, "gone": None, "tags": ["x", "y"]},
        ],
        "num_records": 2,
        "state": "online",
    }
    out = scrub_document(doc)
    assert list(out) == list(doc)
    assert len(out["records"]) == 2
    assert out["records"][0]["name"] != "a"
    assert out["records"][1]["name"] is None
    assert out["records"][0]["gone"] is None
    assert out["records"][0]["tags"] == []
    assert len(out["records"][1]["tags"]) == 2
    for key in ("count", "ratio", "ok"):
        assert type(out["records"][0][key]) is type(doc["records"][0][key])
    assert out["state"] == "online"
    assert out["num_records"] == 2


def test_empty_sensitive_string_and_bool_are_kept() -> None:
    assert scrub_document({"name": "", "enabled_name": True}) == {"name": "", "enabled_name": True}


def test_embedded_identifiers_keep_the_surrounding_shape() -> None:
    uuid = "5f1c3a2e-9b7d-4c1a-8e2f-0a1b2c3d4e5f"
    out = scrub_document({"href": f"/api/storage/volumes/{uuid}?x=1"})
    assert out["href"].startswith("/api/storage/volumes/")
    assert out["href"].endswith("?x=1")
    assert uuid not in out["href"]


def test_uppercase_uuid_stays_uppercase() -> None:
    out = Scrubber().scrub_string("5F1C3A2E-9B7D-4C1A-8E2F-0A1B2C3D4E5F")
    assert out == out.upper()


def test_version_strings_are_not_taken_for_addresses() -> None:
    assert scrub_document({"version": "9.14.1.0"}) == {"version": "9.14.1.0"}


def test_timestamps_and_plain_text_are_untouched() -> None:
    doc = {"time": "2024-01-02T12:30:45Z", "message": "std::vector failed at 12:30:45"}
    assert scrub_document(doc) == doc


def test_input_is_not_mutated() -> None:
    doc = {"name": "keepme", "items": [{"host": "h"}]}
    scrub_document(doc)
    assert doc == {"name": "keepme", "items": [{"host": "h"}]}


def test_cli_file_round_trip(tmp_path: Path) -> None:
    src = tmp_path / "in.json"
    dst = tmp_path / "out.json"
    src.write_text(json.dumps({"name": "secretname", "ip": "10.9.8.7"}), encoding="utf-8")
    assert main([str(src), "-o", str(dst)]) == 0
    out = dst.read_text(encoding="utf-8")
    assert "secretname" not in out
    assert "10.9.8.7" not in out
    assert json.loads(out).keys() == {"name", "ip"}


def test_cli_rejects_invalid_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    assert main([str(bad)]) == 1
    assert "not valid JSON" in capsys.readouterr().err


# --- credentials, whole-value replacement and --strict (security review of #1354) ----------

_JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhbGljZSJ9.c2lnbmF0dXJlMTIzNA"
_B64 = "q83JfK2mZpX9aLw0RtYuIoPb7NcVdE5hGs1T"

SECRET_KEYS = [
    "token",
    "access_token",
    "refreshToken",
    "password",
    "passwd",
    "client_secret",
    "api_key",
    "apiKey",
    "access_key",
    "private_key",
    "credentials",
    "cookie",
    "session_id",
    "auth",
    "authorization",
    "auth_key",
]


@pytest.mark.parametrize("key", SECRET_KEYS)
def test_secret_keys_replace_the_whole_value(key: str) -> None:
    value = "hunter2-Sup3rS3cret!/x"
    out = scrub_document({key: value, "n": {key: [value, value + "2"]}})
    dumped = json.dumps(out)
    assert "hunter2" not in dumped
    assert "Sup3r" not in dumped
    assert out[key].startswith("REDACTED-")
    assert out[key] == out["n"][key][0]


def test_secret_number_and_nested_dict_are_replaced() -> None:
    out = scrub_document({"credentials": {"user": "bob", "pin": 123456, "ok": True, "x": None}})
    assert "bob" not in json.dumps(out)
    assert out["credentials"]["pin"] != 123456
    assert isinstance(out["credentials"]["pin"], int)
    assert out["credentials"]["ok"] is True
    assert out["credentials"]["x"] is None


@pytest.mark.parametrize(
    "key",
    [
        "authentication_method",
        "auth_type",
        "authMode",
        "session_count",
        "token_enabled",
        "tokenType",
        "session_timeout",
        "credential_status",
    ],
)
def test_setting_keys_with_secret_words_are_not_secrets(key: str) -> None:
    assert scrub_document({key: "basic"}) == {key: "basic"}


@pytest.mark.parametrize(
    "text",
    [_JWT, "Bearer abc123.def456-ghi789", "bearer Zm9vYmFyYmF6cXV4"],
)
def test_jwt_and_bearer_content_is_replaced(text: str) -> None:
    out = Scrubber().scrub_string(f"Authorization header was {text} end")
    token = text.split()[-1]
    assert token not in out
    assert out.endswith(" end")
    assert "REDACTED-" in out


def test_long_high_entropy_runs_are_replaced_but_words_are_not() -> None:
    s = Scrubber()
    assert _B64 not in s.scrub_string(f"key={_B64}")
    assert "a" * 40 in s.scrub_string("a" * 40)  # low entropy: not a secret
    hexrun = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
    assert hexrun not in s.scrub_string(hexrun)
    assert s.scrub_string("/api/storage/volumes") == "/api/storage/volumes"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("hostname", "filer01.corp.example.com extra 10.1.2.3 filer01"),
        ("host", "10.1.2.3 and backup-host-9"),
        ("fqdn", "ok filer01.corp.example.com trailing"),
        ("wwpn", "20:00:00:25:b5:aa:bb:cc,20:00:00:25:b5:aa:bb:dd"),
        ("wwnn", "wwn 2000-0025-b5aa-bbcc"),
        ("uuid", "id 5f1c3a2e-9b7d-4c1a-8e2f-0a1b2c3d4e5f suffix"),
        ("serial_number", "SN 951234567890 rev B"),
        ("name", "vol_one 10.0.0.9"),
    ],
)
def test_key_sensitive_values_are_replaced_whole(key: str, value: str) -> None:
    out = scrub_document({key: value})[key]
    for piece in value.replace(",", " ").replace("-", " ").split():
        if len(piece) >= 6:
            assert piece not in out, piece
    assert out != value


def test_whole_value_pattern_keeps_its_consistent_fake() -> None:
    doc = {"host": "10.1.2.3", "note": "see 10.1.2.3", "wwpn": "20:00:00:25:b5:aa:bb:cc"}
    out = scrub_document(doc)
    assert out["host"] == out["note"].removeprefix("see ")
    assert out["wwpn"] == "20:00:00:00:00:00:00:01"


def test_find_opaque_lists_paths_not_values() -> None:
    from tools.scripts.scrub_recording import find_opaque

    leaked = "Zx9Qw3Er5Ty7Ui1Op2As4Df6Gh8"
    doc = {"records": [{"note": f"x {leaked}", "ok": "fine", "n": 1}], leaked + "k": "v"}
    found = find_opaque(doc)
    assert found == ["$.records[0].note", "$.<opaque key>"]
    assert leaked not in "".join(found)


def test_strict_cli_fails_without_writing_and_hides_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    leaked = "Zx9Qw3Er5Ty7Ui1Op2As4Df6Gh8"  # 27 chars, entropy under the replace threshold
    src = tmp_path / "in.json"
    dst = tmp_path / "out.json"
    src.write_text(json.dumps({"items": [{"note": leaked}]}), encoding="utf-8")
    assert main([str(src), "-o", str(dst)]) == 2
    err = capsys.readouterr().err
    assert "$.items[0].note" in err
    assert leaked not in err
    assert not dst.exists()
    assert main([str(src), "-o", str(dst), "--no-strict"]) == 0
    assert dst.exists()


def test_strict_passes_on_scrubbed_fakes(tmp_path: Path) -> None:
    src = tmp_path / "in.json"
    src.write_text(
        json.dumps({"uuid": "5f1c3a2e-9b7d-4c1a-8e2f-0a1b2c3d4e5f", "k": _B64, "t": _JWT}),
        encoding="utf-8",
    )
    assert main([str(src), "-o", str(tmp_path / "o.json")]) == 0
