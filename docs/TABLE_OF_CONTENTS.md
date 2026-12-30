# All Documents

Complete index of all documentation, organized by audience and as a full alphabetical list.

> These lists are auto-generated from document frontmatter.
> Run `python tools/generate_doc_toc.py` to update.

## By Audience

### For Users
<!-- BEGIN:audience=users -->
- [Add an ONTAP Cluster and Validate It](how-to/add-ontap-cluster.md) - Add a cluster to the inventory, store its credentials, and check the connection with nf doctor
- [AIQUM API](usage/aiqum-api.md) - Call Active IQ Unified Manager with AIQUMAPIClient
- [API Examples](examples/api.md) - Detailed Python API usage examples
- [API Reference](reference/api.md) - Python API documentation
- [Basic Usage](usage/basics.md) - Getting started with pynetappfoundry
- [Cache System](reference/cache.md) - Architecture, storage layout, lazy loading, and CLI for the cluster metadata cache
- [Check Recent Events by Severity](how-to/check-events.md) - Pull EMS events from your ONTAP clusters, filter by severity or event name, and read them from a CSV file
- [CLI Guide](usage/cli.md) - The nf command-line interface, its module layout, and how to extend it
- [CLI Reference](reference/cli.md) - Command-line interface documentation
- [Cluster Resolver](usage/cluster-resolver.md) - Find one ONTAP cluster in the ONTAP, AIQUM and OCCM caches and read what each holds, from the caches alone
- [Compliance Checks](usage/compliance-checks.md) - Configure and run config-driven compliance checks against cached cluster metadata
- [Configuration Guide](getting-started/configuration.md) - Set up a config directory and each API (ONTAP, AIQUM, DII, Console) from a fresh install
- [Configuration Schema Reference](reference/config-schema.md) - Complete reference for pynetappfoundry TOML configuration files
- [Console](usage/console.md) - Call the NetApp Console (BlueXP) SaaS API with ConsoleAPIClient and the org-scoped Console facade
- [Console Agent](usage/console-agent.md) - Manage on-prem working environments through a Console agent with ConsoleAgentClient
- [DataSource](usage/data-source.md) - Unified entry point for reading cluster data from cache or live API
- [Diagnose a Failing Setup with nf doctor](how-to/diagnose-with-doctor.md) - Run nf doctor, read each check section, and fix the common failures from the hint under them
- [Digital Advisor API](usage/digital-advisor-api.md) - Query Active IQ Digital Advisor with DigitalAdvisorAPIClient
- [Doit Tasks Reference](development/doit-tasks-reference.md) - Complete reference for all doit automation tasks
- [Fill the Cache and Query It](how-to/fill-and-query-cache.md) - Fill the local cluster cache, check how fresh it is, and read single fields from it for one cluster or many
- [Find Expiring Licenses and Export Them to CSV](how-to/check-licenses.md) - List the licenses on your ONTAP clusters, export them to CSV, and check for expiring or missing licenses with an optional email
- [GitHub Repository Settings](development/github-repository-settings.md) - Complete reference for all GitHub repository settings the template expects
- [How-to Guides](how-to/index.md) - Task-oriented guides that take you from a goal to a working, verified setup
- [Installation Guide](getting-started/installation.md) - How to install and set up your project
- [Keeping Up to Date](template/updates.md) - Stay in sync with improvements to the pyproject-template
- [Migration Guide](template/migration.md) - Migrate existing Python projects to use this template
- [New Project Setup](template/new-project.md) - Create a new Python project from this template
- [ONTAP Access Patterns](usage/ontap-access-patterns.md) - Guide to choosing between the three ONTAP access methods
- [pynetappfoundry Documentation](index.md) - ONTAP administration library and CLI tools
- [Query Layer](usage/query-layer.md) - Guide to the REST query layer (QuerySet, Query, Mutation for ONTAP and DII writes, JobTracker, related, realtime)
- [Report Cloud Details](usage/report-cloud-details.md) - How the inventory and HTML reports take cloud provider details from the OCCM cache, when they fall back to the ONTAP CLI path, and the Console links (including System Manager) they add
- [Report Data Layer](usage/report-data.md) - Where the data behind the html, inventory and space-usage reports is built, how to call it without rendering, and the one shared cluster platform and license type answer
- [Run Compliance Checks Against Your Fleet](how-to/run-compliance-checks.md) - Write compliance rules, run them against the cached cluster metadata with nf data compliance, and read the results and exit codes
- [Run nf Unattended](how-to/run-unattended.md) - Run nf commands from cron or a systemd timer, with the config directory, the SOPS age key, logs and exit codes set up for a scheduled job
- [Script Against the Python API](how-to/script-python-api.md) - Load the config in Python, find clusters, read cached cluster data through ClusterEntry.ontap, and query with DataSource
- [Set Up a Config Directory and SOPS Secrets](how-to/sops-secrets.md) - Create the config directory, generate an age key and store credentials encrypted with SOPS
- [Set Up AIQUM](how-to/setup-aiqum.md) - Add Active IQ Unified Manager instances, store their credentials, and check the connection
- [Set Up Console and Its Agents](how-to/setup-console.md) - Configure a Console (BlueXP) account at the root or per scope, add its agents, and check them with nf doctor
- [Set Up Digital Advisor](how-to/setup-digital-advisor.md) - Store a Digital Advisor personal access token or refresh token, and check that it works
- [Set Up the DII API](how-to/setup-dii.md) - Connect to Data Infrastructure Insights with a read-only token, add tenants, and add the optional read-write key
- [Template Management](template/manage.md) - Unified interface for creating projects, checking updates, and syncing
- [Template Tools Reference](template/tools-reference.md) - Complete reference for all template tools in tools/pyproject_template/
- [Use Scopes to Separate Environments](how-to/use-scopes.md) - Split the config directory into scopes, each with its own inventory, credentials and thresholds, and check one scope at a time
- [Using This Template](template/index.md) - Overview of using pyproject-template for your Python projects
<!-- END:audience=users -->

