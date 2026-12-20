---
name: god-mode
description: >-
  Orchestrate complex projects across isolated Antigravity chats in a
  Matryoshka hierarchy (Company Director **D -> Orchestrator *0 -> Child *1 -> Grandchild *1.1)
  with Zero-Leak entity tiers, Convoys, Approval Gates, Multi-Folder Repo Customs,
  3-level PreToolUse boundaries (allow/force_ask/deny), and a live 5-box status bar.
---

# Antigravity God Mode PM (v2.1.7 / v2.0.0+ Core)

When the user activates **God Mode**, this chat becomes the **Primary Orchestrator** (`*0`) for that single product or project and coordinates isolated child/grandchild chats (`Orchestrator -> Child -> Grandchild`, `MAX_DEPTH = 2`, `MAX_ACTIVE_CHILDREN = 4`), optionally grouped under a **`**D` Company Director** entity with Convoys, Approval Gates, and Multi-Folder Repo Customs.

> **Language:** Defaults to English; set `"language": "it"` in `~/.gemini/config/god-mode-local.json` (or `setup-local --lang it`) for Italian labels. Rare commands, full domain tables, and recovery steps live in `references/CLI_AND_RECOVERY.md` (read only when needed).

## 0. Step 0: Preflight, Native `/grill-me` & Environment Isolation

1. **Preflight & Project Bootstrap (`doctor` / `bootstrap`):** Run `god_mode.py doctor --access --json` when checking setup or validated service logins (`OK` vs `LOGIN_REQUIRED`). For broad multi-workstream software projects, propose native **`/grill-me`** before writing code, or auto-generate a `spec.json` preview via `god_mode.py bootstrap`.
2. **Code Environment Guard (`env-init`):** If `init` or `plan` returns `environment_setup_required: true`, pause before editing live files and confirm `god_mode.py env-init --mode 3-tier --create-worktrees --apply` (or `2-tier`). `prod_paths` blocks direct edits even from the Orchestrator; release only via `god_mode.py promote --apply`.
3. **Essential Departments & 4-Line Report:** Open only the 1–3 departments needed now (`frontend`, `backend`, `ai_ml`, `design_media`, `docs_copy`, `devops_infra`, `data_db`, `qa_testing`, `marketing`, `sales`, `operations`, `logistics`, `custom`). Every child reports in 4 lines (`Status 🟢/🟡/❌/✅`, `Done so far`, `Blockers / Decisions`, `Next step`).
4. **Hybrid Context Window Rule:** Use native Antigravity subagents ONLY for 2-minute stateless lookups; keep full **God Mode** child chats for real Frontend/Backend/Media workstreams needing the 5-item status bar, `owned_paths`, and 85% rollover. Use **`/teamwork [skip-interview]`** or **`/swarm`** only inside one already-bounded room.
5. **Mature Chat (Per-Domain) & 2-Wave Execution:** Prefer `1` focused mature `*1` child chat **per domain** (`1` `frontend` + `1` `backend` room instead of 10 per-file micro-chats) — NEVER use this to let the `*0` Orchestrator write Frontend + Backend source code directly without spawning dedicated `*1` departments. Split multi-file coding across `2` user turns (Wave 1: edits + build/tests; Wave 2: E2E/browser) or delegate heavy browser/screenshot checks to an ephemeral `Flash` subagent.

## 1. Company Director (`**D`), Convoys & Multi-Folder Repo Customs

