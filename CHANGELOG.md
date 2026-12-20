# Changelog — Antigravity God Mode PM

All notable changes to this plugin are documented in this file following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and Semantic Versioning.

---

## [2.1.7] - 2026-12-20

### Added
- **Orchestrator (`*0`) Direct Code-Write Guard (`gm_core/hook_policies.py`, `skills/god-mode/SKILL.md`)**:
  - `PreToolUse` now blocks (`"deny"`) direct `write_file`, `edit_file`, and shell/inline-script source mutations by non-Release `*0` Orchestrators on application source files in code projects, permitting only coordination artifacts (`artifact_dir`, `own_brain`, `HANDOVER*.md`, `CONTRACT*.md`, `spec.json`, `0_MAPPA_GOD_MODE.md`) and shared root manifests while exempting designated `Release Regia` control towers for merge/changelog/release duties.
  - Clarified the **Mature Chat (Per-Domain)** rule in `SKILL.md` (`1` mature `*1` `frontend` + `1` mature `*1` `backend` room rather than coding monolithically inside `*0`).
- **Hard Release Gatekeeper on `DEPLOY_REQUEST` (`gm_core/deploy.py`, `orchestrator_tools.py`, `bridge_locks.py`, `cli.py`, `entity_director.py`)**:
  - Every `bridge-send --kind DEPLOY_REQUEST` (and `promote --require-release-gate`) now enforces (a) separate `--fe-signoff` + `--be-signoff` confirmations from distinct `*1` Frontend and Backend departments (or explicit `--single-owner-ack`), and (b) a verified `--e2e-prod-matrix` (`APP_ENV=production`, zero `localhost` route-guard bypass, interactive buttons, links/redirects, full CRUD upload+reload+delete cycle, and all target domains), surfacing `release_gatekeeper` metadata in `release-regia-status`.

---

## [2.1.6] - 2026-12-20

### Added
- **Cross-Platform Windows / macOS / Linux Plugin Portability (`hooks.json`, `gm_core/hook_shell.py`, `gm_core/handover_docs.py`, `skills/*/SKILL.md`)**:
  - Updated `hooks.json` lifecycle commands with automatic `python3 -B -> py -3 -B -> python -B` fallback so out-of-the-box `agy plugin install .` runs cleanly on Windows (`cmd /c` with Python Launcher `py.exe` or `python.exe`) as well as macOS and Linux (`sh -c`) while preserving `stdin` hook payloads intact.
  - Extended `hook_shell.py` binary normalizers (`_normalize_cli_binary_name`, `_is_python_exe`) and child `PreToolUse` AST/script guards to recognize `py`, `py.exe`, `python.exe`, and `python3.exe`, plus plugin-installed script paths (`~/.gemini/config/plugins/antigravity-god-mode-pm/scripts/`).
  - Documented deterministic `<GM_SCRIPTS>` resolution from `SKILL.md` (`<SKILL_DIR>/../../scripts` for plugin installs and `<SKILL_DIR>/scripts` for standalone skill installs) across `god-mode` and `cto-sesto-senso`.
- **Unified v2.1 Naming, Permanent Archive Unplugging & Hierarchy Self-Healing (`gm_core/naming.py`, `entity_director.py`, `orchestrator_ops.py`, `hook_policies.py`)**:
  - Standardized natural-spaced sidebar titles (`DIRECTOR | <Entity> — <Topic>`, `RELEASE | ...`, `ORCH | ...`, `Dept <N> | ... (P<N>)` and IT equivalents) with full legacy parser compatibility.
  - Retired/rolled-over rooms are automatically renamed `X ARCHIVIO | ... (ex-Dir / ex-Reg / ex-Ril / ex-Rep)`, detached from `conversationGroupId`, short-circuited to `{}` in `PreInvocation`/`PostToolUse`, and guarded/redirected on `bridge-send`.
  - Added `director-rollover`, `hierarchy-audit` (including manual rollover transcript detection and paginated `ListConversations(includeArchived=True)` cleanup), single-shot `--expect-reply` Return-Receipt callbacks (`pending_callbacks`), Zero-Leak own-Director redirect hints, and sub-500ms read-only `radar` / `stalled-radar`.