### For Contributors
<!-- BEGIN:audience=contributors -->
- [Add a Feature: End-to-End Walkthrough](examples/add-a-feature.md) - Step-by-step example of adding a module, CLI subcommand, tests, and docs to the project
- [Adding a New API Backend](development/adding-backends.md) - Developer guide for extending the DataSource framework with new API backends
- [ADR-0001: Use SQLite for cluster metadata caching](decisions/0001-use-sqlite-for-cluster-metadata-caching.md) - Use SQLite as the storage backend for caching ONTAP cluster metadata, refreshed manually via `nf cache refresh`.
- [ADR-0002: Track SMB Client Impact During Azure Maintenance Events](decisions/0002-track-smb-client-impact-azure-maintenance.md) - Extend Azure maintenance event tracking to capture SMB client impact metrics -- LIF failover timing, CIFS transition time, CIFS Witness notifications, and aggregate giveback -- during CVO HA failover events.
- [ADR-0003: Use base SQLiteDB class with version-based migrations](decisions/0003-use-base-sqlitedb-class-with-version-based-migrations.md) - Create a base SQLiteDB class, inherited by all SQLite database classes, that provides schema-version tracking and convention-based `_upgrade_to_v{N}` migration methods.
- [ADR-0004: Declarative field mapping framework for ONTAP collection](decisions/0004-declarative-field-mapping-framework.md) - Use a declarative field mapping framework (FieldMapping/TypeMapping) and generic parser functions to map ONTAP REST API and CLI responses to cache models, replacing hand-written per-type parsing methods.
- [ADR-0005: UUID index for cache cross-references](decisions/0005-uuid-index-for-cache-cross-references.md) - Add a cached `uuid_index` property on `CachedClusterMetadata` that builds a flat UUID-to-object index across all cached model types for O(1) cross-reference lookups.
- [ADR-0006: Generalize field mapping framework for multi-API data collection](decisions/0006-generalize-field-mapping-for-multi-api.md) - Extend the declarative field mapping framework from ONTAP-only to multi-API by adding a configurable records path, an `api_type` tag, and an optional CLI command on `TypeMapping`.
- [ADR-0007: Deep URL-tree structure with automatic model and mapping discovery](decisions/0007-url-tree-model-registry.md) - Restructure the cache module into a deep directory tree mirroring ONTAP REST API URL paths, with co-located models and mappings auto-registered in a `ModelRegistry` singleton.
- [ADR-0008: OpenAPI codegen for model and mapping generation](decisions/0008-openapi-codegen-for-model-generation.md) - Build a codegen tool that parses OpenAPI 3.0 specs to generate Pydantic model classes, FieldMapping/TypeMapping declarations, and TOML config overlays, with its own `$ref` resolution rather than `datamodel-code-generator`.
- [ADR-0009: Per-Model SQL Table Storage for Cache Layer](decisions/0009-sql-table-storage.md) - Replace the single JSON-blob cache storage table with per-model SQL tables generated from Pydantic model field definitions, enabling SQL-level queries and per-field updates.
- [ADR-0010: ClusterEntry and namespace access pattern](decisions/0010-clusterentry-and-namespace-access-pattern.md) - Replace eager cache enrichment in `Config.__init__()` with `ClusterEntry`, a dict-like wrapper exposing lazy, namespaced `@cached_property` accessors for cached API metadata.
- [ADR-0011: Nested models to replace flat model pattern](decisions/0011-nested-models-to-replace-flat-model-pattern.md) - Replace flat Pydantic model field naming with nested models that mirror the ONTAP API's nested structure, moving flattening to a dedicated adapter at the cache boundary.
- [ADR-0012: Unified DataSource Accessor for All Cluster Reads](decisions/0012-unified-datasource-accessor.md) - Introduce `DataSource` as the single accessor unifying the project's four divergent cluster-read paths, with per-call source override and a backend registry keyed by API type (superseded by ADR-0013).
- [ADR-0013: DataSource as a Thin Facade Over the Collector](decisions/0013-datasource-as-a-thin-facade-over-the-collector.md) - Revise ADR-0012's implementation so `OntapBackend` becomes a thin delegate over the metadata collector's fetch logic, with the cache treated as a single-point-in-time snapshot that live fetches never persist into.
- [ADR-0014: Parallel Cluster Refresh](decisions/0014-parallel-cluster-refresh.md) - Add a `--parallel-clusters` flag to `nf cache refresh --all` that collects clusters concurrently with a thread pool while all cache writes stay serialized on the main thread.
- [ADR-0015: DII backend: live-only, bare-array envelope, offset/limit pagination](decisions/0015-dii-backend-live-only-bare-array-envelope-offsetlimit-pagination.md) - Add a live-only DII backend to the DataSource framework that parses DII's bare-array response envelope and offset/limit pagination directly, with no local cache.
- [ADR-0016: PR-based release is the only supported flow](decisions/0016-pr-based-release-is-the-only-supported-flow.md) - Make the PR-based release flow (`doit release_create` opens a release PR, `doit release_tag` tags `main` after merge) the only supported release path, removing the redundant direct-to-`main` release tasks.
- [ADR-0017: where-expressions are cache-only (rationale)](decisions/0017-where-expressions-are-cache-only-rationale.md) - Record why `.where()`-string expressions and the non-equality typed DSL operators that compile to them are supported only on the cache path, with live paths rejecting them.
- [ADR-0018: Cache schema versioning and backward-compatibility policy](decisions/0018-cache-schema-versioning-and-backward-compatibility-policy.md) - Codify the on-disk SQLite cache schema's compatibility contract -- rebuild-tolerant, no downgrade support, and `SCHEMA_VERSION` kept internal.
- [ADR-0019: Console runtime client architecture: org-scoped access and per-token-type wrapper isolation](decisions/0019-console-runtime-client-architecture-org-scoped-access-and-per-token-type-wrapper-isolation.md) - Define the Console runtime client as org-scoped (not `ClusterEntry`-scoped), with two internal per-token-type `APIWrapper` instances for user vs. service tokens, hand-authored for v1 and codegen-generated at scale.
- [ADR-0020: Label nf cache query wildcard results with their source item](decisions/0020-label-nf-cache-query-wildcard-results-with-their-source-item.md) - Label nf cache query wildcard and filter results with the array item they came from, by name/svm.name/uuid/index, and switch their JSON shape to a list of key/value records.
- [ADR-0021: Collect CLI-only ONTAP data through the private CLI REST passthrough](decisions/0021-collect-cli-only-ontap-data-through-the-private-cli-rest-passthrough.md) - Collect ONTAP data that has no public REST endpoint through the private CLI REST passthrough, with hand-written models at the URL-tree path, an optional fetch, and a derived diff key.
- [ADR-0022: One CLI error-exit convention: raise CliError](decisions/0022-one-cli-error-exit-convention-raise-clierror.md) - Commands report errors by raising CliError, a ClickException that keeps the red stdout output, instead of print_error plus ctx.exit.
- [ADR-0023: Register cache mappings lazily from a generated index](decisions/0023-register-cache-mappings-lazily-from-a-generated-index.md) - Cache mappings register on first lookup from a generated, committed index instead of importing every mapping.py at startup, with a one-time walk as a stale-index fallback.
- [ADR-0024: Generated models carry only API data; computed values live in separate hand-written models](decisions/0024-generated-models-carry-only-api-data-computed-values-live-in-separate-hand-written-models.md) - Generated models carry only API data; values computed from other collected data live in separate hand-written models.
- [ADR-0025: Pin ONTAP SSH host keys and TLS certificate fingerprints on first use](decisions/0025-pin-ontap-ssh-host-keys-and-tls-certificate-fingerprints-on-first-use.md) - The ONTAP SSH and REST clients record each host's SSH host key and TLS certificate fingerprint on first use and require it to match afterwards.
- [ADR-0026: AIQUM backend caches collected collections and reads the HAL records envelope](decisions/0026-aiqum-backend-is-live-only-and-reads-the-hal-records-envelope.md) - The AIQUM DataSource backend caches three collected collections in its own SQLite file, keeps every other mapping live-only, reads the HAL records envelope with link paging, and takes the instance from the cluster argument.
- [ADR-0027: OCCM backend is live-only and delegates to the typed Console agent ops](decisions/0027-occm-backend-is-live-only-and-delegates-to-the-typed-console-agent-ops.md) - The OCCM DataSource backend is live-only, calls the typed Console agent ops, takes the agent from the cluster argument, and filters in memory.
- [ADR-0028: Scope directories partition the config dir with per-scope credentials, thresholds and Console account](decisions/0028-scope-directories-partition-the-config-dir-with-per-scope-credentials-thresholds-and-console-account.md) - A top-level directory with scope.toml partitions the config dir, with its own inventory, credentials, thresholds and Console account.
- [ADR-0029: Console discovery walks scope accounts and merges hand-written spec fragments](decisions/0029-console-discovery-walks-scope-accounts-and-merges-hand-written-spec-fragments.md) - Console discovery walks each scope's Console account to its organizations, working environments and agents, and the Console spec merges hand-written fragments for the agents-mgmt endpoints.
- [ADR-0030: OCCM cache is discovery-driven and maps working environments to agents](decisions/0030-occm-cache-is-discovery-driven-and-maps-working-environments-to-agents.md) - The OCCM cache walks Console discovery to each agent, stores the on-prem working environments per agent, and derives the working environment to agent mapping from them.
- [ADR-0031: One command stores every SOPS secret and encrypt-value is removed](decisions/0031-one-command-stores-every-sops-secret-and-encrypt-value-is-removed.md) - nf config set-credential --setting stores every SOPS-encrypted secret in the right settings file with tomlkit, and nf config encrypt-value is removed.
- [ADR-0032: Cross-cache cluster resolution is UUID-first with a name fallback over one linking table](decisions/0032-cross-cache-cluster-resolution-is-uuid-first-with-a-name-fallback-over-one-linking-table.md) - The cluster resolver links the ONTAP, AIQUM and OCCM caches by cluster UUID first and by exact name second, through one table of linking fields.
- [ADR-0033: Reports read cloud details from the OCCM cache first with a whole-record CLI fallback](decisions/0033-reports-read-cloud-details-from-the-occm-cache-first-with-a-whole-record-cli-fallback.md) - The inventory and HTML reports take AWS cloud details from the OCCM cache through the cluster resolver and fall back to the ONTAP CLI path for the whole cluster when the cache cannot answer it completely; Azure and GCP keep the CLI path.
- [ADR-0034: Config checks are shared static functions returning structured results](decisions/0034-config-checks-are-shared-static-functions-returning-structured-results.md) - Config checks live in core/config_checks.py as static functions returning structured results that nf config validate renders.
- [ADR-0035: nf doctor runs static, environment and read-only live checks with fix hints](decisions/0035-nf-doctor-runs-static-environment-and-read-only-live-checks-with-fix-hints.md) - nf doctor adds environment and read-only live checks to the static config checks, each with a fix hint.
- [ADR-0036: Digital Advisor client is a read-only GraphQL client with rotating refresh-token write-back](decisions/0036-digital-advisor-client-is-a-read-only-graphql-client-with-rotating-refresh-token-write-back.md) - Digital Advisor is read through a small read-only GraphQL client that rotates and writes back its refresh token.
- [ADR-0037: Digital Advisor backend is live-only and generates curated GraphQL selections from its models](decisions/0037-digital-advisor-backend-is-live-only-and-generates-curated-graphql-selections-from-its-models.md) - The Digital Advisor backend is live-only and generates curated GraphQL selections, with no personal data, from its models.
- [ADR-0038: nf config download-spec fetches the committed API specs of the installed release](decisions/0038-nf-config-download-spec-fetches-the-committed-api-specs-of-the-installed-release.md) - nf config download-spec downloads each API's committed spec from GitHub at the installed release tag or commit instead of a live system.
- [ADR-0039: DII writes use a separate read-write key client and extend Mutation](decisions/0039-dii-writes-use-a-separate-read-write-key-client-and-extend-mutation.md) - DII writes go through a read-write DIIAPIClient that carries only the read-write key, and Mutation handles DII models with the item path and update method taken from the spec.
- [ADR-0040: Split cluster data commands out of nf cache into nf data](decisions/0040-split-cluster-data-commands-out-of-nf-cache-into-nf-data.md) - Cluster data commands move from nf cache to a new nf data group, with no nf cache aliases kept.
- [ADR-0041: Group cluster cache commands under nf cache cluster](decisions/0041-group-cluster-cache-commands-under-nf-cache-cluster.md) - The ONTAP cluster cache commands move to nf cache cluster, with no aliases at the old paths.
- [ADR-0042: One cluster selector for every multi-cluster command](decisions/0042-one-cluster-selector-for-every-multi-cluster-command.md) - Every multi-cluster command takes one selector, --cluster/-C, --filter/-f or --all/-a, and exactly one of them is required.
- [ADR-0043: Shared --format and --output options for commands that print data](decisions/0043-shared-format-and-output-options-for-commands-that-print-data.md) - Nineteen commands that print data take --format table|json|csv and --output FILE, and in a JSON or CSV run messages go to stderr.
- [ADR-0044: CLI commands are noun groups with verb subcommands named for what they do](decisions/0044-cli-commands-are-noun-groups-with-verb-subcommands-named-for-what-they-do.md) - The naming rule for nf commands, and the renames of data check, config download-schema and download-spec, and metrics dump-dii, and the move of utils run-cmd to cluster exec.
- [ADR-0045: Report data-building lives in a library reports package with one cache-backed cluster platform answer](decisions/0045-report-data-building-lives-in-a-library-reports-package-with-one-cache-backed-cluster-platform-answer.md) - Report data-building moves into a library reports package, and one cache-backed answer decides cluster platform, HA, provider and license type.
- [ADR-0046: Import heavy modules lazily with explicit lazy keywords](decisions/0046-import-heavy-modules-lazily-with-explicit-lazy-keywords.md) - Module-level imports used only inside functions are marked with the lazy keyword, with no global lazy mode.
- [ADR-9001: Use uv for package management](decisions/9001-use-uv-for-package-management.md) - Use uv for dependency management, virtual environments and package installation
- [ADR-9002: Use doit for task automation](decisions/9002-use-doit-for-task-automation.md) - Use doit as the task runner for testing, linting, building and other routine operations
- [ADR-9003: Use ruff for linting and formatting](decisions/9003-use-ruff-for-linting-and-formatting.md) - Use ruff as the one tool for linting and formatting, in place of flake8, black and isort
- [ADR-9004: Auto-discover doit tasks from modules](decisions/9004-auto-discover-doit-tasks.md) - Import every task_* function under tools/doit/ automatically instead of listing each one in dodo.py
- [ADR-9005: AI agent command restrictions via hooks](decisions/9005-ai-agent-command-restrictions.md) - Block dangerous commands such as --force, --admin and --no-verify at the tool level, through each AI agent's hooks
- [ADR-9006: Merge-gate workflow requiring ready-to-merge label](decisions/9006-merge-gate-workflow.md) - A merge-gate workflow, enforced by branch protection, keeps a PR from merging until it carries the ready-to-merge label
- [ADR-9007: Use mypy for static type checking](decisions/9007-use-mypy-for-type-checking.md) - Use mypy in strict mode, run by doit code_check, the pre-commit hooks and CI
- [ADR-9008: PR-based development workflow](decisions/9008-pr-based-development-workflow.md) - Every change goes Issue → Branch → Commit → PR → Merge, and nothing is committed to main directly
- [ADR-9009: Use pre-commit hooks for quality gates](decisions/9009-use-pre-commit-hooks-for-quality-gates.md) - Run quality and safety checks through the pre-commit framework before every commit
- [ADR-9010: Use conventional commits format](decisions/9010-use-conventional-commits-format.md) - Write every commit message, merge commits included, in the Conventional Commits format
- [ADR-9011: Use pytest for testing](decisions/9011-use-pytest-for-testing.md) - Use pytest, with pytest-xdist for parallel runs and pytest-cov for coverage
- [ADR-9012: Use mkdocs with Material theme for documentation](decisions/9012-use-mkdocs-with-material-theme-for-documentation.md) - Build the documentation with MkDocs and the Material theme, and host it on GitHub Pages
- [ADR-9013: Python version support policy with bookend CI strategy](decisions/9013-python-version-support-policy.md) - Support the last three Python versions, testing the oldest and newest on every PR and older ones on demand
- [ADR-9014: Use click for application CLI](decisions/9014-use-click-for-application-cli.md) - Build the package's user-facing command-line interface with click, registered as a console script
- [ADR-9015: install_tools framework: archive extraction and custom URLs](decisions/9015-install-tools-framework-archive-extraction-and-custom-urls.md) - Extend the install_tools framework with archive extraction and custom download URLs, keeping it backward compatible
- [ADR-9016: Unify ADR directories under docs/decisions](decisions/9016-unify-adr-directories.md) - Keep every ADR in docs/decisions/, numbering template decisions 9XXX and project decisions from 0001
- [ADR-9017: Template tooling and its tests are template-owned](decisions/9017-template-tooling-and-its-tests-are-template-owned.md) - A test under tests/template/ is template-owned when its target does not survive configuration
- [ADR-9018: AGENTS.md carries only shared, always-on instructions](decisions/9018-agentsmd-carries-only-shared-always-on-instructions.md) - Content belongs in AGENTS.md only when it holds for every agent and must be in effect at all times
- [ADR-9019: The dangerous-command hook is a guardrail, not a security boundary](decisions/9019-the-dangerous-command-hook-is-a-guardrail-not-a-security-boundary.md) - The dangerous-command hook guards against a non-adversarial agent, not a determined one
- [ADR-9020: A template version is a commit SHA](decisions/9020-a-template-version-is-a-commit-sha.md) - A template version is a commit SHA, not a release tag or a branch name
- [ADR-9021: A PR may target the unmerged branch it builds on](decisions/9021-a-pr-may-target-the-unmerged-branch-it-builds-on.md) - A PR may target the unmerged branch it builds on, but it merges only into main
- [ADR-9022: Worktrees live in worktrees/, each with its own environment](decisions/9022-worktrees-live-in-worktrees-each-with-its-own-environment.md) - A worktree lives in worktrees/<branch>, is created with doit worktree_create, and has its own environment
- [ADR-9023: Shared workflow skills are written once in .agents/skills/ and generated for Claude](decisions/9023-shared-workflow-skills-live-in-agents-skills-generated-for-claude.md) - Shared workflow skills live once in .agents/skills/ and doit agent_skills_sync generates Claude's copy
- [ADR-9024: One implement-issue skill takes an issue to a green PR](decisions/9024-one-implement-issue-skill-takes-an-issue-to-a-green-pr.md) - One shared implement-issue skill replaces /claude:plan, /claude:implement, /ghi-finalize and the per-agent plan/implement matrix
- [ADR-9025: Delegated agents receive GitHub data from the host and run without network](decisions/9025-delegated-agents-receive-github-data-from-the-host-and-run-without-network.md) - The host fetches GitHub issue/PR data with doit agent_context and writes it to files, so delegated agent prompts read those instead of calling gh
- [ADR-9026: Doc-scanning tests honor sync-exclude.toml and discover markdown via git](decisions/9026-doc-scanning-tests-honor-sync-excludetoml-and-discover-markdown-via-git.md) - The shipped doc-link and doc-path tests discover markdown via git ls-files instead of rglob, and skip a target excluded in sync-exclude.toml
- [ADR-9027: implement-issue works in a per-issue worktree](decisions/9027-implement-issue-works-in-a-per-issue-worktree.md) - implement-issue always works in a per-issue worktree under worktrees/, so several issues can run at once
- [ADR-9028: implement-issues runs issues in parallel background agents](decisions/9028-implement-issues-runs-issues-in-parallel-background-agents.md) - implement-issues runs implement-issue for several issues at once, one worktree and one nested-capable background agent each, capped at 2 by default
- [ADR-9029: implement-issue host plan and Coder checking budget](decisions/9029-implement-issue-host-plan-and-coder-checking-budget.md) - The implement-issue host may write the plan after posting findings, with a review pass, and the Coder runs a bounded set of checks while Step 5 runs the one full doit code_check
- [ADR-9030: Cross-agent roles resolve through a per-user config](decisions/9030-cross-agent-roles-resolve-through-a-per-user-config.md) - Cross-agent roles resolve through one doit task reading a layered per-user config, subagent first, with Codex subagents taking a model and effort and Copilot subagent models resolving to the CLI
- [ADR-9031: A project adds rebuildable names for worktree removal in pyproject.toml](decisions/9031-a-project-adds-rebuildable-names-for-worktree-removal-in-pyprojecttoml.md) - doit pr_merge reads extra rebuildable names from [tool.pyproject-template.worktree] in the main checkout's pyproject.toml, rejecting over-broad names
- [ADR-9032: doit code_test divides xdist workers among the user's live test runs](decisions/9032-doit-test-divides-xdist-workers-among-the-users-live-test-runs.md) - doit code_test starts usable CPUs divided by (the user's live xdist runs + 1) workers, at least 1, unless PYTEST_XDIST_AUTO_NUM_WORKERS is set
- [ADR-9033: doit task names lead with the target they act on](decisions/9033-doit-task-names-lead-with-the-target-they-act-on.md) - Every doit task is named <target>_<action>; default is the only exception and the old names are removed with no aliases
- [ADR-9034: Managed repository settings live in one versioned file](decisions/9034-managed-repository-settings-live-in-one-versioned-file.md) - The managed repository settings are kept in one TOML file in version control, with labels and the Actions policy left where they are
- [ADR-9035: The recorded template commit is the base of a three-way sync check](decisions/9035-the-recorded-template-commit-is-the-base-of-a-three-way-sync-check.md) - The check compares the template at the recorded commit, the template at the checked commit and the project, and only reports
- [Agent Roles and Models](development/ai/agent-roles.md) - How to choose which CLI and model runs each cross-agent role (plan, plan review, code, review, adversarial review) from a per-user config
- [AI Agent Setup Guide](development/AI_SETUP.md) - Configure Claude, Copilot, Codex, and Antigravity for this project
- [AI Agent Token-Efficiency Add-Ons](development/ai/token-efficiency-add-ons.md) - Opt-in catalogue of external tools for reducing token usage in Claude Code sessions
- [AI Architectural Conventions](development/ai/architectural-conventions.md) - Imperative-form architectural rules AI agents must follow when generating code
- [AI Command Blocking](development/ai/command-blocking.md) - Hooks that block dangerous commands from AI agents
- [AI Enforcement Principles](development/ai/enforcement-principles.md) - How we enforce AI agent behavior in code and settings
- [API Reference](reference/api.md) - Python API documentation
- [Architecture Decision Records](decisions/README.md) - Explain what an ADR is, the template-meta (9XXX) vs. project-level (0001+) numbering series, the ADR format, and how to create a new one with `doit adr_create`.
- [Azure Maintenance SMB Client Impact Tracking](plans/azure-smb-impact-tracking.md) - Plan to extend the `save-azure` command to capture SMB client impact metrics -- LIF failover timing, CIFS transition time, Witness notifications, and aggregate giveback -- during CVO HA failover events.
- [Cache Model Architecture](development/cache-models.md) - End-to-end guide for the codegen pipeline, cache models, field strategies, and SQL storage
- [Cache System](reference/cache.md) - Architecture, storage layout, lazy loading, and CLI for the cluster metadata cache
- [CI/CD Testing Guide](development/ci-cd-testing.md) - GitHub Actions pipelines for testing, linting, and coverage
- [Claude Code Statusline](development/ai/statusline.md) - Custom statusline showing git branch, Python version, and project info
- [CLI Guide](usage/cli.md) - The nf command-line interface, its module layout, and how to extend it
- [Cross-Agent Delegation Matrix](development/ai/cross-agent-delegation.md) - Commands that let any supported AI CLI hand a review task to any other; plan and implement are handled by the shared implement-issue skill instead
- [Dependabot Auto-merge](development/dependabot-automerge.md) - How the dependabot auto-merge workflow evaluates, enables, and skips PRs
- [Doit Tasks Reference](development/doit-tasks-reference.md) - Complete reference for all doit automation tasks
- [Field Mapping Framework](development/field-mapping.md) - Declarative framework for mapping API/CLI data to cache models
- [First 5 Minutes with an AI Agent](development/ai/first-5-minutes.md) - Narrative walkthrough of the AI agent workflow from issue to merge
- [GitHub Repository Settings](development/github-repository-settings.md) - Complete reference for all GitHub repository settings the template expects
- [install_tools Framework](development/install-tools-framework.md) - Reusable framework for installing developer tools from GitHub releases or other URLs into ~/.local/bin
- [Installation Guide](getting-started/installation.md) - How to install and set up your project
- [LSP Tool and Diagnostic Noise](development/ai/lsp-tool.md) - What the LSP tool gives an AI agent, why pyright diagnostics arrive stale, and the two opt-outs agents can flip on themselves
- [ONTAP Access Patterns](usage/ontap-access-patterns.md) - Guide to choosing between the three ONTAP access methods
- [Optional Extensions](development/extensions.md) - Additional tools and extensions for testing, security, and more
- [Per-Stack Rule Files](development/ai/rule-files.md) - How to author, load and mirror the short self-check rule files in .claude/rules/
- [Performance Benchmarks](development/benchmarks.md) - Running, interpreting, and comparing the pytest-benchmark suite
- [Plan: Add `nf cache query` Command](plans/cache-query-command.md) - Plan for a new `nf cache query` command that queries specific dot-notation fields from cached cluster metadata, for a single cluster, a filtered subset, or all clusters.
- [PyNetAppFoundry Code Review & Improvement Plan](plans/first-pass-refactor.md) - Code review tracking critical issues, priorities, and improvement work needed to move the project toward production-readiness.
- [pynetappfoundry Documentation](index.md) - ONTAP administration library and CLI tools
- [Python Project Coding Standards](development/coding-standards.md) - Guidelines for exceptions, typing, structure, testing, and documentation
- [Query Layer](usage/query-layer.md) - Guide to the REST query layer (QuerySet, Query, Mutation for ONTAP and DII writes, JobTracker, related, realtime)
- [Release Automation & Security](development/release-and-automation.md) - Automated versioning, release management, and security tooling
- [Report Data Layer](usage/report-data.md) - Where the data behind the html, inventory and space-usage reports is built, how to call it without rendering, and the one shared cluster platform and license type answer
- [Review Focus Areas](development/ai/review-focus-areas.md) - Checklists for the errors, tests, types and comments focus areas available to every review and adversarial-review surface
- [Ruff Auto-Fix on Edit Hook](development/ai/ruff-fix-hook.md) - PostToolUse hook that runs ruff --fix on edited Python files
- [Slash Commands and Workflows](development/ai/slash-commands.md) - Reference for the slash commands and dual-agent workflow this project ships with
- [Subsystem Audit (2026-11)](plans/subsystem-audit-2026-11.md) - Audit of every pynetappfoundry subsystem covering patterns, libraries, bugs, refactors, documentation drift and test gaps, with a ranked backlog.
- [Template Tools Reference](template/tools-reference.md) - Complete reference for all template tools in tools/pyproject_template/
- [Tooling Roles and Architectural Boundaries](development/tooling-roles.md) - What each tool is for, who uses it, and where runtime code ends and dev tooling begins
- [Unit Registry](development/unit-registry.md) - Standalone unit registry for ONTAP API field measurements
<!-- END:audience=contributors -->

