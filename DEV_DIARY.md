# Engineering Field Diary — Antigravity God Mode PM

A concise, zero-leak record of real-world field lessons that drove architectural refinements across releases.

---

## v2.1.7 (2026-12-20) — Preventing Monolithic `*0` Orchestrators & Enforcing Hard `DEPLOY_REQUEST` Sign-Offs

### 1. Why `*0` Orchestrators Had to Be Blocked from Writing Application Source Code
Field telemetry showed that leaving `write_file`/`edit_file` open to `*0` Orchestrators tempted agents to misread "prefer 1 focused mature chat" and write both Frontend and Backend code inside a single `*0` window—saturating context memory and skipping cross-department contract verification. Treating non-Release `*0` rooms like architectural conductors (allowing contracts, `spec.json`, `HANDOVER.md`, and shared manifests while denying direct edits or shell writes on application source files, and keeping designated `Release Regia` towers free to resolve merges/changelogs) forces clean `*1` `frontend` + `*1` `backend` separation every time.

### 2. Hard Release Gatekeeper (`FE + BE` Dual Sign-Off & Production-Mode E2E Matrix)
To prevent premature cloud releases, `bridge-send --kind DEPLOY_REQUEST` (and `promote --require-release-gate`) now deterministically requires distinct `--fe-signoff` and `--be-signoff` verdicts (or an explicit `--single-owner-ack`) paired with a non-placeholder `--e2e-prod-matrix` certifying `APP_ENV=production` checks (zero `localhost` bypass, every interactive button, link/redirect, full CRUD upload+reload+delete cycle, and all target domains).

---

## v2.1.6 (2026-12-20) — True Out-of-the-Box Cross-Platform Install, Archive Unplugging & Release Control Tower

### 1. Eliminating Hidden First-Install Friction Across macOS, Linux, and Windows
Validating the plugin from a brand-new external user's perspective surfaced two classic "works on the author's machine" traps: `hooks.json` invoked `python3` directly (which fails on standard Windows Python installs that expose `py -3` or `python.exe`), and `SKILL.md` showed repo-relative `scripts/god_mode.py` paths that break as soon as a user opens an empty project folder outside the plugin directory. Chaining `python3 -B -> py -3 -B -> python -B` in `hooks.json` (which preserves `stdin` intact across missing binaries), teaching `hook_shell.py` to normalize `.exe` and `py` launchers, and resolving `<GM_SCRIPTS>` directly from the loaded `SKILL.md` path makes `agy plugin install .` work out of the box on every platform.

### 2. Why Archived Rooms Needed `X ARCHIVIO |` Renaming and Permanent Group Unplugging
Archiving superseded chats after `Compact X/3` rollovers hid them from the default list, but typing `Director` or `Regia` in sidebar search still surfaced dozens of retired generations, and shared `conversationGroupId` links kept associating old rooms with active threads. Prefixing retired titles with `X ARCHIVIO | ... (ex-Dir / ex-Reg / ex-Ril / ex-Rep)`, clearing `conversationGroupId`, short-circuiting hooks on retired nodes, and routing `bridge-send` to the active successor permanently isolates history from live operations.

### 3. Release Control Tower, `reality-census`, Return-Receipts & Sub-500ms Stalled Radar
Running parallel multi-repo entities exposed three operational hazards: sibling repositories sharing a cloud project target, unacknowledged handoffs causing ping-pong wakeups, and dormant rooms holding unread bridge messages. Binding `release-regia-set` to composite `(repo_key, cloud_target)` keys paired with `<2.5s` `reality-census`, single-shot `--expect-reply` Return-Receipts, native same-project `send_message` primary delivery, and a single-RPC `<500ms` read-only `radar` keeps multi-chat delivery deterministic at zero idle token cost.

---

## v1.4.0 (2026-12-05) — Prompt Diet, Doctor, 3-Level Hook Hardening & Modular Split