- **Release & Deploy Gatekeeper + CTO Sesto Senso (`gm_core/entity_director.py`, `scripts/reality_census_local.py`, `skills/cto-sesto-senso/SKILL.md`)**:
  - Added composite `(repo_key, cloud_target)` Release Regia binding (`release-regia-set`, `release-regia-status`), selective staging guards (blocking `git add .`/`-A`/`-u` and `git commit -a` in coding children), `--ports-manifest` handoff metadata, AST-verified read-only `python3 -c` / `py -3 -c` and read-only `xargs` allowances in child rooms, and `<2.5s` Zero-Leak `reality-census` (worktree-aware Cloud-Twins, Port-Twins, Blast-Radius, and optional local Ollama pre-mortem).
  - Added `director-hold` pause/resume governance, Briefing Director vertical tree view, and native Android Director companion app (`android_app/`).

---

## [2.0.0] - 2026-12-07

### Added
- **Company / Entity Director (`scripts/gm_core/entity_director.py`, `naming.py`, `cli.py`)**:
  - Added 4-level organizational hierarchy (`**D Director -> *0 Orchestrators -> *N Children -> *N.M Grandchildren`) via `director-init`, `director-attach`, `director-detach`, `director-gate`, and `director-status` with zero background timers and zero idle token burn.
  - Added strict Zero-Leak `isolation_tier` boundaries (`public_oss`, `enterprise_client`, `internal_platform`) preventing cross-entity leakage across unrelated companies or public/private repositories.
  - Added `PreToolUse` Director role guards blocking `director` rooms from directly mutating repository code or spawning operational child rooms, plus Entity-level human approval gates (`spend`, `deploy`, `client_comm`) blocking live deployments when `gates.deploy.locked` is active.
- **Tracked Cross-Orchestrator Convoys (`convoy-create`, `convoy-advance`, `convoy-list`)**:
  - Tracks end-to-end work packages across sister Orchestrators of the same Entity (e.g., Client/PM Orchestrator <-> Engineering Orchestrator) with automatic disk-bridge dispatch/return and passive `PreInvocation` / `active-links` visibility.
- **Multi-Folder Repository Customs (`refinery-check`, `protected_repos.json`, `tree_registry.py`)**:
  - Resolves canonical physical paths and `git rev-parse --git-common-dir` across all active trees and folders on the machine to detect overlapping uncommitted edits across separate projects or worktrees.
  - Added lockless `runtime/protected_repos.json` snapshot so even unregistered chats receive a `PreToolUse` `force_ask` prompt before editing `prod_locked` paths owned by an active Orchestrator.
  - Fixed `register_project_workspace` in `tree_registry.py` so multi-workspace Antigravity `project_id` entries never overwrite the primary `project_name`.
- **Optional Native Right Side-Panel UI Plugin (`ui_plugin/god-mode-panel/`)**:
  - Added a zero-dependency native Antigravity `sidecar_sdk` auxiliary pane (`SIDECAR_UI_ENTRYPOINT_AUX_PANE`, zero `hooks.json` so zero duplicate hook runs) displaying Zero-Leak Entity tabs, live Context Window memory bars, tracked Convoys, interactive Gate lock/unlock toggles, multi-folder customs warnings, and click-to-speak TTS (`Audio: ON/OFF`).
- **Windows CI Hardening (`.github/workflows/ci.yml`, `gm_core/storage.py`)**:
  - Added `shell: bash` across CI steps and cross-platform `msvcrt` / fallback file-locking when `fcntl` is unavailable on Windows.

---

## [1.4.0] - 2026-12-05

### Added
- **Universal Domain Model & Compact Naming (`gm_core/config.py`, `gm_core/naming.py`, `docs/ADVANCED_ARCHITECTURE.md`)**:
  - Generalized God Mode to 13 built-in domains (`frontend`, `backend`, `ai_ml`, `devops_infra`, `data_db`, `design_media`, `docs_copy`, `qa_testing`, `marketing`, `sales`, `operations`, `logistics`, `custom`) with out-of-repo domain customization via `god-mode-local.json`.
  - Replaced legacy `[GM | Project | Gen1 > Label]` titles with compact v1.4 titles (`*0 <Tag> — Orch <Topic>`, `*N <Tag> · <Area> — <Topic>`) paired with normalized `annotations.tags` (`gm`, `god-mode`, `tag:`, `role:`, `domain:`, `seq:`, `date:`) and full legacy parser compatibility.
  - Migrated user-facing `--workstream` flags and docs while keeping `--cantiere` CLI aliases and `"cantieri"` state keys 100% backward compatible.
