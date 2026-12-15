# Advanced Architecture & Reference — Antigravity God Mode PM (v1.4.0)

This guide covers the modular internals, extended domain defaults, cross-project disk bridge, environment variables, and controlled promotion/rollback lifecycle.

---

## 1. Modular Package Layout (`scripts/gm_core/`)

All top-level CLI entry-points remain 100% backward compatible (`scripts/god_mode.py`, `scripts/god_mode_hook.py`, `scripts/god_mode_registry.py`, `scripts/update_status_bar.py`, `scripts/security_audit.py`) and delegate cleanly to cohesive modules under `scripts/gm_core/`:

| Module | Responsibility |
| :--- | :--- |
| `gm_core/config.py` | Runtime path resolution, out-of-repo `god-mode-local.json` loading, built-in domains, presets |
| `gm_core/storage.py` | Atomic JSON writes (`os.replace`), cross-platform file locks, corrupt registry backup/recovery, `prod_paths` & secret file checks |
| `gm_core/naming.py` | Unified v2.1 titles (`ROLE \| Entity — Short Topic (P<N>)`), multi-version parser (`v2.1` / `v2.0` / `v1.4` / legacy `[GM \| ...]`), `annotations.tags`, sequence allocation, health thresholds |
| `gm_core/adapters.py` | `ConversationService` Connect HTTP+JSON client, `ExternalTerminalError`, `transcriptPath` multi-edition resolution, passive server-restart detection, desktop notifications |
| `gm_core/bridge_locks.py` | Cross-project disk bridge (`bridge/inbox/` + `0700` sandbox spool), hop circuit breaker (`MAX_ROUTING_HOPS=2`), TTL resource lease locks, alert spools |
| `gm_core/doctor.py` | `doctor [--access] [--repair]`, `access-record`, `access-status`, `bootstrap` auto-detector |
| `gm_core/deploy.py` | `env-init`, `env-status`, `promote` (`--dry-run` / `--apply`), SHA256 snapshots, `rollback`, `promotions_log.jsonl` |
| `gm_core/feedback.py` | `feedback-log`, `feedback-export` (`security_audit` gate + GitHub Issue URL builder) |
| `gm_core/hook_policies.py` | `SessionStart`, `PreInvocation` deduplication, 3-level `PreToolUse` (`allow`/`force_ask`/`deny`), ultra-light `PostToolUse`, `Stop` |
| `gm_core/orchestrator_planning.py` | `validate_spec`, `CONTRACT_*.md`, `HANDOVER_*.md`, `0_MAPPA_GOD_MODE.md`, `init`, `plan` |
| `gm_core/orchestrator_spawn.py` | Planned workstream `spawn`, dynamic `spawn-child` (depth & anti-collision checks) |
| `gm_core/orchestrator_ops.py` | `check`, `active-links`, `rollover`, `route`, `done`, `close-tree`, `verify-integration`, `bridge-*`, `lock`, `setup-local` |
| `gm_core/cli.py` | Argument parser (`--workstream` with `--cantiere` legacy alias) and friendly CLI error formatting |

---

## 2. Built-In Universal Domains