### 1. Putting `SKILL.md` on a Diet and Shortening Chat Titles
Real multi-workstream sessions exposed two ergonomic bottlenecks: an oversized `SKILL.md` inflated every prompt budget, and bracketed `[GM | Project | Gen1 > Domain]` titles truncated in narrow sidebars before showing the task name. Trimming `SKILL.md` to 59 lines (moving CLI tables and troubleshooting to `references/CLI_AND_RECOVERY.md`) and introducing compact `*N Tag · Area — Topic` titles paired with machine-readable `annotations.tags` keeps both context windows and sidebars crisp while keeping legacy `[GM | ...]` parsers working.

### 2. Zero-Touch Onboarding with `doctor`, `access-record`, and `bootstrap`
Users starting in external terminals or unfamiliar workspaces struggled with raw Python tracebacks when Language Server variables were missing, or hesitated to hand-write `spec.json` files. `ExternalTerminalError` now emits a two-line human recovery hint (`exit 1`), `doctor [--access] [--repair]` surfaces real runtime, hook matcher, MCP server-name, and moved-folder states (`CARTELLA SPOSTATA` / `FOLDER MOVED`), `access-record` preserves validated tool facts across resets without storing secrets, and `bootstrap` infers starter workstreams safely.

### 3. Replacing Timers with Passive Restart Dormancy & Fail-Closed 3-Level Hooks
Restarting the IDE left active-looking links pointing at silent conversations without running periodic pollers. Comparing the live `ANTIGRAVITY_LS_ADDRESS` against `runtime/server_session.json` marks untouched chats `dormant_after_restart` passively using zero timers and fires one wakeup notification when `bridge-send` or `done` targets a dormant Orchestrator. On the safety side, `PreToolUse` now guards child `read_file`, shell secret-file reads, and literal secret writes, prompts with `force_ask` on ambiguous indirect shell commands (`python -c`, `curl`, command substitutions), and delegates lock heartbeats to a lockless `PostToolUse` fast-path.

### 4. Splitting Monolithic Scripts into `scripts/gm_core/` Without Breaking Imports
Growing three ~2,000-line scripts made single-domain edits risky. Splitting internals into cohesive `scripts/gm_core/` modules behind thin `god_mode.py`, `god_mode_registry.py`, and `god_mode_hook.py` facades keeps monkeypatched test hooks, CLI aliases (`--cantiere` alongside `--workstream`), and JSON state schemas 100% compatible under cross-platform CI (`ubuntu`, `macOS`, `Windows`) and Elastic License 2.0.

---

## v1.3.0 (2026-12-02) — Operational Quality, Project Profiles, Anonymized Feedback & Hook Optimization

### 1. Eliminating "False-Green" Dormant Threads
Multi-chat runs showed child and cross-workspace threads sitting idle after finishing a turn while still displaying active green links, causing users and Orchestrators to send follow-ups into silent windows. Combining `GetConversation` `run_state`, `transcript.jsonl` event age, unread bridge queue age, and workspace matching lets `active-links` and `bridge-send` warn early whenever a target needs reopening or manual wakeup.

### 2. Tailoring Status Bars & Local Config Beyond Code Projects
Fixed software-only status boxes (`Sul Mac / Git / Controlli / Online / Chat`) felt out of place on design, documentation, and research sessions. Exposing built-in project presets (`programmazione`, `grafica`, `documentazione`, `ricerca`), per-box overrides, and a guided `setup-local` command makes every session self-explanatory without hand-editing JSON files.

### 3. Privacy-First Upstream Feedback Without Silent Telemetry
Users wanted an effortless way to capture status or routing friction in chat while keeping Zero-Leak guarantees intact. Reusing `security_audit.py` inside `feedback-log` and `feedback-export` ensures every diagnostic bundle is stripped of home paths, emails, phones, literal UUIDs, and private terms locally, producing an auditable dry-run GitHub Issue URL before any explicit `--send --confirm-send` confirmation.