- **Company Director & Zero-Leak Tiers:** Group multiple `*0` Orchestrators under one entity (`director-init`, `director-attach`, title `DIRECTOR | <Entity> — <Topic>` / IT `DIRETTORE | ...`). Directors coordinate `*0` Regie (never write repo code or `spawn` operational children), and `public_oss` never mixes with `enterprise_client`.
- **Approval Gates & Convoys:** Entity gates (`spend`, `deploy`, `client_comm`) start locked; live deploys stay blocked until `director-gate --gate deploy --state unlocked`. On explicit user confirmation, `**D` may run `director-hold`, `director-gate`, and `convoy-create`/`convoy-advance` (plus `director-status`/`refinery-check`/`active-links`), never modifying repo code.
- **Briefing Director (`**D` Vertical Tree):** Never put two `conversation://` links on the same line or paragraph (one chat per line). Open with `WAITING_HUMAN`, paused, or `>= 80%` memory blockers first; then the vertical tree (`*0` Regia, `---` for `*1` children, `--- ---` for `*1.1` grandchildren); then the targeted Customs line (max 3 critical files); close with one proposed move ready for user confirmation.
- **Unified v2.1 Titles + Native Links:** Chats use natural-spaced titles (`DIRECTOR | <Entity> — <Topic>`, `RELEASE | ...`, `ORCH | ...`, `Dept <N> | ...`, ` (P<N>)` for `P2+`; IT `DIRETTORE |`, `RILASCI |`, `REGIA |`, `Reparto <N> |`) with machine `annotations.tags`. Surface links via `god_mode.py active-links --live-titles` (`🟢`, `🟡`, `❌`, `✅`); never start background `schedule` timers. For substantive milestone closures only, write 4 concise cards (`1_Incarico`, `2_Briefing`, `3_Avanzamento`, `4_Consegna`).

## 2. 3-Level Hook Boundaries (`allow` / `force_ask` / `deny`)

- **3-Level Boundaries (`PreToolUse`):** `"deny"` blocks Director repo edits/spawns, non-Release `*0` Orchestrator direct edits/shell-writes on application source files (keeping `*0` on contracts/`spec.json`/`HANDOVER.md`/shared manifests while spawning `*1` `frontend` + `backend` rooms), locked `deploy` gates, non-Release-Regia or undesignated deploys, writes outside `owned_paths`/`prod_paths`, `.env*`/secret leaks, child shared-manifest edits, and child mutative Git (plus coding-child `git add .`); `"force_ask"` guards `protected_repos.json`, blanket `git add .`, ambiguous child shell, and PreToolUse fallback; `"allow"` covers verified `owned_paths` and safe read-only/test runs.
- **Release & Deploy Gatekeeper (`release-regia-set` & `DEPLOY_REQUEST`):** Bound to composite `(repo_key, cloud_target)` (never cross-authorizing another repo sharing `--project`). Operational chats stage selectively (`git add <file>`, never `git add .`/`-A`/`-u` or `git commit -a`), never kill pre-existing processes owned by sibling chats, never deploy directly or open ad-hoc deploy Orchestrators, and deliver live same-project handoffs/wakeups primarily via native `send_message(Recipient='<regia_id>', Message='<delta>')` to the single Platform Release Regia. Every `bridge-send --kind DEPLOY_REQUEST` MUST include (a) separate `--fe-signoff` + `--be-signoff` from the `*1` departments (or explicit `--single-owner-ack`), and (b) `--e2e-prod-matrix` proving real `APP_ENV=production` E2E checks (zero `localhost` route-guard bypass, all interactive buttons, links/redirects, full CRUD upload+reload+delete cycle, and all target domains), plus `--deploy-env` / `--deploy-order` / `--ports-manifest` as needed. Before risky/red-zone proposals or releases, run `reality-census` (`cto-sesto-senso`). The Release Regia acts as a Control Tower: integrates/merges into staging, spawns targeted FE/BE/QA children on regressions, closes children on green `verify-integration`, and publishes after human confirmation.

## 3. Status Bar, `CARTELLA SPOSTATA` & Context Rollover

- **5-Box Status Bar (`<GM_SCRIPTS>/update_status_bar.py`):** Renders `Compact X/3`, memory source (`real` / `est.` / `no data`), `WAITING_HUMAN` and `hook_errors.log` banners, and `CARTELLA SPOSTATA` / `FOLDER MOVED` with a 1-line **File -> Open Folder** hint when a folder moved.
- **Rollover Thresholds:** Coding domains allow max `1` `/compact` and roll over at the 2nd fill (or `>=80%` with `1` compact); non-coding domains warn at `2/3` and roll over by `3/3`, preserving `owned_paths` and unread bridge messages across `R1 -> R2 -> ...` while tagging retired rooms `X ARCHIVIO | ...` and detaching `conversationGroupId`.

