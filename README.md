# Antigravity God Mode PM

One Conductor. Isolated Matryoshka chats. Deterministic hook firewalls that stop collisions and context collapse before a single byte hits disk.

<p align="center">
  <a href="assets/hero-demo.mp4">
    <img src="assets/hero-banner.png" alt="Antigravity God Mode PM — The Glass Cockpit inside the Matryoshka" width="100%" />
  </a>
</p>

<!-- When hero-demo.mp4 is uploaded to GitHub release/assets, replace or pair with an inline <video src="assets/hero-demo.mp4" muted autoplay loop playsinline></video> block -->

---

## The Problem

A single chat window was never built to act as an entire engineering team.

When you drive UI components, backend endpoints, database migrations, and deployment checks inside one long session:

1. **Context saturates early.** Repeated compactions strip architectural decisions and edge-case constraints until the model starts guessing.
2. **Workstreams overwrite each other.** A quick API fix silently breaks frontend types, or an unfocused edit leaks into `.env` or shared manifests.
3. **Sidebars become unreadable.** Every sub-task leaves behind orphaned threads, stale states, and duplicate instructions.

Prompt-only rules ("please do not edit `.env`") fail under pressure. You need structural isolation backed by deterministic lifecycle enforcement.

<p align="center">
  <img src="assets/before-after-workflow.svg" alt="Single-chat context collapse vs God Mode Matryoshka isolated rooms workflow" width="100%" />
</p>

---

## The Architecture: One Conductor, Isolated Matryoshka Chats

**Antigravity God Mode PM** turns your primary conversation into a single calm **Conductor (Orchestrator)** while delegating specialized work into isolated child and grandchild Antigravity chats (`Orchestrator -> Child -> Grandchild`, up to `MAX_DEPTH = 2` and `MAX_ACTIVE_CHILDREN = 4`).

<p align="center">
  <img src="assets/architecture-matryoshka.svg" alt="Matryoshka multi-chat tree with Contract-First shared read-only boundary and PreToolUse hook perimeter" width="100%" />
</p>

### Built-In Universal Domains

| Domain | Scope | Default Policy |
| :--- | :--- | :--- |
| `frontend` | UI, React/CSS/HTML, components, browser | Heavy coding (`pro` default; early rollover at 1–2 compactions) |
| `backend` | APIs, Python/Node/Go services, server routes | Heavy coding (`pro` default; early rollover at 1–2 compactions) |
| `ai_ml` | LLMs, RAG, embeddings, prompts, TTS/STT, evals | Heavy coding (`pro` default; early rollover at 1–2 compactions) |
| `devops_infra` | Docker, CI/CD, Terraform, cloud infra, networking | Heavy coding (`pro` default; early rollover at 1–2 compactions) |
| `data_db` | SQL/NoSQL schemas, migrations, ETL, analytics | Heavy coding (`pro` default; early rollover at 1–2 compactions) |
| `design_media` | UI systems, SVG, video, audio, WebGL, animations | Advanced model (`pro`) |
| `docs_copy` | READMEs, specs, copywriting, changelogs | Fast model (`flash`) |
| `qa_testing` | E2E suites, unit tests, audits, benchmarks | Fast model (`flash`) |
| `custom` | Focused single-purpose tasks | Fast model (`flash`) |

### Contract-First Splits & Cross-Project Disk Bridge

- **Contract-First Alignment:** Whenever `god_mode.py plan` detects both `frontend` and `backend` in the same spec, it automatically generates a read-only `CONTRACT_<project>.md` and injects it into `read_paths` for both child chats.
- **Cross-Project Disk Bridge:** Child threads that receive an off-topic request trigger `god_mode.py route --send-bridge`, delivering structured payloads through `~/.gemini/god-mode/runtime/bridge/inbox/` with an automatic circuit breaker (`MAX_ROUTING_HOPS = 2`, raising `WAITING_HUMAN` with `ROUTING_LOOP` if exceeded).
- **Controlled Contract & Manifest Amendments:** Child chats cannot mutate `CONTRACT_<project>.md` or root manifests (`package.json`, `pyproject.toml`) directly. If an API shape or dependency must change mid-flight, the child triggers `god_mode.py alert` (raising `WAITING_HUMAN` / Orchestrator review) so the Conductor can update the shared contract or install the package cleanly before sibling workstreams continue.

---

## Hard Hook Firewalls (Not Polite Prompts)

Polite system instructions are advisory. `hooks.json` runs `scripts/god_mode_hook.py` directly on Antigravity lifecycle events (`SessionStart`, `PreInvocation`, `PreToolUse`, `PostToolUse`, `Stop`):

