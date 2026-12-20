# Antigravity God Mode PM

One Conductor. Isolated Matryoshka chats. Policy-enforced `PreToolUse` tool boundaries (`allow` / `force_ask` / `deny`), compact sidebar titles, and `Compact X/3` handover rollovers for Google Antigravity.

<p align="center">
  <a href="assets/hero-demo.mp4">
    <img src="assets/hero-banner.png" alt="Antigravity God Mode PM — Multi-Chat Matryoshka Orchestrator" width="100%" />
  </a>
</p>

---

## Why Use God Mode (Before vs After)

- **Before:** One long chat mixes UI, API, and database edits; repeated compactions erase constraints, parallel tasks overwrite shared manifests, and dozens of unlabelled threads clutter your sidebar.
- **After (v2.1):** Coordinate multiple independent **Orchestrators (`*0`)** of the same company or client under a lightweight **Company Director (`**D`)** and **Release Regia** with tracked **Convoys**, human **Approval Gates**, **Multi-Folder Repository Customs**, `<200ms` **Stalled-Chat Radar**, **CTO Sesto Senso (`reality-census`)**, isolated **Child (`*1`, `*2`)** workstreams with 3-level `PreToolUse` policies, and an optional **Native Right Side-Panel (`ui_plugin/god-mode-panel/`)** inside Antigravity.

---

## First 60 Seconds: 3 Prompts Ready to Paste

> You never need to type CLI flags manually during normal work: your Antigravity agent invokes `scripts/god_mode.py` behind the scenes when you paste prompts like these.

1. **Preflight & Auto-Detect Workspace:**
   > *"Run God Mode `doctor` and `bootstrap` on this folder, then show me the proposed frontend/backend split before creating chats."*
2. **Launch Isolated Dev/Staging/Prod Workstreams:**
   > *"Activate God Mode on this project, isolate Dev/Staging/Prod worktrees, and open only the essential child chats under a shared read-only API contract."*
3. **Check Saturation, Active Links & Clean Rollover:**
   > *"Show `active-links` with live statuses, flag any dormant thread or moved folder, and roll over any chat approaching its compaction limit."*

Want to verify your installation from the terminal right away?

```bash
python3 scripts/god_mode.py doctor --access --json
```

---

## Tested Prerequisites & Compatibility

| Requirement | Verified Baseline | Notes |
| :--- | :--- | :--- |
| **Google Antigravity** | `agy 1.5.14` | Native plugin (`plugin.json`, `hooks.json`, `ConversationService`) |
| **Python** | `Python 3.10+` | Tested up to Python 3.14; standard library only (zero external `pip` deps) |
| **Operating System** | macOS, Linux, Windows | Cross-platform `hooks.json` (`python3` / `py -3` / `python`) & CI verified on all 3 OSes |

> Note: Commands that call `ConversationService` (`spawn`, `rollover`, `discover-projects`, `active-links --live-titles`) require `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` injected by an active Antigravity session. Running them from an external terminal prints a 2-line guide instead of a traceback.

---

## God Mode + `/teamwork` vs Skill Pack vs Generic Hooks

| Approach | Room & Env Isolation | 3-Level Tool Firewall (`PreToolUse`) | Memory & Handover Lifecycle |
| :--- | :--- | :--- | :--- |
| **God Mode + `/teamwork [skip-interview]`** | Persistent `Orchestrator -> Child -> Grandchild` rooms, Dev/Staging/Prod lock, per-room model pinning (`pro` vs `flash`), plus ephemeral in-room parallelism via `/teamwork [skip-interview]` | Native `allow` / `force_ask` / `deny` verdicts on `read_file`, `write_file`, `edit_file`, `run_command`, `browser_*` | Real post-compaction `Compact X/3`, `HANDOVER_*.md`, bridge migration, compact sidebar titles + `annotations.tags` |
| **Plain Skill Pack** | Single shared chat window; prompt-only reminders | None (advisory prompt text only) | Manual copy-paste between chats |
| **Generic Shell Hooks** | No multi-chat tree, no contract sharing, no rollover | Binary block/allow on a single regex list without `owned_paths` trees | No transcript compaction awareness or sidebar hygiene |

<p align="center">
  <img src="assets/architecture-matryoshka.svg" alt="Matryoshka multi-chat tree with Contract-First shared read-only boundary and PreToolUse hook perimeter" width="100%" />
</p>

---

## Install & Quick Check (macOS, Linux & Windows)

```bash
git clone https://github.com/NicolaCuomo/Antigravity-God-Mode-PM.git
cd Antigravity-God-Mode-PM
agy plugin validate . --strict
agy plugin install .
```

Or simply paste the repository URL into an Antigravity chat and ask the agent to clone and install the plugin for you. Verify from terminal anytime (`python3` on macOS/Linux, `py -3` or `python` on Windows):

```bash
python3 -B scripts/god_mode.py doctor --access --json
```

If you prefer auto-generating `spec.json` instead of writing JSON by hand:

