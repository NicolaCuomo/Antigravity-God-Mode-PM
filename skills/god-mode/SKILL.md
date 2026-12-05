---
name: god-mode
description: >-
  Orchestrate complex projects across isolated Antigravity chats in a
  Matryoshka tree (Orchestrator -> Child -> Grandchild) with Contract-First
  frontend/backend splits, 3-level PreToolUse policy boundaries (allow/force_ask/deny),
  short sidebar titles with metadata in annotations.tags, cross-project bridging,
  rollover handovers, and a live 5-box status bar.
---

# Antigravity God Mode PM (v1.4.0)

When the user activates **God Mode**, this chat becomes the **Primary Orchestrator** (`*0`) for that single product or project and coordinates isolated child/grandchild chats (`Orchestrator -> Child -> Grandchild`, `MAX_DEPTH = 2`, `MAX_ACTIVE_CHILDREN = 4`), backed by lifecycle hooks, Step 0 environment isolation, short sidebar titles, and `Compact X/3` rollover.

> **Language:** Defaults to English; set `"language": "it"` in `~/.gemini/config/god-mode-local.json` (or `setup-local --lang it`) for Italian labels. Rare commands, full domain tables, and recovery steps live in `references/CLI_AND_RECOVERY.md` (read only when needed).

## 0. Step 0: Preflight, Native `/grill-me` & Environment Isolation

1. **Preflight & Project Bootstrap (`doctor` / `bootstrap`):** Run `god_mode.py doctor --access --json` when checking setup or validated service logins (`OK` vs `LOGIN_REQUIRED`). For broad multi-workstream software projects, propose native **`/grill-me`** before writing code, or auto-generate a `spec.json` preview via `god_mode.py bootstrap`.
2. **Code Environment Guard (`env-init`):** If `init` or `plan` returns `environment_setup_required: true`, pause before editing live files and confirm `god_mode.py env-init --mode 3-tier --create-worktrees --apply` (or `2-tier`). `prod_paths` blocks direct edits even from the Orchestrator; release only via `god_mode.py promote --apply`.
3. **Essential Departments & 4-Line Report:** Open only the 1–3 departments needed now (`frontend`, `backend`, `ai_ml`, `design_media`, `docs_copy`, `devops_infra`, `data_db`, `qa_testing`, `marketing`, `sales`, `operations`, `logistics`, `custom`). Every child reports in 4 lines (`Status 🟢/🟡/❌/✅`, `Done so far`, `Blockers / Decisions`, `Next step`).
4. **2-Level Hybrid Model:** Use **God Mode** for persistent isolated rooms, model pinning (`pro` vs `flash`), and `PreToolUse` boundaries; use **`/teamwork [skip-interview]`** or **`/swarm`** only inside one already-bounded room.

## 1. Short Titles, Sidebar Hygiene & Dormant Awareness

- **Short Titles + Searchable `annotations.tags`:** New chats use compact titles (`*0 <Tag> — Orch <Topic>` / `*0 <Tag> — Regia <Topic>`, `*N <Tag> · <Area> — <Topic>`, `*N.M <Tag> · <Area> — <Topic>`, with `R2`/`R3` on rollover) while `gm`, `tag:<ProjectTag>`, `role:...`, `domain:...`, `seq:...`, `date:...` live in `annotations.tags`. Legacy `[GM | ...]` titles remain fully recognized.
- **Native Links & `done`:** Keep only the active Orchestrator pinned (`pinned: true`). Archive finished children with `god_mode.py done --chat-id <id> --summary "..."`. Surface active threads via `god_mode.py active-links --live-titles` using clickable `[Title](conversation://<id>)` links and 4 symbols only (`🟢`, `🟡`, `❌`, `✅`).
- **Passive Restart Dormancy (Zero Timers):** Never start background `schedule` timers. If `ANTIGRAVITY_LS_ADDRESS` changes across restarts, idle rooms are passively marked `dormant_after_restart`, and dispatches to a dormant Orchestrator trigger an immediate desktop notification.
- **Major Release Cards:** For substantive milestone closures only, write 4 concise cards (`1_Incarico`, `2_Briefing`, `3_Avanzamento`, `4_Consegna`).

## 2. 3-Level Hook Boundaries (`allow` / `force_ask` / `deny`)

- **Child Perimeter (`PreToolUse`):**
  - `"deny"`: writes outside `owned_paths`, `prod_paths` mutations (all chats including Orchestrator), `.env*` / key / credentials reads (`read_file` or shell) and secret literals in writes, shared root manifests, and child mutative Git/deploy commands (auto-handoff via `send_message` / `bridge-send` + `done`).
  - `"force_ask"`: ambiguous child shell commands (inline interpreters, package installs, complex pipelines) trigger Antigravity's native confirmation UI with an explicit `reason`. Mutative `PreToolUse` exceptions fail-safe to `"force_ask"`, while other lifecycle events remain fail-open and log to `hook_errors.log`.
  - `"allow"`: verified reads/writes inside `owned_paths` and safe read-only/test commands.
- **Orchestrator Gate:** `git commit`/deploy in the Orchestrator waits until heavy-coding children are `DONE`/`ARCHIVED` and `god_mode.py verify-integration` passes.

## 3. Status Bar, `CARTELLA SPOSTATA` & Context Rollover

- **5-Box Status Bar (`scripts/update_status_bar.py`):** Renders `Compact X/3`, memory source (`real` / `est.` / `no data`), `WAITING_HUMAN` and `hook_errors.log` alert banners, and `CARTELLA SPOSTATA` / `FOLDER MOVED` (instead of `ROTTO`/`BROKEN`) with a 1-line **File -> Open Folder** hint when a workspace directory moved.
- **Rollover Thresholds:** Coding domains allow max `1` `/compact` to finish a small task and roll over at the 2nd fill (or `>=80%` with `1` compact); non-coding domains warn at `2/3` and roll over by `3/3`. Preserve `owned_paths` and unread bridge messages across `R1 -> R2 -> ...`.

## 4. Essential CLI (`scripts/god_mode.py`)

```bash
python3 scripts/god_mode.py doctor --access --json
python3 scripts/god_mode.py bootstrap --dry-run
python3 scripts/god_mode.py init --state-dir "<ARTIFACT_DIR>/gm_<name>" --project-title "<Project>"
python3 scripts/god_mode.py env-init --state-dir "<ARTIFACT_DIR>/gm_<name>" --mode 3-tier --create-worktrees --apply
python3 scripts/god_mode.py plan --state-dir "<ARTIFACT_DIR>/gm_<name>" --spec "<ARTIFACT_DIR>/gm_<name>/spec.json"
python3 scripts/god_mode.py spawn --state-dir "<ARTIFACT_DIR>/gm_<name>"
python3 scripts/god_mode.py spawn-child --parent "<id>" --title "<Topic>" --domain frontend --owned-paths "<path>"
python3 scripts/god_mode.py active-links --live-titles
python3 scripts/god_mode.py check --state-dir "<ARTIFACT_DIR>/gm_<name>" --live-titles --json
python3 scripts/god_mode.py rollover --state-dir "<ARTIFACT_DIR>/gm_<name>" --workstream "<slug>"
python3 scripts/god_mode.py done --chat-id "<id>" --summary "<result>"
python3 scripts/god_mode.py verify-integration --command "<test_cmd>"
```
