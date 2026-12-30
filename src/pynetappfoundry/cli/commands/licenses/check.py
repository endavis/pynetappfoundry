"""Check clusters for licensing issues."""

from __future__ import annotations

import html
from datetime import UTC, datetime
from typing import Any

import click

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.options import allow_partial_option, cluster_selector, output_options
lazy from pynetappfoundry.cli.errors import EXIT_FAILED, CliError, all_failed, raise_or_accept
lazy from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_csv, write_json
lazy from pynetappfoundry.cli.utils import print_error, print_info, print_warning
lazy from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
lazy from pynetappfoundry.core.cluster_platform import SHORT_CHECK_LICENSE_TYPES
lazy from pynetappfoundry.core.cluster_platform import license_type as _license_type
lazy from pynetappfoundry.core.config import Config
lazy from pynetappfoundry.core.models import ClusterConfig
lazy from pynetappfoundry.query import QuerySet
lazy from pynetappfoundry.utils.email import send_email

ERROR_NO_LICENSE = "No License"
ERROR_NO_LICENSES_LISTED = "Could not get licenses"

CHECK_COLUMNS = (
    "Cluster",
    "Node",
    "Issue",
    "Serial #",
    "License Type",
    "Days Left",
    "Expires",
)


def _issue_row(issue: dict[str, Any]) -> tuple[Any, ...]:
    """Build a raw machine-readable row for one license issue.

    ``-1`` is a placeholder for "not applicable" in ``serial_number``,
    ``license_type`` and ``expires``. For ``days_checked`` it is a real value
    only on an "Expiring license" issue (or one with no ``error``).
    """

    def real(value: Any) -> Any:
        return None if value == -1 else value

    error = issue.get("error")
    days = issue.get("days_checked")
    if days == -1 and error is not None and error != "Expiring license":
        days = None
    expires = real(issue.get("expires"))
    if isinstance(expires, datetime):
        expires = expires.isoformat()
    return (
        issue.get("cluster"),
        issue.get("owner") or issue.get("node") or None,
        error,
        real(issue.get("serial_number")),
        real(issue.get("license_type")),
        days,
        expires,
    )


@click.command()
@cluster_selector()
@output_options("table", "json", "csv")
@click.option(
    "--send-email/--no-send-email",
    "send_email_flag",
    default=True,
    help="Send email notification (default: True).",
)
@allow_partial_option()
@with_config("License check failed")
def check(
    config: Config,
    clusters: dict[str, dict[str, Any]],
    output: OutputSpec,
    send_email_flag: bool = True,
    allow_partial: bool = False,
) -> None:
    """Check clusters for licensing issues.

    Examines all clusters for license expiration and missing licenses,
    optionally sending email notifications. Use --format json or csv to print
    the issues for scripting (messages go to stderr, and email is unchanged).

    With --allow-partial, a run in which some clusters could not be read exits 0;
    the gaps are still named on stderr. A run in which every cluster failed, or in
    which the notification email was not sent, still exits 1.
    """
    license_issues: list[dict[str, Any]] = []
    unreadable: list[str] = []

    for name, details in clusters.items():
        print_info(f"Checking {name}...")
        for issue in _check_cluster_licenses(name, details, config):
            if issue.get("unreadable"):
                unreadable.append(name)
            else:
                license_issues.append(issue)

    if output.is_machine:
        rows = [_issue_row(issue) for issue in license_issues]
        if output.format is OutputFormat.CSV:
            write_csv(output, CHECK_COLUMNS, rows)
        else:
            write_json(output, [dict(zip(CHECK_COLUMNS, r, strict=True)) for r in rows], indent=2)

    email_error: Exception | None = None
    try:
        if license_issues:
            print_warning(f"Found {len(license_issues)} licensing issues:")
            if not output.is_machine:
                for issue in license_issues:
                    _print_issue(issue)
            if send_email_flag:
                _send_license_email(config, license_issues)
        elif not unreadable:
            print_info("No licensing issues found.")
            if send_email_flag:
                _send_no_issues_email(config)
    except Exception as e:
        email_error = e
        print_error(f"Could not send the notification email: {e}")

    problems: list[str] = []
    if unreadable:
        problems.append(f"could not read {len(unreadable)} cluster(s): {', '.join(unreadable)}")
    if email_error is not None:
        problems.append("the notification email was not sent")
    if problems:
        error = CliError(
            f"License check incomplete: {'; '.join(problems)}",
            exit_code=EXIT_FAILED,
            exc=email_error,
            stderr=True,
        )
        raise_or_accept(
            error,
            accept=allow_partial
            and email_error is None
            and not all_failed(unreadable, len(clusters)),
        )


