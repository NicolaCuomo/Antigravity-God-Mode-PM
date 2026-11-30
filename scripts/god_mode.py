#!/usr/bin/env python3
"""
Antigravity God Mode PM Orchestrator CLI.
Manages multi-level Matrioska chat trees, Contract-First frontend/backend splits,
protected .env*/manifest rules, routing circuit breakers, resource lease locks,
pre-commit integration gates, rollover handovers, and emergency hook kill switch.
"""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request
import uuid

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import god_mode_registry as reg_lib  # noqa: E402

STATUS_BAR_SCRIPT = str(SCRIPT_DIR / "update_status_bar.py")
MIN_HANDOVER_CHARS = 80


def _load_status_bar_module():
    spec = importlib.util.spec_from_file_location("vibe_status_bar", STATUS_BAR_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load status bar script: {STATUS_BAR_SCRIPT}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_STATUS_BAR_MOD = _load_status_bar_module()
compute_memory_metrics = _STATUS_BAR_MOD.compute_memory_metrics


def save_json_atomic(path: str, data: dict) -> None:
    reg_lib.write_json_atomic(path, data)


def load_state(state_dir: str) -> tuple[str, dict]:
    state_path = os.path.join(os.path.abspath(state_dir), "GOD_MODE_STATE.json")
    if not os.path.exists(state_path):
        raise FileNotFoundError(f"GOD_MODE_STATE.json not found in {state_dir}. Run 'init' first.")
    with open(state_path, "r", encoding="utf-8") as fp:
        return state_path, json.load(fp)


def call_conversation_service(method: str, payload: dict) -> dict:
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not ls_addr or not csrf:
        raise RuntimeError(
            "ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN missing; "
            "run outside sandbox inside an active Antigravity session."
        )
    url = f"http://{ls_addr}/product.v1.ConversationService/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"ConversationService.{method} HTTP {exc.code}: {body[:300]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"ConversationService.{method} network error: {exc.reason}") from exc


def collect_git_owned_snapshot(workspace_path: str | None, owned_paths: list[str]) -> str:
    """Collects non-blocking git status --short and git diff --stat scoped to owned_paths."""
    if not workspace_path or not os.path.isdir(workspace_path):
        return ""
    rel_targets: list[str] = []
    ws_norm = reg_lib.normalize_path(workspace_path)
    for raw_p in owned_paths or []:
        np = reg_lib.normalize_path(raw_p)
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
        return f"### Git Snapshot ({reg_lib.now_iso()})\nStatus:\n```text\n{st_txt}\n```\nDiff stat:\n```text\n{df_txt}\n```"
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
    for term in reg_lib.DOMAIN_FORBIDDEN_TERMS.get(domain, []):
        if term and term in haystack:
            raise ValueError(f"Environment isolation violation on '{slug}' ({domain}): forbidden term '{term}'.")

    for pair in reg_lib.ISOLATION_PAIRS:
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
) -> list[dict]:
    """Validates domains, .env*/manifest protection, circuit breaker, isolation rules, and path collisions."""
    raw_cantieri = spec.get("workstreams") if spec.get("workstreams") is not None else spec.get("cantieri")
    if not isinstance(raw_cantieri, list) or not raw_cantieri:
        raise ValueError("Spec must contain a non-empty 'workstreams' (or legacy 'cantieri') list.")
    if len(raw_cantieri) > reg_lib.MAX_ACTIVE_CHILDREN and not spec.get("force_max_children"):
        raise ValueError(
            f"Circuit breaker: maximum {reg_lib.MAX_ACTIVE_CHILDREN} active child chats per tree "
            f"(requested {len(raw_cantieri)}). Set 'force_max_children': true only with explicit user confirmation."
        )

    seen_slugs: set[str] = set()
    owned_owners: list[tuple[str, str, str]] = []
    validated: list[dict] = []
    global_reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry()) if check_global_reg else None

    for idx, item in enumerate(raw_cantieri, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Workstream #{idx} is invalid (expected JSON object).")
        slug = reg_lib.sanitize_slug(str(item.get("slug") or item.get("id") or f"workstream_{idx}"))
        if slug in seen_slugs:
            raise ValueError(f"Duplicate slug in spec: {slug}")
        seen_slugs.add(slug)

        domain = str(item.get("domain") or "").strip()
        if domain not in reg_lib.VALID_DOMAINS:
            raise ValueError(f"Unsupported domain '{domain}' on '{slug}'. Valid: {sorted(reg_lib.VALID_DOMAINS)}")

        title = str(item.get("title") or "").strip()
        if not title:
            raise ValueError(f"Missing title for workstream '{slug}'.")

        owned_paths = [str(p).strip() for p in (item.get("owned_paths") or []) if str(p).strip()]
        read_paths = [str(p).strip() for p in (item.get("read_paths") or []) if str(p).strip()]
        skills = [str(s).strip() for s in (item.get("skills") or []) if str(s).strip()]
        forbidden = [str(f).strip() for f in (item.get("forbidden_domains") or []) if str(f).strip()]
        first_step = str(item.get("first_step") or item.get("goal") or "").strip()
        notes = str(item.get("notes") or "").strip()
        raw_model = str(item.get("model") or "").strip()
        model = reg_lib.choose_model_for_domain(domain, explicit_model=raw_model, inherited_model=regia_model)

        target_ws = str(item.get("target_workspace") or "").strip() or None
        target_pid = str(item.get("target_project_id") or "").strip() or None
        eff_ws = target_ws or workspace_path

        for raw_p in owned_paths:
            blocked, reason = reg_lib.is_protected_shared_path(raw_p, eff_ws)
            if blocked:
                raise ValueError(f"Forbidden path in owned_paths of '{slug}' ({raw_p}): {reason}")

        haystack = " ".join([title, first_step, notes, *owned_paths, *read_paths, *skills]).lower()
        _check_domain_isolation_rules(slug, domain, haystack)

        for raw_p in owned_paths:
            norm_p = reg_lib.normalize_path(raw_p)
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
            conflicts = reg_lib.check_owned_paths_conflict(global_reg, None, target_pid, owned_paths)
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
            "first_step": first_step,
            "notes": notes,
            "target_workspace": target_ws,
            "target_project_id": target_pid,
        })
    return validated


def ensure_contract_file(state_dir: str, project_title: str, explicit_contract: str | None = None) -> str:
    """Creates or references the shared read-only API contract for frontend/backend splits."""
    if explicit_contract and os.path.exists(explicit_contract):
        return os.path.abspath(explicit_contract)
    slug = reg_lib.sanitize_slug(project_title)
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
    skills_lines = "\n".join(f"- `{s}`" for s in cantiere.get("skills", [])) or "- No extra required skills"
    forb_lines = "\n".join(f"- `{d}`" for d in cantiere.get("forbidden_domains", [])) or "- All files outside your `owned_paths`"
    notes_line = cantiere.get("notes") or "Operate strictly inside your assigned file boundaries."
    god_cli = str(SCRIPT_DIR / "god_mode.py")

    if is_cross_project:
        report_cmd = (
            f'python3 "{god_cli}" bridge-send --from "$ANTIGRAVITY_CONVERSATION_ID" '
            f'--to "{orchestrator_id}" --kind REPORT --summary "<result summary>"'
        )
        report_line = f"Cross-project: send `{report_cmd}` and close with `python3 \"{god_cli}\" done --chat-id $ANTIGRAVITY_CONVERSATION_ID`."
    else:
        report_line = (
            f'Same project: send summary to Orchestrator via `send_message(Recipient="{orchestrator_id}", Message="...")` '
            f'and close with `python3 "{god_cli}" done --chat-id $ANTIGRAVITY_CONVERSATION_ID`.'
        )

    is_coding = cantiere.get("domain") in reg_lib.HEAVY_CODING_DOMAINS
    compact_rule = (
        "Coding rule: max 1 `/compact` to refine the current task; roll over immediately on 2nd fill or new feature."
        if is_coding
        else f"Warning at {soft_compacts}/{max_compacts} `/compact`, mandatory rollover by {max_compacts}/{max_compacts}."
    )
    snap_block = f"\n\n{git_snapshot}\n" if git_snapshot else ""

    content = f"""# {cantiere['title']} (Generation R{gen})

## (a) Goal, Workstream Role & Orchestrator (`{orchestrator_id}`)
- **God Mode Project:** {project_title} (`group_id`: `{group_id}`)
- **Workstream / Domain:** `{slug}` (`{cantiere['domain']}`) | **Model:** `{reg_lib.human_model_label(cantiere.get('model'))}`
- **Primary Orchestrator Chat:** `{orchestrator_id}`
- **Operational note:** {notes_line}

## (b) Exclusive Write Paths (`owned_paths`) & Read-Only References
**Files editable ONLY by this chat (enforced by PreToolUse hook):**
{owned_lines}

**Read-only reference paths (inspect targeted line ranges only):**
{read_lines}

## (c) Skills, Restrictions & Anti-Collision Rules
**Skills to activate:**
{skills_lines}

**Hard restrictions (enforced by PreToolUse hook):**
{forb_lines}
- Never modify `.env*` or shared manifests (`package.json`, lockfiles, `requirements.txt`, `pyproject.toml`, `tsconfig.json`, `firebase.json`): request changes from the Orchestrator.
- Never run mutative Git commands (`git commit`, `git push`, `git checkout`, `git restore`, `git reset`, `git stash`, `git clean`) or deploy commands from child chats.

## (d) Next Step, Reporting, Alerts & Rollover
1. **First step:** {cantiere.get('first_step') or 'Inspect assigned paths and execute the initial implementation step.'}
2. **Mandatory status bar on every reply:** `python3 "{STATUS_BAR_SCRIPT}" --out ~/.gemini/antigravity/brain/$ANTIGRAVITY_CONVERSATION_ID/stato_5_voci.html --locale OK --git AUTO --build OK --live ATTESA --argomento OK --max-compacts {max_compacts} --nota "<summary>"` and embed `<agent-embed ...>` on line 1.
3. **Report to Orchestrator:** {report_line}
4. **If human input is needed:** run `python3 "{god_cli}" alert --chat-id $ANTIGRAVITY_CONVERSATION_ID --code ACTION_REQUIRED --reason "<reason>"` and stop.
5. **Memory control ({compact_rule}):** check with `python3 "{god_cli}" check --state-dir "{state_dir}" --json`; when rollover is needed, update this handover file and run `python3 "{god_cli}" rollover --state-dir "{state_dir}" --workstream "{slug}" --reason "compact threshold reached"`.{snap_block}
"""
    os.makedirs(state_dir, exist_ok=True)
    with open(handover_path, "w", encoding="utf-8") as fp:
        fp.write(content)
    return handover_path