- **Sub-5ms Fast-Path Bypass:** Non-God-Mode conversations inspect `registry.json` and exit immediately without touching state or slowing down regular chats.
- **Fail-Open Reliability:** Any unexpected hook exception is appended to `hook_errors.log` and returns `allow` so your IDE session is never frozen.
- **Exclusive `owned_paths` Perimeter:** `PreToolUse` denies `write_file`, `edit_file`, and mutative shell writes (`>`, `tee`, `rm`, `mv`, `cp`) targeting files outside a child chat's assigned directory or file scope—while still permitting harmless `/tmp/` scratches and FD redirects (`2>&1`, `/dev/null`).
- **Protected `.env*` & Shared Manifests:** Child chats are physically blocked from editing `.env*` files at any depth and root project manifests (`package.json`, lockfiles, `requirements.txt`, `pyproject.toml`, `tsconfig.json`, `firebase.json`, `firestore.rules`, `Cargo.toml`, `go.mod`, `Dockerfile`, `docker-compose.yml`). Dependency changes must go through the Orchestrator.
- **Mutative Git & Deploy Block on Children:** Child threads cannot run `git commit`, `push`, `checkout`, `restore`, `reset`, `clean`, `stash`, `switch`, `merge`, `rebase`, or deploy commands.
- **Orchestrator Pre-Commit Integration Gate:** Even the Conductor cannot run `git commit`, `git push`, or deploy until every heavy-coding child chat reaches `DONE`/`ARCHIVED` and `god_mode.py verify-integration` records a passing unified build/test run (and any subsequent repo edit automatically invalidates that stamp).
- **Exclusive Resource Lease Locks:** Contended resources such as `browser` use exclusive TTL locks (`600s` default) with automatic `PostToolUse` heartbeats, `WAITING_HUMAN` eviction protection, and `force-unlock` recovery.

---

## Fork & Auto-Update Without Leaking Secrets

Never commit private domain rules, internal hostnames, or custom keywords inside a public plugin repository.

**Antigravity God Mode PM** loads optional personal overrides from **outside the repository** at `~/.gemini/config/god-mode-local.json` (or any path defined by `GOD_MODE_LOCAL_CONFIG`):

```json
{
  "brand_title": "Workspace God Mode",
  "language": "en",
  "runtime_dir": "~/.gemini/god-mode/runtime",
  "extra_domains": {
    "storefront_prod": {
      "label": "Store Prod",
      "keywords": ["storefront", "checkout", "prod"],
      "heavy_coding": false,
      "default_model": "flash",
      "risky": true
    },
    "storefront_staging": {
      "label": "Store Staging",
      "keywords": ["staging", "sandbox"],
      "heavy_coding": false,
      "default_model": "flash"
    }
  },
  "environment_isolation_pairs": [
    {
      "domains": ["storefront_prod", "storefront_staging"],
      "rules": {
        "storefront_prod": { "forbidden_terms": ["staging.example.internal"] },
        "storefront_staging": { "forbidden_terms": ["prod.example.internal"] }
      },
      "mixed_terms_a": ["prod.example.internal"],
      "mixed_terms_b": ["staging.example.internal"]
    }
  ],
  "extra_protected_manifests": ["Makefile", "helmfile.yaml"],
  "extra_risky_words": ["production", "invoice", "billing"],
  "status_bar": {
    "lang": "en",
    "compaction_threshold": 400000
  }
}
```

When you pull upstream improvements via `git pull` or `agy plugin`, the core engine updates cleanly while your local config stays untouched and private. Before pushing any fork or PR, verify zero leaks with:

```bash
python3 scripts/security_audit.py --json
```

`security_audit.py` scans Git-tracked files for machine paths, email addresses, phone numbers, UUIDs, secret key patterns, tracked runtime files, and custom private terms.

---

## Ultra-Slim Control (`Compact X/3` + Native Chat Links)

Instead of guessing when context has degraded, `update_status_bar.py` reads real token counters from `transcript.jsonl` (`input_tokens + cache_read_tokens + output_tokens` against a `400,000` compaction threshold):

<p align="center">
  <img src="assets/status-bar-showcase.svg" alt="Live 5-box status bar, real token telemetry, and waiting-human escalation banner" width="100%" />
</p>