def _check_cluster_licenses(
    name: str,
    details: dict[str, Any],
    config: Config,
) -> list[dict[str, Any]]:
    """Check a single cluster for license issues."""
    from pynetappfoundry.models.ontap.cluster.licensing.licenses import (
        OntapLicensePackageResponse,
    )
    from pynetappfoundry.models.ontap.cluster.nodes import OntapNodeResponse

    issues: list[dict[str, Any]] = []
    days_to_check = 30
    current_time = datetime.now(UTC)

    try:
        cluster_config = ClusterConfig(**details)
        client = ONTAPAPIClient(cluster=cluster_config, config=config)

        packages: list[OntapLicensePackageResponse] = QuerySet(
            OntapLicensePackageResponse, client, config=config
        ).all()

        nodes_response: list[OntapNodeResponse] = QuerySet(
            OntapNodeResponse, client, config=config
        ).all()

        nodes_data: dict[str, dict[str, Any]] = {}
        for node in nodes_response:
            nodes_data[node.name] = {
                "serial_number": node.serial_number,
                "has_license": False,
            }

        if not packages:
            issues.append(
                {
                    "cluster": name,
                    "owner": "",
                    "error": ERROR_NO_LICENSES_LISTED,
                    "days_checked": -1,
                    "serial_number": -1,
                    "expires": -1,
                    "license_type": -1,
                }
            )
            return issues

        for pkg in packages:
            for lic in pkg.licenses:
                serial_number = lic.serial_number
                license_type = _license_type(serial_number)
                days_check = 13 if license_type in SHORT_CHECK_LICENSE_TYPES else days_to_check

                owner = lic.owner or "none"
                if owner in nodes_data:
                    nodes_data[owner]["has_license"] = True
                    nodes_data[owner]["license_type"] = license_type

                if lic.expiry_time and owner != "none":
                    expiry_time = datetime.fromisoformat(lic.expiry_time)
                    delta = expiry_time - current_time
                    days_difference = delta.days

                    if days_difference < days_check:
                        issues.append(
                            {
                                "cluster": name,
                                "owner": owner,
                                "error": "Expiring license",
                                "days_checked": days_difference,
                                "serial_number": serial_number,
                                "expires": expiry_time,
                                "license_type": license_type,
                            }
                        )

        # Check for nodes without licenses
        for node_name, node_data in nodes_data.items():
            if not node_data.get("has_license", False):
                issues.append(
                    {
                        "cluster": name,
                        "node": node_name,
                        "error": ERROR_NO_LICENSE,
                        "days_checked": -1,
                        "serial_number": node_data.get("serial_number", "Unknown"),
                        "expires": -1,
                        "license_type": "None",
                    }
                )

    except Exception as e:
        print_error(f"Could not retrieve licenses for {name}: {e}")
        issues.append(
            {
                "cluster": name,
                "error": str(e),
                "unreadable": True,
            }
        )

    return issues


def _real(value: Any) -> str | None:
    """Return ``value`` as text, or None for a missing or sentinel (None, -1, "") value."""
    if value is None or value == "" or (not isinstance(value, bool) and value == -1):
        return None
    return str(value)


def _plural_days(days: Any) -> str:
    """Format a day count with the correct singular or plural noun."""
    return f"{days} day" if isinstance(days, (int, float)) and days == 1 else f"{days} days"