def write_master_map(state: dict) -> str:
    map_path = os.path.join(state["state_dir"], "0_MAPPA_GOD_MODE.md")
    excluded = ", ".join(state.get("excluded_domains") or []) or "None"
    contract_line = f"\n- **Shared Frontend/Backend Contract:** `{state['contract_path']}`" if state.get("contract_path") else ""
    rows = []
    for c in state.get("cantieri", []):
        cid = c.get("chat_id") or "PENDING"
        gen = f"R{c.get('generation', 1)}"
        model_lbl = reg_lib.human_model_label(c.get("model"))
        paths = ", ".join(f"`{os.path.basename(p)}`" for p in c.get("owned_paths", []))
        rows.append(
            f"| {c['index']} | `{c['slug']}` | `{c['domain']}` | {model_lbl} | `{cid}` ({gen}) | {paths} |"
        )
    table = "\n".join(rows) if rows else "| - | None | - | - | - | - |"

    content = f"""# God Mode Map - {state['project_title']}

- **Primary Orchestrator:** `{state['orchestrator_id']}`
- **Conversation Group (`conversationGroupId`):** `{state['group_id']}`
- **Status:** `{state.get('status', 'INIT')}`{contract_line}
- **Rollover Threshold:** warn at `{state['soft_compacts']}` `/compact`, mandatory rollover by `{state['max_compacts']}` `/compact` (earlier at 1-2 for heavy coding).
- **Excluded domains:** {excluded}

| # | Workstream | Domain | Model | Chat ID | Assigned Paths (`owned_paths`) |
| :---: | :--- | :--- | :---: | :--- | :--- |
{table}
"""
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
    return (
        f"[GOD MODE | {project_title} | Workstream {cantiere['slug']} | R{gen}]\n"
        f"Read ONLY this initial handover (do not open other historical files on turn 1): {handover_path}\n"
        f"Primary Orchestrator: {orchestrator_id}.\n"
        f"Respect `owned_paths` boundaries, the ban on `.env*`/shared manifests, and the ban on mutative Git or deploy commands. "
        f"Execute the first step, update `stato_5_voci.html` on every reply, and report back to the Orchestrator "
        f"applying the rollover rule at {soft_compacts}-{max_compacts} `/compact`."
    )


def _sync_tree_into_global_registry(state: dict) -> None:
    """Syncs local GOD_MODE_STATE.json into the global Matrioska registry."""
    root_id = state.get("root_orchestrator_id") or state["orchestrator_id"]
    active_regia_id = state["orchestrator_id"]
    proj_id = state.get("project_id") or ""
    proj_name = state.get("project_title") or "Project"
    ws_path = state.get("workspace_path") or ""

    def _mutate(reg: dict) -> dict:
        trees = reg.setdefault("trees", {})
        nodes = reg.setdefault("nodes", {})
        tree = trees.setdefault(root_id, {
            "root_chat_id": root_id,
            "active_regia_id": active_regia_id,
            "matrioska_id": state.get("group_id") or root_id[:8],
            "group_id": state.get("group_id") or "",
            "project_title": proj_name,
            "project_id": proj_id,
            "workspace_path": ws_path,
            "state_dir": state.get("state_dir") or "",
            "contract_path": state.get("contract_path") or "",
            "status": "ACTIVE",
            "soft_compacts": int(state.get("soft_compacts") or 2),
            "max_compacts": int(state.get("max_compacts") or 3),
            "integration_verified_at": None,
            "locks": {},
            "created_at": state.get("created_at") or reg_lib.now_iso(),
        })
        tree["active_regia_id"] = active_regia_id
        tree["project_title"] = proj_name
        tree["workspace_path"] = ws_path or tree.get("workspace_path") or ""
        tree["state_dir"] = state.get("state_dir") or tree.get("state_dir") or ""
        if state.get("contract_path"):
            tree["contract_path"] = state["contract_path"]

        regia_prev = list(state.get("previous_orchestrator_ids") or [])
        regia_gen = len(regia_prev) + 1
        regia_title = state.get("regia_formatted_title") or reg_lib.format_chat_title(
            proj_name, "regia", "custom", proj_name, generation=regia_gen
        )
        regia_existing = nodes.get(active_regia_id) or {}
        child_ids = list(regia_existing.get("children_ids") or [])
        for old_regia in regia_prev:
            old_node = nodes.get(old_regia) or {}
            for old_child in old_node.get("children_ids") or []:
                if old_child not in child_ids:
                    child_ids.append(old_child)
                if old_child in nodes and nodes[old_child].get("parent_chat_id") == old_regia:
                    nodes[old_child]["parent_chat_id"] = active_regia_id
        for c in state.get("cantieri", []):
            cid = c.get("chat_id")
            if cid and cid not in child_ids:
                child_ids.append(cid)

        nodes[active_regia_id] = {
            **regia_existing,
            "chat_id": active_regia_id,
            "root_chat_id": root_id,
            "parent_chat_id": None,
            "children_ids": child_ids,
            "depth": 0,
            "role": "regia",
            "slug": "regia",
            "domain": "custom",
            "title": regia_title,
            "model": state.get("regia_model") or regia_existing.get("model") or "pro",
            "project_id": proj_id,
            "project_name": proj_name,
            "workspace_path": ws_path,
            "group_id": state.get("group_id") or "",
            "owned_paths": [],
            "generation": regia_gen,
            "previous_chat_ids": regia_prev,
            "status": regia_existing.get("status") if regia_existing.get("status") in ("WAITING_HUMAN", "DONE") else "ACTIVE",
            "state_dir": state.get("state_dir") or "",
            "updated_at": reg_lib.now_iso(),
        }

        for old_regia in regia_prev:
            if old_regia in nodes:
                nodes[old_regia]["status"] = "ARCHIVED"
                nodes[old_regia]["superseded_by"] = active_regia_id

        for c in state.get("cantieri", []):
            cid = c.get("chat_id")
            if not cid:
                continue
            c_prev = nodes.get(cid) or {}
            merged_children = list(c_prev.get("children_ids") or [])
            for old_c in c.get("previous_chat_ids") or []:
                old_c_node = nodes.get(old_c) or {}
                for grand_id in old_c_node.get("children_ids") or []:
                    if grand_id not in merged_children:
                        merged_children.append(grand_id)
                    if grand_id in nodes and nodes[grand_id].get("parent_chat_id") == old_c:
                        nodes[grand_id]["parent_chat_id"] = cid
            c_pid = c.get("target_project_id") or proj_id
            c_pname = c.get("target_project_name") or proj_name
            c_title = c.get("formatted_title") or reg_lib.format_chat_title(
                proj_name,
                "figlio",
                c["domain"],
                c["title"],
                generation=int(c.get("generation") or 1),
                cross_project_name=c_pname if (c_pid and proj_id and c_pid != proj_id) else None,
            )
            nodes[cid] = {
                **c_prev,
                "chat_id": cid,
                "root_chat_id": root_id,
                "parent_chat_id": active_regia_id,
                "children_ids": merged_children,
                "depth": 1,
                "role": "cantiere",
                "slug": c["slug"],
                "domain": c["domain"],
                "title": c_title,
                "model": c.get("model") or "pro",
                "project_id": c_pid,
                "project_name": c_pname,
                "workspace_path": c.get("target_workspace") or ws_path,
                "group_id": state.get("group_id") or "" if (c_pid == proj_id) else "",
                "owned_paths": list(c.get("owned_paths") or []),
                "handover_path": c.get("handover_path") or "",
                "state_dir": state.get("state_dir") or "",
                "generation": int(c.get("generation") or 1),
                "previous_chat_ids": list(c.get("previous_chat_ids") or []),
                "status": c_prev.get("status") if c_prev.get("status") in ("WAITING_HUMAN", "DONE", "ARCHIVED") else "ACTIVE",
                "updated_at": reg_lib.now_iso(),
            }
            for old_c in c.get("previous_chat_ids") or []:
                if old_c in nodes:
                    nodes[old_c]["status"] = "ARCHIVED"
                    nodes[old_c]["superseded_by"] = cid
        return reg

    reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _mutate)


