"""Compliance check data models.

Defines the Pydantic models used to represent compliance rules,
per-cluster overrides, and check results.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

Severity = Literal["info", "warning", "error"]

RuleErrorStage = Literal["load", "override", "merge", "query", "completeness"]


class ComplianceRule(BaseModel):
    """A single compliance rule definition.

    Unknown fields are rejected so a typo is reported, not ignored.

    Attributes:
        name: Rule identifier (key from TOML config).
        description: Human-readable description of the rule.
        model: Cache model path (e.g. ``"storage.volumes"``).
        where: Filter expression for the query engine.
        severity: Severity level (``"info"``, ``"warning"``, ``"error"``).
        enabled: Whether the rule is active.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    model: str
    where: str
    severity: Severity = "warning"
    enabled: bool = True


class ClusterComplianceOverride(BaseModel):
    """Per-cluster override for a compliance rule.

    All fields are optional; only non-None values override the global rule.

    Attributes:
        enabled: Override enabled state.
        description: Override description.
        model: Override model path.
        where: Override filter expression.
        severity: Override severity level.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    description: str | None = None
    model: str | None = None
    where: str | None = None
    severity: Severity | None = None


class ComplianceResult(BaseModel):
    """Result of a single compliance check against one cluster.

    Attributes:
        rule_name: Name of the rule that was violated.
        description: Rule description.
        model: Cache model path that was queried.
        severity: Severity of the violation.
        cluster_name: Name of the cluster checked.
        match_count: Number of matching (violating) records.
        matches: List of model dicts representing violations.
    """

    rule_name: str
    description: str
    model: str
    severity: Severity
    cluster_name: str
    match_count: int
    matches: list[dict[str, Any]]


class ComplianceRuleError(BaseModel):
    """A compliance rule that was skipped or failed, with the reason.

    Attributes:
        rule_name: Name of the rule (table key) that failed.
        cluster_name: Cluster the failure applies to, or None for global rules.
        stage: Where the failure happened: ``"load"`` (global rule),
            ``"override"`` (cluster override), ``"merge"`` (override applied
            to a rule), ``"query"`` (rule execution) or ``"completeness"`` (the
            rule ran, but the data of its model is not known to be complete).
        message: Human-readable reason.
    """

    rule_name: str
    cluster_name: str | None = None
    stage: RuleErrorStage
    message: str