### For AI Agents
<!-- BEGIN:audience=ai-agents -->
- [Agent Roles and Models](development/ai/agent-roles.md) - How to choose which CLI and model runs each cross-agent role (plan, plan review, code, review, adversarial review) from a per-user config
- [AI Agent Setup Guide](development/AI_SETUP.md) - Configure Claude, Copilot, Codex, and Antigravity for this project
- [AI Agent Sync Checklist](template/ai-sync-checklist.md) - Step-by-step checklist for AI agents synchronizing downstream projects with pyproject-template
- [AI Agent Token-Efficiency Add-Ons](development/ai/token-efficiency-add-ons.md) - Opt-in catalogue of external tools for reducing token usage in Claude Code sessions
- [AI Architectural Conventions](development/ai/architectural-conventions.md) - Imperative-form architectural rules AI agents must follow when generating code
- [AI Command Blocking](development/ai/command-blocking.md) - Hooks that block dangerous commands from AI agents
- [AI Enforcement Principles](development/ai/enforcement-principles.md) - How we enforce AI agent behavior in code and settings
- [Claude Code Statusline](development/ai/statusline.md) - Custom statusline showing git branch, Python version, and project info
- [Cross-Agent Delegation Matrix](development/ai/cross-agent-delegation.md) - Commands that let any supported AI CLI hand a review task to any other; plan and implement are handled by the shared implement-issue skill instead
- [First 5 Minutes with an AI Agent](development/ai/first-5-minutes.md) - Narrative walkthrough of the AI agent workflow from issue to merge
- [LSP Tool and Diagnostic Noise](development/ai/lsp-tool.md) - What the LSP tool gives an AI agent, why pyright diagnostics arrive stale, and the two opt-outs agents can flip on themselves
- [Review Focus Areas](development/ai/review-focus-areas.md) - Checklists for the errors, tests, types and comments focus areas available to every review and adversarial-review surface
- [Ruff Auto-Fix on Edit Hook](development/ai/ruff-fix-hook.md) - PostToolUse hook that runs ruff --fix on edited Python files
- [Slash Commands and Workflows](development/ai/slash-commands.md) - Reference for the slash commands and dual-agent workflow this project ships with
- [Tooling Roles and Architectural Boundaries](development/tooling-roles.md) - What each tool is for, who uses it, and where runtime code ends and dev tooling begins
<!-- END:audience=ai-agents -->

