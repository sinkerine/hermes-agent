# Hermes Agent Constitution

## Core Principles

### I. Prompt Cache Integrity (NON-NEGOTIABLE)

- Per-conversation prompt caching MUST be preserved across all frontends. Code MUST NOT mutate
  past context, swap toolsets, reload memories, or rebuild the system prompt mid-conversation;
  the sole permitted exception is context compression.
- Slash commands that modify system-prompt state MUST defer changes to the next session unless
  invoked with an explicit opt-in `--now` flag.
- Any change to the stock system prompt or model tool surface MUST regenerate the snapshot via
  `scripts/ci/prompt_surface.py render`, pass `tests/ci/test_prompt_surface.py`, and receive
  `hermes-agent-core` approval.
- *Rationale*: Invalidating the cached prompt prefix mid-conversation multiplies user API costs
  and degrades responsiveness across CLI, TUI, Desktop, Web, ACP, and gateway sessions.

### II. Narrow Core, Edge Extensibility

- New capability MUST live at the edges rather than expanding the core. Contributors MUST choose
  the highest rung on the footprint ladder that solves the task: extend existing code → CLI
  command + skill → service-gated tool (`check_fn` answers reachability or opt-in, never
  per-session surface) → plugin → MCP server in the catalog → new core tool.
- Core MUST NOT import a specific bundled plugin, and plugins MUST use only the published plugin
  API (`hermes_cli/data/plugin_api.json` and `ctx`). New core/plugin boundary crossings are
  forbidden and enforced by `scripts/boundary_lint.py`.
- Third-party products and new memory providers MUST ship as standalone plugin repositories
  rather than entering the core tree. Hooks without a concrete consumer are forbidden.
- *Rationale*: Every core tool definition is sent on every API call; keeping the core narrow
  protects prompt budget, startup latency, and modular isolation across 25+ platform integrations.

### III. Profile Isolation & Host Portability (NON-NEGOTIABLE)

- One process serves many profiles. Code running outside a turn (boot probes, eviction, tickers,
  deferred callbacks, RPC methods, thread hops, child spawns) MUST explicitly bind the owning
  profile scope; unbound reads of `os.environ`, module globals, or import-time values are
  forbidden (`HX002`/`HX004`/`HX005`/`HX012`, `PS-P05`/`PS-P06`).
- Code MUST NOT hardcode `~/.hermes`; paths MUST use `get_hermes_home()` and user-facing text
  MUST use `display_hermes_home()` (`HX001`).
- Process identity MUST NOT be inferred from argv substrings (`HX003`). Machine facts and
  executable lookup MUST go through `hermes_platform`.
- Secrets MUST be stored exclusively in `.env`. Non-secret behavioral configuration MUST live in
  `config.yaml` rather than introducing new `HERMES_*` environment variables.
- *Rationale*: Unbound state silently leaks across profiles, while hardcoded paths and ad-hoc
  platform probes break cross-platform reliability on Linux, macOS, and Windows/WSL2.

### IV. Code Health & Structural Discipline

- Python code MUST import cleanly on Python 3.11 (no PEP 695 syntax), perform no import-time
  side effects other than tool registration (no I/O, threads, config, or env reads), and keep
  imports at module top without topic modules importing package facades.
- New Python units MUST respect complexity and size ratchets: functions CC ≤ 20, ≤ 300 lines,
  nesting ≤ 6; files ≤ 2,000 lines. Existing units above these limits MUST NOT grow and MUST
  move extracted code into topical sibling modules (`<stem>/<topic>.py` behind a thin
  `<stem>/__init__.py` facade).
- Internal refactors MUST execute a clean cutover: migrate every caller, update affected docs in
  the same change, and leave no re-export shims, dead flags, or defensive `try/except: pass`
  wrappers around infallible code.
- Dependencies in `pyproject.toml` MUST declare upper bounds (`>=floor,<next_major`), git URLs
  and Actions MUST be pinned to a SHA, and `uv.lock` MUST be updated via `hermes pm lock`.
- *Rationale*: Enforced ratchets and clean module boundaries prevent god-files, circular imports,
  and unmaintainable compatibility layers.

### V. Behavior-Contract Verification

- Tests MUST be executed through `scripts/run_tests.sh`, never bare `pytest`, and MUST NEVER
  write to `~/.hermes/` (always use an isolated temporary `HERMES_HOME`).
- Tests MUST verify observable behavior contracts; change-detector tests, source-reading tests,
  and faking `sys.platform` instead of using `@pytest.mark.platforms(...)` are forbidden.
- Every blocking lint and static check in `python scripts/check` (`just check`) MUST pass before
  acceptance. Any new config key or slash command MUST ship with its documentation so
  `tests/ci/test_docs_drift.py` passes.