```bash
# Preview detected folders (frontend, backend, tests, docs)
python3 scripts/god_mode.py bootstrap --dry-run

# Save spec.json and initialize plan when inside Antigravity
python3 scripts/god_mode.py bootstrap --apply --state-dir /tmp/gm_demo
```

---

## What It Blocks & Known Shell Boundaries

`hooks.json` routes Antigravity lifecycle events (`SessionStart`, `PreInvocation`, `PreToolUse`, `PostToolUse`, `Stop`) through `scripts/god_mode.py` / `scripts/god_mode_hook.py` using lockless fast-path reads on `registry.json` and `payload["transcriptPath"]` multi-edition compatibility (`antigravity/`, `antigravity-cli/`, `antigravity-ide/`):

- **What `PreToolUse` Denies (`"deny"`):**
  - `write_file`, `edit_file`, and explicit shell writes targeting files outside a child chat's `owned_paths` or targeting protected root manifests (`package.json`, lockfiles, `pyproject.toml`, `requirements.txt`, `tsconfig.json`, `firebase.json`, etc.).
  - Direct writes or mutative shell/Git commands targeting `prod_paths` across **every** chat in the tree, including the Orchestrator (releases go through `god_mode.py promote --apply`).
  - Child `read_file` and shell file-read access to `.env*` secrets (allowing `.env.example`, `.env.sample`, `.env.template`), private keys (`*.pem`, `*.key`, `*.p8`), and credentials JSON, plus literal secret key patterns inside child `write_file` / `edit_file` payloads.
  - Child `git commit`, `push`, `checkout`, `restore`, `reset`, `clean`, `stash`, `switch`, `merge`, `rebase`, and deploy commands (triggering automatic handoff guidance back to the Orchestrator), plus unverified Orchestrator commits while coding children remain open.
- **What `PreToolUse` Escalates (`"force_ask"`):**
  - Ambiguous or indirect shell commands in child chats (inline `python -c` / `bash -c` / `node -e`, package installs, `curl`/`wget`, command substitutions, or complex pipelines where scope cannot be proven statically) prompt Antigravity's native confirmation UI with an explicit `reason`.
  - Unexpected errors during mutative `PreToolUse` checks fail safe to `"force_ask"` (logging to `hook_errors.log` and surfacing a status-bar banner), while non-mutative lifecycle events stay fail-open.
- **Known Shell Boundaries (Honest Scope):**
  - `PreToolUse` is an application-level policy boundary inside Antigravity, not an OS kernel container. Obfuscated dynamic scripts or binaries launched outside Antigravity can still attempt arbitrary disk I/O unless paired with OS sandboxing; that is why ambiguous child shell commands default to `"force_ask"` for human review.

---

## Compact Titles, Status Bar & Zero-Leak Privacy

- **Readable Sidebar Titles & Archive Hygiene (v2.1):** Threads use natural-spaced unified titles (`DIRECTOR | Acme Corp — General Command`, `RELEASE | Demo App — Deploy`, `ORCH | Demo App — Main Plan`, `Dept 1 | Demo App — Settings UI (P2)`, or IT `DIRETTORE |`, `RILASCI |`, `REGIA |`, `Reparto 1 |`) while retired rooms are automatically renamed `X ARCHIVIO | ...` and detached from `conversationGroupId` and live hooks so archived generations never pollute sidebar search. Machine tags (`gm`, `tag:...`, `role:...`, `domain:...`, `seq:...`, `date:...`) live in `annotations.tags` with 100% backward compatibility for `v2.0`, `v1.4`, and legacy `[GM | ...]` titles.
- **5-Box Status Bar (`scripts/update_status_bar.py`):** Shows `Compact X/3`, explicit memory source (`real` / `est.` / `no data`), `WAITING_HUMAN` & `hook_errors.log` warning banners, and `FOLDER MOVED` / `CARTELLA SPOSTATA` with a 1-line **File -> Open Folder** hint instead of alarming generic errors when a directory moves.
- **Validated Access Semaphore (`doctor --access` / `access-record`):** Tracks service login readiness (`OK` vs `LOGIN_REQUIRED`) in `chmod 0600` local runtime JSON without storing passwords or cookies, plus read-only MCP server names from `mcp_config.json`.
- **Private Local Overrides:** Store custom domains, environment isolation pairs, and language (`en` / `it`) outside the repo in `~/.gemini/config/god-mode-local.json` (`python3 scripts/god_mode.py setup-local`).
- **Verification & Audit:**

```bash
python3 -B -m unittest discover -s tests -p "test_*.py" -v
python3 -B scripts/security_audit.py --json
```

See [docs/ADVANCED_ARCHITECTURE.md](docs/ADVANCED_ARCHITECTURE.md) for the full domain catalog, cross-project disk bridge, environment variables, modular package layout (`scripts/gm_core/`), and kill-switch / rollback details.

---

## License

Elastic License 2.0 (ELv2) — `Copyright (c) 2026 Nicola Cuomo`. See [LICENSE](LICENSE).