### 4. Clarifying the 2-Level Boundary with Native `/teamwork` and `/swarm`
Testing native `/teamwork` inside an Orchestrator clarified how the two systems complement each other: God Mode governs persistent rooms, model selection, `prod_paths` / `owned_paths` firewalls, and `Compact X/3` rollovers, while `/teamwork [skip-interview]` accelerates parallel execution inside a single already-bounded room. Pairing this with `chat_id` deduplication in `active-links --all` and optional 4-card closing artifacts keeps large multi-department runs readable.

### 5. Closing Field Bugs: Rollover Paths, Sandbox Spools, Escaping & Premature `done`
Real multi-workstream testing exposed four sharp edges fixed together: propagating full `owned_paths` across `R1 -> R2` rollovers with dedicated `workstreams/<slug>` defaults; overlaying read-only sandbox alert spools immediately so `WAITING_HUMAN` never lags; escaping AppleScript notification payloads against `-2741` errors; and guarding `done` against unread bridge messages plus enforcing automatic child-to-Orchestrator handoff when `PreToolUse` denies Git/deploy commands.

### 6. Single-Block `PreInvocation` Hooks & Quote-Safe Command Matching
Transcript inspection revealed repeated `PreInvocation` UI rows caused by emitting separate `[God Mode Action Required]` and `[God Mode Active Chats]` steps and re-injecting static lists on every mid-turn tool invocation (`invocationNum > 1`). Merging those signals into one compact `systemMessage`, suppressing redundant mid-turn injections when state is unchanged, and stripping quoted argument text before checking `REGIA_COMMIT_DEPLOY_RX` eliminated both UI clutter and false-positive CLI blocks.

---

## v1.2.0 (2026-11-30) — Environment Isolation, Production Lock & Field Hardening

### 1. Why Step 0 Environment Isolation Could No Longer Be Optional
During `v1.1.0` development, edits applied directly to an installed live skill folder immediately affected unrelated active client threads running on the same machine. Relying on contributors to manually remember creating isolated Dev, Staging, and Production worktrees fails under real operational load. In `v1.2.0`, `init` and `plan` detect code/software/skill projects automatically and pause with `environment_setup_required: true`, guiding the Orchestrator to scaffold 2-tier or 3-tier environments (`env-init`) before a single production byte is modified.

### 2. Why `PreToolUse` Must Lock `prod_paths` Even Against the Orchestrator
Child `owned_paths` guardrails alone do not stop an Orchestrator from running a quick `edit_file`, shell redirect, or `git commit` inside a production directory. We moved the `prod_paths` check ahead of the Orchestrator fast-allow branch in `god_mode_hook.py` so **every** chat in the tree is physically blocked from direct writes or mutative shell/Git commands inside `prod_paths`—permitting releases solely through unchained `god_mode.py promote --apply` (which runs tests/audits, captures a `pre_promote_*` SHA256 snapshot, copies atomically, verifies post-copy SHA256, and logs to `promotions_log.jsonl`).

### 3. Preserving In-Flight Legacy Trees via `schema_version` Pinning
Upgrading a multi-chat orchestrator must never break or reformat long-running client trees mid-flight. New trees pin `"schema_version": "1.2.0"`, while legacy trees lacking `schema_version` automatically remain in `"1.1.0"` compatibility mode until explicitly migrated.

### 4. Lessons from Multi-Generation Rollovers (`R1 -> R2 -> R3`) & Sandboxed Alerts
Field runs surfaced four edge cases addressed together in `v1.2.0`:
- **Superseded Orchestrator `done` & `WAITING_HUMAN` protection:** When an older Orchestrator window (`R1`/`R2`) closed out after handing off to `R3`, `cmd_done` treated it as the active tree owner and closed active/`WAITING_HUMAN` children as `DONE`. `cmd_done` now ignores tree closure on superseded Orchestrators and refuses premature closure on unacknowledged `WAITING_HUMAN` nodes unless `--force` is passed.
- **Unread bridge message inheritance:** `rollover` now migrates unread bridge messages from outgoing Orchestrator/workstream inboxes to the replacement chat across generations.
- **Sandbox-safe `alert`:** Just like `bridge-send`, `record_alert_in_registry` now falls back to a `0700` temp spool drained on `SessionStart` and `PreInvocation` when sandboxes block direct writes to `registry.json`.
- **Legacy map sync & CLI parity:** `check` and `active-links` now share consistent flags and propagate live title updates on legacy nodes back into `0_MAPPA_GOD_MODE.md`.

