#!/usr/bin/env python3
"""Spawn orchestration for planned workstreams and dynamic child/grandchild chats."""

import argparse
import json
import os

from gm_core import adapters
from gm_core import alerts_spool
from gm_core import config as cfg
from gm_core import handover_docs as hdoc
from gm_core import naming
from gm_core import storage
from gm_core import tree_registry


def _spawn_one_cantiere(state: dict, c: dict, git_snapshot: str = "") -> dict:
    """Create one child conversation, apply compact title/tags, and write its handover."""
    t_pid = c.get("target_project_id") or state.get("project_id") or ""
    same_project = (not t_pid) or (not state.get("project_id")) or (t_pid == state.get("project_id"))
    is_cross = not same_project
    gen = int(c.get("generation") or 1)
    proj_tag = c.get("project_tag") or state.get("project_tag") or naming.make_project_tag(state["project_title"], 16)
    seq_num = int(c.get("seq_num") or c.get("index") or 1)
    seq_label = c.get("seq_label") or f"*{seq_num}"
    now_ts = storage.now_iso()
    dcode = naming.compact_date_code(now_ts)
    c["project_tag"] = proj_tag
    c["seq_num"] = seq_num
    c["seq_label"] = seq_label
    c["date_code"] = dcode
    title = naming.format_chat_title(
        state["project_title"],
        "figlio",
        c["domain"],
        c["title"],
        generation=gen,
        cross_project_name=c.get("target_project_name") if is_cross else None,
        project_tag=state.get("project_label") or proj_tag,
        seq_label=seq_label,
        date_code=dcode,
    )
    c["formatted_title"] = title
    handover_path = hdoc.write_handover_file(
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
    tags = naming.format_chat_tags(
        state["group_id"],
        state["project_title"],
        "figlio",
        c["domain"],
        c["slug"],
        generation=gen,
        project_tag=proj_tag,
        seq_label=seq_label,
        date_code=dcode,
    )
    payload = {
        "title": title,
        "model": c.get("model") or "pro",
        "tags": tags,
        "prompt": [{"text": hdoc.build_bootstrap_prompt(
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

    created = adapters._conv_rpc("CreateConversation", payload)
    conv = created.get("conversation") or created
    new_id = conv.get("id")
    if not new_id:
        raise RuntimeError(f"CreateConversation did not return an id for {c['slug']}: {created}")

    annotations = {"title": title, "tags": tags}
    if same_project and state.get("group_id"):
        annotations["conversationGroupId"] = state["group_id"]
    adapters._conv_rpc("UpdateConversation", {"conversationId": new_id, "annotations": annotations})

    c["chat_id"] = new_id
    c["handover_path"] = handover_path
    c["spawned_at"] = now_ts
    return c


def cmd_spawn(args: argparse.Namespace) -> int:
    """Spawn all planned workstreams (or a single named workstream) under the Orchestrator."""
    from gm_core import orchestrator_planning as planning

    state_path, state = storage.load_state(args.state_dir)
    if not state.get("cantieri"):
        raise ValueError("No planned workstreams found. Run 'plan' first.")

    pid_aligned = adapters._align_state_project_id(state)
    regia_gen = len(state.get("previous_orchestrator_ids") or []) + 1
    proj_tag = state.get("project_tag") or naming.make_project_tag(state["project_title"], 16)
    state["project_tag"] = proj_tag
    regia_dcode = state.get("date_code") or naming.compact_date_code(state.get("created_at"))
    regia_topic = state.get("regia_topic") or state["project_title"]
    from gm_core import entity_director
    reg_cur = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    root_id_cur = state.get("root_orchestrator_id") or state["orchestrator_id"]
    orch_role = "release_regia" if entity_director.is_root_active_release_regia(reg_cur, root_id_cur) else "regia"
    regia_title = naming.format_chat_title(
        state["project_title"],
        orch_role,
        "custom",
        regia_topic,
        generation=regia_gen,
        project_tag=state.get("project_label") or proj_tag,
        seq_label="*0",
        date_code=regia_dcode,
    )
    state["regia_formatted_title"] = regia_title
    regia_tags = naming.format_chat_tags(
        state["group_id"],
        state["project_title"],
        "regia",
        "custom",
        "regia",
        generation=regia_gen,
        project_tag=proj_tag,
        seq_label="*0",
        date_code=regia_dcode,
    )
    adapters._conv_rpc("UpdateConversation", {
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
    state["updated_at"] = storage.now_iso()
    storage.save_json_atomic(state_path, state)
    map_path = hdoc.write_master_map(state)
    planning._sync_tree_into_global_registry(state)
    out = {
        "status": "ACTIVE",
        "group_id": state["group_id"],
        "project_id": state.get("project_id") or "",
        "regia_title": regia_title,
        "spawned": spawned_results,
        "map_path": map_path,
    }
    if pid_aligned:
        out["project_id_aligned"] = pid_aligned
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_spawn_child(args: argparse.Namespace) -> int:
    """Spawn a child or grandchild chat respecting circuit breakers, protected paths, and cross-project bindings."""
    parent_id = (args.parent or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not parent_id:
        raise ValueError("Provide --parent or set ANTIGRAVITY_CONVERSATION_ID.")

    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    parent_node = (reg.get("nodes") or {}).get(parent_id)
    if not parent_node:
        raise ValueError(f"Parent chat '{parent_id}' not found in global Matrioska registry.")
    if parent_node.get("role") == "director":
        raise ValueError(
            "Company Director chats (**D) coordinate *0 Orchestrators via 'director-attach' and 'convoy-create' "
            "and cannot spawn operational child workstreams directly."
        )

    root_id = parent_node.get("root_chat_id") or parent_id
    tree = (reg.get("trees") or {}).get(root_id) or {}
    if tree.get("status") == "CLOSED":
        raise ValueError("Matrioska tree is already CLOSED: initialize a new Orchestrator instead.")

    parent_depth = int(parent_node.get("depth") or 0)
    child_depth = parent_depth + 1
    if child_depth > cfg.MAX_DEPTH and not args.force:
        raise ValueError(
            f"Circuit breaker: max depth {cfg.MAX_DEPTH} reached (Orchestrator -> Child -> Grandchild). "
            "Explicit user confirmation (--force) is required to go deeper."
        )
    active_count = tree_registry.count_active_children(reg, root_id)
    if active_count >= cfg.MAX_ACTIVE_CHILDREN and not args.force:
        raise ValueError(
            f"Circuit breaker: already {active_count}/{cfg.MAX_ACTIVE_CHILDREN} active child chats in tree. "
            "Close completed chats or pass --force only with explicit user confirmation."
        )

    project_title = tree.get("project_title") or parent_node.get("project_name") or "Project"
    regia_id = tree.get("active_regia_id") or root_id
    group_id = tree.get("group_id") or parent_node.get("group_id") or ""
    role = "nipote" if child_depth >= 2 else "figlio"

    domain = args.domain.strip()
    if domain not in cfg.VALID_DOMAINS:
        raise ValueError(f"Invalid domain: {domain}. Valid: {sorted(cfg.VALID_DOMAINS)}")
    slug = naming.sanitize_slug(args.slug or args.title)
    owned_paths = [p.strip() for p in (args.owned_paths or []) if p.strip()]
    read_paths = [p.strip() for p in (args.read_paths or []) if p.strip()]

    parent_ws = parent_node.get("workspace_path") or tree.get("workspace_path") or ""
    same_ws_as_parent = bool(
        args.target_workspace and parent_ws
        and storage.normalize_path(args.target_workspace) == storage.normalize_path(parent_ws)
    )
    if same_ws_as_parent and not args.target_project_id:
        t_pid, t_ws, t_pname = None, storage.normalize_path(args.target_workspace), parent_node.get("project_name") or project_title
    else:
        t_pid, t_ws, t_pname = tree_registry.resolve_project_target(args.target_workspace, args.target_project_id)
        if args.target_workspace and not t_pid:
            raise ValueError(
                f"Cross-project workspace '{args.target_workspace}' not found in projects_map.json: "
                "refusing silent fallback. Run discover-projects or pass --target-project-id."
            )

    live_parent_pid = adapters._resolve_live_project_id(parent_id)
    parent_pid = live_parent_pid or parent_node.get("project_id") or tree.get("project_id") or ""
    effective_pid = t_pid or parent_pid
    effective_ws = t_ws or parent_ws
    effective_pname = t_pname or parent_node.get("project_name") or project_title
    is_cross = bool(effective_pid and parent_pid and effective_pid != parent_pid)

    for raw_p in owned_paths:
        blocked, reason = storage.is_protected_shared_path(raw_p, effective_ws)
        if blocked:
            raise ValueError(f"Forbidden path in owned_paths ({raw_p}): {reason}")

    tree_prod_paths = list(tree.get("prod_paths") or ((tree.get("environments") or {}).get("prod_paths") or []))
    if not owned_paths and effective_ws:
        cand_dir = f"workstreams/{slug}"
        prod_hit = storage.find_prod_path_overlap([cand_dir], tree_prod_paths, workspace_path=effective_ws) if tree_prod_paths else None
        reg_hit = tree_registry.check_owned_paths_conflict(
            reg, root_id, effective_pid, [cand_dir], workspace_path=effective_ws
        )
        if not prod_hit and not reg_hit:
            owned_paths = [cand_dir]

    if owned_paths and tree_prod_paths:
        overlap = storage.find_prod_path_overlap(owned_paths, tree_prod_paths, workspace_path=effective_ws)
        if overlap:
            cand_p, prod_p = overlap
            raise ValueError(
                f"Forbidden path in owned_paths: '{cand_p}' points to or overlaps "
                f"protected Production path '{prod_p}'."
            )

    if owned_paths:
        conflicts = tree_registry.check_owned_paths_conflict(
            reg, root_id, effective_pid, owned_paths, workspace_path=effective_ws
        )
        if conflicts:
            c0 = conflicts[0]
            raise ValueError(
                f"owned_paths collision on '{c0['path']}' with '{c0['owner_title']}' ({c0['owner_chat_id']})."
            )

    if tree.get("contract_path") and domain in ("frontend", "backend") and tree["contract_path"] not in read_paths:
        read_paths.insert(0, tree["contract_path"])

    parent_model = adapters.detect_chat_model_from_transcript(parent_id) or parent_node.get("model")
    model = naming.choose_model_for_domain(domain, explicit_model=args.model, inherited_model=parent_model)
    parent_short = cfg.DOMAIN_LABELS.get(parent_node.get("domain") or "", parent_node.get("slug") or "Parent")
    proj_tag = tree.get("project_tag") or parent_node.get("project_tag") or naming.make_project_tag(project_title, 16)
    seq_num, seq_label = naming.next_tree_child_seq(reg, root_id, parent_id, role=role)
    created_at = storage.now_iso()
    date_code = naming.compact_date_code(created_at)
    formatted_title = naming.format_chat_title(
        project_title,
        role,
        domain,
        args.title,
        generation=1,
        parent_label=parent_short if role == "nipote" else None,
        cross_project_name=effective_pname if is_cross else None,
        project_tag=proj_tag,
        seq_label=seq_label,
        date_code=date_code,
    )

    handover_dir = tree.get("state_dir") or os.path.join(cfg.RUNTIME_DIR, "handovers", root_id)
    soft_c = int(tree.get("soft_compacts") or 2)
    max_c = int(tree.get("max_compacts") or 3)
    c_dict = {
        "index": seq_num,
        "slug": slug,
        "domain": domain,
        "title": args.title,
        "project_tag": proj_tag,
        "seq_num": seq_num,
        "seq_label": seq_label,
        "date_code": date_code,
        "model": model,
        "owned_paths": owned_paths,
        "read_paths": read_paths,
        "skills": [s.strip() for s in (args.skills or []) if s.strip()],
        "forbidden_domains": [],
        "first_step": args.first_step or args.title,
        "notes": args.notes or f"Child chat opened from {parent_node.get('title') or parent_id[:8]}.",
        "generation": 1,
    }
    handover_path = hdoc.write_handover_file(
        project_title, group_id, regia_id, handover_dir, c_dict,
        soft_compacts=soft_c, max_compacts=max_c, is_cross_project=is_cross,
    )
    tags = naming.format_chat_tags(
        group_id or root_id[:8],
        project_title,
        role,
        domain,
        slug,
        generation=1,
        project_tag=proj_tag,
        seq_label=seq_label,
        date_code=date_code,
    )
    payload = {
        "title": formatted_title,
        "model": model,
        "tags": tags,
        "prompt": [{"text": hdoc.build_bootstrap_prompt(project_title, regia_id, c_dict, handover_path, soft_c, max_c)}],
    }
    if effective_pid:
        payload["projectId"] = effective_pid

    created = adapters._conv_rpc("CreateConversation", payload)
    conv = created.get("conversation") or created
    new_id = conv.get("id")
    if not new_id:
        raise RuntimeError(f"CreateConversation failed: {created}")

    annotations = {"title": formatted_title, "tags": tags}
    if not is_cross and group_id:
        annotations["conversationGroupId"] = group_id
    adapters._conv_rpc("UpdateConversation", {"conversationId": new_id, "annotations": annotations})

    def _mutate(cur_reg: dict) -> dict:
        nodes = cur_reg.setdefault("nodes", {})
        pnode = nodes.get(parent_id)
        if pnode:
            kids = pnode.setdefault("children_ids", [])
            if new_id not in kids:
                kids.append(new_id)
            if role == "nipote":
                pnode["next_sub_seq"] = max(int(pnode.get("next_sub_seq") or 1), seq_num + 1)
        t_cur = (cur_reg.get("trees") or {}).get(root_id)
        if t_cur:
            t_cur.setdefault("project_tag", proj_tag)
            if role != "nipote":
                t_cur["next_seq"] = max(int(t_cur.get("next_seq") or 1), seq_num + 1)
            if domain in cfg.HEAVY_CODING_DOMAINS:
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
            "project_tag": proj_tag,
            "seq_num": seq_num,
            "seq_label": seq_label,
            "created_at": created_at,
            "date_code": date_code,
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
            "updated_at": created_at,
        }
        return cur_reg

    storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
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


_spawn_one_workstream = _spawn_one_cantiere