def inspect_chat_health(
    chat_id: str,
    soft_compacts: int,
    max_compacts: int,
    domain: str = "custom",
    live_api: bool = False,
) -> dict:
    transcript = reg_lib.get_transcript_path(chat_id)
    metrics = compute_memory_metrics(
        transcript,
        reg_lib.COMPACTION_THRESHOLD,
        system_estimate=reg_lib.SYSTEM_PROMPT_ESTIMATE,
    )
    compactions = int(metrics.get("compactions") or 0)
    pct = metrics.get("pct")
    action = reg_lib.evaluate_chat_health(compactions, pct, soft_compacts, max_compacts, domain=domain)
    model_used = reg_lib.detect_chat_model_from_transcript(chat_id)

    res = {
        "chat_id": chat_id,
        "transcript_exists": os.path.exists(transcript),
        "compactions": compactions,
        "max_compacts": max_compacts,
        "pct": pct,
        "active_tokens": metrics.get("active_tokens"),
        "steps": metrics.get("steps"),
        "model_detected": model_used,
        "action": action,
    }
    if live_api and chat_id:
        try:
            conv = call_conversation_service("GetConversation", {"conversationId": chat_id})
            st = conv.get("state") or {}
            res["runState"] = st.get("runState")
            res["summary"] = st.get("summary")
        except Exception as exc:
            res["live_api_error"] = str(exc)
    return res


