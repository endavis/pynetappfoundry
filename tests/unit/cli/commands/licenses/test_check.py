"""Tests for licenses check command."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from pynetappfoundry.cli.commands.licenses.check import (
    _build_styled_html,
    _check_cluster_licenses,
    _issue_row,
    _print_issue,
    _send_license_email,
    _send_no_issues_email,
)
from pynetappfoundry.models.ontap.cluster.licensing.licenses.model import (
    OntapLicensePackageResponse,
    OntapLicensePackageResponseLicense,
)
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse


def _make_license(
    *,
    owner: str = "node1",
    serial: str = "SN-001",
    expiry: str = "",
    active: bool = True,
) -> OntapLicensePackageResponseLicense:
    """Create a license sub-model with common defaults."""
    return OntapLicensePackageResponseLicense(
        owner=owner,
        serial_number=serial,
        expiry_time=expiry,
        active=active,
    )


def _make_package(
    *,
    description: str = "Base License",
    licenses: list[OntapLicensePackageResponseLicense] | None = None,
) -> OntapLicensePackageResponse:
    """Create a license package model with common defaults."""
    return OntapLicensePackageResponse(
        name="base",
        description=description,
        licenses=licenses or [],
    )


def _make_node(*, name: str = "node1", serial_number: str = "NODE-SN-001") -> OntapNodeResponse:
    """Create a node model with common defaults."""
    return OntapNodeResponse(name=name, serial_number=serial_number)


@pytest.fixture
def mock_config() -> MagicMock:
    """Create a mock Config object."""
    config = MagicMock()
    config.get_user.return_value = ("admin", "password123")
    config.get_ontap_api_settings.return_value = MagicMock(
        base_api_path="/api",
        timeout=30.0,
    )
    return config


@pytest.fixture
def sample_details() -> dict[str, Any]:
    """Sample cluster connection details."""
    return {"ip": "10.0.0.1", "bu": "Platform", "env": "Prod"}


class TestCheckClusterLicenses:
    """Tests for _check_cluster_licenses."""

    @patch("pynetappfoundry.cli.commands.licenses.check.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.check.ONTAPAPIClient")
    def test_expiring_license(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        """License expiring within threshold is reported."""
        expiry = (datetime.now(UTC) + timedelta(days=10)).isoformat()
        lic = _make_license(expiry=expiry)
        pkg = _make_package(licenses=[lic])
        node = _make_node()

        qs_instance = MagicMock()
        qs_instance.all.side_effect = [[pkg], [node]]
        mock_qs_cls.return_value = qs_instance

        issues = _check_cluster_licenses("cluster1", sample_details, mock_config)

        assert len(issues) == 1
        assert issues[0]["error"] == "Expiring license"
        assert issues[0]["days_checked"] in (9, 10)
        # Verify config= is threaded to QuerySet (DataSource shim)
        for call in mock_qs_cls.call_args_list:
            assert call.kwargs.get("config") is mock_config

    @patch("pynetappfoundry.cli.commands.licenses.check.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.check.ONTAPAPIClient")
    def test_license_ok(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        """License not expiring within threshold generates no issues."""
        expiry = (datetime.now(UTC) + timedelta(days=100)).isoformat()
        lic = _make_license(expiry=expiry)
        pkg = _make_package(licenses=[lic])
        node = _make_node()

        qs_instance = MagicMock()
        qs_instance.all.side_effect = [[pkg], [node]]
        mock_qs_cls.return_value = qs_instance

        issues = _check_cluster_licenses("cluster1", sample_details, mock_config)

        assert len(issues) == 0
        # Verify config= is threaded to QuerySet (DataSource shim)
        for call in mock_qs_cls.call_args_list:
            assert call.kwargs.get("config") is mock_config

    @patch("pynetappfoundry.cli.commands.licenses.check.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.check.ONTAPAPIClient")
    def test_expired_license(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        """Expired license (days < 0) is reported."""
        expiry = (datetime.now(UTC) - timedelta(days=5)).isoformat()
        lic = _make_license(expiry=expiry)
        pkg = _make_package(licenses=[lic])
        node = _make_node()

        qs_instance = MagicMock()
        qs_instance.all.side_effect = [[pkg], [node]]
        mock_qs_cls.return_value = qs_instance

        issues = _check_cluster_licenses("cluster1", sample_details, mock_config)

        assert len(issues) == 1
        assert issues[0]["days_checked"] < 0

    @patch("pynetappfoundry.cli.commands.licenses.check.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.check.ONTAPAPIClient")
    def test_no_license_node(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        """Node without a license is flagged."""
        # License owned by node1, but node2 exists without a license
        expiry = (datetime.now(UTC) + timedelta(days=100)).isoformat()
        lic = _make_license(owner="node1", expiry=expiry)
        pkg = _make_package(licenses=[lic])
        node1 = _make_node(name="node1")
        node2 = _make_node(name="node2", serial_number="NODE-SN-002")

        qs_instance = MagicMock()
        qs_instance.all.side_effect = [[pkg], [node1, node2]]
        mock_qs_cls.return_value = qs_instance

        issues = _check_cluster_licenses("cluster1", sample_details, mock_config)

        assert len(issues) == 1
        assert issues[0]["error"] == "No License"
        assert issues[0]["node"] == "node2"

    @patch("pynetappfoundry.cli.commands.licenses.check.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.check.ONTAPAPIClient")
    def test_serial_prefix_9092(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        """Serial prefix 9092 uses 13-day check and Cloud Capacity type."""
        # 10 days out: under 13-day threshold for 9092 prefix
        expiry = (datetime.now(UTC) + timedelta(days=10)).isoformat()
        lic = _make_license(serial="90920001", expiry=expiry)
        pkg = _make_package(licenses=[lic])
        node = _make_node()

        qs_instance = MagicMock()
        qs_instance.all.side_effect = [[pkg], [node]]
        mock_qs_cls.return_value = qs_instance

        issues = _check_cluster_licenses("cluster1", sample_details, mock_config)

        assert len(issues) == 1
        assert issues[0]["license_type"] == "ONTAP Cloud Capacity"

    @patch("pynetappfoundry.cli.commands.licenses.check.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.check.ONTAPAPIClient")
    def test_serial_prefix_2265(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        """Serial prefix 2265 uses 13-day check and Data Tiering type."""
        expiry = (datetime.now(UTC) + timedelta(days=10)).isoformat()
        lic = _make_license(serial="22650001", expiry=expiry)
        pkg = _make_package(licenses=[lic])
        node = _make_node()

        qs_instance = MagicMock()
        qs_instance.all.side_effect = [[pkg], [node]]
        mock_qs_cls.return_value = qs_instance

        issues = _check_cluster_licenses("cluster1", sample_details, mock_config)

        assert len(issues) == 1
        assert issues[0]["license_type"] == "Data Tiering"

    @patch("pynetappfoundry.cli.commands.licenses.check.print_error")
    @patch("pynetappfoundry.cli.commands.licenses.check.ONTAPAPIClient")
    def test_error_handling(
        self,
        mock_client_cls: MagicMock,
        mock_print_error: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        """Connection failure is handled gracefully."""
        mock_client_cls.side_effect = Exception("Connection refused")

        issues = _check_cluster_licenses("cluster1", sample_details, mock_config)

        assert len(issues) == 1
        assert "Connection refused" in issues[0]["error"]
        mock_print_error.assert_called_once()


class TestBuildStyledHtml:
    """Tests for _build_styled_html."""

    def test_expired_issue_has_red_class(self) -> None:
        """Expired license uses red-white styling."""
        issues = [
            {
                "cluster": "cluster1",
                "owner": "node1",
                "serial_number": "SN-001",
                "license_type": "ONTAP BYOL",
                "days_checked": -5,
                "expires": datetime(2026, 3, 27, tzinfo=UTC),
            }
        ]

        html = _build_styled_html(issues)

        assert "red-white" in html
        assert "has expired 5 days ago" in html
        assert "cluster1" in html
        assert "node1" in html
        assert "SN-001" in html
        assert "ONTAP BYOL" in html

    def test_expiring_issue_has_yellow_class(self) -> None:
        """Expiring license uses yellow-black styling."""
        issues = [
            {
                "cluster": "cluster1",
                "owner": "node1",
                "serial_number": "SN-001",
                "license_type": "ONTAP BYOL",
                "days_checked": 10,
                "expires": datetime(2026, 4, 11, tzinfo=UTC),
            }
        ]

        html = _build_styled_html(issues)

        assert "yellow-black" in html
        assert "expires in 10 days" in html

    def test_html_has_style_tag(self) -> None:
        """HTML includes style definitions."""
        html = _build_styled_html([])

        assert "<style>" in html
        assert "background-color: red" in html
        assert "background-color: yellow" in html

    def test_html_has_intro_paragraph(self) -> None:
        """HTML includes introductory text."""
        html = _build_styled_html([])

        assert "The following licenses should be checked" in html


class TestSendLicenseEmail:
    """Tests for _send_license_email."""

    @patch("pynetappfoundry.cli.commands.licenses.check.send_email")
    def test_sends_styled_html(
        self,
        mock_send: MagicMock,
        mock_config: MagicMock,
    ) -> None:
        """Email body contains styled HTML with issue details."""
        licensing = MagicMock()
        licensing.mailfrom = "from@test.com"
        licensing.mailto = "to@test.com"
        mock_config.get_licensing_settings.return_value = licensing

        issues = [
            {
                "cluster": "cluster1",
                "owner": "node1",
                "serial_number": "SN-001",
                "license_type": "ONTAP BYOL",
                "days_checked": 10,
                "expires": datetime(2026, 4, 11, tzinfo=UTC),
            }
        ]

        _send_license_email(mock_config, issues)

        mock_send.assert_called_once()
        call_kwargs = mock_send.call_args
        body = call_kwargs.kwargs.get("body") or call_kwargs[1].get("body")
        assert "yellow-black" in body
        assert "cluster1" in body
        assert call_kwargs.kwargs.get("high_priority") or call_kwargs[1].get("high_priority")

    @patch("pynetappfoundry.cli.commands.licenses.check.print_warning")
    def test_no_settings_skips(
        self,
        mock_warn: MagicMock,
        mock_config: MagicMock,
    ) -> None:
        """Skips email when licensing settings are not configured."""
        mock_config.get_licensing_settings.return_value = None

        _send_license_email(mock_config, [])

        mock_warn.assert_called_once()


class TestSendNoIssuesEmail:
    """Tests for _send_no_issues_email."""

    @patch("pynetappfoundry.cli.commands.licenses.check.send_email")
    def test_sends_no_issues(
        self,
        mock_send: MagicMock,
        mock_config: MagicMock,
    ) -> None:
        """Sends 'no issues' email with correct subject."""
        licensing = MagicMock()
        licensing.mailfrom = "from@test.com"
        licensing.mailto = "to@test.com"
        mock_config.get_licensing_settings.return_value = licensing

        _send_no_issues_email(mock_config)

        mock_send.assert_called_once()
        call_kwargs = mock_send.call_args
        subject = call_kwargs.kwargs.get("subject") or call_kwargs[1].get("subject")
        body = call_kwargs.kwargs.get("body") or call_kwargs[1].get("body")
        assert "No licensing issues found" in subject
        assert "No licensing issues" in body

    @patch("pynetappfoundry.cli.commands.licenses.check.print_warning")
    def test_no_settings_skips(
        self,
        mock_warn: MagicMock,
        mock_config: MagicMock,
    ) -> None:
        """Skips email when licensing settings are not configured."""
        mock_config.get_licensing_settings.return_value = None

        _send_no_issues_email(mock_config)

        mock_warn.assert_called_once()


_CHECK = "pynetappfoundry.cli.commands.licenses.check"


class TestPrintIssue:
    """Tests for _print_issue."""

    @patch(f"{_CHECK}.print_warning")
    @patch(f"{_CHECK}.print_error")
    def test_negative_days_is_error(self, mock_err: MagicMock, mock_warn: MagicMock) -> None:
        _print_issue(
            {"cluster": "c1", "owner": "node1", "serial_number": "SN1", "days_checked": -3}
        )
        mock_err.assert_called_once_with("  c1 - node1 - SN1 has expired!")
        mock_warn.assert_not_called()

    @patch(f"{_CHECK}.print_warning")
    @patch(f"{_CHECK}.print_error")
    def test_positive_days_is_warning(self, mock_err: MagicMock, mock_warn: MagicMock) -> None:
        _print_issue({"cluster": "c1", "owner": "node1", "days_checked": 5})
        mock_warn.assert_called_once_with("  c1 - node1 - expires in 5 days")
        mock_err.assert_not_called()

    @patch(f"{_CHECK}.print_warning")
    @patch(f"{_CHECK}.print_error")
    def test_zero_days_is_warning(self, mock_err: MagicMock, mock_warn: MagicMock) -> None:
        _print_issue({"cluster": "c1", "owner": "node1", "days_checked": 0})
        mock_warn.assert_called_once_with("  c1 - node1 - expires in 0 days")
        mock_err.assert_not_called()

    @patch(f"{_CHECK}.print_warning")
    @patch(f"{_CHECK}.print_error")
    def test_negative_float_is_error(self, mock_err: MagicMock, mock_warn: MagicMock) -> None:
        _print_issue({"cluster": "c1", "owner": "n", "serial_number": "S", "days_checked": -1.5})
        mock_err.assert_called_once_with("  c1 - n - S has expired!")
        mock_warn.assert_not_called()

    @patch(f"{_CHECK}.print_warning")
    @patch(f"{_CHECK}.print_error")
    def test_missing_keys_default_to_unknown(
        self, mock_err: MagicMock, mock_warn: MagicMock
    ) -> None:
        _print_issue({"cluster": "c1"})
        mock_warn.assert_called_once_with("  c1 - Unknown - expires in Unknown days")
        mock_err.assert_not_called()

    @patch(f"{_CHECK}.print_warning")
    @patch(f"{_CHECK}.print_error")
    def test_expired_missing_owner_and_serial(
        self, mock_err: MagicMock, mock_warn: MagicMock
    ) -> None:
        _print_issue({"cluster": "c1", "days_checked": -1})
        mock_err.assert_called_once_with("  c1 - Unknown - Unknown has expired!")
        mock_warn.assert_not_called()

    @patch(f"{_CHECK}.print_warning")
    @patch(f"{_CHECK}.print_error")
    def test_non_numeric_days_is_warning(self, mock_err: MagicMock, mock_warn: MagicMock) -> None:
        _print_issue({"cluster": "c1", "owner": "n", "days_checked": "Unknown"})
        mock_warn.assert_called_once_with("  c1 - n - expires in Unknown days")
        mock_err.assert_not_called()


class TestCheckExitCode:
    """`licenses check` exits non-zero on unreadable clusters or a failed email (#1214)."""

    @staticmethod
    def _invoke(
        issues: list[dict[str, Any]],
        args: list[str],
        *,
        email_error: Exception | None = None,
    ) -> Any:
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.licenses.check import check

        config = MagicMock()
        config.get_clusters.return_value = {"c1": {"ip": "10.0.0.1"}}
        with (
            patch("pynetappfoundry.cli.decorators.Config", return_value=config),
            patch("pynetappfoundry.cli.decorators.setup_logger"),
            patch(f"{_CHECK}._check_cluster_licenses", return_value=issues),
            patch(f"{_CHECK}._send_license_email", side_effect=email_error) as mock_lic,
            patch(f"{_CHECK}._send_no_issues_email", side_effect=email_error) as mock_none,
        ):
            result = CliRunner().invoke(check, ["--all", *args], obj={})
        result.mock_license_email = mock_lic  # type: ignore[attr-defined]
        result.mock_no_issues_email = mock_none  # type: ignore[attr-defined]
        return result

    def test_unreadable_cluster_exits_nonzero(self) -> None:
        """An unreadable cluster fails the run and is not reported as a license issue."""
        result = self._invoke(
            [{"cluster": "c1", "error": "boom", "unreadable": True}], ["--no-send-email"]
        )
        assert result.exit_code == 1
        assert "c1" in result.output
        assert "Found 1 licensing issues" not in result.output

    def test_unreadable_cluster_sends_no_all_clear_email(self) -> None:
        """No 'No licensing issues' email goes out when a cluster could not be read."""
        result = self._invoke([{"cluster": "c1", "error": "boom", "unreadable": True}], [])
        assert result.exit_code == 1
        result.mock_no_issues_email.assert_not_called()

    def test_clean_run_exits_zero(self) -> None:
        """No issues and no failures exits 0."""
        result = self._invoke([], ["--no-send-email"])
        assert result.exit_code == 0

    def test_license_issue_alone_exits_zero(self) -> None:
        """A real license issue is reported but does not change the exit code."""
        issue = {"cluster": "c1", "owner": "n1", "days_checked": 5, "serial_number": "S"}
        result = self._invoke([issue], ["--no-send-email"])
        assert result.exit_code == 0

    def test_failed_license_email_exits_nonzero(self) -> None:
        """A failed send is printed and exits non-zero."""
        issue = {"cluster": "c1", "owner": "n1", "days_checked": 5, "serial_number": "S"}
        result = self._invoke([issue], [], email_error=OSError("smtp down"))
        assert result.exit_code == 1
        assert "smtp down" in result.output

    def test_failed_no_issues_email_exits_nonzero(self) -> None:
        """A failed 'no issues' send also exits non-zero."""
        result = self._invoke([], [], email_error=OSError("smtp down"))
        assert result.exit_code == 1
        assert "smtp down" in result.output


class TestEmailRaises:
    """The email helpers ask send_email to raise."""

    @patch(f"{_CHECK}.send_email")
    def test_helpers_pass_raise_on_error(
        self, mock_send: MagicMock, mock_config: MagicMock
    ) -> None:
        """Both helpers set raise_on_error=True."""
        licensing = MagicMock()
        licensing.mailfrom = "a@b.c"
        licensing.mailto = "d@e.f"
        mock_config.get_licensing_settings.return_value = licensing
        _send_license_email(mock_config, [])
        _send_no_issues_email(mock_config)
        assert all(c.kwargs["raise_on_error"] is True for c in mock_send.call_args_list)


class TestIssueRow:
    """``_issue_row`` maps a raw issue dict to machine-readable values (#1249)."""

    def test_expiring_license(self) -> None:
        expires = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
        row = _issue_row(
            {
                "cluster": "c1",
                "owner": "n1",
                "error": "Expiring license",
                "days_checked": 5,
                "serial_number": "9092-1",
                "expires": expires,
                "license_type": "ONTAP Cloud Capacity",
            }
        )
        assert row == (
            "c1",
            "n1",
            "Expiring license",
            "9092-1",
            "ONTAP Cloud Capacity",
            5,
            expires.isoformat(),
        )

    def test_expired_keeps_negative_one_days(self) -> None:
        row = _issue_row(
            {"cluster": "c1", "owner": "n1", "error": "Expiring license", "days_checked": -1}
        )
        assert row[5] == -1

    def test_no_license_sentinels_become_none(self) -> None:
        row = _issue_row(
            {
                "cluster": "c1",
                "node": "node1",
                "error": "No License",
                "days_checked": -1,
                "serial_number": -1,
                "expires": -1,
                "license_type": -1,
            }
        )
        assert row == ("c1", "node1", "No License", None, None, None, None)

    def test_could_not_get_licenses(self) -> None:
        row = _issue_row(
            {
                "cluster": "c1",
                "owner": "",
                "error": "Could not get licenses",
                "days_checked": -1,
                "serial_number": -1,
                "expires": -1,
                "license_type": -1,
            }
        )
        assert row == ("c1", None, "Could not get licenses", None, None, None, None)

    def test_synthetic_issue_without_error_keeps_days(self) -> None:
        assert _issue_row({"cluster": "c1", "days_checked": -1})[5] == -1


class TestCheckMachineOutput:
    """`licenses check --format json|csv` (#1249)."""

    _EXPIRES = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)

    def _issues(self) -> list[dict[str, Any]]:
        return [
            {
                "cluster": "c1",
                "owner": "n1",
                "error": "Expiring license",
                "days_checked": 5,
                "serial_number": "S1",
                "expires": self._EXPIRES,
                "license_type": "ONTAP BYOL",
            },
            {
                "cluster": "c1",
                "node": "n2",
                "error": "No License",
                "days_checked": -1,
                "serial_number": "S2",
                "expires": -1,
                "license_type": "None",
            },
        ]

    def test_json_rows_and_stderr_messages(self) -> None:
        result = TestCheckExitCode._invoke(self._issues(), ["--format", "json", "--no-send-email"])
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert data[0] == {
            "Cluster": "c1",
            "Node": "n1",
            "Issue": "Expiring license",
            "Serial #": "S1",
            "License Type": "ONTAP BYOL",
            "Days Left": 5,
            "Expires": self._EXPIRES.isoformat(),
        }
        assert data[1]["Days Left"] is None
        assert data[1]["Expires"] is None
        assert "Checking c1" in result.stderr
        assert "Found 2 licensing issues" in result.stderr
        assert "Checking" not in result.stdout

    def test_no_issues_writes_empty_list(self) -> None:
        result = TestCheckExitCode._invoke([], ["--format", "json", "--no-send-email"])
        assert result.exit_code == 0
        assert json.loads(result.stdout) == []
        assert "No licensing issues found" in result.stderr

    def test_csv_header(self) -> None:
        result = TestCheckExitCode._invoke([], ["--format", "csv", "--no-send-email"])
        assert result.stdout.splitlines()[0] == (
            "Cluster,Node,Issue,Serial #,License Type,Days Left,Expires"
        )

    def test_unreadable_cluster_still_writes_data_then_exits_1(self) -> None:
        issues = [*self._issues()[:1], {"cluster": "c2", "error": "boom", "unreadable": True}]
        result = TestCheckExitCode._invoke(issues, ["--format", "json", "--no-send-email"])
        assert result.exit_code == 1
        assert len(json.loads(result.stdout)) == 1

    def test_email_still_sent(self) -> None:
        issues = self._issues()
        result = TestCheckExitCode._invoke(issues, ["--format", "json"])
        assert result.exit_code == 0
        result.mock_license_email.assert_called_once()
        assert result.mock_license_email.call_args.args[1] == issues

    def test_email_failure_keeps_json_and_exits_1(self) -> None:
        result = TestCheckExitCode._invoke(
            self._issues(), ["--format", "json"], email_error=RuntimeError("smtp")
        )
        assert result.exit_code == 1
        assert len(json.loads(result.stdout)) == 2
