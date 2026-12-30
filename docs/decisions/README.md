---
title: Architecture Decision Records
description: Explain what an ADR is, the template-meta (9XXX) vs. project-level (0001+) numbering series, the ADR format, and how to create a new one with `doit adr_create`.
audience:
  - contributors
tags:
  - adr
---

# Architecture Decision Records

This directory contains Architecture Decision Records (ADRs) for the project.

## What is an ADR?

An ADR documents an architectural decision: what was decided and why. The detailed discussion and specification lives in the GitHub Issue; the ADR provides a summary with links.

## Two Series

All ADRs live in this single directory, but they follow a two-series numbering convention:

| Series | Prefix | Scope |
|--------|--------|-------|
| **Template-meta** | `9XXX` | Decisions about the template itself — tooling choices, workflows, and conventions inherited by every downstream project. Created with `doit adr_create --template`. |
| **Project-level** | `0001+` | Decisions made by this repository's owner about this project. Created with `doit adr_create`. |

Downstream projects spawned from `pyproject-template` inherit the 9XXX template ADRs via the clone. A downstream project can keep, delete, or supersede any template ADR with its own 0001-series ADR.

## ADR Format

ADRs use a simplified format:

```markdown
# ADR-NNNN: Title

## Status
Accepted

## Decision
Brief summary of what was decided.

## Rationale
Why this decision was made.

## Related Issues
- Issue #XX: Description

## Related Documentation
- [Relevant Doc](../path/to/doc.md)
```

See [adr-template.md](adr-template.md) for the template.

## Creating a New ADR

```bash
# Project-level ADR (0001-series) — interactive
doit adr_create --title="Your decision title"

# Project-level ADR — non-interactive
doit adr_create --title="Use Redis" --body="## Status\nAccepted\n..."
doit adr_create --title="Use Redis" --body-file=adr.md

# Template-meta ADR (9XXX-series) — add --template
doit adr_create --title="Use some tool" --template
doit adr_create --title="Use some tool" --template --body-file=adr.md
```

Use `--template` when the decision is about the template's own tooling, workflow, or conventions (something every downstream project will inherit). Use the default (project-level) for decisions specific to this project.

`doit adr_create` also adds the ADR to the Index below and to the `mkdocs.yml` nav, or prints a reminder
naming the file it could not edit. The nav label is `ADR-NNNN <title>`; shorten it by hand if you like.

## When to Create an ADR

Create an ADR when:
- Introducing a new tool, framework, or library
- Changing development workflow or processes
- Making decisions that affect project architecture

The Issue contains the full discussion; the ADR summarizes the outcome.

## ADR Statuses

- **Accepted**: Decision is in effect
- **Deprecated**: No longer relevant (kept for history)
- **Superseded**: Replaced by a newer ADR

## Index

### Template-meta ADRs (9XXX)

| ADR | Title | Status |
|-----|-------|--------|
| [9001](9001-use-uv-for-package-management.md) | Use uv for package management | Accepted |
| [9002](9002-use-doit-for-task-automation.md) | Use doit for task automation | Accepted |
| [9003](9003-use-ruff-for-linting-and-formatting.md) | Use ruff for linting and formatting | Accepted |
| [9004](9004-auto-discover-doit-tasks.md) | Auto-discover doit tasks from modules | Accepted |
| [9005](9005-ai-agent-command-restrictions.md) | AI agent command restrictions via hooks | Accepted |
| [9006](9006-merge-gate-workflow.md) | Merge-gate workflow requiring ready-to-merge label | Accepted |
| [9007](9007-use-mypy-for-type-checking.md) | Use mypy for static type checking | Accepted |
| [9008](9008-pr-based-development-workflow.md) | PR-based development workflow | Accepted |
| [9009](9009-use-pre-commit-hooks-for-quality-gates.md) | Use pre-commit hooks for quality gates | Accepted |
| [9010](9010-use-conventional-commits-format.md) | Use conventional commits format | Accepted |
| [9011](9011-use-pytest-for-testing.md) | Use pytest for testing | Accepted |
| [9012](9012-use-mkdocs-with-material-theme-for-documentation.md) | Use mkdocs with Material theme for documentation | Accepted |
| [9013](9013-python-version-support-policy.md) | Python version support policy with bookend CI strategy | Accepted |
| [9014](9014-use-click-for-application-cli.md) | Use click for application CLI | Accepted |
| [9015](9015-install-tools-framework-archive-extraction-and-custom-urls.md) | install_tools framework: archive extraction and custom URLs | Accepted |
| [9016](9016-unify-adr-directories.md) | Unify ADR directories under docs/decisions | Accepted |
| [9017](9017-template-tooling-and-its-tests-are-template-owned.md) | Template tooling and its tests are template-owned | Accepted |
| [9018](9018-agentsmd-carries-only-shared-always-on-instructions.md) | AGENTS.md carries only shared, always-on instructions | Accepted |
| [9019](9019-the-dangerous-command-hook-is-a-guardrail-not-a-security-boundary.md) | The dangerous-command hook is a guardrail, not a security boundary | Accepted |
| [9020](9020-a-template-version-is-a-commit-sha.md) | A template version is a commit SHA | Accepted |
| [9021](9021-a-pr-may-target-the-unmerged-branch-it-builds-on.md) | A PR may target the unmerged branch it builds on | Accepted |
| [9022](9022-worktrees-live-in-worktrees-each-with-its-own-environment.md) | Worktrees live in worktrees/, each with its own environment | Accepted |
| [9023](9023-shared-workflow-skills-live-in-agents-skills-generated-for-claude.md) | Shared workflow skills live once in .agents/skills/ and are generated for Claude | Accepted |
| [9024](9024-one-implement-issue-skill-takes-an-issue-to-a-green-pr.md) | One implement-issue skill takes an issue to a green PR | Accepted |
| [9025](9025-delegated-agents-receive-github-data-from-the-host-and-run-without-network.md) | Delegated agents receive GitHub data from the host and run without network | Accepted |
| [9031](9031-a-project-adds-rebuildable-names-for-worktree-removal-in-pyprojecttoml.md) | A project adds rebuildable names for worktree removal in pyproject.toml | Accepted |
| [9032](9032-doit-test-divides-xdist-workers-among-the-users-live-test-runs.md) | doit code_test divides xdist workers among the user's live test runs | Accepted |
| [9033](9033-doit-task-names-lead-with-the-target-they-act-on.md) | doit task names lead with the target they act on | Accepted |
| [9034](9034-managed-repository-settings-live-in-one-versioned-file.md) | Managed repository settings live in one versioned file | Accepted |
| [9035](9035-the-recorded-template-commit-is-the-base-of-a-three-way-sync-check.md) | The recorded template commit is the base of a three-way sync check | Accepted |