- **Zero-Touch Bootstrap, Pre-Flight Diagnostics & Access Ledger (`gm_core/doctor.py`, `gm_core/cli.py`, `gm_core/storage.py`)**:
  - Added `doctor [--access] [--repair] [--json]` inspecting Language Server connectivity, `mcp_config.json` server names (zero secret/env value ingestion), `hooks.json` `read_file` matcher coverage, registry integrity, and status bar health (`CARTELLA SPOSTATA` / `FOLDER MOVED` check).
  - Added `access-record` and `access-status` storing validated tool/service access facts (`chmod 0o600` in `runtime/validated_access.json`, literal-secret guarded) and surfacing them at `init` and Orchestrator turn 1.
  - Added `bootstrap [--dry-run | --apply]` to auto-detect repository layout and build a minimal working workstream plan without hand-writing JSON.
  - Added `ExternalTerminalError` producing a 2-line stderr diagnostic (`exit 1`) outside IDE terminals instead of raw stack traces, plus `.bak` backup and recovery via `repair_corrupt_registry`.
- **Passive Server-Restart Dormancy & Status Bar Diagnostics (`gm_core/adapters.py`, `scripts/update_status_bar.py`)**:
  - Added `sync_server_session_restart()` (`runtime/server_session.json`) to mark chats `dormant_after_restart` when the Antigravity Language Server address changes and clear dormancy on the next active turn, plus zero-timer macOS desktop wakeup hints on `bridge-send`/`done`.
  - Added `CARTELLA SPOSTATA` / `FOLDER MOVED` warning card, recent `hook_errors.log` banner (`hook_errors_count`), and explicit memory source labels (`real` / `est.` / `no data`, IT/EN) in `update_status_bar.py`.
- **3-Level Hook Hardening, Secret Guard & Lockless Fast-Path (`hooks.json`, `gm_core/hook_policies.py`, `gm_core/hook_shell.py`, `gm_core/storage.py`)**:
  - Added `read_file` to `PreToolUse` matcher, blocking child reads and shell reads (`cat`/`head`/`less`/redirects) of secret files (`.env*` excluding examples/samples/templates, private keys, credential files) and blocking literal secret patterns in child writes/edits.
  - Implemented 3-level `PreToolUse` verdicts (`allow`, `force_ask`, `deny`) with fail-closed `force_ask` fallback on hook exceptions for mutative/read tools and fail-open behavior on `PreInvocation`.
  - Moved lock heartbeats into a lockless `PostToolUse` fast-path (no-op unless locks are held) and added `transcriptPath` multi-edition resolution (`antigravity/`, `antigravity-cli/`, `antigravity-ide/`).
- **Modular Core Split, CI Matrix & ELv2 Licensing (`scripts/gm_core/`, `.github/workflows/ci.yml`, `LICENSE`, `plugin.json`)**:
  - Refactored `god_mode.py`, `god_mode_registry.py`, and `god_mode_hook.py` into thin backward-compatible facades backed by cohesive modules under `scripts/gm_core/`.
  - Rewrote `README.md` for 60-second onboarding with verified behavior boundaries, trimmed `SKILL.md` to 59 lines + `references/CLI_AND_RECOVERY.md`, added `docs/ADVANCED_ARCHITECTURE.md`, added cross-platform GitHub Actions CI (`ubuntu-latest`, `macos-latest`, `windows-latest`), and updated `LICENSE` to Elastic License 2.0 (`ELv2`, Copyright (c) 2026 Nicola Cuomo).

---

## [1.3.0] - 2026-12-02

### Added
- **Dormant vs Active Chat Detection (`god_mode_registry.py`, `god_mode.py`, `SKILL.md`)**:
  - `evaluate_chat_activity()` and `inspect_transcript_activity()` combine `GetConversation` `run_state`, `transcript.jsonl` event age, unread `bridge/inbox/` queue/age (`300s` threshold), and cross-workspace matching inside `_collect_active_links_for_tree` and `active-links`.
  - Clearly distinguishes `paused after turn end`, `dormant - reopen needed`, and `cross-workspace - dormant` (with matching Italian labels) instead of marking idle threads as unconditionally active.
  - `bridge-send` surfaces `execution_state`, `is_dormant`, `dormant_reason`, and an explicit `dormant_warning` when targeting dormant or cross-workspace threads.
- **Project Type Presets, Customizable 5-Box Status Bar & Guided Local Setup (`update_status_bar.py`, `god_mode.py`)**:
  - Added `--project-type` presets (`programmazione`, `grafica`, `documentazione`, `ricerca` in IT & EN), `status_bar.custom_titles` / `status_bar.custom_labels` / `status_bar.project_badge` overrides, auto-resolution from `GOD_MODE_STATE.json` / `god-mode-local.json`, and an inline `1px`-bordered `Type:` / `Tipo:` indicator.
  - Added `god_mode.py setup-local` with ready team presets (`software`, `creative`, `marketing`, `research`) and `--custom-box` overrides to configure local departments and language without editing JSON manually.