- *Rationale*: Contract tests catch real regressions without coupling to internals, and isolated
  test environments prevent corrupting developer or user state.

### VI. Independent Roles (NON-NEGOTIABLE)

- The orchestrator MUST NOT edit product code, tests or harnesses.
- Every writing task MUST have exactly one executor. Executors MAY write at the same time only in
  separate worktrees, on lanes that the task graph in tasks.md marks as independent and whose paths
  do not overlap. At most three MAY run at once.
- One executor MUST integrate each wave, and only it MAY write files shared between lanes. Nothing is
  accepted until it is verified on the integrated source.
- Verification and review MUST use separate fresh-context agents that did not write the change.
- Source and HEAD MUST stay frozen while a verifier or reviewer reads them.

### VII. Evidence-Gated Acceptance

- Every acceptance criterion MUST map to a test or check in tasks.md.
- Behavior changes MUST have a test that fails before the change and passes after it.
- Each milestone in tasks.md MUST end with verification, and the feature MUST end with independent review.
- Each review scope MUST have at most three review rounds. Confirmed Critical or Important findings block acceptance.

### VIII. Human Approval

- Implementation MUST NOT start before a human approves the spec, plan and tasks.
- New E2E resource costs MUST be approved by a human before execution.

## Security & Architectural Constraints

- **Security Disclosure (`SECURITY.md`)**: §3.1 vulnerability findings MUST be reported privately
  via GitHub Security Advisories or `security@nousresearch.com` and MUST NEVER appear in public
  issues, PRs, commits, or comments. §3.2 hardening proceeds through normal public workflow.
- **Telemetry & Secrets**: Outbound telemetry MUST NOT be added without an explicit opt-in gate.
  Secret-resolution errors MUST return metadata only and MUST NOT expose raw secret values.
- **TypeScript Frontends (`apps/desktop/`, `ui-tui/`)**: UI code MUST use feature-owned
  nanostores over threaded state, thin route roots, `interface` for props and shared shapes, and
  table-driven dispatch over condition ladders. Desktop code MUST keep routes in `src/app`, atoms
  in `src/store`, and pure helpers in `src/lib`.
- **Environment Management**: Contributors MUST NOT mutate Hermes environments with raw `pip` or
  `uv`; environment provisioning and locking MUST go through `hermes pm` / `./activate` / Nix.

## Development Workflow & Quality Gates

- **Isolated Development**: Provision via `./activate` or the Nix dev shell using an isolated
  `HERMES_HOME` and `HERMES_RUNTIME_DIR`.
- **Verification Scope**: Run `python scripts/check` (`just check`) and targeted
  `scripts/run_tests.sh` suites covering changed behavior and callers. Run `scripts/boundary_lint.py`
  when modifying core or plugin boundaries. Desktop E2E suites MUST run only on explicit request.
- **Code-Health Waivers**: `# noqa` does NOT waive `HX0xx`/`PS-P0x` findings; justified waivers
  MUST use `# health: allow <RULE> -- <why>`.
- **Spec-Driven Delivery**: Work follows the Spec Kit lifecycle (specify → plan → tasks → human
  approval → isolated wave execution → independent verification → independent review). Every bug
  fix MUST ship with 1–2 invariant tests proven red on the base before passing on the change.
- **Branch Hygiene**: Feature branches MUST be rebased onto `main` before merging so stale
  branches cannot silently revert newer fixes; salvage changes via cherry-pick to preserve
  authorship.

## Governance

- This constitution governs Spec Kit specifications, plans, tasks, and reviews for Hermes Agent
  and supersedes conflicting ad-hoc practices. Area-specific technical guidance resides in the
  root `AGENTS.md` and each area's nested `AGENTS.md` per its routing table.
- **Amendment Procedure**: Amendments MUST be proposed with clear rationale, reviewed and
  approved by a human maintainer, and accompanied by a Sync Impact Report (removed before commit)
  plus any required migration notes.
- **Versioning Policy**: Constitution versions follow `MAJOR.MINOR.PATCH` semantic versioning:
  - `MAJOR`: Backward-incompatible principle or governance removals or redefinitions.
  - `MINOR`: New principle or section added, or materially expanded guidance.
  - `PATCH`: Clarifications, wording adjustments, typo fixes, or non-semantic refinements.
- **Compliance Review**: Every specification, implementation plan, task list, PR, and independent
  review MUST verify compliance with these principles. Unresolved Critical or Important findings
  block acceptance.

**Version**: 1.0.0 | **Ratified**: 2026-12-19 | **Last Amended**: 2026-12-19
