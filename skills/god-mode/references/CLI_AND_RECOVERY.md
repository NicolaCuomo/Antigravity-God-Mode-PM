# God Mode CLI, Domains & Recovery Reference (v2.1.7)

Read this reference on demand when running advanced orchestration, Company Director governance, Convoys, diagnostics, overrides, or recovery operations.

---

## 1. Universal Domains & Default Policies

| Domain | Scope | Default Model & Rollover Policy |
| :--- | :--- | :--- |
| `frontend` | UI, React/CSS/HTML, components, browser | Isolated from `backend` (`pro`; rollover at 1–2 compactions) |
| `backend` | API, Python/Node/Go services, server routes | Isolated from `frontend` (`pro`; rollover at 1–2 compactions) |
| `ai_ml` | LLMs, prompts, RAG, embeddings, TTS/STT, evals | Advanced model (`pro`; rollover at 1–2 compactions) |
| `devops_infra` | Docker, CI/CD, Terraform, cloud infra, networking | Advanced model (`pro`; rollover at 1–2 compactions) |
| `data_db` | SQL/NoSQL schemas, migrations, ETL, analytics | Advanced model (`pro`; rollover at 1–2 compactions) |
| `design_media` | UI systems, SVG, video, audio, WebGL, animations | Advanced model (`pro`) |
| `docs_copy` | READMEs, specs, copywriting, changelogs, drafts | Fast model (`flash`) |
| `qa_testing` | E2E suites, unit tests, audits, benchmarks | Fast model (`flash`) |
| `marketing` | Campaigns, editorial plans, launches, social | Fast model (`flash`) |
| `sales` | Commercial offers, quotes, CRM, pricing | Fast model (`flash`) |
| `operations` | Onboarding, checklists, go-live, support | Fast model (`flash`) |
| `logistics` | Hardware, shipping, inventory, delivery | Fast model (`flash`) |
| `custom` | General single-purpose task | Fast model (`flash`) |

---

## 2. Out-of-Repo Overrides (`~/.gemini/config/god-mode-local.json`)

Use `python3 scripts/god_mode.py setup-local --preset <software|creative|marketing|research> --lang <en|it>` or configure `~/.gemini/config/god-mode-local.json` (`GOD_MODE_LOCAL_CONFIG`) for private domains, `environment_isolation_pairs`, `extra_protected_manifests`, `extra_risky_words`, `extra_audit_terms`, and `status_bar` (`lang`, `project_type`: `programmazione`|`grafica`|`documentazione`|`ricerca`, `custom_titles`, `custom_labels`).

---

## 3. Advanced CLI Commands (`<GM_SCRIPTS>/god_mode.py`)

Resolve `<GM_SCRIPTS>` from `SKILL.md`: `<SKILL_DIR>/../../scripts` (plugin install at `~/.gemini/config/plugins/antigravity-god-mode-pm/scripts`), `<SKILL_DIR>/scripts` (standalone `~/.gemini/config/skills/god-mode/scripts`), or `./scripts` inside the source repo. On Windows, invoke `py -3 -B` or `python -B` instead of `python3`.