- **Intelligent Feedback Capture & Anonymized OSS Issue Export (`security_audit.py`, `god_mode.py`, `.github/ISSUE_TEMPLATE/ux_feedback.yml`, `SKILL.md`)**:
  - Added reusable `audit_text()`, `sanitize_text()`, and `sanitize_structure()` helpers inside `scripts/security_audit.py`.
  - Added `god_mode.py feedback-log` to capture scrubbed operational diagnostics (`chmod 0o600` inside `runtime/feedback/`) and `god_mode.py feedback-export` (`--dry-run` default) enforcing Zero-Leak audit validation before building a pre-filled GitHub Issue URL or executing `gh issue create` only with explicit `--send --confirm-send`.
  - Added `.github/ISSUE_TEMPLATE/ux_feedback.yml` structured for `Dormant chat / status mismatch`, `Custom domains / lights`, `Bridge / handover`, and `Bug`.
- **2-Level Hybrid Positioning (`God Mode` vs `/teamwork` & `/swarm`), Clickable Step 0 Intake & 4 Closing Cards (`README.md`, `SKILL.md`)**:
  - Documented the 2-level hybrid architecture distinguishing persistent multi-chat isolation from ephemeral in-room `/teamwork [skip-interview]` parallelism, added clickable `ask_question` Step 0 intake guidance, and standardized optional 4-card release summaries (`1_Incarico`, `2_Briefing`, `3_Avanzamento`, `4_Consegna`).

### Fixed
- **Preserved `owned_paths` & Dedicated Workstream Subfolders on Rollovers (`god_mode_registry.py`, `god_mode.py`)**:
  - Auto-assigns non-conflicting `workstreams/<slug>` folders when omitted and preserves full `owned_paths` arrays across Orchestrator and child rollovers (`R1 -> R2 -> ...`).
- **Immediate Spool Alert Visibility, Safe AppleScript Escaping & Unread Bridge `done` Guard (`god_mode_registry.py`, `god_mode.py`)**:
  - Added read-only spool overlay (`list_spooled_alerts_readonly`, `overlay_spooled_alerts`) so `🟡 WAITING_HUMAN` alerts staged inside sandboxes appear immediately in `active-links`, `update_status_bar.py`, and registry queries before hook drain.
  - Escaped AppleScript title/body/sound payloads (with soundless fallback) in `send_notification()` to eliminate `syntax error (-2741)`.
  - Added `peek_unread_bridge_messages()` guard to `god_mode.py done` blocking premature closure on unread bridge messages unless `--force` is passed, plus `active-links --all` deduplication by `chat_id` across parallel rollover generations.
- **Automatic Child Handoff on Git/Deploy Block & `PreInvocation` Hook Deduplication (`god_mode_hook.py`, `god_mode.py`, `SKILL.md`)**:
  - Updated `FORBIDDEN_CHILD_GIT_DEPLOY_RX` denials and `write_handover_file()` guidance so child chats immediately hand off verified work to the Orchestrator instead of stalling or requesting unnecessary release sub-chats.
  - Consolidated unread bridge notices, `[God Mode Action Required]`, and `[God Mode Active Chats]` into a single compact `injectSteps` `systemMessage` (deduplicating alerted chats) and suppressed redundant mid-turn `invocationNum > 1` re-injections unless unread messages, alert signatures, or rollover status change.
  - Normalized quoted CLI arguments (`_strip_quoted_args`) before matching `REGIA_COMMIT_DEPLOY_RX` and `FORBIDDEN_CHILD_GIT_DEPLOY_RX`, preventing false-positive hook blocks on text flags such as `--first-step` or `--summary`.

---

## [1.2.0] - 2026-11-30