def cmd_init(args: argparse.Namespace) -> int:
    state_dir = os.path.abspath(args.state_dir)
    orch_id = (args.orchestrator_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not orch_id:
        raise ValueError("Pass --orchestrator-id or set ANTIGRAVITY_CONVERSATION_ID.")
    proj_id = (args.project_id or os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip()
    ws_path = os.path.abspath(args.workspace or os.getcwd())
    regia_model = reg_lib.detect_chat_model_from_transcript(orch_id) or "pro"
    if proj_id:
        try:
            reg_lib.register_project_workspace([ws_path], proj_id, args.project_title.strip())
        except PermissionError:
            pass

    group_id = f"gm-{uuid.uuid4().hex[:8]}"
    regia_title = reg_lib.format_chat_title(args.project_title.strip(), "regia", "custom", args.project_title.strip(), generation=1)
    state_path = os.path.join(state_dir, "GOD_MODE_STATE.json")
    state = {
        "version": "2.1",
        "project_title": args.project_title.strip(),
        "orchestrator_id": orch_id,
        "root_orchestrator_id": orch_id,
        "regia_formatted_title": regia_title,
        "regia_model": regia_model,
        "project_id": proj_id,
        "workspace_path": ws_path,
        "group_id": group_id,
        "state_dir": state_dir,
        "soft_compacts": int(args.soft_compacts),
        "max_compacts": int(args.max_compacts),
        "status": "INIT",
        "created_at": reg_lib.now_iso(),
        "previous_orchestrator_ids": [],
        "excluded_domains": [],
        "cantieri": [],
    }
    save_json_atomic(state_path, state)
    map_path = write_master_map(state)
    reg_sync = "ok"
    try:
        _sync_tree_into_global_registry(state)
        reg_lib.gc_closed_trees()
    except PermissionError:
        reg_sync = "deferred_to_spawn"
    print(json.dumps({
        "status": "INIT",
        "state_path": state_path,
        "map_path": map_path,
        "group_id": group_id,
        "regia_title": regia_title,
        "registry_sync": reg_sync,
    }, ensure_ascii=False))
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    state_path, state = load_state(args.state_dir)
    with open(os.path.abspath(args.spec), "r", encoding="utf-8") as fp:
        spec = json.load(fp)

    regia_model = state.get("regia_model") or reg_lib.detect_chat_model_from_transcript(state["orchestrator_id"])
    cantieri = validate_spec(spec, regia_model=regia_model, workspace_path=state.get("workspace_path"))
    state["excluded_domains"] = [str(x) for x in (spec.get("excluded_domains") or [])]

    domains_present = {c["domain"] for c in cantieri}
    contract_path = None
    if "frontend" in domains_present and "backend" in domains_present:
        contract_path = ensure_contract_file(state["state_dir"], state["project_title"], spec.get("contract_path"))
        state["contract_path"] = contract_path

    existing_by_slug = {c["slug"]: c for c in state.get("cantieri", [])}
    merged: list[dict] = []
    handovers: list[str] = []

    for c in cantieri:
        prev = existing_by_slug.get(c["slug"], {})
        t_pid, t_ws, t_pname = reg_lib.resolve_project_target(c.get("target_workspace"), c.get("target_project_id"))
        if c.get("target_workspace") and not t_pid:
            raise ValueError(
                f"Target workspace '{c['target_workspace']}' is not mapped in projects_map.json: "
                "open a chat in that project or provide an explicit target_project_id."
            )
        is_cross = bool(t_pid and state.get("project_id") and t_pid != state["project_id"])
        read_paths = list(c.get("read_paths") or [])
        if contract_path and c["domain"] in ("frontend", "backend") and contract_path not in read_paths:
            read_paths.insert(0, contract_path)

        c_full = {
            **c,
            "read_paths": read_paths,
            "target_project_id": t_pid or state.get("project_id"),
            "target_workspace": t_ws or state.get("workspace_path"),
            "target_project_name": t_pname or state["project_title"],
            "generation": int(prev.get("generation") or 1),
            "chat_id": prev.get("chat_id"),
            "previous_chat_ids": list(prev.get("previous_chat_ids") or []),
            "spawned_at": prev.get("spawned_at"),
        }
        c_full["formatted_title"] = reg_lib.format_chat_title(
            state["project_title"],
            "figlio",
            c_full["domain"],
            c_full["title"],
            generation=c_full["generation"],
            cross_project_name=c_full["target_project_name"] if is_cross else None,
        )
        hp = write_handover_file(
            state["project_title"],
            state["group_id"],
            state["orchestrator_id"],
            state["state_dir"],
            c_full,
            soft_compacts=int(state.get("soft_compacts") or 2),
            max_compacts=int(state.get("max_compacts") or 3),
            is_cross_project=is_cross,
        )
        c_full["handover_path"] = hp
        handovers.append(hp)
        merged.append(c_full)

    state["cantieri"] = merged
    state["status"] = "PLANNED"
    state["updated_at"] = reg_lib.now_iso()
    save_json_atomic(state_path, state)
    map_path = write_master_map(state)
    print(json.dumps({
        "status": "PLANNED",
        "cantieri_count": len(merged),
        "contract_path": contract_path,
        "handovers": handovers,
        "map_path": map_path,
        "models": {c["slug"]: c["model"] for c in merged},
    }, ensure_ascii=False))
    return 0


def _spawn_one_cantiere(state: dict, c: dict, git_snapshot: str = "") -> dict:
    t_pid = c.get("target_project_id") or state.get("project_id") or ""
    same_project = (not t_pid) or (not state.get("project_id")) or (t_pid == state.get("project_id"))
    is_cross = not same_project
    gen = int(c.get("generation") or 1)
    title = reg_lib.format_chat_title(
        state["project_title"],
        "figlio",
        c["domain"],
        c["title"],
        generation=gen,
        cross_project_name=c.get("target_project_name") if is_cross else None,
    )
    c["formatted_title"] = title
    handover_path = write_handover_file(
        state["project_title"],
        state["group_id"],
        state["orchestrator_id"],
        state["state_dir"],
        c,
        soft_compacts=int(state.get("soft_compacts") or 2),
        max_compacts=int(state.get("max_compacts") or 3),
        is_cross_project=is_cross,
        git_snapshot=git_snapshot,
    )
    tags = reg_lib.format_chat_tags(
        state["group_id"], state["project_title"], "figlio", c["domain"], c["slug"], generation=gen
    )
    payload = {
        "title": title,
        "model": c.get("model") or "pro",
        "tags": tags,
        "prompt": [{"text": build_bootstrap_prompt(
            state["project_title"],
            state["orchestrator_id"],
            c,
            handover_path,
            int(state.get("soft_compacts") or 2),
            int(state.get("max_compacts") or 3),
        )}],
    }
    if t_pid:
        payload["projectId"] = t_pid

    created = call_conversation_service("CreateConversation", payload)
    conv = created.get("conversation") or created
    new_id = conv.get("id")
    if not new_id:
        raise RuntimeError(f"CreateConversation did not return an id for {c['slug']}: {created}")

    annotations = {"title": title, "tags": tags}
    if same_project and state.get("group_id"):
        annotations["conversationGroupId"] = state["group_id"]
    call_conversation_service("UpdateConversation", {"conversationId": new_id, "annotations": annotations})

    c["chat_id"] = new_id
    c["handover_path"] = handover_path
    c["spawned_at"] = reg_lib.now_iso()
    return c


def cmd_spawn(args: argparse.Namespace) -> int:
    state_path, state = load_state(args.state_dir)
    if not state.get("cantieri"):
        raise ValueError("No planned workstreams found. Run 'plan' first.")

    regia_gen = len(state.get("previous_orchestrator_ids") or []) + 1
    regia_title = reg_lib.format_chat_title(
        state["project_title"], "regia", "custom", state["project_title"], generation=regia_gen
    )
    state["regia_formatted_title"] = regia_title
    regia_tags = reg_lib.format_chat_tags(
        state["group_id"], state["project_title"], "regia", "custom", "regia", generation=regia_gen
    )
    call_conversation_service("UpdateConversation", {
        "conversationId": state["orchestrator_id"],
        "annotations": {
            "title": regia_title,
            "conversationGroupId": state["group_id"],
            "tags": regia_tags,
            "pinned": True,
        },
    })

    spawned_results = []
    for c in state["cantieri"]:
        if args.workstream and c["slug"] != args.workstream:
            continue
        if c.get("chat_id"):
            continue
        _spawn_one_cantiere(state, c)
        spawned_results.append({
            "slug": c["slug"],
            "chat_id": c["chat_id"],
            "title": c["formatted_title"],
            "model": c["model"],
            "generation": c["generation"],
        })

    state["status"] = "ACTIVE"
    state["updated_at"] = reg_lib.now_iso()
    save_json_atomic(state_path, state)
    map_path = write_master_map(state)
    _sync_tree_into_global_registry(state)
    print(json.dumps({
        "status": "ACTIVE",
        "group_id": state["group_id"],
        "regia_title": regia_title,
        "spawned": spawned_results,
        "map_path": map_path,
    }, ensure_ascii=False))
    return 0


def cmd_spawn_child(args: argparse.Namespace) -> int:
    """Spawns a child or grandchild chat respecting circuit breakers, protected paths, and cross-project bindings."""
    parent_id = (args.parent or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not parent_id:
        raise ValueError("Provide --parent or set ANTIGRAVITY_CONVERSATION_ID.")

    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    parent_node = (reg.get("nodes") or {}).get(parent_id)
    if not parent_node:
        raise ValueError(f"Parent chat '{parent_id}' not found in global Matrioska registry.")

    root_id = parent_node.get("root_chat_id") or parent_id
    tree = (reg.get("trees") or {}).get(root_id) or {}
    if tree.get("status") == "CLOSED":
        raise ValueError("Matrioska tree is already CLOSED: initialize a new Orchestrator instead.")

    parent_depth = int(parent_node.get("depth") or 0)
    child_depth = parent_depth + 1
    if child_depth > reg_lib.MAX_DEPTH and not args.force:
        raise ValueError(
            f"Circuit breaker: max depth {reg_lib.MAX_DEPTH} reached (Orchestrator -> Child -> Grandchild). "
            "Explicit user confirmation (--force) is required to go deeper."
        )
    active_count = reg_lib.count_active_children(reg, root_id)
    if active_count >= reg_lib.MAX_ACTIVE_CHILDREN and not args.force:
        raise ValueError(
            f"Circuit breaker: already {active_count}/{reg_lib.MAX_ACTIVE_CHILDREN} active child chats in tree. "
            "Close completed chats or pass --force only with explicit user confirmation."
        )

    project_title = tree.get("project_title") or parent_node.get("project_name") or "Project"
    regia_id = tree.get("active_regia_id") or root_id
    group_id = tree.get("group_id") or parent_node.get("group_id") or ""
    role = "nipote" if child_depth >= 2 else "figlio"

    domain = args.domain.strip()
    if domain not in reg_lib.VALID_DOMAINS:
        raise ValueError(f"Invalid domain: {domain}. Valid: {sorted(reg_lib.VALID_DOMAINS)}")
    slug = reg_lib.sanitize_slug(args.slug or args.title)
    owned_paths = [p.strip() for p in (args.owned_paths or []) if p.strip()]
    read_paths = [p.strip() for p in (args.read_paths or []) if p.strip()]

    t_pid, t_ws, t_pname = reg_lib.resolve_project_target(args.target_workspace, args.target_project_id)
    if args.target_workspace and not t_pid:
        raise ValueError(
            f"Cross-project workspace '{args.target_workspace}' not found in projects_map.json: "
            "refusing silent fallback. Run discover-projects or pass --target-project-id."
        )

    parent_pid = parent_node.get("project_id") or tree.get("project_id") or ""
    effective_pid = t_pid or parent_pid
    effective_ws = t_ws or parent_node.get("workspace_path") or ""
    effective_pname = t_pname or parent_node.get("project_name") or project_title
    is_cross = bool(effective_pid and parent_pid and effective_pid != parent_pid)

    for raw_p in owned_paths:
        blocked, reason = reg_lib.is_protected_shared_path(raw_p, effective_ws)
        if blocked:
            raise ValueError(f"Forbidden path in owned_paths ({raw_p}): {reason}")

    if owned_paths:
        conflicts = reg_lib.check_owned_paths_conflict(reg, root_id, effective_pid, owned_paths)
        if conflicts:
            c0 = conflicts[0]
            raise ValueError(
                f"owned_paths collision on '{c0['path']}' with '{c0['owner_title']}' ({c0['owner_chat_id']})."
            )

    if tree.get("contract_path") and domain in ("frontend", "backend") and tree["contract_path"] not in read_paths:
        read_paths.insert(0, tree["contract_path"])

    parent_model = reg_lib.detect_chat_model_from_transcript(parent_id) or parent_node.get("model")
    model = reg_lib.choose_model_for_domain(domain, explicit_model=args.model, inherited_model=parent_model)
    parent_short = reg_lib.DOMAIN_LABELS.get(parent_node.get("domain") or "", parent_node.get("slug") or "Parent")
    formatted_title = reg_lib.format_chat_title(
        project_title,
        role,
        domain,
        args.title,
        generation=1,
        parent_label=parent_short if role == "nipote" else None,
        cross_project_name=effective_pname if is_cross else None,
    )

    handover_dir = tree.get("state_dir") or os.path.join(reg_lib.RUNTIME_DIR, "handovers", root_id)
    soft_c = int(tree.get("soft_compacts") or 2)
    max_c = int(tree.get("max_compacts") or 3)
    c_dict = {
        "index": len(reg.get("nodes") or {}) + 1,
        "slug": slug,
        "domain": domain,
        "title": args.title,
        "model": model,
        "owned_paths": owned_paths,
        "read_paths": read_paths,
        "skills": [s.strip() for s in (args.skills or []) if s.strip()],
        "forbidden_domains": [],
        "first_step": args.first_step or args.title,
        "notes": args.notes or f"Child chat opened from {parent_node.get('title') or parent_id[:8]}.",
        "generation": 1,
    }
    handover_path = write_handover_file(
        project_title, group_id, regia_id, handover_dir, c_dict,
        soft_compacts=soft_c, max_compacts=max_c, is_cross_project=is_cross,
    )
    tags = reg_lib.format_chat_tags(group_id or root_id[:8], project_title, role, domain, slug, generation=1)
    payload = {
        "title": formatted_title,
        "model": model,
        "tags": tags,
        "prompt": [{"text": build_bootstrap_prompt(project_title, regia_id, c_dict, handover_path, soft_c, max_c)}],
    }
    if effective_pid:
        payload["projectId"] = effective_pid

    created = call_conversation_service("CreateConversation", payload)
    conv = created.get("conversation") or created
    new_id = conv.get("id")
    if not new_id:
        raise RuntimeError(f"CreateConversation failed: {created}")

    annotations = {"title": formatted_title, "tags": tags}
    if not is_cross and group_id:
        annotations["conversationGroupId"] = group_id
    call_conversation_service("UpdateConversation", {"conversationId": new_id, "annotations": annotations})

    def _mutate(cur_reg: dict) -> dict:
        nodes = cur_reg.setdefault("nodes", {})
        pnode = nodes.get(parent_id)
        if pnode:
            kids = pnode.setdefault("children_ids", [])
            if new_id not in kids:
                kids.append(new_id)
        t_cur = (cur_reg.get("trees") or {}).get(root_id)
        if t_cur and domain in reg_lib.HEAVY_CODING_DOMAINS:
            t_cur["integration_verified_at"] = None
        nodes[new_id] = {
            "chat_id": new_id,
            "root_chat_id": root_id,
            "parent_chat_id": parent_id,
            "children_ids": [],
            "depth": child_depth,
            "role": role,
            "slug": slug,
            "domain": domain,
            "title": formatted_title,
            "model": model,
            "project_id": effective_pid,
            "project_name": effective_pname,
            "workspace_path": effective_ws,
            "group_id": group_id if not is_cross else "",
            "owned_paths": owned_paths,
            "handover_path": handover_path,
            "state_dir": handover_dir,
            "generation": 1,
            "previous_chat_ids": [],
            "status": "ACTIVE",
            "topic_summary": args.first_step or args.title,
            "updated_at": reg_lib.now_iso(),
        }
        return cur_reg

    reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _mutate)
    print(json.dumps({
        "status": "SPAWNED_CHILD",
        "chat_id": new_id,
        "parent_chat_id": parent_id,
        "root_chat_id": root_id,
        "depth": child_depth,
        "role": role,
        "title": formatted_title,
        "model": model,
        "cross_project": is_cross,
        "project_id": effective_pid,
        "workspace_path": effective_ws,
        "handover_path": handover_path,
    }, ensure_ascii=False))
    return 0


def _print_check_report(tree_meta: dict, ordered_nodes: list[dict], live_api: bool, as_json: bool) -> dict:
    soft_c = int(tree_meta.get("soft_compacts") or 2)
    max_c = int(tree_meta.get("max_compacts") or 3)
    node_reports = []
    for n in ordered_nodes:
        cid = n["chat_id"]
        h = inspect_chat_health(cid, soft_c, max_c, domain=n.get("domain") or "custom", live_api=live_api)
        h.update({
            "title": n.get("title"),
            "role": n.get("role"),
            "depth": n.get("depth", 0),
            "domain": n.get("domain"),
            "status": n.get("status"),
            "model": n.get("model"),
            "project_name": n.get("project_name"),
            "needs_human": n.get("needs_human"),
        })
        node_reports.append(h)

    report = {
        "project_title": tree_meta.get("project_title"),
        "root_chat_id": tree_meta.get("root_chat_id"),
        "tree_status": tree_meta.get("status", "ACTIVE"),
        "group_id": tree_meta.get("group_id"),
        "integration_verified_at": tree_meta.get("integration_verified_at"),
        "locks": tree_meta.get("locks") or {},
        "nodes": node_reports,
    }
    if not as_json:
        print(f"Matrioska [{report['tree_status']}]: {report['project_title']} (root {report['root_chat_id']})")
        for h in node_reports:
            indent = "  " * int(h.get("depth") or 0)
            print(
                f"{indent}- [{h['status']}] {h['title']} | {reg_lib.human_model_label(h.get('model'))} | "
                f"{h['action']} (Compact {h['compactions']}/{max_c}) -> {h['chat_id']}"
            )
    return report


def cmd_check(args: argparse.Namespace) -> int:
    try:
        reg_lib.gc_closed_trees()
    except PermissionError:
        pass
    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    if args.all:
        reports = []
        for root_id, tree in (reg.get("trees") or {}).items():
            if tree.get("status") == "CLOSED" and not args.include_closed:
                continue
            _, ordered = reg_lib.get_tree_for_chat(reg, tree.get("active_regia_id") or root_id, include_archive=False)
            if not args.include_closed:
                ordered = [n for n in ordered if n.get("status") in reg_lib.ACTIVE_NODE_STATUSES]
            reports.append(_print_check_report(tree, ordered, args.live_api, args.json))
        if args.json:
            print(json.dumps({"trees": reports}, ensure_ascii=False, indent=2))
        return 0

    if not args.state_dir:
        raise ValueError("Pass --state-dir or --all.")
    _, state = load_state(args.state_dir)
    try:
        _sync_tree_into_global_registry(state)
    except PermissionError:
        pass
    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    soft_c = int(state.get("soft_compacts") or 2)
    max_c = int(state.get("max_compacts") or 3)

    orch_health = inspect_chat_health(state["orchestrator_id"], soft_c, max_c, live_api=args.live_api)
    cantieri_health = []
    for c in state.get("cantieri", []):
        if c.get("chat_id"):
            h = inspect_chat_health(c["chat_id"], soft_c, max_c, domain=c["domain"], live_api=args.live_api)
            h["slug"] = c["slug"]
            h["generation"] = c.get("generation", 1)
            h["model"] = c.get("model")
        else:
            h = {
                "slug": c["slug"],
                "chat_id": None,
                "generation": c.get("generation", 1),
                "action": "NOT_SPAWNED",
            }
        cantieri_health.append(h)

    _, active_nodes = reg_lib.get_active_nodes_for_chat(reg, state["orchestrator_id"], exclude_self=False)
    report = {
        "project_title": state["project_title"],
        "group_id": state["group_id"],
        "status": state.get("status"),
        "orchestrator": orch_health,
        "cantieri": cantieri_health,
        "active_matrioska_nodes": len(active_nodes),
        "matrioska_nodes": len(active_nodes),
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"God Mode: {state['project_title']} | Orchestrator {state['orchestrator_id']} -> "
            f"{orch_health['action']} (Compact {orch_health['compactions']}/{max_c})"
        )
        for h in cantieri_health:
            print(
                f"  - {h['slug']}: chat={h.get('chat_id') or 'NONE'} | "
                f"action={h['action']} | comp={h.get('compactions', 0)}/{max_c}"
            )
    return 0


def cmd_rollover(args: argparse.Namespace) -> int:
    state_path, state = load_state(args.state_dir)
    if args.use_self and args.workstream:
        raise ValueError("Use '--self' OR '--workstream <slug>', not both.")
    if not args.use_self and not args.workstream:
        raise ValueError("Provide '--workstream <slug>' or '--self'.")

    reason = (args.reason or "Context saturation / compaction threshold reached").strip()
    if args.use_self:
        handover_orch = os.path.join(state["state_dir"], "HANDOVER_0_orchestrator.md")
        verify_handover_non_empty(handover_orch)
        old_id = state["orchestrator_id"]
        next_gen = len(state.get("previous_orchestrator_ids") or []) + 2
        inherited_model = reg_lib.resolve_rollover_model(old_id, state.get("regia_model"))
        new_title = reg_lib.format_chat_title(
            state["project_title"], "regia", "custom", state["project_title"], generation=next_gen
        )
        tags = reg_lib.format_chat_tags(
            state["group_id"], state["project_title"], "regia", "custom", "regia", generation=next_gen
        )
        payload = {
            "title": new_title,
            "model": inherited_model,
            "tags": tags,
            "prompt": [{"text": (
                f"[GOD MODE ROLLOVER ORCHESTRATOR R{next_gen}] Reason: {reason}\n"
                f"Read ONLY: {handover_orch} and {os.path.join(state['state_dir'], '0_MAPPA_GOD_MODE.md')}.\n"
                f"Update the status bar on every reply."
            )}],
        }
        if state.get("project_id"):
            payload["projectId"] = state["project_id"]
        created = call_conversation_service("CreateConversation", payload)
        conv = created.get("conversation") or created
        new_id = conv.get("id")
        if not new_id:
            raise RuntimeError(f"Orchestrator rollover failed: {created}")
        call_conversation_service("UpdateConversation", {
            "conversationId": new_id,
            "annotations": {"title": new_title, "conversationGroupId": state["group_id"], "tags": tags, "pinned": True},
        })
        call_conversation_service("UpdateConversation", {
            "conversationId": old_id,
            "annotations": {"archived": True, "pinned": False},
        })
        state.setdefault("previous_orchestrator_ids", []).append(old_id)
        state["orchestrator_id"] = new_id
        state["regia_formatted_title"] = new_title
        state["regia_model"] = inherited_model
        save_json_atomic(state_path, state)
        write_master_map(state)
        _sync_tree_into_global_registry(state)
        reg_lib.send_notification(
            reg_lib.BRAND_TITLE, f"Orchestrator Rollover R{next_gen}",
            f"Opened new Orchestrator chat ({reg_lib.human_model_label(inherited_model)}).",
            priority="normal",
        )
        print(json.dumps({
            "new_chat_id": new_id,
            "archived_chat_id": old_id,
            "orchestrator_id": new_id,
            "model": inherited_model,
            "title": new_title,
        }, ensure_ascii=False))
        return 0

    target = next((c for c in state.get("cantieri", []) if c["slug"] == args.workstream), None)
    if target is None:
        raise ValueError(f"Workstream '{args.workstream}' not found in GOD_MODE_STATE.json")
    handover_path = os.path.join(state["state_dir"], f"HANDOVER_{target['index']}_{target['slug']}.md")
    verify_handover_non_empty(handover_path)

    git_snap = ""
    if target.get("domain") in reg_lib.HEAVY_CODING_DOMAINS:
        git_snap = collect_git_owned_snapshot(
            target.get("target_workspace") or state.get("workspace_path"),
            target.get("owned_paths") or [],
        )

    old_id = target.get("chat_id")
    target["model"] = reg_lib.resolve_rollover_model(old_id, target.get("model"))
    target["generation"] = int(target.get("generation") or 1) + 1
    if old_id:
        target.setdefault("previous_chat_ids", []).append(old_id)
    _spawn_one_cantiere(state, target, git_snapshot=git_snap)
    if old_id:
        call_conversation_service("UpdateConversation", {
            "conversationId": old_id,
            "annotations": {"archived": True, "pinned": False},
        })
    state["updated_at"] = reg_lib.now_iso()
    save_json_atomic(state_path, state)
    write_master_map(state)
    _sync_tree_into_global_registry(state)
    reg_lib.send_notification(
        reg_lib.BRAND_TITLE,
        f"Rollover {target['slug']} R{target['generation']}",
        f"Opened replacement window ({reg_lib.human_model_label(target['model'])}).",
        priority="normal",
    )
    print(json.dumps({
        "new_chat_id": target["chat_id"],
        "archived_chat_id": old_id,
        "orchestrator_id": state["orchestrator_id"],
        "generation": target["generation"],
        "model": target["model"],
        "title": target.get("formatted_title"),
        "git_snapshot_included": bool(git_snap),
        "reason": reason,
    }, ensure_ascii=False))
    return 0


def cmd_route(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    pid = (args.project_id or os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip()
    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    decision = reg_lib.route_topic(reg, cid or None, pid or None, args.topic, hop_count=args.hop_count)
    if args.send_bridge and decision.get("decision") == "FORWARD_CROSS_PROJECT":
        msg = reg_lib.write_bridge_message(
            from_chat_id=cid or "orchestrator",
            from_project_id=pid,
            to_chat_id=decision["target_chat_id"],
            to_project_id=decision.get("target_project_id") or "",
            kind="DISPATCH",
            summary=args.topic,
            hop_count=decision.get("hop_count", args.hop_count + 1),
        )
        decision["bridge_message_id"] = msg.get("id")
    print(json.dumps(decision, ensure_ascii=False))
    return 0


def cmd_done(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not cid:
        raise ValueError("Pass --chat-id or set ANTIGRAVITY_CONVERSATION_ID.")

    summary = (args.summary or "Workstream completed.").strip()
    info = {"chat_id": cid, "archived": False, "cross_project": False, "tree_closed": False}

    reg_pre = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    node_pre = (reg_pre.get("nodes") or {}).get(cid) or {}
    git_snap = ""
    if node_pre.get("domain") in reg_lib.HEAVY_CODING_DOMAINS:
        git_snap = collect_git_owned_snapshot(node_pre.get("workspace_path"), node_pre.get("owned_paths") or [])
    full_summary = f"{summary}\n{git_snap}" if git_snap else summary

    def _mutate(reg: dict) -> dict:
        nodes = reg.setdefault("nodes", {})
        node = nodes.get(cid)
        if not node:
            return reg
        node["status"] = "ARCHIVED" if (args.archive and node.get("role") not in ("regia", "orchestrator")) else "DONE"
        if node.get("needs_human"):
            node["needs_human"]["ack"] = True
        node["done_summary"] = full_summary
        node["updated_at"] = reg_lib.now_iso()
        root_id = node.get("root_chat_id") or cid
        info["root_chat_id"] = root_id
        tree = (reg.get("trees") or {}).get(root_id)
        if tree:
            locks = tree.setdefault("locks", {})
            for k in [lk for lk, lv in locks.items() if lv.get("holder_chat_id") == cid]:
                locks.pop(k, None)
            if node.get("domain") in reg_lib.HEAVY_CODING_DOMAINS:
                tree["integration_verified_at"] = None
            regia_id = tree.get("active_regia_id") or root_id
            regia_node = nodes.get(regia_id) or {}
            info["regia_id"] = regia_id
            info["regia_project_id"] = regia_node.get("project_id") or ""
            info["group_id"] = tree.get("group_id") or ""
            info["cross_project"] = bool(
                node.get("project_id") and regia_node.get("project_id") and node["project_id"] != regia_node["project_id"]
            )
        info["title"] = node.get("title") or cid[:8]
        info["role"] = node.get("role")
        info["project_id"] = node.get("project_id") or ""
        return reg

    reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _mutate)

    if info.get("role") in ("regia", "orchestrator") and info.get("root_chat_id"):
        close_res = reg_lib.close_tree_in_registry(info["root_chat_id"], archive_now=False)
        info["tree_closed"] = close_res.get("closed", False)

    if args.archive and info.get("role") not in ("regia", "orchestrator"):
        try:
            call_conversation_service("UpdateConversation", {
                "conversationId": cid,
                "annotations": {"archived": True, "pinned": False},
            })
            info["archived"] = True
        except Exception as exc:
            info["archive_warning"] = str(exc)

    if info.get("cross_project") and info.get("regia_id"):
        reg_lib.write_bridge_message(
            from_chat_id=cid,
            from_project_id=info.get("project_id") or "",
            to_chat_id=info["regia_id"],
            to_project_id=info.get("regia_project_id") or "",
            kind="REPORT",
            summary=f"Completed: {summary} (conversation://{cid})",
            group_id=info.get("group_id"),
            hop_count=0,
        )
        reg_lib.send_notification(
            reg_lib.BRAND_TITLE,
            f"Completed: {info.get('title', cid[:8])}",
            summary,
            priority="normal",
        )

    print(json.dumps(info, ensure_ascii=False))
    return 0


def cmd_close_tree(args: argparse.Namespace) -> int:
    res = reg_lib.close_tree_in_registry(args.root_id.strip(), archive_now=args.archive_now)
    print(json.dumps(res, ensure_ascii=False))
    return 0


def cmd_gc(args: argparse.Namespace) -> int:
    archived = reg_lib.gc_closed_trees(max_age_seconds=int(args.max_age_hours * 3600))
    print(json.dumps({"archived_count": len(archived), "archived_paths": archived}, ensure_ascii=False))
    return 0


def cmd_verify_integration(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    root_id = args.root_id or ((reg.get("nodes") or {}).get(cid) or {}).get("root_chat_id")
    if not root_id:
        raise ValueError("Pass --root-id or run inside a registered Matrioska chat.")

    pending_coding = []
    for n in (reg.get("nodes") or {}).values():
        if n.get("root_chat_id") != root_id or n.get("role") in ("regia", "orchestrator"):
            continue
        if n.get("domain") in reg_lib.HEAVY_CODING_DOMAINS and n.get("status") not in ("DONE", "ARCHIVED"):
            pending_coding.append({"chat_id": n["chat_id"], "title": n.get("title"), "status": n.get("status")})
    if pending_coding and not args.allow_pending:
        raise RuntimeError(f"Cannot verify integration: coding child chats still open: {pending_coding}")

    cmd_result = None
    if args.command:
        ws = ((reg.get("trees") or {}).get(root_id) or {}).get("workspace_path") or os.getcwd()
        res = subprocess.run(args.command, shell=True, cwd=ws, capture_output=True, text=True, timeout=300)
        cmd_result = {"returncode": res.returncode, "stdout_tail": res.stdout[-400:], "stderr_tail": res.stderr[-400:]}
        if res.returncode != 0:
            raise RuntimeError(f"Integration command failed (exit {res.returncode}): {res.stderr[-300:] or res.stdout[-300:]}")

    ts = reg_lib.now_iso()

    def _mutate(cur: dict) -> dict:
        t = (cur.get("trees") or {}).get(root_id)
        if t:
            t["integration_verified_at"] = ts
            t["integration_note"] = args.note or args.command or "manual_verified"
        return cur

    reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _mutate)
    print(json.dumps({
        "status": "INTEGRATION_VERIFIED",
        "root_chat_id": root_id,
        "integration_verified_at": ts,
        "command_result": cmd_result,
    }, ensure_ascii=False))
    return 0


def cmd_alert(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not cid:
        raise ValueError("Pass --chat-id or set ANTIGRAVITY_CONVERSATION_ID.")
    res = reg_lib.record_alert_in_registry(
        cid,
        args.code.strip() or "ACTION_REQUIRED",
        args.reason.strip(),
        notify_mac=not args.no_notify,
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0


def cmd_ack(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not cid:
        raise ValueError("Pass --chat-id or set ANTIGRAVITY_CONVERSATION_ID.")

    def _mutate(reg: dict) -> dict:
        node = (reg.get("nodes") or {}).get(cid)
        if node:
            if node.get("needs_human"):
                node["needs_human"]["ack"] = True
                node["needs_human"]["acked_at"] = reg_lib.now_iso()
            if node.get("status") == "WAITING_HUMAN":
                node["status"] = "ACTIVE"
            node["updated_at"] = reg_lib.now_iso()
        return reg

    reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _mutate)
    print(json.dumps({"status": "ACKED", "chat_id": cid}, ensure_ascii=False))
    return 0


def cmd_bridge_send(args: argparse.Namespace) -> int:
    from_id = (args.from_chat or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not from_id or not args.to_chat:
        raise ValueError("Both --from and --to are required.")
    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    from_node = (reg.get("nodes") or {}).get(from_id) or {}
    to_node = (reg.get("nodes") or {}).get(args.to_chat) or {}
    msg = reg_lib.write_bridge_message(
        from_chat_id=from_id,
        from_project_id=from_node.get("project_id") or os.environ.get("ANTIGRAVITY_PROJECT_ID") or "",
        to_chat_id=args.to_chat.strip(),
        to_project_id=to_node.get("project_id") or "",
        kind=args.kind,
        summary=args.summary,
        artifact_paths=args.artifacts,
        group_id=from_node.get("group_id") or to_node.get("group_id"),
        hop_count=args.hop_count,
    )
    print(json.dumps(msg, ensure_ascii=False))
    return 0


def cmd_bridge_read(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not cid:
        raise ValueError("Pass --chat-id or set ANTIGRAVITY_CONVERSATION_ID.")
    msgs = reg_lib.pop_unread_bridge_messages(cid)
    print(json.dumps({"chat_id": cid, "count": len(msgs), "messages": msgs}, ensure_ascii=False))
    return 0


def cmd_discover_projects(args: argparse.Namespace) -> int:
    resp = call_conversation_service("ListConversations", {"pageSize": 100, "includeArchived": True})
    convs = resp.get("conversations") or []
    projects: dict[str, dict] = {}
    for c in convs:
        meta = c.get("metadata") or {}
        pid = meta.get("projectId")
        if not pid:
            continue
        title = (c.get("annotations") or {}).get("title") or (c.get("state") or {}).get("summary") or ""
        entry = projects.setdefault(pid, {"project_id": pid, "sample_titles": [], "count": 0})
        entry["count"] += 1
        if title and len(entry["sample_titles"]) < 3:
            entry["sample_titles"].append(title)

    pmap = reg_lib.read_json_safe(reg_lib.PROJECTS_MAP_PATH, reg_lib.empty_projects_map())
    for pid, info in projects.items():
        known_ws = ((pmap.get("projects") or {}).get(pid) or {}).get("workspaces") or []
        info["workspaces"] = known_ws
    print(json.dumps({"projects": list(projects.values()), "mapped_workspaces": pmap.get("workspaces") or {}}, ensure_ascii=False, indent=2))
    return 0


def cmd_lock(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    node = (reg.get("nodes") or {}).get(cid) or {}
    root_id = args.root_id or node.get("root_chat_id")
    if not root_id:
        raise ValueError("Pass --root-id or run inside a registered Matrioska chat.")
    if args.action == "status":
        locks = ((reg.get("trees") or {}).get(root_id) or {}).get("locks") or {}
        print(json.dumps({"root_chat_id": root_id, "locks": locks}, ensure_ascii=False))
        return 0
    locks = reg_lib.manage_resource_lock(
        root_id, args.resource, args.action, cid or "manual",
        title=node.get("title") or "", ttl_seconds=args.ttl,
    )
    print(json.dumps({"root_chat_id": root_id, "locks": locks}, ensure_ascii=False))
    return 0


def cmd_force_unlock(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "manual").strip()
    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    root_id = args.root_id or ((reg.get("nodes") or {}).get(cid) or {}).get("root_chat_id")
    if not root_id:
        raise ValueError("Pass --root-id for force-unlock.")
    locks = reg_lib.manage_resource_lock(root_id, args.resource, "force_unlock", cid)
    print(json.dumps({"status": "UNLOCKED", "root_chat_id": root_id, "resource": args.resource, "locks": locks}, ensure_ascii=False))
    return 0


def _resolve_live_conversation_info(chat_id: str) -> dict | None:
    """Queries GetConversation for the real live title and archived flag."""
    if not chat_id:
        return None
    try:
        resp = call_conversation_service("GetConversation", {"conversationId": chat_id})
    except Exception:
        return None
    conv = resp.get("conversation") or resp
    if not isinstance(conv, dict):
        return None
    ann = conv.get("annotations") or {}
    st = conv.get("state") or {}
    title = str(ann.get("title") or st.get("summary") or "").strip()
    return {
        "title": title,
        "archived": bool(ann.get("archived")),
        "run_state": st.get("runState"),
    }


def _safe_md_link_label(label: str) -> str:
    """Preserves balanced brackets (e.g., [GM | ...]) and neutralizes unbalanced ones."""
    clean = " ".join(str(label or "").split()).strip()
    if not clean:
        return "Chat"
    depth = 0
    balanced = True
    for ch in clean:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth < 0:
                balanced = False
                break
    if not balanced or depth != 0:
        clean = clean.replace("[", "(").replace("]", ")")
    return clean


def cmd_active_links(args: argparse.Namespace) -> int:
    """Returns ONLY active chats formatted as native Markdown links [Title](conversation://<id>)."""
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not cid:
        raise ValueError("Pass --chat-id or set ANTIGRAVITY_CONVERSATION_ID.")

    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    tree, active_nodes = reg_lib.get_active_nodes_for_chat(reg, cid, exclude_self=not args.include_self)
    max_c = int((tree or {}).get("max_compacts") or 3)
    if reg_lib.DEFAULT_LANGUAGE == "it":
        status_map = {"ACTIVE": "attiva", "WAITING_HUMAN": "in attesa di conferma", "BLOCKED": "bloccata"}
        empty_msg = "Nessuna altra chat attiva in questo momento."
    else:
        status_map = {"ACTIVE": "active", "WAITING_HUMAN": "waiting for human", "BLOCKED": "blocked"}
        empty_msg = "No other active chats right now."

    title_updates: dict[str, str] = {}
    archived_in_ide: set[str] = set()
    items: list[dict] = []
    md_lines: list[str] = []

    for n in active_nodes:
        nid = str(n.get("chat_id") or "")
        if not nid:
            continue
        title = str(n.get("title") or nid[:8]).strip()
        title_source = str(n.get("title_source") or "registry")

        if args.live_titles:
            live_info = _resolve_live_conversation_info(nid)
            if live_info:
                if live_info.get("archived"):
                    archived_in_ide.add(nid)
                    continue
                if live_info.get("title"):
                    title = live_info["title"]
                    title_source = "antigravity_live"
                    if title != n.get("title"):
                        title_updates[nid] = title

        transcript = reg_lib.get_transcript_path(nid)
        comp = int(n.get("compactions") or 0)
        pct = n.get("memory_pct")
        if os.path.exists(transcript):
            try:
                m = compute_memory_metrics(
                    transcript,
                    reg_lib.COMPACTION_THRESHOLD,
                    system_estimate=reg_lib.SYSTEM_PROMPT_ESTIMATE,
                )
                comp = int(m.get("compactions") or 0)
                pct = m.get("pct")
            except Exception:
                pass

        status_raw = str(n.get("status") or "ACTIVE")
        status_lbl = status_map.get(status_raw, status_map["ACTIVE"])
        label = _safe_md_link_label(title)
        md_link = f"[{label}](conversation://{nid})"
        line = f"- {md_link} (Compact {comp}/{max_c}, {status_lbl})"
        md_lines.append(line)
        items.append({
            "chat_id": nid,
            "title": title,
            "title_source": title_source,
            "role": n.get("role"),
            "domain": n.get("domain"),
            "status": status_raw,
            "status_label": status_lbl,
            "compactions": comp,
            "max_compacts": max_c,
            "memory_pct": pct,
            "markdown_link": md_link,
            "markdown_line": line,
        })

    if title_updates or archived_in_ide:
        try:
            def _sync_live(cur: dict) -> dict:
                nodes = cur.get("nodes") or {}
                for nid, real_t in title_updates.items():
                    if nid in nodes:
                        nodes[nid]["title"] = real_t
                        nodes[nid]["title_source"] = "antigravity_live"
                        nodes[nid]["updated_at"] = reg_lib.now_iso()
                for nid in archived_in_ide:
                    if nid in nodes:
                        nodes[nid]["status"] = "ARCHIVED"
                        nodes[nid]["updated_at"] = reg_lib.now_iso()
                return cur
            reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _sync_live)
        except Exception:
            pass

    if args.json:
        print(json.dumps({
            "chat_id": cid,
            "root_chat_id": (tree or {}).get("root_chat_id"),
            "count": len(items),
            "synced_live_titles": len(title_updates),
            "auto_archived": sorted(archived_in_ide),
            "items": items,
            "markdown": "\n".join(md_lines),
        }, ensure_ascii=False, indent=2))
    else:
        print("\n".join(md_lines) if md_lines else empty_msg)
    return 0


def cmd_config_info(args: argparse.Namespace) -> int:
    print(json.dumps({
        "brand_title": reg_lib.BRAND_TITLE,
        "language": reg_lib.DEFAULT_LANGUAGE,
        "status_bar_lang": reg_lib.STATUS_BAR_LANG,
        "runtime_dir": reg_lib.RUNTIME_DIR,
        "brain_dir": reg_lib.BRAIN_DIR,
        "local_config_path": reg_lib.LOCAL_CONFIG_PATH,
        "local_config_loaded": bool(reg_lib.LOCAL_CONFIG),
        "valid_domains": sorted(reg_lib.VALID_DOMAINS),
        "heavy_coding_domains": sorted(reg_lib.HEAVY_CODING_DOMAINS),
        "flash_default_domains": sorted(reg_lib.FLASH_DEFAULT_DOMAINS),
        "kill_switch_active": reg_lib.is_kill_switch_active(),
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_disable(args: argparse.Namespace) -> int:
    os.makedirs(os.path.dirname(reg_lib.DISABLED_SENTINEL_PATH), exist_ok=True)
    with open(reg_lib.DISABLED_SENTINEL_PATH, "w", encoding="utf-8") as fp:
        fp.write(f"Disabled at {reg_lib.now_iso()}: {args.reason or 'manual kill switch'}\n")
    print(json.dumps({"status": "DISABLED", "sentinel": reg_lib.DISABLED_SENTINEL_PATH}, ensure_ascii=False))
    return 0


def cmd_enable(args: argparse.Namespace) -> int:
    if os.path.exists(reg_lib.DISABLED_SENTINEL_PATH):
        os.remove(reg_lib.DISABLED_SENTINEL_PATH)
    print(json.dumps({"status": "ENABLED"}, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Antigravity God Mode PM Orchestrator CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize primary Orchestrator and Matrioska registry")
    p_init.add_argument("--state-dir", required=True)
    p_init.add_argument("--project-title", required=True)
    p_init.add_argument("--orchestrator-id", default=None)
    p_init.add_argument("--project-id", default=None)
    p_init.add_argument("--workspace", default=None)
    p_init.add_argument("--soft-compacts", type=int, default=2)
    p_init.add_argument("--max-compacts", type=int, default=3)

    p_plan = sub.add_parser("plan", help="Validate spec, generate shared API contract and handovers")
    p_plan.add_argument("--state-dir", required=True)
    p_plan.add_argument("--spec", required=True)

    p_spawn = sub.add_parser("spawn", help="Create and link child Antigravity chats for planned workstreams")
    p_spawn.add_argument("--state-dir", required=True)
    p_spawn.add_argument("--workstream", "--cantiere", dest="workstream", default=None, help="Target workstream slug to spawn (legacy alias: --cantiere)")

    p_child = sub.add_parser("spawn-child", help="Spawn a child or grandchild chat inside an existing Matrioska tree")
    p_child.add_argument("--parent", default=None)
    p_child.add_argument("--title", required=True)
    p_child.add_argument("--domain", default="custom")
    p_child.add_argument("--slug", default=None)
    p_child.add_argument("--model", default="auto")
    p_child.add_argument("--owned-paths", nargs="*", default=[])
    p_child.add_argument("--read-paths", nargs="*", default=[])
    p_child.add_argument("--skills", nargs="*", default=[])
    p_child.add_argument("--first-step", default="")
    p_child.add_argument("--notes", default="")
    p_child.add_argument("--target-project-id", default=None)
    p_child.add_argument("--target-workspace", default=None)
    p_child.add_argument("--force", action="store_true")

    p_check = sub.add_parser("check", help="Check context memory and compaction counts across trees")
    p_check.add_argument("--state-dir", default=None)
    p_check.add_argument("--all", action="store_true")
    p_check.add_argument("--include-closed", action="store_true")
    p_check.add_argument("--json", action="store_true")
    p_check.add_argument("--live-api", action="store_true")

    p_links = sub.add_parser("active-links", help="List ONLY active chats as native [Title](conversation://<id>) links")
    p_links.add_argument("--chat-id", default=None)
    p_links.add_argument("--include-self", action="store_true")
    p_links.add_argument("--live-titles", action="store_true")
    p_links.add_argument("--json", action="store_true")

    p_roll = sub.add_parser("rollover", help="Automated chat rollover with handover verification and Git snapshot")
    p_roll.add_argument("--state-dir", required=True)
    p_roll.add_argument("--workstream", "--cantiere", dest="workstream", default=None, help="Target workstream slug to roll over (legacy alias: --cantiere)")
    p_roll.add_argument("--self", dest="use_self", action="store_true")
    p_roll.add_argument("--reason", default="")

    p_route = sub.add_parser("route", help="Route an off-topic request with circuit breaker hop_count")
    p_route.add_argument("--chat-id", default=None)
    p_route.add_argument("--project-id", default=None)
    p_route.add_argument("--topic", required=True)
    p_route.add_argument("--hop-count", type=int, default=0)
    p_route.add_argument("--send-bridge", action="store_true")

    p_done = sub.add_parser("done", help="Mark a chat done (closes tree if Orchestrator, archives if child)")
    p_done.add_argument("--chat-id", default=None)
    p_done.add_argument("--summary", default="Completed")
    p_done.add_argument("--no-archive", dest="archive", action="store_false")

    p_close = sub.add_parser("close-tree", help="Close a Matrioska tree and optionally archive immediately")
    p_close.add_argument("--root-id", required=True)
    p_close.add_argument("--archive-now", action="store_true")

    p_gc = sub.add_parser("gc", help="Archive CLOSED trees older than threshold")
    p_gc.add_argument("--max-age-hours", type=float, default=24.0)

    p_vi = sub.add_parser("verify-integration", help="Record unified build/test pass on Orchestrator before commit/deploy")
    p_vi.add_argument("--root-id", default=None)
    p_vi.add_argument("--chat-id", default=None)
    p_vi.add_argument("--command", default=None)
    p_vi.add_argument("--note", default="")
    p_vi.add_argument("--allow-pending", action="store_true")

    p_alert = sub.add_parser("alert", help="Flag human intervention needed and send native notification")
    p_alert.add_argument("--chat-id", default=None)
    p_alert.add_argument("--code", default="ACTION_REQUIRED")
    p_alert.add_argument("--reason", required=True)
    p_alert.add_argument("--no-notify", action="store_true")

    p_ack = sub.add_parser("ack", help="Acknowledge and clear a WAITING_HUMAN alert")
    p_ack.add_argument("--chat-id", default=None)

    p_bsend = sub.add_parser("bridge-send", help="Send a cross-project disk bridge message with hop_count")
    p_bsend.add_argument("--from", dest="from_chat", default=None)
    p_bsend.add_argument("--to", dest="to_chat", required=True)
    p_bsend.add_argument("--kind", default="REPORT")
    p_bsend.add_argument("--summary", required=True)
    p_bsend.add_argument("--hop-count", type=int, default=0)
    p_bsend.add_argument("--artifact", dest="artifacts", action="append", default=[])

    p_bread = sub.add_parser("bridge-read", help="Read and consume pending cross-project bridge messages")
    p_bread.add_argument("--chat-id", default=None)

    sub.add_parser("discover-projects", help="Discover active projectId mappings via ListConversations")

    p_lock = sub.add_parser("lock", help="Manage exclusive resource lease locks with TTL")
    p_lock.add_argument("--action", choices=["acquire", "release", "status"], required=True)
    p_lock.add_argument("--resource", default="browser")
    p_lock.add_argument("--root-id", default=None)
    p_lock.add_argument("--chat-id", default=None)
    p_lock.add_argument("--ttl", type=int, default=reg_lib.DEFAULT_LOCK_TTL_SECONDS)

    p_funlock = sub.add_parser("force-unlock", help="Force-release a stuck or orphaned resource lock")
    p_funlock.add_argument("--resource", required=True)
    p_funlock.add_argument("--root-id", default=None)
    p_funlock.add_argument("--chat-id", default=None)

    sub.add_parser("config-info", help="Print resolved runtime paths, local overrides, and valid domains")

    p_dis = sub.add_parser("disable", help="Activate immediate global hook kill switch")
    p_dis.add_argument("--reason", default="")
    sub.add_parser("enable", help="Deactivate global hook kill switch")

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    dispatch = {
        "init": cmd_init,
        "plan": cmd_plan,
        "spawn": cmd_spawn,
        "spawn-child": cmd_spawn_child,
        "check": cmd_check,
        "active-links": cmd_active_links,
        "rollover": cmd_rollover,
        "route": cmd_route,
        "done": cmd_done,
        "close-tree": cmd_close_tree,
        "gc": cmd_gc,
        "verify-integration": cmd_verify_integration,
        "alert": cmd_alert,
        "ack": cmd_ack,
        "bridge-send": cmd_bridge_send,
        "bridge-read": cmd_bridge_read,
        "discover-projects": cmd_discover_projects,
        "lock": cmd_lock,
        "force-unlock": cmd_force_unlock,
        "config-info": cmd_config_info,
        "disable": cmd_disable,
        "enable": cmd_enable,
    }
    handler = dispatch.get(args.cmd)
    if handler is None:
        raise ValueError(f"Unknown command: {args.cmd}")
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