### Project-level ADRs (0001+)

| ADR | Title | Status |
|-----|-------|--------|
| [0001](0001-use-sqlite-for-cluster-metadata-caching.md) | Use SQLite for cluster metadata caching | Accepted, amended by #1352 |
| [0002](0002-track-smb-client-impact-azure-maintenance.md) | Track SMB client impact during Azure maintenance | Accepted |
| [0003](0003-use-base-sqlitedb-class-with-version-based-migrations.md) | Use base SQLiteDB class with version-based migrations | Accepted |
| [0004](0004-declarative-field-mapping-framework.md) | Declarative field mapping framework for ONTAP collection | Accepted, amended by #1352 |
| [0005](0005-uuid-index-for-cache-cross-references.md) | UUID index for cache cross-references | Superseded |
| [0006](0006-generalize-field-mapping-for-multi-api.md) | Generalize field mapping framework for multi-API data collection | Accepted |
| [0007](0007-url-tree-model-registry.md) | Deep URL-tree structure with automatic model and mapping discovery | Accepted |
| [0008](0008-openapi-codegen-for-model-generation.md) | OpenAPI codegen for model and mapping generation | Accepted |
| [0009](0009-sql-table-storage.md) | Per-Model SQL Table Storage for Cache Layer | Accepted |
| [0010](0010-clusterentry-and-namespace-access-pattern.md) | ClusterEntry and namespace access pattern | Accepted |
| [0011](0011-nested-models-to-replace-flat-model-pattern.md) | Nested models to replace flat model pattern | Accepted, amended by #1352 |
| [0012](0012-unified-datasource-accessor.md) | Unified DataSource Accessor for All Cluster Reads | Superseded |
| [0013](0013-datasource-as-a-thin-facade-over-the-collector.md) | DataSource as a Thin Facade Over the Collector | Proposed |
| [0014](0014-parallel-cluster-refresh.md) | Parallel Cluster Refresh | Accepted, amended by #1352 |
| [0015](0015-dii-backend-live-only-bare-array-envelope-offsetlimit-pagination.md) | DII backend: live-only, bare-array envelope, offset/limit pagination | Accepted |
| [0016](0016-pr-based-release-is-the-only-supported-flow.md) | PR-based release is the only supported flow | Accepted |
| [0017](0017-where-expressions-are-cache-only-rationale.md) | where-expressions are cache-only (rationale) | Accepted |
| [0018](0018-cache-schema-versioning-and-backward-compatibility-policy.md) | Cache schema versioning and backward-compatibility policy | Accepted |
| [0019](0019-console-runtime-client-architecture-org-scoped-access-and-per-token-type-wrapper-isolation.md) | Console runtime client architecture: org-scoped access and per-token-type wrapper isolation | Accepted |
| [0020](0020-label-nf-cache-query-wildcard-results-with-their-source-item.md) | Label nf cache query wildcard results with their source item | Accepted |
| [0021](0021-collect-cli-only-ontap-data-through-the-private-cli-rest-passthrough.md) | Collect CLI-only ONTAP data through the private CLI REST passthrough | Accepted |
| [0022](0022-one-cli-error-exit-convention-raise-clierror.md) | One CLI error-exit convention: raise CliError | Accepted |
| [0023](0023-register-cache-mappings-lazily-from-a-generated-index.md) | Register cache mappings lazily from a generated index | Accepted |
| [0024](0024-generated-models-carry-only-api-data-computed-values-live-in-separate-hand-written-models.md) | Generated models carry only API data; computed values live in separate hand-written models | Accepted |
| [0025](0025-pin-ontap-ssh-host-keys-and-tls-certificate-fingerprints-on-first-use.md) | Pin ONTAP SSH host keys and TLS certificate fingerprints on first use | Accepted |
| [0026](0026-aiqum-backend-is-live-only-and-reads-the-hal-records-envelope.md) | AIQUM backend caches collected collections and reads the HAL records envelope | Accepted, amended by #1055, #1303, #1352 |
| [0027](0027-occm-backend-is-live-only-and-delegates-to-the-typed-console-agent-ops.md) | OCCM backend is live-only and delegates to the typed Console agent ops | Accepted, amended by #1352 |
| [0028](0028-scope-directories-partition-the-config-dir-with-per-scope-credentials-thresholds-and-console-account.md) | Scope directories partition the config dir with per-scope credentials, thresholds and Console account | Accepted, amended by #1081, #1089 |
| [0029](0029-console-discovery-walks-scope-accounts-and-merges-hand-written-spec-fragments.md) | Console discovery walks scope accounts and merges hand-written spec fragments | Accepted |
| [0030](0030-occm-cache-is-discovery-driven-and-maps-working-environments-to-agents.md) | OCCM cache is discovery-driven and maps working environments to agents | Accepted, amended by #1352 |
| [0031](0031-one-command-stores-every-sops-secret-and-encrypt-value-is-removed.md) | One command stores every SOPS secret and encrypt-value is removed | Accepted |
| [0032](0032-cross-cache-cluster-resolution-is-uuid-first-with-a-name-fallback-over-one-linking-table.md) | Cross-cache cluster resolution is UUID-first with a name fallback over one linking table | Accepted |
| [0033](0033-reports-read-cloud-details-from-the-occm-cache-first-with-a-whole-record-cli-fallback.md) | Reports read cloud details from the OCCM cache first with a whole-record CLI fallback | Accepted |
| [0034](0034-config-checks-are-shared-static-functions-returning-structured-results.md) | Config checks are shared static functions returning structured results | Accepted |
| [0035](0035-nf-doctor-runs-static-environment-and-read-only-live-checks-with-fix-hints.md) | nf doctor runs static, environment and read-only live checks with fix hints | Accepted, amended by #1352 |
| [0036](0036-digital-advisor-client-is-a-read-only-graphql-client-with-rotating-refresh-token-write-back.md) | Digital Advisor client is a read-only GraphQL client with rotating refresh-token write-back | Accepted |
| [0037](0037-digital-advisor-backend-is-live-only-and-generates-curated-graphql-selections-from-its-models.md) | Digital Advisor backend is live-only and generates curated GraphQL selections from its models | Accepted |
| [0038](0038-nf-config-download-spec-fetches-the-committed-api-specs-of-the-installed-release.md) | nf config download-spec fetches the committed API specs of the installed release | Accepted |
| [0039](0039-dii-writes-use-a-separate-read-write-key-client-and-extend-mutation.md) | DII writes use a separate read-write key client and extend Mutation | Accepted, amended by #1185, #1184 |
| [0040](0040-split-cluster-data-commands-out-of-nf-cache-into-nf-data.md) | Split cluster data commands out of nf cache into nf data | Accepted, amended by #1352 |
| [0041](0041-group-cluster-cache-commands-under-nf-cache-cluster.md) | Group cluster cache commands under nf cache cluster | Accepted |
| [0042](0042-one-cluster-selector-for-every-multi-cluster-command.md) | One cluster selector for every multi-cluster command | Accepted |
| [0043](0043-shared-format-and-output-options-for-commands-that-print-data.md) | Shared --format and --output options for commands that print data | Accepted |
| [0044](0044-cli-commands-are-noun-groups-with-verb-subcommands-named-for-what-they-do.md) | CLI commands are noun groups with verb subcommands named for what they do | Accepted |
| [0045](0045-report-data-building-lives-in-a-library-reports-package-with-one-cache-backed-cluster-platform-answer.md) | Report data-building lives in a library reports package with one cache-backed cluster platform answer | Accepted |
| [0046](0046-import-heavy-modules-lazily-with-explicit-lazy-keywords.md) | Import heavy modules lazily with explicit lazy keywords | Accepted |
