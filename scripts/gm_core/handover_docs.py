#!/usr/bin/env python3
"""Spec validation, shared Frontend/Backend contracts, handover dossiers, and 0_MAPPA_GOD_MODE.md."""

import os
import subprocess

from gm_core import alerts_spool
from gm_core import config as cfg
from gm_core import naming
from gm_core import storage
from gm_core import tree_registry

MIN_HANDOVER_CHARS = 80


def collect_git_owned_snapshot(workspace_path: str | None, owned_paths: list[str]) -> str:
    """Collects non-blocking git status --short and git diff --stat scoped to owned_paths."""
    if not workspace_path or not os.path.isdir(workspace_path):
        return ""
    rel_targets: list[str] = []
    ws_norm = storage.normalize_path(workspace_path)
    for raw_p in owned_paths or []:
        np = storage.normalize_path(raw_p, base_dir=ws_norm)
        try:
            if os.path.commonpath([np, ws_norm]) == ws_norm:
                rel_targets.append(os.path.relpath(np, ws_norm))
        except ValueError:
            continue
    cmd_suffix = ["--", *rel_targets] if rel_targets else []
    try:
        st = subprocess.run(
            ["git", "-C", ws_norm, "status", "--short", *cmd_suffix],
            capture_output=True, text=True, timeout=3.0,
        )
        df = subprocess.run(
            ["git", "-C", ws_norm, "diff", "--stat", *cmd_suffix],
            capture_output=True, text=True, timeout=3.0,
        )
        if st.returncode != 0 and df.returncode != 0:
            return ""
        st_txt = st.stdout.strip() or "(no pending modifications)"
        df_txt = df.stdout.strip() or "(empty diff)"
        return f"### Git Snapshot ({storage.now_iso()})\nStatus:\n```text\n{st_txt}\n```\nDiff stat:\n```text\n{df_txt}\n```"
    except Exception:
        return ""



def verify_handover_non_empty(handover_path: str) -> None:
    if not os.path.exists(handover_path):
        raise FileNotFoundError(f"Missing handover file before rollover: {handover_path}")
    with open(handover_path, "r", encoding="utf-8", errors="ignore") as fp:
        txt = fp.read().strip()
    if len(txt) < MIN_HANDOVER_CHARS:
        raise ValueError(
            f"Handover too short or empty ({len(txt)} chars < {MIN_HANDOVER_CHARS}): "
            f"update {handover_path} before archiving this chat."
        )



def _check_domain_isolation_rules(slug: str, domain: str, haystack: str) -> None:
    """Enforces per-domain forbidden_terms and environment_isolation_pairs from local override config."""
    for term in cfg.DOMAIN_FORBIDDEN_TERMS.get(domain, []):
        if term and term in haystack:
            raise ValueError(f"Environment isolation violation on '{slug}' ({domain}): forbidden term '{term}'.")

    for pair in cfg.ISOLATION_PAIRS:
        pair_domains = {str(d).strip() for d in (pair.get("domains") or []) if str(d).strip()}
        rules = pair.get("rules") or {}
        if domain in pair_domains and isinstance(rules.get(domain), dict):
            for term in rules[domain].get("forbidden_terms") or []:
                t_low = str(term).strip().lower()
                if t_low and t_low in haystack:
                    raise ValueError(f"Environment isolation violation on '{slug}' ({domain}): forbidden term '{t_low}'.")
        elif pair_domains and domain not in pair_domains:
            terms_a = [str(t).strip().lower() for t in (pair.get("mixed_terms_a") or []) if str(t).strip()]
            terms_b = [str(t).strip().lower() for t in (pair.get("mixed_terms_b") or []) if str(t).strip()]
            has_a = any(t in haystack for t in terms_a)
            has_b = any(t in haystack for t in terms_b)
            if has_a and has_b:
                raise ValueError(
                    f"Environment isolation violation on '{slug}': mixed isolated environment contexts require separate chats."
                )



