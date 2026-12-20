---
name: cto-sesto-senso
description: >-
  Preventive CTO Sixth-Sense protocol for architectural proposals, Red-Zone edits
  (auth, payments, database, cloud infra, deploy), Convoy releases, and 2nd-failure
  debugging brakes. Runs a <2.5s Zero-Leak local Reality Census (Cloud-Twins,
  Blast-Radius, Multi-Chat Bridge collisions), fresh-mind Gary Klein Pre-Mortem
  review with silent self-correction, and 3-sentence Zero-Blue-Text founder translation.
---

# CTO Sesto Senso — Preventive Reality Census & Pre-Mortem Protocol

Activate **`cto-sesto-senso`** proactively before proposing risky architectures, touching high-impact shared infrastructure, releasing across parallel chats, or attempting a third blind bugfix.

## 1. Automatic Triggers & Micro-Edit Exemption

Trigger this 4-step protocol automatically whenever ANY of the following holds:

1. **Pre-Proposal Architectural Gate:** Immediately after understanding a multi-file or structural request, **before** presenting an architectural plan or modifying shared entrypoints.
2. **Red-Zone Perimeter:** Any change touching login/authentication, billing/payments, database schemas or migrations, cloud IAM/secrets/config (`.firebaserc`, `firebase.json`, `apphosting.yaml`, `firestore.rules`), or production deployment scripts.
3. **Pre-Release & Convoy Handoff:** Before promoting to production, running a cloud release from the designated Release Regia, or dispatching/closing a cross-Orchestrator Convoy.
4. **2nd Failed Fix Brake:** Whenever a second consecutive fix attempt fails on the same bug or test failure — stop immediately and run the Reality Census before proposing a third attempt.

> **Exemption:** Skip on isolated micro-edits (copy/typo fixes, single-component CSS/spacing tweaks, or pure unit-test additions with zero state, API, port, or deploy impact).

## 2. The 4 Mandatory Steps

### Step 1 — Local Reality Census (`< 2.5s`, 100% Read-Only & Zero-Leak)

Resolve `<GM_SCRIPTS>` relative to this `SKILL.md` path (`<SKILL_DIR>/../../scripts` when installed as the `antigravity-god-mode-pm` plugin, `~/.gemini/config/skills/god-mode/scripts` when installed standalone, or `./scripts` in the repository; on Windows use `py -3 -B` or `python -B`), then run the deterministic local census on the target repository and candidate files (never reading `.env` secrets):

```bash
python3 -B "<GM_SCRIPTS>/god_mode.py" reality-census \
  --repo "<repo_path>" \
  --files "<rel_file_1>" "<rel_file_2>" \
  --idea "<one-line change intent>" \
  --ollama-premortem \
  --json
```

Inspect three ground-truth signals before designing or editing:
- **Cloud-Twins & Port-Twins:** Detect separate local repositories sharing the same cloud project/hosting target or local ports (`127.0.0.1:<port>`). Never deploy Repo B under Repo A's Release Regia solely because they share `--project`.
- **Blast-Radius (`graphify-out/graph.json` + static imports):** Count how many modules import or reference each target file; treat shared entrypoints (`main.py`, `App.tsx`, `Layout.tsx`, `rbac_modules.json`, `firebase.json`, `firestore.rules`, `apphosting.yaml`) as high-blast zones.
- **Historical Guardrails (`git log -n 5`):** Check recent commit titles on each target file for prior `fix`, `security`, `auth`, `lock`, or `guardrail` invariants that must never be regressed.

### Step 2 — Multi-Chat Active Bridge & Process Hygiene Check

Verify `bridge.active_release_regia`, `bridge.active_chats_on_repo`, `bridge.file_collisions`, and `bridge.recent_bridge_notices` in the census output:
- Respect active `owned_paths` claims and tree locks held by sibling chats; stage selectively (`git add <file1> <file2>`, never `git add .` / `-A` / `-u` or `git commit -a`).
- Child workstreams must **never** kill pre-existing local server processes started by another chat; instead report stale non-autoreload backends via `bridge-send --deploy-env <env> --deploy-order "<seq>" --ports-manifest "port=8080,reload=false,stale_after_commit=true"`.

### Step 3 — Fresh-Mind Devil's Advocate & Silent Self-Correction

Assume the proposed change failed in production 24 hours from now (Gary Klein Pre-Mortem):
- For everyday Red-Zone checks, use the zero-token `--ollama-premortem` output (automatic deterministic fallback when local Ollama is offline). For major new architectures, invoke a stateless fresh-mind reviewer (`egm-design` or `egm-zoom-out`).
- Filter findings strictly into **at most 3 risks** across `true_danger`, `paper_tiger_covered`, and `cross_chat_or_cloud_collision` — never invent extra product features or scope creep.
- **Silent Self-Correction:** Fix technical flaws, missing rollbacks, or collision hazards in your plan *before* speaking to the user, rather than dumping raw audit anxieties into chat.

### Step 4 — Zero-Blue-Text Founder Translation (Voice-Friendly Output)

When reporting a decision or readiness check to a non-technical founder or product owner:
- **Zero Blue Text / Zero CLI Jargon:** Never dump raw CLI commands, backticked file paths, variable names, JSON snippets, or low-level programmer forks into the user-facing message.
- **Max 3 Plain Sentences** (optimized for text-to-speech listening):
  1. **Practical Real-World Effect:** State clearly what changes for users or operations in plain business language.
  2. **Parachute Already Armed:** Confirm in one short clause which safety net is already in place (isolated workspace, twin-cloud lock, instant rollback).
  3. **One Entrepreneur Decision:** Close with a single clear yes/no or business-priority choice to proceed.