### Added
- **Step 0 Automatic Environment Detection & Scaffolding (`env-init` / `env-status`)**:
  - `god_mode.py init` and `god_mode.py plan` automatically detect software/code/skill projects (`software_product` project type, heavy-coding domains, `.git` repositories, or manifest/source markers) without isolated environments and emit `environment_setup_required: true`, `recommended_mode` (`3-tier` or `2-tier`), and `prompt_for_user` before any live file is modified.
  - Added `god_mode.py env-init` (`--mode 2-tier|3-tier`, `--dev-path`, `--staging-path`, repeatable `--prod-paths`, `--dev-branch`, `--staging-branch`, `--create-worktrees`, `--dry-run` default / `--apply`), persisting `environments` + `prod_paths` into `GOD_MODE_STATE.json` and `registry.json` and rendering an `Environments & Production Lock` table in `0_MAPPA_GOD_MODE.md`.
  - Added `god_mode.py env-status` to inspect Git branches/dirty state across Dev, Staging, and Production, verify `prod_paths` lock integrity in `registry.json`, and surface staging verdicts, pre-release snapshots, and recent promotions.
- **Physical `prod_paths` Lock in `PreToolUse` Hook (`god_mode_hook.py`)**:
  - `PreToolUse` blocks direct `write_file`, `edit_file`, and mutative `run_command` operations (shell redirects, `rm`/`mv`/`cp`/`touch`/`sed -i`, mutative Git commands, deploys, inline scripting) targeting any configured `prod_paths` **for every chat in the tree, including the Primary Orchestrator**, allowing only sanctioned unchained `god_mode.py promote` / `rollback` commands from the Orchestrator and emitting clear remediation guidance (`dev_path` + `promote`).
  - `validate_spec` and `spawn-child` reject `owned_paths` pointing to or overlapping `prod_paths`.
- **Controlled Release Command (`god_mode.py promote`)**:
  - Defaults to safe `--dry-run`, comparing source vs target SHA256 hashes (always excluding `runtime/`, `.git/`, `__pycache__/`, `HANDOVER*.md`, `GOD_MODE_STATE.json`, `.env*`), running `--test-cmd` and `--audit-cmd` gates, and printing the full release plan without touching target bytes.
  - With `--apply`, rejects failed gates, automatically captures a `pre_promote_<version>_<ts>` SHA256 snapshot inside `<target>/runtime/snapshots/` (leaving `runtime/registry.json` untouched), copies files atomically, verifies post-copy SHA256 checksums, appends an entry to `runtime/promotions_log.jsonl`, and outputs the exact `rollback --version pre_promote_... --apply` command.
- **`schema_version` Pinning & Legacy Compatibility**:
  - New trees pin `"schema_version": "1.2.0"` in `GOD_MODE_STATE.json` and `registry.json`; existing trees without `schema_version` stay pinned in `"1.1.0"` compatibility mode so active client threads remain untouched until explicitly migrated.

### Fixed (v1.1.1 Field Hardening Backlog)
- **Snapshot `target_dir` Persistence**: `create_skill_snapshot`, `list_skill_snapshots`, and `rollback_skill_snapshot` persist and honor `target_dir` so `rollback --version` resolves the original target directory automatically.
- **Bridge Unread Message Inheritance on Rollover (`R1 -> R2 -> R3`)**: `god_mode.py rollover` migrates unread bridge messages (from both primary inbox and sandbox spool) from the outgoing Orchestrator or workstream to the new generation.
- **Prevented Premature `DONE` Closure on `WAITING_HUMAN` Children**: `cmd_done` on a superseded Orchestrator (`R1`/`R2` after rollover) no longer closes the active tree, `cmd_done` refuses premature closure when `WAITING_HUMAN` children or unacked `WAITING_HUMAN` nodes remain unless `--force` is passed, and `close_tree_in_registry` preserves `WAITING_HUMAN` nodes unless forced.
- **Sandbox-Safe `god_mode.py alert` via `0700` Temp Spool**: When `update_json_locked` on `registry.json` raises `PermissionError` inside a sandbox, `record_alert_in_registry` stages the alert in a `0700` temp spool (`ALERT_FALLBACK_SPOOL_DIR`) automatically drained in `SessionStart`, `PreInvocation`, `check`, and `active-links`.
- **Legacy `0_MAPPA_GOD_MODE.md` Sync & Unified `check` / `active-links` CLI Flags**: Unified `--state-dir`, `--chat-id`, `--all`, `--include-closed`, `--include-done`, `--include-self`, `--live-titles`, `--live-api`, and `--json` across `check` and `active-links`, syncing live IDE titles on legacy nodes back into `registry.json`, `GOD_MODE_STATE.json`, and `0_MAPPA_GOD_MODE.md`.

---

## [1.1.0] - 2026-11-30

