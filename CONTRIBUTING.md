# CONTRIBUTING.md — Contributor & AI Maintainer Guide

This repository contains the open-source **Antigravity God Mode PM** plugin. Every automated agent or human contributor working on this codebase must follow these rules.

---

## 1. Zero-Leak Security Policy (Mandatory Gate)
- **Never commit** machine paths (user home prefixes), personal emails, phone numbers, real conversation/project UUIDs, credentials, `.env*` files, or private client/workspace names.
- Always run the automated audit before committing:
  `python3 -B scripts/security_audit.py`
  The command must exit `0` with `Zero-Leak Audit [PASS]` and `findings=0`.
- Keep `runtime/`, `HANDOVER.md`, `HANDOVER_*.md`, `CONTRACT_*.md`, `GOD_MODE_STATE.json`, and `*.log` strictly untracked (see `.gitignore`).

## 2. Environment Isolation & Production Lock (Mandatory Rule)
- **Never edit production paths directly** (`prod_paths`, installed live skill directories, or frozen release checkouts) from any chat—including the Primary Orchestrator—unless going through the controlled release command `python3 scripts/god_mode.py promote --source <dir> --target <prod_dir> --version <v> --apply` after Staging verification and explicit human confirmation.
- On any software/code/skill project, run Step 0 environment isolation (`god_mode.py env-init`) before starting implementation, keep `owned_paths` inside Dev/Staging worktrees (never overlapping `prod_paths`), and verify with `god_mode.py env-status`.
- Before modifying live scripts in an installed environment, `promote --apply` (and `snapshot`) automatically takes a SHA256-verified backup without overwriting `runtime/registry.json`, `runtime/projects_map.json`, or active chat trees.
- Every functional change or bug fix must update:
  - `CHANGELOG.md`
  - `DEV_DIARY.md` (when capturing real engineering decisions or field lessons)
  - `tests/test_god_mode_e2e.py` (with regression coverage for every fixed bug)

## 3. Verification Checklist Before Any Commit
1. Syntax check all Python files under `scripts/` and `tests/` (`python3 -B` / `ast.parse`).
2. Run the full E2E suite: `python3 -B -m unittest tests/test_god_mode_e2e.py`.
3. Run the Zero-Leak audit: `python3 -B scripts/security_audit.py`.
4. Respect release branch separation (`main` vs `dev/*`, `staging/*`, and `release/*` branches) and never `git push` without explicit maintainer approval.
