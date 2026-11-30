---
name: god-mode
description: >-
  Orchestrate complex projects across isolated Antigravity chats organized in
  a multi-level Matrioska tree (Orchestrator -> Child -> Grandchild) with
  Contract-First frontend/backend splits, PreToolUse anti-collision hooks,
  cross-project file bridging, automated handover rollovers, native notifications,
  and a live 5-box context status bar.
---

# Antigravity God Mode PM

When the user activates **God Mode**, the active chat becomes the **Primary Orchestrator** and coordinates **separate Antigravity chats** organized in a multi-level **Matrioska tree** (`Orchestrator -> Child -> Grandchild`), backed by deterministic lifecycle hooks (`hooks.json`), anti-collision path boundaries, cross-project bridging, and automated context rollover.

> **Multilingual support:** Core CLI output and handovers default to English. Set `"language": "it"` and `"status_bar": {"lang": "it"}` in `~/.gemini/config/god-mode-local.json` (or pass `--lang it` to `update_status_bar.py`) for Italian status labels and prefixes.

---

## 1. Matrioska Tree, Searchable Titles & Clean Sidebar

1. **Multi-Level Registry (`~/.gemini/god-mode/runtime/registry.json`):**
   - `god_mode.py init`, `plan`, and `spawn` create the Primary Orchestrator (`depth 0`) and initial workstream chats (`depth 1`).
   - `god_mode.py spawn-child --parent <id>` opens child (`depth 1`) or grandchild (`depth 2`) chats under any existing node.
   - Same-project chats share a `conversationGroupId`; cross-project chats stay linked in the same logical tree and exchange structured artifacts through the disk bridge (`bridge/inbox/`).
2. **Structured Chat Titles:**
   - Orchestrator: `[GM | <Project>] Orchestrator - <Topic>` (appends `R2`, `R3` on rollover).
   - Child: `[GM | <Project> > <Domain>] <Topic>` (or `> Cross > <OtherProject>`).
   - Grandchild: `[GM | <Project> > <Parent> > <Domain>] <Topic>`.
3. **Sidebar Hygiene (`done --no-archive` optional, archive by default) & Active-Only Links:**
   - Only the active Orchestrator stays pinned (`pinned: true`).
   - When a child workstream completes, run `god_mode.py done --chat-id <id> --summary "..."` to mark it done and archive it from the sidebar (`archived: true`, preserving full history).
   - Always list only truly active chats (`ACTIVE`, `WAITING_HUMAN`, `BLOCKED` — never `DONE` or `ARCHIVED` unless explicitly asked) using native Markdown links `[Real Title](conversation://<id>)` from `god_mode.py active-links --live-titles`.

---

## 2. Universal Domains, Local Overrides & Model Selection

### Universal Domains (Built-in)

| Domain | Scope | Default Model & Rollover Policy |
| :--- | :--- | :--- |
| `frontend` | UI, React/CSS/HTML, components, browser | Isolated from `backend` when touching both UI and server/DB (`pro`; early rollover 1-2 compactions). |
| `backend` | API, Python/Node/Go services, server routes | Isolated from `frontend` (`pro`; early rollover 1-2 compactions). |
| `ai_ml` | LLMs, prompts, RAG, embeddings, TTS/STT, evals | Advanced model (`pro`; early rollover 1-2 compactions). |
| `design_media` | UI design, SVG, video, audio, animations, WebGL | Advanced model (`pro`). |
| `docs_copy` | READMEs, specs, copywriting, changelogs, drafts | Fast model (`flash`). |
| `devops_infra` | Docker, CI/CD, Terraform, cloud infra, networking | Advanced model (`pro`; early rollover 1-2 compactions). |
| `data_db` | SQL/NoSQL schemas, migrations, ETL, analytics | Advanced model (`pro`; early rollover 1-2 compactions). |
| `qa_testing` | E2E suites, unit tests, audits, benchmarks | Fast model (`flash`). |
| `custom` | General single-purpose task | Fast model (`flash`). |

### Out-of-Repo Local Overrides (`~/.gemini/config/god-mode-local.json`)

To keep private business domains, keywords, environment isolation rules (such as Production vs Staging/Trial), extra protected manifests, and custom brand titles outside the open-source plugin repository (so `git pull` or plugin updates stay 100% clean):

- Set `GOD_MODE_LOCAL_CONFIG` or create `~/.gemini/config/god-mode-local.json`.
- Supported keys: `brand_title`, `language`, `runtime_dir`, `brain_dir`, `extra_domains`, `extra_protected_manifests`, `extra_risky_words`, `environment_isolation_pairs`, `extra_safe_readonly_prefixes`, `status_bar`.

### Model Rules
- **Rollover Model Inheritance:** `god_mode.py rollover` reads the last model used from the outgoing chat's `transcript.jsonl` and preserves it in the replacement window.
- **No Empty Workstreams:** Do not spawn a separate `backend` chat for a single-file `frontend` tweak.

---

## 3. Topic Routing, Contract-First & Anti-Collision Guardrails

1. **Contract-First Protocol (`frontend` + `backend`):**
   - When `god_mode.py plan` detects both `frontend` and `backend`, it automatically generates a read-only `CONTRACT_<project>.md` and injects it into `read_paths` for both child chats.
   - `.env*` files at any depth and shared root manifests (`package.json`, lockfiles, `requirements.txt`, `pyproject.toml`, `tsconfig.json`, `firebase.json`, `firestore.rules`, `Cargo.toml`, `go.mod`, etc.) are blocked from child `owned_paths` and enforced by `PreToolUse`; dependency changes must be requested from the Orchestrator.