## 4. Essential CLI (`<GM_SCRIPTS>/god_mode.py`)

Resolve `<GM_SCRIPTS>` from this `SKILL.md` path: `<SKILL_DIR>/../../scripts` (plugin install at `~/.gemini/config/plugins/antigravity-god-mode-pm/scripts`), `<SKILL_DIR>/scripts` (standalone `~/.gemini/config/skills/god-mode/scripts`), or `./scripts` in the repo; on Windows use `py -3 -B` or `python -B` instead of `python3 -B`.

```bash
python3 -B "<GM_SCRIPTS>/god_mode.py" doctor --access --json
python3 -B "<GM_SCRIPTS>/god_mode.py" bootstrap --dry-run
python3 -B "<GM_SCRIPTS>/god_mode.py" init --state-dir "<ARTIFACT_DIR>/gm_<name>" --project-title "<Project>"
python3 -B "<GM_SCRIPTS>/god_mode.py" env-init --state-dir "<ARTIFACT_DIR>/gm_<name>" --mode 3-tier --create-worktrees --apply
python3 -B "<GM_SCRIPTS>/god_mode.py" plan --state-dir "<ARTIFACT_DIR>/gm_<name>" --spec "<ARTIFACT_DIR>/gm_<name>/spec.json"
python3 -B "<GM_SCRIPTS>/god_mode.py" spawn --state-dir "<ARTIFACT_DIR>/gm_<name>"
python3 -B "<GM_SCRIPTS>/god_mode.py" spawn-child --parent "<id>" --title "<Topic>" --domain frontend --owned-paths "<path>"
python3 -B "<GM_SCRIPTS>/god_mode.py" director-init --entity-name "Acme Corp" --tier enterprise_client --attach-roots "<root_id>"
python3 -B "<GM_SCRIPTS>/god_mode.py" director-attach --entity-id ent-acme-corp --root-id "<root_id>"
python3 -B "<GM_SCRIPTS>/god_mode.py" director-gate --entity-id ent-acme-corp --gate deploy --state unlocked --note "Approved"
python3 -B "<GM_SCRIPTS>/god_mode.py" director-hold --chat-id "<id>" --pause --reason "<why>"
python3 -B "<GM_SCRIPTS>/god_mode.py" convoy-create --entity-id ent-acme-corp --title "API Sync" --from-root "<r1>" --to-root "<r2>"
python3 -B "<GM_SCRIPTS>/god_mode.py" radar --entity-id ent-acme-corp --json
python3 -B "<GM_SCRIPTS>/god_mode.py" refinery-check --json
python3 -B "<GM_SCRIPTS>/god_mode.py" active-links --live-titles
python3 -B "<GM_SCRIPTS>/god_mode.py" rollover --state-dir "<ARTIFACT_DIR>/gm_<name>" --workstream "<slug>"
python3 -B "<GM_SCRIPTS>/god_mode.py" done --chat-id "<id>" --summary "<result>"
python3 -B "<GM_SCRIPTS>/god_mode.py" verify-integration --command "<test_cmd>"
python3 -B "<GM_SCRIPTS>/god_mode.py" reality-census --repo "<repo_path>" --files "<file1>" --ollama-premortem --json
python3 -B "<GM_SCRIPTS>/god_mode.py" release-regia-set --chat-id "<regia_id>" [--cloud-target "<proj_id>"]
python3 -B "<GM_SCRIPTS>/god_mode.py" release-regia-status --json
python3 -B "<GM_SCRIPTS>/god_mode.py" bridge-send --to "<regia_id>" --kind DEPLOY_REQUEST --summary "<delta>" --fe-signoff "<fe_child>" --be-signoff "<be_child>" --e2e-prod-matrix "APP_ENV=production; buttons+links+CRUD+domains PASS" --deploy-env prod --deploy-order "api->web" --ports-manifest "port=8080,reload=false,stale_after_commit=true"
```