def validate_spec(
    spec: dict,
    regia_model: str | None = None,
    workspace_path: str | None = None,
    check_global_reg: bool = True,
    prod_paths: list[str] | None = None,
) -> list[dict]:
    """Validates domains, .env*/manifest/prod_paths protection, circuit breaker, isolation rules, and path collisions."""
    raw_cantieri = spec.get("workstreams") if spec.get("workstreams") is not None else spec.get("cantieri")
    if not isinstance(raw_cantieri, list) or not raw_cantieri:
        raise ValueError("Spec must contain a non-empty 'workstreams' (or legacy 'cantieri') list.")
    if len(raw_cantieri) > cfg.MAX_ACTIVE_CHILDREN and not spec.get("force_max_children"):
        raise ValueError(
            f"Circuit breaker: maximum {cfg.MAX_ACTIVE_CHILDREN} active child chats per tree "
            f"(requested {len(raw_cantieri)}). Set 'force_max_children': true only with explicit user confirmation."
        )

    eff_prod_paths = list(prod_paths or []) or [
        str(p).strip()
        for p in (spec.get("prod_paths") or ((spec.get("environments") or {}).get("prod_paths") or []))
        if str(p).strip()
    ]
    seen_slugs: set[str] = set()
    owned_owners: list[tuple[str, str, str]] = []
    validated: list[dict] = []
    global_reg = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry()) if check_global_reg else None

    for idx, item in enumerate(raw_cantieri, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Workstream #{idx} is invalid (expected JSON object).")
        slug = naming.sanitize_slug(str(item.get("slug") or item.get("id") or f"workstream_{idx}"))
        if slug in seen_slugs:
            raise ValueError(f"Duplicate slug in spec: {slug}")
        seen_slugs.add(slug)

        domain = str(item.get("domain") or "").strip()
        if domain not in cfg.VALID_DOMAINS:
            raise ValueError(f"Unsupported domain '{domain}' on '{slug}'. Valid: {sorted(cfg.VALID_DOMAINS)}")

        title = str(item.get("title") or "").strip()
        if not title:
            raise ValueError(f"Missing title for workstream '{slug}'.")

        has_explicit_owned = "owned_paths" in item
        owned_paths = [str(p).strip() for p in (item.get("owned_paths") or []) if str(p).strip()]
        read_paths = [str(p).strip() for p in (item.get("read_paths") or []) if str(p).strip()]
        skills = [str(s).strip() for s in (item.get("skills") or []) if str(s).strip()]
        forbidden = [str(f).strip() for f in (item.get("forbidden_domains") or []) if str(f).strip()]
        raw_constraints = item.get("constraints") if item.get("constraints") is not None else item.get("locked_data")
        if isinstance(raw_constraints, list):
            constraints = [str(x).strip() for x in raw_constraints if str(x).strip()]
        elif isinstance(raw_constraints, str) and raw_constraints.strip():
            constraints = [raw_constraints.strip()]
        else:
            constraints = []
        first_step = str(item.get("first_step") or item.get("goal") or "").strip()
        notes = str(item.get("notes") or "").strip()
        raw_model = str(item.get("model") or "").strip()
        model = naming.choose_model_for_domain(domain, explicit_model=raw_model, inherited_model=regia_model)

        target_ws = str(item.get("target_workspace") or "").strip() or None
        target_pid = str(item.get("target_project_id") or "").strip() or None
        eff_ws = target_ws or workspace_path

        if not has_explicit_owned and not owned_paths and eff_ws:
            cand_dir = f"workstreams/{slug}"
            cand_norm = storage.normalize_path(cand_dir, base_dir=eff_ws)
            prod_hit = storage.find_prod_path_overlap([cand_dir], eff_prod_paths, workspace_path=eff_ws) if eff_prod_paths else None
            local_hit = any(
                cand_norm == prev_norm or os.path.commonpath([cand_norm, prev_norm]) in (cand_norm, prev_norm)
                for prev_norm, _, _ in owned_owners
            ) if owned_owners else False
            reg_hit = tree_registry.check_owned_paths_conflict(
                global_reg, None, target_pid, [cand_dir], workspace_path=eff_ws
            ) if global_reg else []
            if not prod_hit and not local_hit and not reg_hit:
                owned_paths = [cand_dir]

        for raw_p in owned_paths:
            blocked, reason = storage.is_protected_shared_path(raw_p, eff_ws)
            if blocked:
                raise ValueError(f"Forbidden path in owned_paths of '{slug}' ({raw_p}): {reason}")

        if owned_paths and eff_prod_paths:
            overlap = storage.find_prod_path_overlap(owned_paths, eff_prod_paths, workspace_path=eff_ws)
            if overlap:
                cand_p, prod_p = overlap
                raise ValueError(
                    f"Forbidden path in owned_paths of '{slug}': '{cand_p}' points to or overlaps "
                    f"protected Production path '{prod_p}'."
                )

        haystack = " ".join([title, first_step, notes, *owned_paths, *read_paths, *skills]).lower()
        _check_domain_isolation_rules(slug, domain, haystack)

        for raw_p in owned_paths:
            norm_p = storage.normalize_path(raw_p, base_dir=eff_ws)
            for prev_norm, prev_slug, prev_raw in owned_owners:
                if norm_p == prev_norm:
                    raise ValueError(f"owned_paths collision on '{raw_p}': claimed by both '{prev_slug}' and '{slug}'.")
                try:
                    common = os.path.commonpath([norm_p, prev_norm])
                except ValueError:
                    common = ""
                if common in (norm_p, prev_norm):
                    raise ValueError(
                        f"Hierarchical owned_paths collision between '{prev_raw}' ({prev_slug}) and '{raw_p}' ({slug})."
                    )
            owned_owners.append((norm_p, slug, raw_p))

        if global_reg and owned_paths:
            conflicts = tree_registry.check_owned_paths_conflict(
                global_reg, None, target_pid, owned_paths, workspace_path=eff_ws
            )
            if conflicts:
                c0 = conflicts[0]
                raise ValueError(
                    f"Global owned_paths collision on '{c0['path']}' with '{c0['owner_title']}' ({c0['owner_chat_id']})."
                )

        validated.append({
            "index": idx,
            "slug": slug,
            "domain": domain,
            "title": title,
            "model": model,
            "owned_paths": owned_paths,
            "read_paths": read_paths,
            "skills": skills,
            "forbidden_domains": forbidden,
            "constraints": constraints,
            "first_step": first_step,
            "notes": notes,
            "target_workspace": target_ws,
            "target_project_id": target_pid,
        })
    return validated



def _merge_owned_paths(*path_lists) -> list[str]:
    """Merges owned_paths lists preserving order and removing duplicates without dropping entries."""
    merged: list[str] = []
    seen: set[str] = set()
    for plist in path_lists:
        for raw in (plist or []):
            clean = str(raw or "").strip()
            if clean and clean not in seen:
                seen.add(clean)
                merged.append(clean)
    return merged



def ensure_contract_file(state_dir: str, project_title: str, explicit_contract: str | None = None) -> str:
    """Creates or references the shared read-only API contract for frontend/backend splits."""
    if explicit_contract and os.path.exists(explicit_contract):
        return os.path.abspath(explicit_contract)
    slug = naming.sanitize_slug(project_title)
    cpath = os.path.join(state_dir, f"CONTRACT_{slug}.md")
    if not os.path.exists(cpath):
        os.makedirs(state_dir, exist_ok=True)
        with open(cpath, "w", encoding="utf-8") as fp:
            fp.write(
                f"# Shared Frontend/Backend Contract - {project_title}\n\n"
                "Read-only reference contract generated by the Orchestrator prior to parallel work.\n"
                "Both `frontend` and `backend` chats must strictly match the routes, payloads, and types defined here.\n\n"
                "## Agreed Endpoints & Payloads\n"
                "- Populate or update from the Orchestrator before spawning if specific schemas are required.\n\n"
                "## Shared Dependencies & Root Files\n"
                "- Changes to `package.json`, lockfiles, `requirements.txt`, `pyproject.toml`, `.env*`, "
                "and global configs must be requested from the Orchestrator via `bridge-send` or `send_message`.\n"
            )
    return cpath



def write_handover_file(
    project_title: str,
    group_id: str,
    orchestrator_id: str,
    state_dir: str,
    cantiere: dict,
    soft_compacts: int = 2,
    max_compacts: int = 3,
    is_cross_project: bool = False,
    git_snapshot: str = "",
) -> str:
    idx = int(cantiere.get("index") or 1)
    slug = cantiere["slug"]
    gen = int(cantiere.get("generation") or 1)
    handover_name = f"HANDOVER_{idx}_{slug}.md"
    handover_path = os.path.join(state_dir, handover_name)

    owned_lines = "\n".join(f"- `{p}`" for p in cantiere.get("owned_paths", [])) or "- No write paths assigned"
    read_lines = "\n".join(f"- `{p}`" for p in cantiere.get("read_paths", [])) or "- No extra references"
    raw_constraints = cantiere.get("constraints") or cantiere.get("locked_data")
    if isinstance(raw_constraints, list):
        c_items = [str(x).strip() for x in raw_constraints if str(x).strip()]
    elif isinstance(raw_constraints, str) and raw_constraints.strip():
        c_items = [raw_constraints.strip()]
    else:
        c_items = []
    constraints_lines = (
        "\n".join(f"- {item}" for item in c_items)
        if c_items
        else (
            "- Approved boundaries: follow confirmed technical/creative limits only (no unsolicited scope shifts).\n"
            "- Locked references & platform limits: preserve shared links, external system IDs, and known platform constraints."
        )
    )
    skills_lines = "\n".join(f"- `{s}`" for s in cantiere.get("skills", [])) or "- No extra required skills"
    forb_lines = "\n".join(f"- `{d}`" for d in cantiere.get("forbidden_domains", [])) or "- All files outside your `owned_paths`"
    notes_line = cantiere.get("notes") or "Operate strictly inside your assigned file boundaries."
    god_cli = str(cfg.SCRIPT_DIR / "god_mode.py")
    py_cmd = "python" if os.name == "nt" else "python3"

    if is_cross_project:
        report_cmd = (
            f'{py_cmd} "{god_cli}" bridge-send --from "$ANTIGRAVITY_CONVERSATION_ID" '
            f'--to "{orchestrator_id}" --kind REPORT --summary "<result summary>"'
        )
        report_line = f"Cross-project: send `{report_cmd}` and close with `{py_cmd} \"{god_cli}\" done --chat-id $ANTIGRAVITY_CONVERSATION_ID`."
    else:
        report_line = (
            f'Same project: send summary to Orchestrator via `send_message(Recipient="{orchestrator_id}", Message="...")` '
            f'and close with `{py_cmd} "{god_cli}" done --chat-id $ANTIGRAVITY_CONVERSATION_ID`.'
        )

    is_coding = cantiere.get("domain") in cfg.HEAVY_CODING_DOMAINS
    compact_rule = (
        "Coding rule: max 1 `/compact` to refine the current task; roll over immediately on 2nd fill or new feature."
        if is_coding
        else f"Warning at {soft_compacts}/{max_compacts} `/compact`, mandatory rollover by {max_compacts}/{max_compacts}."
    )
    two_wave_line = (
        "\n6. **2-Wave Execution (coding):** Split heavy coding across 2 turns — Wave 1: code edits + build/tests, then report/check; Wave 2: E2E/browser checks (or delegate heavy browser/screenshot verification to an ephemeral `Flash` subagent)."
        if is_coding
        else ""
    )
    snap_block = f"\n\n{git_snapshot}\n" if git_snapshot else ""
    seq_label = cantiere.get("seq_label") or f"*{idx}"
    proj_tag = cantiere.get("project_tag") or naming.make_project_tag(project_title)

    content = f"""# {cantiere['title']} ({seq_label} | Generation R{gen})

## (a) Goal, Workstream Role & Orchestrator (`{orchestrator_id}`)
- **God Mode Project:** {project_title} (`tag`: `{proj_tag}`, `group_id`: `{group_id}`)
- **Workstream / Domain:** `{slug}` (`{cantiere['domain']}` -> `{seq_label}`) | **Model:** `{naming.human_model_label(cantiere.get('model'))}`
- **Primary Orchestrator Chat:** `{orchestrator_id}`
- **Operational note:** {notes_line}

## (b) Exclusive Write Paths (`owned_paths`) & Read-Only References
**Files editable ONLY by this chat (enforced by PreToolUse hook):**
{owned_lines}

**Read-only reference paths (inspect targeted line ranges only):**
{read_lines}

**Constraints & Locked Data (Vincoli & Dati Bloccati):**
{constraints_lines}

## (c) Skills, Restrictions & Anti-Collision Rules
**Skills to activate:**
{skills_lines}

**Hard restrictions (enforced by PreToolUse hook):**
{forb_lines}
- Never modify `.env*` or shared manifests (`package.json`, lockfiles, `requirements.txt`, `pyproject.toml`, `tsconfig.json`, `firebase.json`): request changes from the Orchestrator.
- Never attempt `git commit`, `git push`, `git checkout`, `git restore`, `git reset`, `git clean`, `git stash`, `git switch`, `git merge`, `git rebase`, or deploy commands from child chats: when tests on your files are green, stop and hand off immediately to the Orchestrator (`send_message` or `bridge-send`).
- **Release Gatekeeper & Ports Manifest:** stage selectively (`git add <file1> <file2>`, never `git add .`/`-A`/`-u` or `git commit -a`) and never open ad-hoc deploy Orchestrators or kill pre-existing processes owned by other chats; on release handoff via `bridge-send`, include `--deploy-env`, `--deploy-order` (when sequence matters), and `--ports-manifest "port=8080,reload=false,stale_after_commit=true"` whenever a shared local backend lacks auto-reload.

## (d) Next Step, Reporting, Alerts & Rollover
1. **First step:** {cantiere.get('first_step') or 'Inspect assigned paths and execute the initial implementation step.'}
2. **Mandatory status bar on every reply:** `{py_cmd} "{str(cfg.SCRIPT_DIR / 'update_status_bar.py')}" --out ~/.gemini/antigravity/brain/$ANTIGRAVITY_CONVERSATION_ID/stato_5_voci.html --locale OK --git AUTO --build OK --live ATTESA --argomento OK --max-compacts {max_compacts} --nota "<summary>"` and embed `<agent-embed ...>` on line 1.
3. **Report to Orchestrator:** {report_line}
4. **If human input is needed:** run `{py_cmd} "{god_cli}" alert --chat-id $ANTIGRAVITY_CONVERSATION_ID --code ACTION_REQUIRED --reason "<reason>"` and stop.
5. **Memory control ({compact_rule}):** check with `{py_cmd} "{god_cli}" check --state-dir "{state_dir}" --json`; when rollover is needed, update this handover file and run `{py_cmd} "{god_cli}" rollover --state-dir "{state_dir}" --workstream "{slug}" --reason "compact threshold reached"`.{two_wave_line}

## (e) Fixed Reporting Format to Orchestrator (Required for Every Department)
Whenever you update the Orchestrator or complete a step, always use these 4 concise lines:
- **Status:** 🟢 Ready/Active | 🟡 Waiting for human | ❌ Blocked | ✅ Completed
- **Done so far:** 1-2 concrete sentences on verified results.
- **Blockers / Decisions:** none, or the single decision needed from the user.
- **Next step:** 1 clear single action.{snap_block}
"""
    os.makedirs(state_dir, exist_ok=True)
    with open(handover_path, "w", encoding="utf-8") as fp:
        fp.write(content)
    return handover_path



def write_master_map(state: dict, reg: dict | None = None) -> str:
    map_path = os.path.join(state["state_dir"], "0_MAPPA_GOD_MODE.md")
    excluded = ", ".join(state.get("excluded_domains") or []) or "None"
    contract_line = f"\n- **Shared Frontend/Backend Contract:** `{state['contract_path']}`" if state.get("contract_path") else ""
    schema_ver = storage.get_schema_version(state)
    if reg is None:
        try:
            reg = alerts_spool.overlay_spooled_alerts(
                storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
            )
        except Exception:
            reg = storage.empty_registry()
    reg_nodes = (reg or {}).get("nodes") or {}

    rows = []
    known_cids: set[str] = set()
    for c in state.get("cantieri", []):
        cid = c.get("chat_id") or "PENDING"
        if cid != "PENDING":
            known_cids.add(cid)
        node = reg_nodes.get(cid) or {}
        gen = f"R{c.get('generation', 1)}"
        model_lbl = naming.human_model_label(node.get("model") or c.get("model"))
        st_lbl = node.get("status") or ("ACTIVE" if cid != "PENDING" else "PLANNED")
        live_title = str(node.get("title") or c.get("formatted_title") or c.get("title") or "").strip()
        paths = ", ".join(f"`{os.path.basename(p)}`" for p in c.get("owned_paths", []))
        rows.append(
            f"| {c['index']} | `{c['slug']}` | `{c['domain']}` | {model_lbl} | `{st_lbl}` | `{cid}` ({gen}) | {live_title} | {paths} |"
        )

    root_id = state.get("root_orchestrator_id") or state.get("orchestrator_id")
    if root_id:
        known_cids.add(root_id)
        known_cids.add(state.get("orchestrator_id") or "")
        for nid, node in reg_nodes.items():
            if nid in known_cids or node.get("root_chat_id") != root_id:
                continue
            if str(node.get("role") or "").strip().lower() in naming.ORCHESTRATOR_ROLES or node.get("superseded_by"):
                continue
            seq_lbl = node.get("seq_label") or "-"
            slug_lbl = node.get("slug") or nid[:8]
            dom_lbl = node.get("domain") or "custom"
            model_lbl = naming.human_model_label(node.get("model"))
            st_lbl = node.get("status") or "ACTIVE"
            gen = f"R{node.get('generation', 1)}"
            live_title = str(node.get("title") or "").strip()
            paths = ", ".join(f"`{os.path.basename(p)}`" for p in (node.get("owned_paths") or []))
            rows.append(
                f"| {seq_lbl} | `{slug_lbl}` | `{dom_lbl}` | {model_lbl} | `{st_lbl}` | `{nid}` ({gen}) | {live_title} | {paths} |"
            )

    table = "\n".join(rows) if rows else "| - | None | - | - | - | - | - | - |"

    env_section = ""
    env_cfg = state.get("environments")
    if isinstance(env_cfg, dict) and env_cfg:
        env_rows = [
            f"| Dev | `{env_cfg.get('dev_path') or '-'}` | `{env_cfg.get('dev_branch') or '-'}` | Writable worktree (active development) |"
        ]
        if env_cfg.get("mode") == "3-tier" and env_cfg.get("staging_path"):
            env_rows.append(
                f"| Staging | `{env_cfg.get('staging_path')}` | `{env_cfg.get('staging_branch') or '-'}` | Pre-release E2E & promotion verification |"
            )
        lock_state = "LOCKED (`PreToolUse` deny; release via `promote --apply`)" if env_cfg.get("prod_locked", True) else "UNLOCKED"
        for pp in env_cfg.get("prod_paths") or state.get("prod_paths") or []:
            env_rows.append(f"| Production | `{pp}` | `main/release` | {lock_state} |")
        env_table = "\n".join(env_rows)
        env_section = (
            f"\n## Environments & Production Lock (`{env_cfg.get('mode', '3-tier')}`)\n\n"
            "| Environment | Path | Branch | Rule / Lock Status |\n"
            "| :--- | :--- | :--- | :--- |\n"
            f"{env_table}\n"
        )

    orch_node = reg_nodes.get(state.get("orchestrator_id") or "") or {}
    orch_title = orch_node.get("title") or state.get("regia_formatted_title") or state.get("project_title")
    rr_line = "Not designated yet — run `god_mode.py release-regia-set --chat-id <regia_id>` before cloud deploy."
    for pkey, rec in ((reg or {}).get("release_regias") or {}).items():
        if isinstance(rec, dict) and rec.get("root_chat_id") == root_id and str(rec.get("status") or "ACTIVE").upper() != "CLOSED":
            cts = ", ".join(rec.get("cloud_targets") or []) or "repo-only"
            rr_line = f"`{rec.get('active_regia_id') or root_id}` (`{pkey}`, targets: `{cts}`)"
            break
    content = f"""# God Mode Map - {state['project_title']}

- **Primary Orchestrator:** `{state['orchestrator_id']}` ({orch_title})
- **Conversation Group (`conversationGroupId`):** `{state['group_id']}`
- **Schema Version:** `{schema_ver}`
- **Status:** `{state.get('status', 'INIT')}`{contract_line}
- **Rollover Threshold:** warn at `{state['soft_compacts']}` `/compact`, mandatory rollover by `{state['max_compacts']}` `/compact` (earlier at 1-2 for heavy coding).
- **Excluded domains:** {excluded}
{env_section}
## Release & Deploy Gatekeeper (Regia Control Tower)

- **Designated Release Regia:** {rr_line}
- **Control Tower Protocol:** integrate workstream deltas into staging, check `release-regia-status` / `bridge-read` (`deploy_env`, `deploy_order`, `ports_manifest` with `reload=false` / `stale_after_commit=true`) before testing shared non-autoreload backends, open targeted FE/BE/QA children only on integration conflicts or regressions, close children on green build/tests, and publish only after explicit human confirmation.

## Workstreams

| # | Workstream | Domain | Model | Status | Chat ID | Live Title | Assigned Paths (`owned_paths`) |
| :---: | :--- | :--- | :---: | :---: | :--- | :--- | :--- |
{table}
"""
    os.makedirs(state["state_dir"], exist_ok=True)
    with open(map_path, "w", encoding="utf-8") as fp:
        fp.write(content)
    return map_path



def build_bootstrap_prompt(
    project_title: str,
    orchestrator_id: str,
    cantiere: dict,
    handover_path: str,
    soft_compacts: int,
    max_compacts: int,
) -> str:
    gen = int(cantiere.get("generation") or 1)
    seq_label = cantiere.get("seq_label") or f"*{int(cantiere.get('index') or 1)}"
    is_coding = cantiere.get("domain") in cfg.HEAVY_CODING_DOMAINS
    wave_rule = (
        " 2-Wave Execution: run Wave 1 (code edits + build/tests) first, leaving E2E/browser or multi-screenshot verification for Wave 2 or an ephemeral `Flash` subagent."
        if is_coding
        else ""
    )
    return (
        f"[GOD MODE | {project_title} | Workstream {cantiere['slug']} {seq_label} | R{gen}]\n"
        f"Read ONLY this initial handover (do not open other historical files on turn 1): {handover_path}\n"
        f"Primary Orchestrator: {orchestrator_id}.\n"
        f"Respect `owned_paths` boundaries, the ban on `.env*`/shared manifests, and the ban on mutative Git or deploy commands. "
        f"Execute the first step, update `stato_5_voci.html` on every reply, and report back to the Orchestrator "
        f"using the fixed 4-line format (Status 🟢/🟡/❌/✅, Done so far, Blockers/Decisions, Next step) "
        f"applying the rollover rule at {soft_compacts}-{max_compacts} `/compact`.{wave_rule}"
    )