- **Early Rollover for Heavy Coding:** Coding domains (`frontend`, `backend`, `ai_ml`, `devops_infra`, `data_db`) allow at most `1` compaction to finish a narrow edit and trigger mandatory rollover at the 2nd compaction (or `>= 80%` with `1` compaction). Non-coding domains warn at `2/3` and roll over by `3/3`.
- **Verified Handover & Model Inheritance:** `god_mode.py rollover` verifies that `HANDOVER_*.md` exists with at least `80` characters, appends a scoped `git status --short` and `git diff --stat` snapshot, preserves the outgoing model, spawns the replacement chat, and archives the saturated one.
- **5-Box Status Bar & `WAITING_HUMAN` Banner:** Renders compact HTML with zero blank lines (`1. Local`, `2. Git`, `3. Checks`, `4. Live`, `5. Chat`), real memory saturation, `Compact X/3`, and instant-open banners when a child requests human approval (`god_mode.py alert`), auto-acknowledging in `PreInvocation` when you reply.
- **Sidebar Hygiene & Native Chat Links:** Completed children are archived via `god_mode.py done`. The Conductor renders only active threads using native clickable Markdown links (`[Title](conversation://<id>)`) synced via `god_mode.py active-links --live-titles`.
- **Native Desktop Notifications:** Uses `terminal-notifier -activate com.google.antigravity` (with `osascript` fallback) on macOS, `notify-send` on Linux, and silent `noop` in headless/CI environments, with a `20s` sound debounce.

---

## 30-Second Quickstart & Essential CLI

### Install as an Antigravity Plugin

```bash
git clone https://github.com/NicolaCuomo/Antigravity-God-Mode-PM.git
cd Antigravity-God-Mode-PM
agy plugin validate . --strict
agy plugin install .
```

### Core Orchestration Commands

```bash
# 1. Inspect resolved paths, local overrides, and active domains
python3 scripts/god_mode.py config-info

# 2. Initialize Primary Orchestrator + Matryoshka registry
python3 scripts/god_mode.py init --state-dir /tmp/gm_demo --project-title "Demo App"

# 3. Validate spec, generate read-only CONTRACT and handovers
python3 scripts/god_mode.py plan --state-dir /tmp/gm_demo --spec /tmp/gm_demo/spec.json

# 4. Spawn planned workstream chats and pin the Orchestrator
python3 scripts/god_mode.py spawn --state-dir /tmp/gm_demo

# 5. Monitor context saturation and compactions across all active trees
python3 scripts/god_mode.py check --all --json

# 6. Render clickable links for active chats only (with live IDE title sync)
python3 scripts/god_mode.py active-links --live-titles

# 7. Record unified build/test pass before commit or deploy
python3 scripts/god_mode.py verify-integration --command "npm run build && pytest"

# 8. Roll over a saturated thread or archive a finished child chat
python3 scripts/god_mode.py rollover --state-dir /tmp/gm_demo --workstream frontend --reason "2/3 compactions"
python3 scripts/god_mode.py done --chat-id "<chat_id>" --summary "Feature verified"
```

<details>
<summary>Minimal <code>spec.json</code> Example</summary>

When `god_mode.py plan` reads a spec containing both `frontend` and `backend`, it validates `owned_paths` against collisions and protected manifests, then automatically creates a read-only `CONTRACT_demo_app.md` shared by both child chats:

```json
{
  "workstreams": [
    {
      "id": "frontend",
      "domain": "frontend",
      "title": "Dashboard UI",
      "owned_paths": ["frontend/src"],
      "goal": "Build the status cards and API client against the shared contract."
    },
    {
      "id": "backend",
      "domain": "backend",
      "title": "API Service",
      "owned_paths": ["backend/src"],
      "goal": "Implement typed JSON endpoints matching the shared contract."
    }
  ]
}
```

</details>

### Environment Variables

| Variable | Purpose | Default |
| :--- | :--- | :--- |
| `GOD_MODE_LOCAL_CONFIG` | Path to out-of-repo override JSON | `~/.gemini/config/god-mode-local.json` |
| `GOD_MODE_RUNTIME_DIR` | Directory for `registry.json`, `bridge/`, `archive/` | `~/.gemini/god-mode/runtime` |
| `GOD_MODE_BRAIN_DIR` | Directory holding `transcript.jsonl` logs | `~/.gemini/antigravity/brain` |
| `GOD_MODE_DISABLED` | Set to `1` to bypass all hooks instantly | Unset |
| `GOD_MODE_NOTIFY_BACKEND` | `auto`, `osascript`, or `noop` | `auto` |
| `GOD_MODE_AUDIO_FALLBACK` | Set to `1` for macOS `afplay` fallback | `0` |

---

## Safety, Tests & Instant Kill Switch

### Instant Kill Switch

Bypass every hook immediately through any of three independent switches:

```bash
# CLI sentinel file (checked before loading the registry)
python3 scripts/god_mode.py disable --reason "maintenance"
python3 scripts/god_mode.py enable

# Environment bypass
export GOD_MODE_DISABLED=1

# Antigravity plugin toggle
agy plugin disable antigravity-god-mode-pm
```

### End-to-End Test Suite & Audit

All tests run in isolated temporary directories without touching real user configuration or conversations:

```bash
python3 -m unittest discover -s tests -p "test_*.py" -v
python3 scripts/security_audit.py --json
```

---

## License

MIT License. See [LICENSE](LICENSE).