### Added
- **Scalable Structured Chat Naming & Searchable Tags**:
  - Standardized titles with stable project tag, explicit hierarchy (`ORCH *0`, `CHILD *1`, `SUB *2.1` in EN; `REGIA *0`, `FIGLIO *1`, `NIPOTE *2.1` in IT), department/domain label, and compact `YYMMDD` date, preserving `*N` sequence numbers across rollovers (`R2`, `R3`).
  - Added universal business domains: `marketing`, `sales`, `operations`, `logistics`.
  - Persisted `project_tag`, `project_type`, `seq_num`, `seq_label`, `created_at`, and `date_code` in state, registry, and Antigravity metadata tags.
- **Step 0 Lean Project Classification & Fixed 4-Line Child Reports**:
  - Orchestrator classifies the project type (`software_product`, `client_delivery`, `marketing_campaign`, `internal_ops`) before spawning so only essential workstreams are opened.
  - Every generated `HANDOVER_*.md` and bootstrap prompt enforces a uniform 4-line child status report back to the Orchestrator.
- **Minimal 4-Symbol Native Chat Links**:
  - `active-links` and `PreInvocation` reminders format native clickable Markdown links (`[Title](conversation://<id>)`) prefixed with only four status indicators (`🟢` active, `🟡` waiting, `❌` blocked, `✅` completed/archived on request).
- **SHA256 Versioned Snapshots & Safe Rollback CLI**:
  - Added `god_mode.py snapshot`, `god_mode.py list-snapshots`, and `god_mode.py rollback` (`--dry-run` by default, `--apply` with automatic `pre_rollback_*` safety backup).
  - Snapshots and rollbacks verify SHA256 checksums for every code/documentation file while keeping `runtime/` and active chat trees untouched.
- **Governance & Maintenance Docs**:
  - Added `CHANGELOG.md`, `AGENTS.md`, and `DEV_DIARY.md` (zero-leak release journal).

### Fixed
- **Relative `owned_paths` in `PreToolUse` Hook (`write_file`, `edit_file`, `run_command`)**:
  - `_is_under_dir` now resolves both candidate paths and relative `owned_paths` against the node's `workspace_path` (with tree `workspace_path` fallback and `os.path.realpath` symlink normalization).
  - Shell command inspection now tracks `cd <dir>` targets and resolves `handover_path` via `_same_resolved_path`.
  - Fixed `collect_git_owned_snapshot` to resolve relative `owned_paths` against `workspace_path`.
- **Broken HTML `Open chat` Button inside Sandboxed Status Bar**:
  - Removed non-working `<a href="conversation://...">` buttons from `update_status_bar.py` banners; clickable links are surfaced natively in chat text.
- **Orchestrator <-> Child `projectId` Alignment & Sandbox-Safe Bridge Spool**:
  - `cmd_init` preserves the Orchestrator's real `ANTIGRAVITY_PROJECT_ID` when `--project-id` conflicts, emitting a warning instead of splitting future children into another project.
  - `cmd_plan` and `cmd_spawn_child` no longer let stale `projects_map.json` entries override `project_id` when `target_workspace` equals the parent workspace.
  - `cmd_spawn`, `cmd_spawn_child`, and `cmd_rollover` query live `GetConversation` metadata to align same-project children to the Orchestrator's immutable `projectId`, preserving native `send_message` instant wakeup.
  - Added `rollover --align-project` to cleanly re-anchor legacy children stuck under a mismatched `projectId`.
  - `write_bridge_message` automatically falls back to a `0700` temp spool when running inside a restricted sandbox, automatically drained by `SessionStart` and `PreInvocation`, and `bridge-send` reports `wakeup_required`, `wakeup_link`, and optional `--notify` for true cross-project chats.

---

## [1.0.0] - 2026-11-29

### Added
- Multi-level Matrioska orchestration (`Orchestrator -> Child -> Grandchild`, `MAX_DEPTH=2`, `MAX_ACTIVE_CHILDREN=4`).
- Contract-First automatic `CONTRACT_<project>.md` generation on `frontend`/`backend` splits.
- Deterministic lifecycle hooks (`SessionStart`, `PreInvocation`, `PreToolUse`, `PostToolUse`, `Stop`) enforcing `owned_paths`, `.env*` & shared manifest protection, child Git/deploy blocks, and Orchestrator pre-commit integration gate.
- Compact 5-box live HTML status bar with real post-compaction memory tracking (`Compact X/3`).
- Cross-project disk bridge with hop circuit breaker (`MAX_ROUTING_HOPS=2`), resource lease locks with TTL, cross-platform notifications, E2E test suite, and Zero-Leak Security Audit.
