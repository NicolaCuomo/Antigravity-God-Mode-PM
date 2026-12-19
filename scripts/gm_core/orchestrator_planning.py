#!/usr/bin/env python3
"""Global registry synchronization and init/plan orchestration (spawning lives in gm_core.orchestrator_spawn)."""

import argparse
import importlib.util
import json
import os
import uuid

from gm_core import adapters
from gm_core import alerts_spool
from gm_core import config as cfg
from gm_core import handover_docs as hdoc
from gm_core import naming
from gm_core import storage
from gm_core import tree_registry
from gm_core.doctor import get_validated_access_summary


def _load_status_bar_module():
    sb_path = str(cfg.SCRIPT_DIR / "update_status_bar.py")
    spec = importlib.util.spec_from_file_location("vibe_status_bar", sb_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load status bar script: {sb_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_STATUS_BAR_MOD = _load_status_bar_module()
compute_memory_metrics = _STATUS_BAR_MOD.compute_memory_metrics


def _sync_tree_into_global_registry(state: dict, *, notify_sisters: bool = True) -> None:
    """Syncs local GOD_MODE_STATE.json into the global Matrioska registry."""
    root_id = state.get("root_orchestrator_id") or state["orchestrator_id"]
    active_regia_id = state["orchestrator_id"]
    proj_id = state.get("project_id") or ""
    proj_name = state.get("project_title") or "Project"
    proj_tag = state.get("project_tag") or naming.make_project_tag(proj_name)
    ws_path = state.get("workspace_path") or ""
    regia_changes: list[tuple[str, str, str]] = []

    def _mutate(reg: dict) -> dict:
        trees = reg.setdefault("trees", {})
        nodes = reg.setdefault("nodes", {})
        is_new_tree = root_id not in trees
        tree = trees.setdefault(root_id, {
            "root_chat_id": root_id,
            "active_regia_id": active_regia_id,
            "matrioska_id": state.get("group_id") or root_id[:8],
            "group_id": state.get("group_id") or "",
            "project_title": proj_name,
            "project_tag": proj_tag,
            "project_type": state.get("project_type") or "auto",
            "next_seq": int(state.get("next_seq") or 1),
            "project_id": proj_id,
            "workspace_path": ws_path,
            "state_dir": state.get("state_dir") or "",
            "contract_path": state.get("contract_path") or "",
            "status": "ACTIVE",
            "soft_compacts": int(state.get("soft_compacts") or 2),
            "max_compacts": int(state.get("max_compacts") or 3),
            "integration_verified_at": None,
            "entity_id": state.get("entity_id") or None,
            "locks": {},
            "created_at": state.get("created_at") or storage.now_iso(),
        })
        if state.get("entity_id"):
            tree["entity_id"] = state["entity_id"]
        else:
            tree.setdefault("entity_id", None)
        if state.get("schema_version"):
            tree["schema_version"] = state["schema_version"]
        elif is_new_tree and "schema_version" not in tree:
            tree["schema_version"] = cfg.LEGACY_SCHEMA_VERSION
        if isinstance(state.get("environments"), dict):
            tree["environments"] = state["environments"]
            tree["prod_paths"] = list(state.get("prod_paths") or state["environments"].get("prod_paths") or [])
        elif state.get("prod_paths"):
            tree["prod_paths"] = list(state["prod_paths"])

        tree["active_regia_id"] = active_regia_id
        tree["project_title"] = proj_name
        tree["project_tag"] = proj_tag
        if state.get("project_type"):
            tree["project_type"] = state["project_type"]
        tree["next_seq"] = max(int(tree.get("next_seq") or 1), int(state.get("next_seq") or 1))
        tree["workspace_path"] = ws_path or tree.get("workspace_path") or ""
        tree["state_dir"] = state.get("state_dir") or tree.get("state_dir") or ""
        if state.get("contract_path"):
            tree["contract_path"] = state["contract_path"]

        regia_prev = list(state.get("previous_orchestrator_ids") or [])
        regia_gen = len(regia_prev) + 1
        regia_existing = nodes.get(active_regia_id) or {}
        regia_created = regia_existing.get("created_at") or state.get("created_at") or storage.now_iso()
        regia_dcode = regia_existing.get("date_code") or naming.compact_date_code(regia_created)
        from gm_core import entity_director as _ed_mod
        is_rel_regia = _ed_mod.is_root_active_release_regia(reg, root_id)
        orch_role = "release_regia" if is_rel_regia else "regia"
        regia_topic = state.get("regia_topic") or proj_name
        stored_rtitle = state.get("regia_formatted_title")
        if is_rel_regia and stored_rtitle and naming.parse_chat_title(stored_rtitle).get("role") == "orchestrator":
            stored_rtitle = None
        regia_title = stored_rtitle or naming.format_chat_title(
            proj_name,
            orch_role,
            "custom",
            regia_topic,
            generation=regia_gen,
            project_tag=state.get("project_label") or proj_tag,
            seq_label="*0",
            date_code=regia_dcode,
        )
        child_ids = list(regia_existing.get("children_ids") or [])
        for old_regia in regia_prev:
            old_node = nodes.get(old_regia) or {}
            for old_child in old_node.get("children_ids") or []:
                old_child_node = nodes.get(old_child) or {}
                if old_child_node.get("superseded_by") or old_child_node.get("status") in ("ARCHIVED", "DONE"):
                    continue
                if old_child not in child_ids:
                    child_ids.append(old_child)
                if old_child in nodes and nodes[old_child].get("parent_chat_id") == old_regia:
                    nodes[old_child]["parent_chat_id"] = active_regia_id
        for c in state.get("cantieri", []):
            cid = c.get("chat_id")
            if not cid or cid in child_ids:
                continue
            ex_cn = nodes.get(cid) or {}
            if ex_cn.get("superseded_by") or ex_cn.get("status") in ("ARCHIVED", "DONE"):
                continue
            child_ids.append(cid)
        child_ids = [
            x for x in child_ids
            if not (nodes.get(x) or {}).get("superseded_by")
            and (nodes.get(x) or {}).get("status") not in ("ARCHIVED", "DONE")
        ]

        regia_owned = hdoc._merge_owned_paths(
            state.get("regia_owned_paths"),
            regia_existing.get("owned_paths"),
            *[nodes.get(old_r, {}).get("owned_paths") for old_r in regia_prev],
        )
        if regia_owned:
            state["regia_owned_paths"] = regia_owned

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
            "project_tag": proj_tag,
            "seq_num": 0,
            "seq_label": "*0",
            "created_at": regia_created,
            "date_code": regia_dcode,
            "title": regia_title,
            "model": state.get("regia_model") or regia_existing.get("model") or "pro",
            "project_id": proj_id,
            "project_name": proj_name,
            "workspace_path": ws_path,
            "group_id": state.get("group_id") or "",
            "owned_paths": regia_owned,
            "generation": regia_gen,
            "previous_chat_ids": regia_prev,
            "status": regia_existing.get("status") if regia_existing.get("status") in ("WAITING_HUMAN", "DONE") else "ACTIVE",
            "state_dir": state.get("state_dir") or "",
            "updated_at": storage.now_iso(),
        }

        for old_regia in regia_prev:
            if old_regia in nodes:
                nodes[old_regia].setdefault("original_title", nodes[old_regia].get("title") or "")
                nodes[old_regia]["status"] = "ARCHIVED"
                nodes[old_regia]["superseded_by"] = active_regia_id
                nodes[old_regia]["group_id"] = ""
                nodes[old_regia]["title"] = naming.format_archived_node_title(
                    nodes[old_regia], tree, is_release_regia=is_rel_regia
                )
        for n_item in nodes.values():
            if n_item.get("root_chat_id") == root_id and n_item.get("parent_chat_id") in regia_prev:
                if n_item.get("superseded_by") or n_item.get("status") in ("ARCHIVED", "DONE"):
                    continue
                n_item["parent_chat_id"] = active_regia_id
                nid_c = n_item.get("chat_id")
                if nid_c and not n_item.get("superseded_by") and nid_c not in child_ids:
                    child_ids.append(nid_c)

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
            c_seq_num = int(c.get("seq_num") or c_prev.get("seq_num") or c.get("index") or 1)
            c_seq_label = c.get("seq_label") or c_prev.get("seq_label") or f"*{c_seq_num}"
            c_created = c_prev.get("created_at") or c.get("spawned_at") or storage.now_iso()
            c_dcode = c.get("date_code") or c_prev.get("date_code") or naming.compact_date_code(c_created)
            c_owned = hdoc._merge_owned_paths(
                c.get("owned_paths"),
                c_prev.get("owned_paths"),
                *[nodes.get(old_c, {}).get("owned_paths") for old_c in (c.get("previous_chat_ids") or [])],
            )
            c["owned_paths"] = c_owned
            tree["next_seq"] = max(int(tree.get("next_seq") or 1), c_seq_num + 1)
            c_title = c.get("formatted_title") or naming.format_chat_title(
                proj_name,
                "figlio",
                c["domain"],
                c["title"],
                generation=int(c.get("generation") or 1),
                cross_project_name=c_pname if (c_pid and proj_id and c_pid != proj_id) else None,
                project_tag=state.get("project_label") or proj_tag,
                seq_label=c_seq_label,
                date_code=c_dcode,
            )
            c_is_archived = c_prev.get("status") == "ARCHIVED"
            eff_c_title = (
                naming.format_archived_node_title(c_prev, tree)
                if c_is_archived
                else c_title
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
                "project_tag": proj_tag,
                "seq_num": c_seq_num,
                "seq_label": c_seq_label,
                "created_at": c_created,
                "date_code": c_dcode,
                "title": eff_c_title,
                "model": c.get("model") or "pro",
                "project_id": c_pid,
                "project_name": c_pname,
                "workspace_path": c.get("target_workspace") or ws_path,
                "group_id": "" if c_is_archived else (state.get("group_id") or "" if (c_pid == proj_id) else ""),
                "owned_paths": c_owned,
                "handover_path": c.get("handover_path") or "",
                "state_dir": state.get("state_dir") or "",
                "generation": int(c.get("generation") or 1),
                "previous_chat_ids": list(c.get("previous_chat_ids") or []),
                "status": c_prev.get("status") if c_prev.get("status") in ("WAITING_HUMAN", "DONE", "ARCHIVED") else "ACTIVE",
                "updated_at": storage.now_iso(),
            }
            for old_c in c.get("previous_chat_ids") or []:
                if old_c in nodes:
                    nodes[old_c].setdefault("original_title", nodes[old_c].get("title") or "")
                    nodes[old_c]["status"] = "ARCHIVED"
                    nodes[old_c]["superseded_by"] = cid
                    nodes[old_c]["group_id"] = ""
                    nodes[old_c]["title"] = naming.format_archived_node_title(nodes[old_c], tree)
        from gm_core import entity_director
        entity_director.rebuild_protected_repos(reg, changes_out=regia_changes)
        return reg

    updated_reg = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    from gm_core import entity_director
    entity_director.write_protected_repos_snapshot(updated_reg)
    if notify_sisters and regia_changes:
        for ch_root, ch_old, ch_new in regia_changes:
            entity_director.notify_sister_regie_of_regia_change(
                updated_reg,
                root_id=ch_root,
                old_regia_id=ch_old,
                new_regia_id=ch_new,
                reason="RELEASE_REGIA_SYNC",
            )



def inspect_chat_health(
    chat_id: str,
    soft_compacts: int,
    max_compacts: int,
    domain: str = "custom",
    live_api: bool = False,
) -> dict:
    transcript = adapters.get_transcript_path(chat_id)
    metrics = compute_memory_metrics(
        transcript,
        cfg.COMPACTION_THRESHOLD,
        system_estimate=cfg.SYSTEM_PROMPT_ESTIMATE,
    )
    compactions = int(metrics.get("compactions") or 0)
    pct = metrics.get("pct")
    action = naming.evaluate_chat_health(compactions, pct, soft_compacts, max_compacts, domain=domain)
    model_used = adapters.detect_chat_model_from_transcript(chat_id)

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
            conv = adapters._conv_rpc("GetConversation", {"conversationId": chat_id})
            st = conv.get("state") or {}
            res["runState"] = st.get("runState")
            res["summary"] = st.get("summary")
        except Exception as exc:
            res["live_api_error"] = str(exc)
    return res



def _build_env_prompt(rec_mode: str, reasons: list[str]) -> str:
    reason_txt = ", ".join(reasons) if reasons else "code_project"
    if cfg.DEFAULT_LANGUAGE == "it":
        return (
            f"Rilevato progetto software/skill ({reason_txt}) senza ambienti separati. "
            f"Chiedi conferma prima di modificare file live e configura subito la modalità consigliata '{rec_mode}' "
            "con `god_mode.py env-init --state-dir <state_dir> --mode " + rec_mode + " --apply`."
        )
    return (
        f"Detected software/skill project ({reason_txt}) without isolated environments. "
        f"Ask confirmation before editing live files and run "
        f"`god_mode.py env-init --state-dir <state_dir> --mode {rec_mode} --apply`."
    )



def cmd_init(args: argparse.Namespace) -> int:
    state_dir = os.path.abspath(args.state_dir)
    env_cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    env_pid = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    orch_id = (args.orchestrator_id or env_cid or "").strip()
    if not orch_id:
        if cfg.DEFAULT_LANGUAGE == "it":
            raise ExternalTerminalError(
                "ID conversazione mancante (ANTIGRAVITY_CONVERSATION_ID assente da terminale esterno).\n"
                "Passa '--orchestrator-id <id>' oppure esegui 'init' da una chat Antigravity (vedi 'python3 scripts/god_mode.py doctor')."
            )
        raise ExternalTerminalError(
            "Conversation ID missing (ANTIGRAVITY_CONVERSATION_ID not set in this external terminal).\n"
            "Pass '--orchestrator-id <id>' or run 'init' inside an active Antigravity chat (see 'python3 scripts/god_mode.py doctor')."
        )
    arg_pid = (args.project_id or "").strip()
    project_id_warning = None
    if env_pid and (not args.orchestrator_id or orch_id == env_cid):
        proj_id = env_pid
        if arg_pid and arg_pid != env_pid:
            project_id_warning = (
                f"--project-id ({arg_pid}) differed from the Orchestrator's real projectId ({env_pid}); "
                "kept the Orchestrator's real projectId so native send_message works with child chats."
            )
    else:
        proj_id = arg_pid or env_pid
    ws_path = os.path.abspath(args.workspace or os.getcwd())
    regia_model = adapters.detect_chat_model_from_transcript(orch_id) or "pro"
    if proj_id:
        try:
            tree_registry.register_project_workspace([ws_path], proj_id, args.project_title.strip())
        except PermissionError:
            pass

    group_id = f"gm-{uuid.uuid4().hex[:8]}"
    proj_title = args.project_title.strip()
    raw_proj_tag = str(getattr(args, "project_tag", None) or "").strip()
    proj_tag = naming.make_project_tag(raw_proj_tag or proj_title, 16)
    regia_topic = (getattr(args, "topic", None) or proj_title).strip()
    created_at = storage.now_iso()
    date_code = naming.compact_date_code(created_at)
    regia_title = naming.format_chat_title(
        proj_title,
        "regia",
        "custom",
        regia_topic,
        generation=1,
        project_tag=raw_proj_tag or proj_tag,
        seq_label="*0",
        date_code=date_code,
    )
    state_path = os.path.join(state_dir, "GOD_MODE_STATE.json")
    state = {
        "version": "2.2",
        "schema_version": cfg.CURRENT_SCHEMA_VERSION,
        "project_title": proj_title,
        "project_tag": proj_tag,
        **({"project_label": raw_proj_tag} if raw_proj_tag else {}),
        "project_type": (getattr(args, "project_type", None) or "auto").strip(),
        "regia_topic": regia_topic,
        "next_seq": 1,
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
        "created_at": created_at,
        "date_code": date_code,
        "previous_orchestrator_ids": [],
        "excluded_domains": [],
        "cantieri": [],
    }
    storage.save_json_atomic(state_path, state)
    map_path = hdoc.write_master_map(state)
    reg_sync = "ok"
    try:
        _sync_tree_into_global_registry(state)
        tree_registry.gc_closed_trees()
    except PermissionError:
        reg_sync = "deferred_to_spawn"

    is_code, rec_mode, det_reasons = storage.is_code_project(
        project_type=state["project_type"],
        workspace_path=ws_path,
    )
    out = {
        "status": "INIT",
        "schema_version": state["schema_version"],
        "state_path": state_path,
        "map_path": map_path,
        "group_id": group_id,
        "project_id": proj_id,
        "project_tag": proj_tag,
        "project_type": state["project_type"],
        "regia_title": regia_title,
        "registry_sync": reg_sync,
        "environment_setup_required": bool(is_code and not state.get("environments")),
    }
    if out["environment_setup_required"]:
        out["recommended_mode"] = rec_mode
        out["detection_reasons"] = det_reasons
        out["prompt_for_user"] = _build_env_prompt(rec_mode, det_reasons)
    try:
        acc_sum = get_validated_access_summary(cfg)
        if acc_sum.get("services") or acc_sum.get("mcp_servers"):
            out["validated_access_summary"] = acc_sum["summary_line"]
    except Exception:
        pass
    if project_id_warning:
        out["project_id_warning"] = project_id_warning
    print(json.dumps(out, ensure_ascii=False))
    return 0



def cmd_plan(args: argparse.Namespace) -> int:
    state_path, state = storage.load_state(args.state_dir)
    with open(os.path.abspath(args.spec), "r", encoding="utf-8") as fp:
        spec = json.load(fp)

    regia_model = state.get("regia_model") or adapters.detect_chat_model_from_transcript(state["orchestrator_id"])
    existing_prod_paths = list(
        state.get("prod_paths")
        or ((state.get("environments") or {}).get("prod_paths") or [])
    )
    cantieri = hdoc.validate_spec(
        spec,
        regia_model=regia_model,
        workspace_path=state.get("workspace_path"),
        prod_paths=existing_prod_paths,
    )
    state["excluded_domains"] = [str(x) for x in (spec.get("excluded_domains") or [])]

    domains_present = {c["domain"] for c in cantieri}
    contract_path = None
    if "frontend" in domains_present and "backend" in domains_present:
        contract_path = hdoc.ensure_contract_file(state["state_dir"], state["project_title"], spec.get("contract_path"))
        state["contract_path"] = contract_path

    existing_by_slug = {c["slug"]: c for c in state.get("cantieri", [])}
    if spec.get("project_type"):
        state["project_type"] = str(spec["project_type"]).strip()
    if spec.get("project_tag"):
        state["project_label"] = str(spec["project_tag"]).strip()
        state["project_tag"] = naming.make_project_tag(state["project_label"], 16)
    proj_tag = state.get("project_tag") or naming.make_project_tag(state["project_title"], 16)
    state["project_tag"] = proj_tag
    next_seq = max(
        int(state.get("next_seq") or 1),
        max((int(c.get("seq_num") or 0) for c in state.get("cantieri", [])), default=0) + 1,
    )
    merged: list[dict] = []
    handovers: list[str] = []

    state_ws_norm = storage.normalize_path(state["workspace_path"]) if state.get("workspace_path") else ""
    for c in cantieri:
        prev = existing_by_slug.get(c["slug"], {})
        c_tws = c.get("target_workspace")
        c_tpid = c.get("target_project_id")
        same_ws_as_regia = bool(
            c_tws and state_ws_norm and storage.normalize_path(c_tws) == state_ws_norm
        )
        if same_ws_as_regia and not c_tpid:
            t_pid, t_ws, t_pname = state.get("project_id"), state_ws_norm, state["project_title"]
        else:
            t_pid, t_ws, t_pname = tree_registry.resolve_project_target(c_tws, c_tpid)
            if c_tws and not t_pid:
                raise ValueError(
                    f"Target workspace '{c_tws}' is not mapped in projects_map.json: "
                    "open a chat in that project or provide an explicit target_project_id."
                )
        is_cross = bool(t_pid and state.get("project_id") and t_pid != state["project_id"])
        read_paths = list(c.get("read_paths") or [])
        if contract_path and c["domain"] in ("frontend", "backend") and contract_path not in read_paths:
            read_paths.insert(0, contract_path)

        if prev.get("seq_num"):
            seq_num = int(prev["seq_num"])
        else:
            seq_num = next_seq
            next_seq += 1
        seq_label = prev.get("seq_label") or f"*{seq_num}"
        dcode = prev.get("date_code") or naming.compact_date_code(prev.get("spawned_at"))

        c_full = {
            **c,
            "owned_paths": hdoc._merge_owned_paths(c.get("owned_paths"), prev.get("owned_paths")),
            "constraints": c.get("constraints") or prev.get("constraints") or [],
            "read_paths": read_paths,
            "target_project_id": t_pid or state.get("project_id"),
            "target_workspace": t_ws or state.get("workspace_path"),
            "target_project_name": t_pname or state["project_title"],
            "explicit_cross_project": is_cross,
            "project_tag": proj_tag,
            "seq_num": seq_num,
            "seq_label": seq_label,
            "date_code": dcode,
            "generation": int(prev.get("generation") or 1),
            "chat_id": prev.get("chat_id"),
            "previous_chat_ids": list(prev.get("previous_chat_ids") or []),
            "spawned_at": prev.get("spawned_at"),
        }
        c_full["formatted_title"] = naming.format_chat_title(
            state["project_title"],
            "figlio",
            c_full["domain"],
            c_full["title"],
            generation=c_full["generation"],
            cross_project_name=c_full["target_project_name"] if is_cross else None,
            project_tag=state.get("project_label") or proj_tag,
            seq_label=seq_label,
            date_code=dcode,
        )
        hp = hdoc.write_handover_file(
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

    state["next_seq"] = next_seq
    state["cantieri"] = merged
    state["status"] = "PLANNED"
    state["updated_at"] = storage.now_iso()
    storage.save_json_atomic(state_path, state)
    map_path = hdoc.write_master_map(state)

    is_code, rec_mode, det_reasons = storage.is_code_project(
        project_type=state.get("project_type"),
        domains=domains_present,
        workspace_path=state.get("workspace_path"),
    )
    env_required = (
        not storage.is_legacy_schema(state)
        and is_code
        and not state.get("environments")
    )
    out = {
        "status": "PLANNED",
        "schema_version": storage.get_schema_version(state),
        "cantieri_count": len(merged),
        "contract_path": contract_path,
        "handovers": handovers,
        "map_path": map_path,
        "models": {c["slug"]: c["model"] for c in merged},
        "environment_setup_required": bool(env_required),
    }
    if env_required:
        out["recommended_mode"] = rec_mode
        out["detection_reasons"] = det_reasons
        out["prompt_for_user"] = _build_env_prompt(rec_mode, det_reasons)
    elif state.get("environments"):
        out["environments"] = state["environments"]
    print(json.dumps(out, ensure_ascii=False))
    return 0


from gm_core.orchestrator_spawn import (  # noqa: E402, F401
    _spawn_one_cantiere,
    _spawn_one_workstream,
    cmd_spawn,
    cmd_spawn_child,
)