---

## v1.1.0 (2026-11-30) — Hardening from Real Multi-Chat Production Runs

### 1. Why Scalable Chat Naming Needed Tags, Sequence Markers, and Dates
During heavy multi-workstream sessions, generic labels like `Copy` or `Design` quickly produced duplicate-looking threads in the sidebar with no timeline or sequence cues. Moving to `[GM | <ProjectTag> | CHILD *1 | <Domain> | YYMMDD] <Topic>` (and preserving `*N` across `R2/R3` rollovers) made every thread immediately filterable by project tag, role, sequence, and creation date.

### 2. Lean Step 0 Intake Instead of a Meta-Orchestrator
We evaluated introducing a top-level "Orchestrator of Orchestrators" across unrelated projects and rejected it: combining multiple projects into a single meta-window accelerates context saturation and wastes tokens. Instead, **1 Product/Project = 1 Primary Orchestrator + 1 Stable Project Tag**, paired with a Step 0 project classifier (`software_product`, `client_delivery`, `marketing_campaign`, `internal_ops`) that spawns only the 2–4 essential workstreams and enforces a fixed 4-line child report format.

### 3. Replacing Sandboxed HTML Buttons with Native Chat Links
Field testing showed that `<a href="conversation://...">` buttons rendered inside sandboxed HTML status-bar embeds cannot open conversations on click. We removed the fake HTML button from `update_status_bar.py` and standardized on native clickable Markdown links directly in chat prose prefixed with four minimal status symbols (`🟢` active, `🟡` waiting, `❌` blocked, `✅` completed).

### 4. Fixing Relative `owned_paths` in `PreToolUse` Hooks
Child chats assigned relative `owned_paths` (such as `src/services/app.py` or `frontend/src/components/Feature`) were falsely denied on their own files because `_is_under_dir` resolved relative paths against the hook process working directory instead of the node's `workspace_path`. Fixing both `write_file`/`edit_file` and `run_command` (including `cd <dir>` shell commands, symlink `realpath` normalization, and `collect_git_owned_snapshot`) eliminated the false denials while preserving strict perimeter isolation.

### 5. Fixing Orchestrator <-> Child `projectId` Drift and Sandbox Bridge Writes
When an Orchestrator initialized with a stale `--project-id` (or when `projects_map.json` pointed to a different project ID than the Orchestrator's immutable Antigravity `projectId`), newly spawned child chats landed in a different project. That blocked native same-project `send_message` wakeups and forced reliance on disk bridge writes that failed inside restricted tool sandboxes.
We solved both layers:
- `init`, `plan`, `spawn`, `spawn-child`, and `rollover` now align same-workspace children to the Orchestrator's live `metadata.projectId` (with `rollover --align-project` to re-anchor legacy children cleanly).
- `bridge-send` falls back automatically to a `0700` temp spool drained by `SessionStart` and `PreInvocation`, and explicitly reports `wakeup_required` with a clickable link and optional `--notify` for genuinely cross-project chats.

### 6. Built-In SHA256 Snapshots and Safe Rollback
To allow the skill/plugin to evolve safely over months without risking active sessions, we added `god_mode.py snapshot`, `list-snapshots`, and `rollback` (`--dry-run` default, automatic `pre_rollback_*` backup before `--apply`, SHA256 verification, and zero modification to `runtime/`).

---

## v1.0.0 (2026-11-29) — Initial Open-Source Release
- Shipped core Matrioska hierarchy, Contract-First Frontend/Backend split, deterministic hook perimeter, 5-box live status bar, cross-project disk bridge, resource lease locks, E2E test suite, and Zero-Leak Security Audit.