| Domain | Scope | Default Model & Rollover Policy |
| :--- | :--- | :--- |
| `frontend` | UI, React/CSS/HTML, components, browser | Heavy coding (`pro`; max 1 `/compact`, rollover on 2nd fill) |
| `backend` | APIs, Python/Node/Go services, server routes | Heavy coding (`pro`; max 1 `/compact`, rollover on 2nd fill) |
| `ai_ml` | LLMs, RAG, embeddings, prompts, TTS/STT, evals | Heavy coding (`pro`; max 1 `/compact`, rollover on 2nd fill) |
| `devops_infra` | Docker, CI/CD, Terraform, cloud infra, networking | Heavy coding (`pro`; max 1 `/compact`, rollover on 2nd fill) |
| `data_db` | SQL/NoSQL schemas, migrations, ETL, analytics | Heavy coding (`pro`; max 1 `/compact`, rollover on 2nd fill) |
| `design_media` | UI systems, SVG, video, audio, WebGL, animations | Advanced model (`pro`; warn `2/3`, rollover `3/3`) |
| `docs_copy` | READMEs, specs, copywriting, changelogs | Fast model (`flash`; warn `2/3`, rollover `3/3`) |
| `qa_testing` | E2E suites, unit tests, audits, benchmarks | Fast model (`flash`; warn `2/3`, rollover `3/3`) |
| `marketing` | Campaigns, editorial plans, launches, social | Fast model (`flash`; warn `2/3`, rollover `3/3`) |
| `sales` | Commercial offers, quotes, CRM, pricing | Fast model (`flash`; warn `2/3`, rollover `3/3`) |
| `operations` | Onboarding, delivery checklists, go-live, support | Fast model (`flash`; warn `2/3`, rollover `3/3`) |
| `logistics` | Hardware, shipping, inventory, delivery | Fast model (`flash`; warn `2/3`, rollover `3/3`) |
| `custom` | Focused single-purpose tasks | Fast model (`flash`; warn `2/3`, rollover `3/3`) |

---

## 3. Environment Variables

| Variable | Purpose | Default |
| :--- | :--- | :--- |
| `GOD_MODE_LOCAL_CONFIG` | Out-of-repo override JSON path | `~/.gemini/config/god-mode-local.json` |
| `GOD_MODE_RUNTIME_DIR` | Directory for `registry.json`, `bridge/`, `snapshots/`, `validated_access.json` | `~/.gemini/god-mode/runtime` |
| `GOD_MODE_BRAIN_DIR` | Fallback transcript directory when `payload["transcriptPath"]` is absent | `~/.gemini/antigravity/brain` |
| `GOD_MODE_MCP_CONFIG` | Optional `mcp_config.json` path inspected read-only by `doctor --access` | `~/.gemini/config/mcp_config.json` |
| `GOD_MODE_DISABLED` | Set to `1` to bypass all hooks immediately | Unset |
| `GOD_MODE_NOTIFY_BACKEND` | `auto`, `osascript`, or `noop` | `auto` |
| `GOD_MODE_AUDIO_FALLBACK` | Set to `1` for macOS `afplay` sound fallback | `0` |

---

## 4. Local Override JSON (`god-mode-local.json`)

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
    }
  },
  "extra_protected_manifests": ["Makefile", "helmfile.yaml"],
  "extra_risky_words": ["production", "invoice", "billing"],
  "status_bar": {
    "lang": "en",
    "project_type": "programmazione",
    "compaction_threshold": 400000
  }
}
```

---

## 5. Controlled Releases, Snapshots, Rollback & Kill Switch

- **Dry-run Promotion Preview & Apply:**
  ```bash
  python3 scripts/god_mode.py promote --source "<staging_dir>" --target "<prod_dir>" --version "v1.4.0" --test-cmd "python3 -B -m unittest discover -s tests -p 'test_*.py'" --audit-cmd "python3 -B scripts/security_audit.py"
  python3 scripts/god_mode.py promote --source "<staging_dir>" --target "<prod_dir>" --version "v1.4.0" --test-cmd "python3 -B -m unittest discover -s tests -p 'test_*.py'" --audit-cmd "python3 -B scripts/security_audit.py" --apply
  ```
- **Versioned SHA256 Snapshots & Rollback (never overwrites `runtime/`):**
  ```bash
  python3 scripts/god_mode.py snapshot --version "v1.4.0" --note "Release baseline"
  python3 scripts/god_mode.py list-snapshots
  python3 scripts/god_mode.py rollback --version "v1.3.0" --apply
  ```
- **Instant Kill Switch:**
  ```bash
  python3 scripts/god_mode.py disable --reason "maintenance"
  python3 scripts/god_mode.py enable
  ```