```bash
# Diagnostics, validated access semaphore, and zero-spec project detection
python3 scripts/god_mode.py doctor --access --json
python3 scripts/god_mode.py access-record --service heygen --status OK --account "Team Profile"
python3 scripts/god_mode.py access-status --json
python3 scripts/god_mode.py bootstrap --dry-run
python3 scripts/god_mode.py bootstrap --apply --state-dir "<ARTIFACT_DIR>/god_mode_<name>"

# Local config & anonymized OSS feedback export (dry-run by default)
python3 scripts/god_mode.py config-info
python3 scripts/god_mode.py setup-local --preset software --lang en
python3 scripts/god_mode.py feedback-log --category status --summary "<observed vs expected>" --chat-id "<chat_id>"
python3 scripts/god_mode.py feedback-export --latest --dry-run

# Cross-project routing, bridge, alerts, and resource locks
python3 scripts/god_mode.py route --topic "<request>" --hop-count 0 --send-bridge
python3 scripts/god_mode.py bridge-send --from "<from_id>" --to "<to_id>" --kind DISPATCH --summary "<message>" --notify
python3 scripts/god_mode.py bridge-read --chat-id "<chat_id>"
python3 scripts/god_mode.py alert --chat-id "<chat_id>" --code ACTION_REQUIRED --reason "<reason>"
python3 scripts/god_mode.py ack --chat-id "<chat_id>"
python3 scripts/god_mode.py lock --action acquire --resource browser --chat-id "<chat_id>"
python3 scripts/god_mode.py force-unlock --resource browser --root-id "<root_id>"
python3 scripts/god_mode.py discover-projects

# Company Director (**D), Zero-Leak Isolation Tiers, Approval Gates, Convoys & Multi-Folder Customs
python3 scripts/god_mode.py director-init --entity-name "Acme Corp" --tier enterprise_client --goal "Ship Store Portal v2" --director-chat-id "<director_id>" --attach-roots "<root_a>" "<root_b>" --json
python3 scripts/god_mode.py director-attach --entity-id ent-acme-corp --root-id "<root_id>" --summary "Status 🟢 | API contract ready"
python3 scripts/god_mode.py director-detach --entity-id ent-acme-corp --root-id "<root_id>"
python3 scripts/god_mode.py director-gate --entity-id ent-acme-corp --gate deploy --state unlocked --note "Human release sign-off"
python3 scripts/god_mode.py director-status --entity-id ent-acme-corp --json
python3 scripts/god_mode.py director-rollover --entity-id ent-acme-corp --new-chat-id "<new_dir_id>" --json
python3 scripts/god_mode.py hierarchy-audit --entity-id ent-acme-corp --apply --json
python3 scripts/god_mode.py radar --entity-id ent-acme-corp --stale-minutes 30 --json
python3 scripts/god_mode.py convoy-create --entity-id ent-acme-corp --title "Checkout Schema Sync" --from-root "<root_a>" --to-root "<root_b>" --step-note "Deliver OpenAPI spec"
python3 scripts/god_mode.py convoy-advance --convoy-id "<cv_id>" --status READY_FOR_REVIEW --step-note "Spec validated" --notify-back
python3 scripts/god_mode.py convoy-list --entity-id ent-acme-corp --json
python3 scripts/god_mode.py refinery-check --workspace "<repo_or_worktree_path>" --json
python3 scripts/god_mode.py reality-census --repo "<repo_path>" --files "<file1>" "<file2>" --idea "<change>" --ollama-premortem --json
python3 scripts/god_mode.py release-regia-set --chat-id "<regia_id>" --cloud-target "<proj_id>" --json
python3 scripts/god_mode.py release-regia-status --json
python3 scripts/god_mode.py bridge-send --from "<from_id>" --to "<regia_id>" --kind DEPLOY_REQUEST --summary "<delta>" --fe-signoff "<fe_child_verdict>" --be-signoff "<be_child_verdict>" --e2e-prod-matrix "APP_ENV=production (zero localhost bypass); buttons+links/redirects+CRUD(upload/reload/delete)+all target domains PASS" --expect-reply --deploy-env prod --deploy-order "db->api->hosting" --ports-manifest "port=8080,reload=false,stale_after_commit=true"

# Environment isolation, promotion, snapshots, rollback & emergency controls
python3 scripts/god_mode.py env-init --state-dir "<ARTIFACT_DIR>/god_mode_<name>" --mode 3-tier --create-worktrees --apply
python3 scripts/god_mode.py env-status --state-dir "<ARTIFACT_DIR>/god_mode_<name>"
python3 scripts/god_mode.py verify-integration --command "<build and test command>"
python3 scripts/god_mode.py promote --source "<staging_dir>" --target "<prod_dir>" --version "v1.4.0" --test-cmd "python3 -B -m unittest discover -s tests -p 'test_*.py'" --audit-cmd "python3 -B scripts/security_audit.py" --apply
python3 scripts/god_mode.py snapshot --version "v1.4.0" --note "Release snapshot"
python3 scripts/god_mode.py list-snapshots
python3 scripts/god_mode.py rollback --version "v1.3.0" --apply
python3 scripts/god_mode.py close-tree --root-id "<root_id>" --archive-now
python3 scripts/god_mode.py gc --max-age-hours 24
python3 scripts/god_mode.py disable --reason "maintenance"
python3 scripts/god_mode.py enable
```

---

## 4. Troubleshooting & Recovery

- **External Terminal Error:** Commands needing live Antigravity RPC (`spawn`, `rollover`, `discover-projects`, `active-links --live-titles`) print a 2-line guide when `ANTIGRAVITY_LS_ADDRESS` / `ANTIGRAVITY_CSRF_TOKEN` are absent outside an active Antigravity session.
- **`CARTELLA SPOSTATA` / `FOLDER MOVED`:** If a workspace directory was moved in Finder/Explorer, `update_status_bar.py` and `doctor` flag it cleanly instead of showing `ROTTO` / `BROKEN`; reopen the new path via **File -> Open Folder**.
- **`hook_errors.log` Banner:** Any recent error in `runtime/hook_errors.log` triggers a status-bar warning banner; inspect with `god_mode.py doctor --json`.
- **Server Restart Dormancy:** When `ANTIGRAVITY_LS_ADDRESS` changes across restarts, open rooms are passively marked `dormant_after_restart` (zero background timers) and bridge dispatches to dormant Orchestrators send a desktop notification.
- **Corrupted `registry.json`:** `doctor` detects invalid JSON and guides restore from backups or re-sync via `check --state-dir`.
- **Company Director & Zero-Leak Tier Guard:** `public_oss` and `enterprise_client` Orchestrator trees can never be mixed (even with `--force-tier`). Directors (`**D`) never edit repository files or run `spawn`/`spawn-child`; dispatch work to `*0` Orchestrators via `convoy-create`.
- **Context Window vs Native Subagents:** Reserve native Antigravity subagents strictly for short (<2 min) stateless lookups; keep full God Mode child chats (`*1`, `*2`) for stateful Frontend/Backend/Media workstreams requiring `owned_paths`, the 5-box status bar, and automatic 85% rollover.
- **Multi-Folder Repo Customs (`refinery-check` & `protected_repos.json`):** Detects sibling Git worktrees sharing the same `--git-common-dir` and overlapping dirty files across folders/entities, and prompts `force_ask` if an unregistered chat tries to edit a locked `prod_paths` repository.