def _issue_summary(issue: dict[str, Any], *, detailed: bool = False) -> tuple[str, str]:
    """Describe a license issue as ``(severity, plain text)``.

    Severity is ``"error"`` or ``"warning"``. The kind is chosen from the
    ``error`` field, never from a sentinel value: ``days_checked == -1`` is also
    what a real license that expired less than a day ago reports. ``detailed``
    adds the license type and expiry date used by the email body. The text is
    not escaped.
    """
    cluster = _real(issue.get("cluster")) or "Unknown"
    owner = _real(issue.get("owner")) or _real(issue.get("node")) or "Unknown"
    serial = _real(issue.get("serial_number"))
    error = issue.get("error")

    if error == ERROR_NO_LICENSE:
        who = f"{cluster} - {owner}" + (f" - {serial}" if serial else "")
        return "error", f"{who} has no license"
    if error == ERROR_NO_LICENSES_LISTED:
        return "error", f"{cluster} - licenses could not be listed"

    days = issue.get("days_checked", "Unknown")
    serial_text = serial or "Unknown"
    expired = isinstance(days, (int, float)) and days < 0
    if detailed:
        license_type = _real(issue.get("license_type")) or "Unknown"
        expires = issue.get("expires", "Unknown")
        if isinstance(expires, datetime):
            expires_str = expires.strftime("%Y-%m-%d")
        else:
            expires_str = _real(expires) or "Unknown"
        head = f"{cluster} - {owner} - {serial_text} - {license_type}"
        if expired:
            ago = _plural_days(abs(days))
            return "error", f"{head} has expired {ago} ago on {expires_str}!"
        return "warning", f"{head} expires in {_plural_days(days)} on {expires_str}."
    if expired:
        return "error", f"{cluster} - {owner} - {serial_text} has expired!"
    return "warning", f"{cluster} - {owner} - expires in {_plural_days(days)}"


def _print_issue(issue: dict[str, Any]) -> None:
    """Print a license issue."""
    severity, text = _issue_summary(issue)
    if severity == "error":
        print_error(f"  {text}")
    else:
        print_warning(f"  {text}")


def _build_styled_html(issues: list[dict[str, Any]]) -> str:
    """Build styled HTML email body for license issues.

    Args:
        issues: List of license issue dicts.

    Returns:
        Styled HTML string.
    """
    html_parts: list[str] = [
        "<html>",
        "<head>",
        "    <style>",
        "    .red-white {",
        "        background-color: red;",
        "        color: white;",
        "        padding: 5px;",
        "        font-weight: bold;",
        "    }",
        "    .yellow-black {",
        "        background-color: yellow;",
        "        color: black;",
        "        padding: 5px;",
        "        font-weight: bold;",
        "    }",
        "    </style>",
        "</head>",
        "<body>",
        "    <p>The following licenses should be checked</p>",
    ]

    for issue in issues:
        severity, text = _issue_summary(issue, detailed=True)
        css_class = "red-white" if severity == "error" else "yellow-black"
        html_parts.append(f"    <p class='{css_class}'>{html.escape(text)}</p>")

    html_parts.extend(["</body>", "</html>"])

    return "\n".join(html_parts)


def _send_license_email(
    config: Config,
    issues: list[dict[str, Any]],
) -> None:
    """Send email about license issues."""
    licensing_settings = config.get_licensing_settings()

    if not licensing_settings:
        print_warning("Email settings not configured, skipping notification")
        return

    html_body = _build_styled_html(issues)

    send_email(
        config,
        subject=f"{datetime.now().date()} : Licensing issues found",
        body=html_body,
        body_type="html",
        mailfrom=licensing_settings.mailfrom,
        mailto=licensing_settings.mailto,
        high_priority=True,
        raise_on_error=True,
    )


def _send_no_issues_email(config: Config) -> None:
    """Send email when no licensing issues are found."""
    licensing_settings = config.get_licensing_settings()

    if not licensing_settings:
        print_warning("Email settings not configured, skipping notification")
        return

    send_email(
        config,
        subject=f"{datetime.now().date()} : No licensing issues found",
        body="No licensing issues",
        body_type="html",
        mailfrom=licensing_settings.mailfrom,
        mailto=licensing_settings.mailto,
        raise_on_error=True,
    )