## Complete Index
<!-- BEGIN:all -->
- [Add a Feature: End-to-End Walkthrough](examples/add-a-feature.md) - Step-by-step example of adding a module, CLI subcommand, tests, and docs to the project
- [Add an ONTAP Cluster and Validate It](how-to/add-ontap-cluster.md) - Add a cluster to the inventory, store its credentials, and check the connection with nf doctor
- [Adding a New API Backend](development/adding-backends.md) - Developer guide for extending the DataSource framework with new API backends
- [ADR-0001: Use SQLite for cluster metadata caching](decisions/0001-use-sqlite-for-cluster-metadata-caching.md) - Use SQLite as the storage backend for caching ONTAP cluster metadata, refreshed manually via `nf cache refresh`.
- [ADR-0002: Track SMB Client Impact During Azure Maintenance Events](decisions/0002-track-smb-client-impact-azure-maintenance.md) - Extend Azure maintenance event tracking to capture SMB client impact metrics -- LIF failover timing, CIFS transition time, CIFS Witness notifications, and aggregate giveback -- during CVO HA failover events.
- [ADR-0003: Use base SQLiteDB class with version-based migrations](decisions/0003-use-base-sqlitedb-class-with-version-based-migrations.md) - Create a base SQLiteDB class, inherited by all SQLite database classes, that provides schema-version tracking and convention-based `_upgrade_to_v{N}` migration methods.
- [ADR-0004: Declarative field mapping framework for ONTAP collection](decisions/0004-declarative-field-mapping-framework.md) - Use a declarative field mapping framework (FieldMapping/TypeMapping) and generic parser functions to map ONTAP REST API and CLI responses to cache models, replacing hand-written per-type parsing methods.
- [ADR-0005: UUID index for cache cross-references](decisions/0005-uuid-index-for-cache-cross-references.md) - Add a cached `uuid_index` property on `CachedClusterMetadata` that builds a flat UUID-to-object index across all cached model types for O(1) cross-reference lookups.
- [ADR-0006: Generalize field mapping framework for multi-API data collection](decisions/0006-generalize-field-mapping-for-multi-api.md) - Extend the declarative field mapping framework from ONTAP-only to multi-API by adding a configurable records path, an `api_type` tag, and an optional CLI command on `TypeMapping`.
- [ADR-0007: Deep URL-tree structure with automatic model and mapping discovery](decisions/0007-url-tree-model-registry.md) - Restructure the cache module into a deep directory tree mirroring ONTAP REST API URL paths, with co-located models and mappings auto-registered in a `ModelRegistry` singleton.
- [ADR-0008: OpenAPI codegen for model and mapping generation](decisions/0008-openapi-codegen-for-model-generation.md) - Build a codegen tool that parses OpenAPI 3.0 specs to generate Pydantic model classes, FieldMapping/TypeMapping declarations, and TOML config overlays, with its own `$ref` resolution rather than `datamodel-code-generator`.
- [ADR-0009: Per-Model SQL Table Storage for Cache Layer](decisions/0009-sql-table-storage.md) - Replace the single JSON-blob cache storage table with per-model SQL tables generated from Pydantic model field definitions, enabling SQL-level queries and per-field updates.
- [ADR-0010: ClusterEntry and namespace access pattern](decisions/0010-clusterentry-and-namespace-access-pattern.md) - Replace eager cache enrichment in `Config.__init__()` with `ClusterEntry`, a dict-like wrapper exposing lazy, namespaced `@cached_property` accessors for cached API metadata.
- [ADR-0011: Nested models to replace flat model pattern](decisions/0011-nested-models-to-replace-flat-model-pattern.md) - Replace flat Pydantic model field naming with nested models that mirror the ONTAP API's nested structure, moving flattening to a dedicated adapter at the cache boundary.
- [ADR-0012: Unified DataSource Accessor for All Cluster Reads](decisions/0012-unified-datasource-accessor.md) - Introduce `DataSource` as the single accessor unifying the project's four divergent cluster-read paths, with per-call source override and a backend registry keyed by API type (superseded by ADR-0013).
- [ADR-0013: DataSource as a Thin Facade Over the Collector](decisions/0013-datasource-as-a-thin-facade-over-the-collector.md) - Revise ADR-0012's implementation so `OntapBackend` becomes a thin delegate over the metadata collector's fetch logic, with the cache treated as a single-point-in-time snapshot that live fetches never persist into.
- [ADR-0014: Parallel Cluster Refresh](decisions/0014-parallel-cluster-refresh.md) - Add a `--parallel-clusters` flag to `nf cache refresh --all` that collects clusters concurrently with a thread pool while all cache writes stay serialized on the main thread.
- [ADR-0015: DII backend: live-only, bare-array envelope, offset/limit pagination](decisions/0015-dii-backend-live-only-bare-array-envelope-offsetlimit-pagination.md) - Add a live-only DII backend to the DataSource framework that parses DII's bare-array response envelope and offset/limit pagination directly, with no local cache.
- [ADR-0016: PR-based release is the only supported flow](decisions/0016-pr-based-release-is-the-only-supported-flow.md) - Make the PR-based release flow (`doit release_create` opens a release PR, `doit release_tag` tags `main` after merge) the only supported release path, removing the redundant direct-to-`main` release tasks.
- [ADR-0017: where-expressions are cache-only (rationale)](decisions/0017-where-expressions-are-cache-only-rationale.md) - Record why `.where()`-string expressions and the non-equality typed DSL operators that compile to them are supported only on the cache path, with live paths rejecting them.
- [ADR-0018: Cache schema versioning and backward-compatibility policy](decisions/0018-cache-schema-versioning-and-backward-compatibility-policy.md) - Codify the on-disk SQLite cache schema's compatibility contract -- rebuild-tolerant, no downgrade support, and `SCHEMA_VERSION` kept internal.
- [ADR-0019: Console runtime client architecture: org-scoped access and per-token-type wrapper isolation](decisions/0019-console-runtime-client-architecture-org-scoped-access-and-per-token-type-wrapper-isolation.md) - Define the Console runtime client as org-scoped (not `ClusterEntry`-scoped), with two internal per-token-type `APIWrapper` instances for user vs. service tokens, hand-authored for v1 and codegen-generated at scale.
- [ADR-0020: Label nf cache query wildcard results with their source item](decisions/0020-label-nf-cache-query-wildcard-results-with-their-source-item.md) - Label nf cache query wildcard and filter results with the array item they came from, by name/svm.name/uuid/index, and switch their JSON shape to a list of key/value records.
- [ADR-0021: Collect CLI-only ONTAP data through the private CLI REST passthrough](decisions/0021-collect-cli-only-ontap-data-through-the-private-cli-rest-passthrough.md) - Collect ONTAP data that has no public REST endpoint through the private CLI REST passthrough, with hand-written models at the URL-tree path, an optional fetch, and a derived diff key.
- [ADR-0022: One CLI error-exit convention: raise CliError](decisions/0022-one-cli-error-exit-convention-raise-clierror.md) - Commands report errors by raising CliError, a ClickException that keeps the red stdout output, instead of print_error plus ctx.exit.
- [ADR-0023: Register cache mappings lazily from a generated index](decisions/0023-register-cache-mappings-lazily-from-a-generated-index.md) - Cache mappings register on first lookup from a generated, committed index instead of importing every mapping.py at startup, with a one-time walk as a stale-index fallback.
- [ADR-0024: Generated models carry only API data; computed values live in separate hand-written models](decisions/0024-generated-models-carry-only-api-data-computed-values-live-in-separate-hand-written-models.md) - Generated models carry only API data; values computed from other collected data live in separate hand-written models.
- [ADR-0025: Pin ONTAP SSH host keys and TLS certificate fingerprints on first use](decisions/0025-pin-ontap-ssh-host-keys-and-tls-certificate-fingerprints-on-first-use.md) - The ONTAP SSH and REST clients record each host's SSH host key and TLS certificate fingerprint on first use and require it to match afterwards.
- [ADR-0026: AIQUM backend caches collected collections and reads the HAL records envelope](decisions/0026-aiqum-backend-is-live-only-and-reads-the-hal-records-envelope.md) - The AIQUM DataSource backend caches three collected collections in its own SQLite file, keeps every other mapping live-only, reads the HAL records envelope with link paging, and takes the instance from the cluster argument.
- [ADR-0027: OCCM backend is live-only and delegates to the typed Console agent ops](decisions/0027-occm-backend-is-live-only-and-delegates-to-the-typed-console-agent-ops.md) - The OCCM DataSource backend is live-only, calls the typed Console agent ops, takes the agent from the cluster argument, and filters in memory.
- [ADR-0028: Scope directories partition the config dir with per-scope credentials, thresholds and Console account](decisions/0028-scope-directories-partition-the-config-dir-with-per-scope-credentials-thresholds-and-console-account.md) - A top-level directory with scope.toml partitions the config dir, with its own inventory, credentials, thresholds and Console account.
- [ADR-0029: Console discovery walks scope accounts and merges hand-written spec fragments](decisions/0029-console-discovery-walks-scope-accounts-and-merges-hand-written-spec-fragments.md) - Console discovery walks each scope's Console account to its organizations, working environments and agents, and the Console spec merges hand-written fragments for the agents-mgmt endpoints.
- [ADR-0030: OCCM cache is discovery-driven and maps working environments to agents](decisions/0030-occm-cache-is-discovery-driven-and-maps-working-environments-to-agents.md) - The OCCM cache walks Console discovery to each agent, stores the on-prem working environments per agent, and derives the working environment to agent mapping from them.
- [ADR-0031: One command stores every SOPS secret and encrypt-value is removed](decisions/0031-one-command-stores-every-sops-secret-and-encrypt-value-is-removed.md) - nf config set-credential --setting stores every SOPS-encrypted secret in the right settings file with tomlkit, and nf config encrypt-value is removed.
- [ADR-0032: Cross-cache cluster resolution is UUID-first with a name fallback over one linking table](decisions/0032-cross-cache-cluster-resolution-is-uuid-first-with-a-name-fallback-over-one-linking-table.md) - The cluster resolver links the ONTAP, AIQUM and OCCM caches by cluster UUID first and by exact name second, through one table of linking fields.
- [ADR-0033: Reports read cloud details from the OCCM cache first with a whole-record CLI fallback](decisions/0033-reports-read-cloud-details-from-the-occm-cache-first-with-a-whole-record-cli-fallback.md) - The inventory and HTML reports take AWS cloud details from the OCCM cache through the cluster resolver and fall back to the ONTAP CLI path for the whole cluster when the cache cannot answer it completely; Azure and GCP keep the CLI path.
- [ADR-0034: Config checks are shared static functions returning structured results](decisions/0034-config-checks-are-shared-static-functions-returning-structured-results.md) - Config checks live in core/config_checks.py as static functions returning structured results that nf config validate renders.
- [ADR-0035: nf doctor runs static, environment and read-only live checks with fix hints](decisions/0035-nf-doctor-runs-static-environment-and-read-only-live-checks-with-fix-hints.md) - nf doctor adds environment and read-only live checks to the static config checks, each with a fix hint.
- [ADR-0036: Digital Advisor client is a read-only GraphQL client with rotating refresh-token write-back](decisions/0036-digital-advisor-client-is-a-read-only-graphql-client-with-rotating-refresh-token-write-back.md) - Digital Advisor is read through a small read-only GraphQL client that rotates and writes back its refresh token.
- [ADR-0037: Digital Advisor backend is live-only and generates curated GraphQL selections from its models](decisions/0037-digital-advisor-backend-is-live-only-and-generates-curated-graphql-selections-from-its-models.md) - The Digital Advisor backend is live-only and generates curated GraphQL selections, with no personal data, from its models.
- [ADR-0038: nf config download-spec fetches the committed API specs of the installed release](decisions/0038-nf-config-download-spec-fetches-the-committed-api-specs-of-the-installed-release.md) - nf config download-spec downloads each API's committed spec from GitHub at the installed release tag or commit instead of a live system.
- [ADR-0039: DII writes use a separate read-write key client and extend Mutation](decisions/0039-dii-writes-use-a-separate-read-write-key-client-and-extend-mutation.md) - DII writes go through a read-write DIIAPIClient that carries only the read-write key, and Mutation handles DII models with the item path and update method taken from the spec.
- [ADR-0040: Split cluster data commands out of nf cache into nf data](decisions/0040-split-cluster-data-commands-out-of-nf-cache-into-nf-data.md) - Cluster data commands move from nf cache to a new nf data group, with no nf cache aliases kept.
- [ADR-0041: Group cluster cache commands under nf cache cluster](decisions/0041-group-cluster-cache-commands-under-nf-cache-cluster.md) - The ONTAP cluster cache commands move to nf cache cluster, with no aliases at the old paths.
- [ADR-0042: One cluster selector for every multi-cluster command](decisions/0042-one-cluster-selector-for-every-multi-cluster-command.md) - Every multi-cluster command takes one selector, --cluster/-C, --filter/-f or --all/-a, and exactly one of them is required.
- [ADR-0043: Shared --format and --output options for commands that print data](decisions/0043-shared-format-and-output-options-for-commands-that-print-data.md) - Nineteen commands that print data take --format table|json|csv and --output FILE, and in a JSON or CSV run messages go to stderr.
- [ADR-0044: CLI commands are noun groups with verb subcommands named for what they do](decisions/0044-cli-commands-are-noun-groups-with-verb-subcommands-named-for-what-they-do.md) - The naming rule for nf commands, and the renames of data check, config download-schema and download-spec, and metrics dump-dii, and the move of utils run-cmd to cluster exec.
- [ADR-0045: Report data-building lives in a library reports package with one cache-backed cluster platform answer](decisions/0045-report-data-building-lives-in-a-library-reports-package-with-one-cache-backed-cluster-platform-answer.md) - Report data-building moves into a library reports package, and one cache-backed answer decides cluster platform, HA, provider and license type.
- [ADR-0046: Import heavy modules lazily with explicit lazy keywords](decisions/0046-import-heavy-modules-lazily-with-explicit-lazy-keywords.md) - Module-level imports used only inside functions are marked with the lazy keyword, with no global lazy mode.
- [ADR-9001: Use uv for package management](decisions/9001-use-uv-for-package-management.md) - Use uv for dependency management, virtual environments and package installation
- [ADR-9002: Use doit for task automation](decisions/9002-use-doit-for-task-automation.md) - Use doit as the task runner for testing, linting, building and other routine operations
- [ADR-9003: Use ruff for linting and formatting](decisions/9003-use-ruff-for-linting-and-formatting.md) - Use ruff as the one tool for linting and formatting, in place of flake8, black and isort
- [ADR-9004: Auto-discover doit tasks from modules](decisions/9004-auto-discover-doit-tasks.md) - Import every task_* function under tools/doit/ automatically instead of listing each one in dodo.py
- [ADR-9005: AI agent command restrictions via hooks](decisions/9005-ai-agent-command-restrictions.md) - Block dangerous commands such as --force, --admin and --no-verify at the tool level, through each AI agent's hooks
- [ADR-9006: Merge-gate workflow requiring ready-to-merge label](decisions/9006-merge-gate-workflow.md) - A merge-gate workflow, enforced by branch protection, keeps a PR from merging until it carries the ready-to-merge label
- [ADR-9007: Use mypy for static type checking](decisions/9007-use-mypy-for-type-checking.md) - Use mypy in strict mode, run by doit code_check, the pre-commit hooks and CI
- [ADR-9008: PR-based development workflow](decisions/9008-pr-based-development-workflow.md) - Every change goes Issue → Branch → Commit → PR → Merge, and nothing is committed to main directly
- [ADR-9009: Use pre-commit hooks for quality gates](decisions/9009-use-pre-commit-hooks-for-quality-gates.md) - Run quality and safety checks through the pre-commit framework before every commit
- [ADR-9010: Use conventional commits format](decisions/9010-use-conventional-commits-format.md) - Write every commit message, merge commits included, in the Conventional Commits format
- [ADR-9011: Use pytest for testing](decisions/9011-use-pytest-for-testing.md) - Use pytest, with pytest-xdist for parallel runs and pytest-cov for coverage
- [ADR-9012: Use mkdocs with Material theme for documentation](decisions/9012-use-mkdocs-with-material-theme-for-documentation.md) - Build the documentation with MkDocs and the Material theme, and host it on GitHub Pages
- [ADR-9013: Python version support policy with bookend CI strategy](decisions/9013-python-version-support-policy.md) - Support the last three Python versions, testing the oldest and newest on every PR and older ones on demand
- [ADR-9014: Use click for application CLI](decisions/9014-use-click-for-application-cli.md) - Build the package's user-facing command-line interface with click, registered as a console script
- [ADR-9015: install_tools framework: archive extraction and custom URLs](decisions/9015-install-tools-framework-archive-extraction-and-custom-urls.md) - Extend the install_tools framework with archive extraction and custom download URLs, keeping it backward compatible
- [ADR-9016: Unify ADR directories under docs/decisions](decisions/9016-unify-adr-directories.md) - Keep every ADR in docs/decisions/, numbering template decisions 9XXX and project decisions from 0001
- [ADR-9017: Template tooling and its tests are template-owned](decisions/9017-template-tooling-and-its-tests-are-template-owned.md) - A test under tests/template/ is template-owned when its target does not survive configuration
- [ADR-9018: AGENTS.md carries only shared, always-on instructions](decisions/9018-agentsmd-carries-only-shared-always-on-instructions.md) - Content belongs in AGENTS.md only when it holds for every agent and must be in effect at all times
- [ADR-9019: The dangerous-command hook is a guardrail, not a security boundary](decisions/9019-the-dangerous-command-hook-is-a-guardrail-not-a-security-boundary.md) - The dangerous-command hook guards against a non-adversarial agent, not a determined one
- [ADR-9020: A template version is a commit SHA](decisions/9020-a-template-version-is-a-commit-sha.md) - A template version is a commit SHA, not a release tag or a branch name
- [ADR-9021: A PR may target the unmerged branch it builds on](decisions/9021-a-pr-may-target-the-unmerged-branch-it-builds-on.md) - A PR may target the unmerged branch it builds on, but it merges only into main
- [ADR-9022: Worktrees live in worktrees/, each with its own environment](decisions/9022-worktrees-live-in-worktrees-each-with-its-own-environment.md) - A worktree lives in worktrees/<branch>, is created with doit worktree_create, and has its own environment
- [ADR-9023: Shared workflow skills are written once in .agents/skills/ and generated for Claude](decisions/9023-shared-workflow-skills-live-in-agents-skills-generated-for-claude.md) - Shared workflow skills live once in .agents/skills/ and doit agent_skills_sync generates Claude's copy
- [ADR-9024: One implement-issue skill takes an issue to a green PR](decisions/9024-one-implement-issue-skill-takes-an-issue-to-a-green-pr.md) - One shared implement-issue skill replaces /claude:plan, /claude:implement, /ghi-finalize and the per-agent plan/implement matrix
- [ADR-9025: Delegated agents receive GitHub data from the host and run without network](decisions/9025-delegated-agents-receive-github-data-from-the-host-and-run-without-network.md) - The host fetches GitHub issue/PR data with doit agent_context and writes it to files, so delegated agent prompts read those instead of calling gh
- [ADR-9026: Doc-scanning tests honor sync-exclude.toml and discover markdown via git](decisions/9026-doc-scanning-tests-honor-sync-excludetoml-and-discover-markdown-via-git.md) - The shipped doc-link and doc-path tests discover markdown via git ls-files instead of rglob, and skip a target excluded in sync-exclude.toml
- [ADR-9027: implement-issue works in a per-issue worktree](decisions/9027-implement-issue-works-in-a-per-issue-worktree.md) - implement-issue always works in a per-issue worktree under worktrees/, so several issues can run at once
- [ADR-9028: implement-issues runs issues in parallel background agents](decisions/9028-implement-issues-runs-issues-in-parallel-background-agents.md) - implement-issues runs implement-issue for several issues at once, one worktree and one nested-capable background agent each, capped at 2 by default
- [ADR-9029: implement-issue host plan and Coder checking budget](decisions/9029-implement-issue-host-plan-and-coder-checking-budget.md) - The implement-issue host may write the plan after posting findings, with a review pass, and the Coder runs a bounded set of checks while Step 5 runs the one full doit code_check
- [ADR-9030: Cross-agent roles resolve through a per-user config](decisions/9030-cross-agent-roles-resolve-through-a-per-user-config.md) - Cross-agent roles resolve through one doit task reading a layered per-user config, subagent first, with Codex subagents taking a model and effort and Copilot subagent models resolving to the CLI
- [ADR-9031: A project adds rebuildable names for worktree removal in pyproject.toml](decisions/9031-a-project-adds-rebuildable-names-for-worktree-removal-in-pyprojecttoml.md) - doit pr_merge reads extra rebuildable names from [tool.pyproject-template.worktree] in the main checkout's pyproject.toml, rejecting over-broad names
- [ADR-9032: doit code_test divides xdist workers among the user's live test runs](decisions/9032-doit-test-divides-xdist-workers-among-the-users-live-test-runs.md) - doit code_test starts usable CPUs divided by (the user's live xdist runs + 1) workers, at least 1, unless PYTEST_XDIST_AUTO_NUM_WORKERS is set
- [ADR-9033: doit task names lead with the target they act on](decisions/9033-doit-task-names-lead-with-the-target-they-act-on.md) - Every doit task is named <target>_<action>; default is the only exception and the old names are removed with no aliases
- [ADR-9034: Managed repository settings live in one versioned file](decisions/9034-managed-repository-settings-live-in-one-versioned-file.md) - The managed repository settings are kept in one TOML file in version control, with labels and the Actions policy left where they are
- [ADR-9035: The recorded template commit is the base of a three-way sync check](decisions/9035-the-recorded-template-commit-is-the-base-of-a-three-way-sync-check.md) - The check compares the template at the recorded commit, the template at the checked commit and the project, and only reports
- [Agent Roles and Models](development/ai/agent-roles.md) - How to choose which CLI and model runs each cross-agent role (plan, plan review, code, review, adversarial review) from a per-user config
- [AI Agent Setup Guide](development/AI_SETUP.md) - Configure Claude, Copilot, Codex, and Antigravity for this project
- [AI Agent Sync Checklist](template/ai-sync-checklist.md) - Step-by-step checklist for AI agents synchronizing downstream projects with pyproject-template
- [AI Agent Token-Efficiency Add-Ons](development/ai/token-efficiency-add-ons.md) - Opt-in catalogue of external tools for reducing token usage in Claude Code sessions
- [AI Architectural Conventions](development/ai/architectural-conventions.md) - Imperative-form architectural rules AI agents must follow when generating code
- [AI Command Blocking](development/ai/command-blocking.md) - Hooks that block dangerous commands from AI agents
- [AI Enforcement Principles](development/ai/enforcement-principles.md) - How we enforce AI agent behavior in code and settings
- [AIQUM API](usage/aiqum-api.md) - Call Active IQ Unified Manager with AIQUMAPIClient
- [API Examples](examples/api.md) - Detailed Python API usage examples
- [API Reference](reference/api.md) - Python API documentation
- [Architecture Decision Records](decisions/README.md) - Explain what an ADR is, the template-meta (9XXX) vs. project-level (0001+) numbering series, the ADR format, and how to create a new one with `doit adr_create`.
- [Azure Maintenance SMB Client Impact Tracking](plans/azure-smb-impact-tracking.md) - Plan to extend the `save-azure` command to capture SMB client impact metrics -- LIF failover timing, CIFS transition time, Witness notifications, and aggregate giveback -- during CVO HA failover events.
- [Basic Usage](usage/basics.md) - Getting started with pynetappfoundry
- [Cache Model Architecture](development/cache-models.md) - End-to-end guide for the codegen pipeline, cache models, field strategies, and SQL storage
- [Cache System](reference/cache.md) - Architecture, storage layout, lazy loading, and CLI for the cluster metadata cache
- [Check Recent Events by Severity](how-to/check-events.md) - Pull EMS events from your ONTAP clusters, filter by severity or event name, and read them from a CSV file
- [CI/CD Testing Guide](development/ci-cd-testing.md) - GitHub Actions pipelines for testing, linting, and coverage
- [Claude Code Statusline](development/ai/statusline.md) - Custom statusline showing git branch, Python version, and project info
- [CLI Guide](usage/cli.md) - The nf command-line interface, its module layout, and how to extend it
- [CLI Reference](reference/cli.md) - Command-line interface documentation
- [Cluster Resolver](usage/cluster-resolver.md) - Find one ONTAP cluster in the ONTAP, AIQUM and OCCM caches and read what each holds, from the caches alone
- [Compliance Checks](usage/compliance-checks.md) - Configure and run config-driven compliance checks against cached cluster metadata
- [Configuration Guide](getting-started/configuration.md) - Set up a config directory and each API (ONTAP, AIQUM, DII, Console) from a fresh install
- [Configuration Schema Reference](reference/config-schema.md) - Complete reference for pynetappfoundry TOML configuration files
- [Console](usage/console.md) - Call the NetApp Console (BlueXP) SaaS API with ConsoleAPIClient and the org-scoped Console facade
- [Console Agent](usage/console-agent.md) - Manage on-prem working environments through a Console agent with ConsoleAgentClient
- [Consumer Notes](template/consumer-notes.md) - Breaking changes and behaviour changes that arrive when a project syncs from the template.
- [Cross-Agent Delegation Matrix](development/ai/cross-agent-delegation.md) - Commands that let any supported AI CLI hand a review task to any other; plan and implement are handled by the shared implement-issue skill instead
- [DataSource](usage/data-source.md) - Unified entry point for reading cluster data from cache or live API
- [Dependabot Auto-merge](development/dependabot-automerge.md) - How the dependabot auto-merge workflow evaluates, enables, and skips PRs
- [Diagnose a Failing Setup with nf doctor](how-to/diagnose-with-doctor.md) - Run nf doctor, read each check section, and fix the common failures from the hint under them
- [Digital Advisor API](usage/digital-advisor-api.md) - Query Active IQ Digital Advisor with DigitalAdvisorAPIClient
- [Doit Tasks Reference](development/doit-tasks-reference.md) - Complete reference for all doit automation tasks
- [Field Mapping Framework](development/field-mapping.md) - Declarative framework for mapping API/CLI data to cache models
- [Fill the Cache and Query It](how-to/fill-and-query-cache.md) - Fill the local cluster cache, check how fresh it is, and read single fields from it for one cluster or many
- [Find Expiring Licenses and Export Them to CSV](how-to/check-licenses.md) - List the licenses on your ONTAP clusters, export them to CSV, and check for expiring or missing licenses with an optional email
- [First 5 Minutes with an AI Agent](development/ai/first-5-minutes.md) - Narrative walkthrough of the AI agent workflow from issue to merge
- [GitHub Repository Settings](development/github-repository-settings.md) - Complete reference for all GitHub repository settings the template expects
- [How-to Guides](how-to/index.md) - Task-oriented guides that take you from a goal to a working, verified setup
- [install_tools Framework](development/install-tools-framework.md) - Reusable framework for installing developer tools from GitHub releases or other URLs into ~/.local/bin
- [Installation Guide](getting-started/installation.md) - How to install and set up your project
- [Keeping Up to Date](template/updates.md) - Stay in sync with improvements to the pyproject-template
- [LSP Tool and Diagnostic Noise](development/ai/lsp-tool.md) - What the LSP tool gives an AI agent, why pyright diagnostics arrive stale, and the two opt-outs agents can flip on themselves
- [Migration Guide](template/migration.md) - Migrate existing Python projects to use this template
- [New Project Setup](template/new-project.md) - Create a new Python project from this template
- [ONTAP Access Patterns](usage/ontap-access-patterns.md) - Guide to choosing between the three ONTAP access methods
- [Optional Extensions](development/extensions.md) - Additional tools and extensions for testing, security, and more
- [Per-Stack Rule Files](development/ai/rule-files.md) - How to author, load and mirror the short self-check rule files in .claude/rules/
- [Performance Benchmarks](development/benchmarks.md) - Running, interpreting, and comparing the pytest-benchmark suite
- [Plan: Add `nf cache query` Command](plans/cache-query-command.md) - Plan for a new `nf cache query` command that queries specific dot-notation fields from cached cluster metadata, for a single cluster, a filtered subset, or all clusters.
- [PyNetAppFoundry Code Review & Improvement Plan](plans/first-pass-refactor.md) - Code review tracking critical issues, priorities, and improvement work needed to move the project toward production-readiness.
- [pynetappfoundry Documentation](index.md) - ONTAP administration library and CLI tools
- [Python Project Coding Standards](development/coding-standards.md) - Guidelines for exceptions, typing, structure, testing, and documentation
- [Query Layer](usage/query-layer.md) - Guide to the REST query layer (QuerySet, Query, Mutation for ONTAP and DII writes, JobTracker, related, realtime)
- [Release Automation & Security](development/release-and-automation.md) - Automated versioning, release management, and security tooling
- [Report Cloud Details](usage/report-cloud-details.md) - How the inventory and HTML reports take cloud provider details from the OCCM cache, when they fall back to the ONTAP CLI path, and the Console links (including System Manager) they add
- [Report Data Layer](usage/report-data.md) - Where the data behind the html, inventory and space-usage reports is built, how to call it without rendering, and the one shared cluster platform and license type answer
- [Review Focus Areas](development/ai/review-focus-areas.md) - Checklists for the errors, tests, types and comments focus areas available to every review and adversarial-review surface
- [Ruff Auto-Fix on Edit Hook](development/ai/ruff-fix-hook.md) - PostToolUse hook that runs ruff --fix on edited Python files
- [Run Compliance Checks Against Your Fleet](how-to/run-compliance-checks.md) - Write compliance rules, run them against the cached cluster metadata with nf data compliance, and read the results and exit codes
- [Run nf Unattended](how-to/run-unattended.md) - Run nf commands from cron or a systemd timer, with the config directory, the SOPS age key, logs and exit codes set up for a scheduled job
- [Script Against the Python API](how-to/script-python-api.md) - Load the config in Python, find clusters, read cached cluster data through ClusterEntry.ontap, and query with DataSource
- [Set Up a Config Directory and SOPS Secrets](how-to/sops-secrets.md) - Create the config directory, generate an age key and store credentials encrypted with SOPS
- [Set Up AIQUM](how-to/setup-aiqum.md) - Add Active IQ Unified Manager instances, store their credentials, and check the connection
- [Set Up Console and Its Agents](how-to/setup-console.md) - Configure a Console (BlueXP) account at the root or per scope, add its agents, and check them with nf doctor
- [Set Up Digital Advisor](how-to/setup-digital-advisor.md) - Store a Digital Advisor personal access token or refresh token, and check that it works
- [Set Up the DII API](how-to/setup-dii.md) - Connect to Data Infrastructure Insights with a read-only token, add tenants, and add the optional read-write key
- [Slash Commands and Workflows](development/ai/slash-commands.md) - Reference for the slash commands and dual-agent workflow this project ships with
- [Subsystem Audit (2026-11)](plans/subsystem-audit-2026-11.md) - Audit of every pynetappfoundry subsystem covering patterns, libraries, bugs, refactors, documentation drift and test gaps, with a ranked backlog.
- [Template Management](template/manage.md) - Unified interface for creating projects, checking updates, and syncing
- [Template Tools Reference](template/tools-reference.md) - Complete reference for all template tools in tools/pyproject_template/
- [Tooling Roles and Architectural Boundaries](development/tooling-roles.md) - What each tool is for, who uses it, and where runtime code ends and dev tooling begins
- [Unit Registry](development/unit-registry.md) - Standalone unit registry for ONTAP API field measurements
- [Use Scopes to Separate Environments](how-to/use-scopes.md) - Split the config directory into scopes, each with its own inventory, credentials and thresholds, and check one scope at a time
- [Using This Template](template/index.md) - Overview of using pyproject-template for your Python projects
<!-- END:all -->

---

## Contributing to Documentation

When adding new documentation:

1. Add frontmatter with `title`, `description`, `audience`, and `tags`:
   ```yaml
   ---
   title: My New Guide
   description: Short description for the index
   audience:
     - users
     - contributors
   tags:
     - setup
     - getting-started
   ---
   ```

2. Place the file in the appropriate directory

3. Run `python tools/generate_doc_toc.py` to update this index

4. The pre-commit hook will also run automatically on commit