2. **Off-Topic Routing & Circuit Breaker (`god_mode.py route`):**
   - When an unrelated request arrives inside a child chat (`5. Chat = NEW CHAT`), stop and run `god_mode.py route --topic "<request>" --hop-count <n> --send-bridge`.
   - Safety limits: `MAX_DEPTH = 2`, `MAX_ACTIVE_CHILDREN = 4` per tree, and `MAX_ROUTING_HOPS = 2` (`hop_count >= 2` sets `WAITING_HUMAN` with code `ROUTING_LOOP`).
3. **Hook Enforcement (`hooks.json` -> `scripts/god_mode_hook.py`):**
   - **Fast-path & Fail-open:** Non-God-Mode chats return immediately (`<5ms`); unexpected exceptions log to `hook_errors.log` without blocking the IDE.
   - **Child Perimeter (`PreToolUse`):** Blocks writes outside `owned_paths`, `.env*`/shared manifests, mutative Git commands (`commit`, `push`, `checkout`, `restore`, `reset`, `clean`, `stash`, `switch`, `merge`, `rebase`), and deploys while allowing harmless FD redirects (`2>&1`, `/dev/null`, `/tmp/`).
   - **Resource Lease Locks (`600s` TTL + heartbeat):** Exclusive locks (`browser`, `localhost:<port>`) renew `heartbeat_at` on `PostToolUse`, protect `WAITING_HUMAN` holders from eviction, and support `god_mode.py force-unlock --resource <name>`.
   - **Orchestrator Pre-Commit Integration Gate:** Blocks `git commit`/deploy in the Orchestrator until all heavy-coding child chats are `DONE`/`ARCHIVED` and `god_mode.py verify-integration` has recorded a passing build/test run; subsequent edits in the Orchestrator automatically invalidate the verification.

---

## 4. Context Rollover (`Compact X/3`), Status Bar & Kill Switch

1. **5-Box Status Bar (`scripts/update_status_bar.py`):**
   - Renders compact HTML with zero blank lines (`<agent-embed src="file://..."></agent-embed>`), real post-compaction memory saturation, `Compact X/3`, and active `WAITING_HUMAN` quick-open banners.
2. **Rollover Thresholds & Handover Gate:**
   - Coding domains (`frontend`, `backend`, `ai_ml`, `devops_infra`, `data_db`): max `1` `/compact` to refine the current task; roll over immediately on the 2nd compaction (or `>= 80%` with `1` compaction).
   - Non-coding domains: warn at `2/3`, mandatory rollover by `3/3`.
   - `god_mode.py rollover` verifies that `HANDOVER_*.md` exists and has at least `80` characters and appends a scoped `git status --short` + `git diff --stat` snapshot.
3. **Native Notifications & Auto-ACK:**
   - Uses `terminal-notifier -activate com.google.antigravity` (with `osascript` fallback) on macOS, `notify-send` on Linux, and silent no-op elsewhere.
   - Global `20s` sound debounce; critical `WAITING_HUMAN` alerts always display visually and auto-ACK in `PreInvocation` when the user replies.
4. **Immediate Kill Switch & Archiving:**
   - `god_mode.py disable` (or `GOD_MODE_DISABLED=1`) immediately bypasses all hooks.
   - `god_mode.py close-tree --root-id <id> --archive-now` closes an entire tree and moves it to `archive/YYYY-MM/`.

---

## 5. Main CLI Commands (`scripts/god_mode.py`)

```bash
# Inspect active configuration, domains, and runtime directory
python3 scripts/god_mode.py config-info

# Initialize Orchestrator + Matrioska registry
python3 scripts/god_mode.py init --state-dir "<ARTIFACT_DIR>/god_mode_<name>" --project-title "<Project>"

# Validate plan (domains, .env*/manifest protection, shared Frontend/Backend contract)
python3 scripts/god_mode.py plan --state-dir "<ARTIFACT_DIR>/god_mode_<name>" --spec "<ARTIFACT_DIR>/god_mode_<name>/spec.json"

# Create planned workstream chats and pin Orchestrator
python3 scripts/god_mode.py spawn --state-dir "<ARTIFACT_DIR>/god_mode_<name>"

# Spawn an ad-hoc child or grandchild chat (max depth 2, max 4 active)
python3 scripts/god_mode.py spawn-child --parent "<chat_id>" --title "<Topic>" --domain frontend --owned-paths "<path>"

# Route an off-topic request (circuit breaker max 2 hops)
python3 scripts/god_mode.py route --topic "<request>" --hop-count 0 --send-bridge

# Emit native Markdown links for ONLY currently active chats
python3 scripts/god_mode.py active-links --live-titles

# Pre-commit Orchestrator integration gate
python3 scripts/god_mode.py verify-integration --command "<build and test command>"

# Complete child chat (archive from sidebar) or close entire tree
python3 scripts/god_mode.py done --chat-id "<chat_id>" --summary "<result>"
python3 scripts/god_mode.py close-tree --root-id "<root_id>" --archive-now

# Emergency controls: unlock orphaned resource, toggle kill switch
python3 scripts/god_mode.py force-unlock --resource browser --root-id "<root_id>"
python3 scripts/god_mode.py disable --reason "emergency"
python3 scripts/god_mode.py enable
```
