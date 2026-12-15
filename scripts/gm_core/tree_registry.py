#!/usr/bin/env python3
"""Matryoshka tree lookup, active-node queries, owned_paths conflict checks, and tree archival/GC."""

import os
import time

from gm_core import alerts_spool
from gm_core import config as cfg
from gm_core import naming
from gm_core import storage


def register_project_workspace(
    workspace_paths: list[str] | None,
    project_id: str | None,
    project_name: str | None = None,
) -> dict:
    """Stores workspace_path <-> project_id mapping without clobbering primary project_name across shared project_id."""
    if not project_id and not workspace_paths:
        return storage.read_json_safe(cfg.PROJECTS_MAP_PATH, storage.empty_projects_map())

    def _mutate(data: dict) -> dict:
        workspaces = data.setdefault("workspaces", {})
        projects = data.setdefault("projects", {})
        ts = storage.now_iso()
        explicit_name = str(project_name).strip() if project_name and str(project_name).strip() else None
        for raw_ws in workspace_paths or []:
            if not raw_ws:
                continue
            ws = storage.normalize_path(raw_ws)
            prev_ws_entry = workspaces.get(ws) if isinstance(workspaces.get(ws), dict) else {}
            eff_name = explicit_name or str(prev_ws_entry.get("project_name") or "").strip() or os.path.basename(ws) or ws
            if project_id:
                workspaces[ws] = {"project_id": project_id, "project_name": eff_name, "last_seen": ts}
                is_new_proj = project_id not in projects or not isinstance(projects.get(project_id), dict)
                proj_entry = projects.setdefault(
                    project_id,
                    {
                        "project_id": project_id,
                        "project_name": eff_name,
                        "workspaces": [],
                        "workspace_paths": [],
                        "workspaces_map": {},
                    },
                )
                ws_list = proj_entry.setdefault("workspaces", [])
                ws_map = proj_entry.setdefault("workspaces_map", {})
                had_other_ws = any(existing_ws != ws for existing_ws in ws_list)
                if ws not in ws_list:
                    ws_list.append(ws)
                proj_entry["workspace_paths"] = list(ws_list)
                ws_map[ws] = {"project_name": eff_name, "updated_at": ts}

                if is_new_proj or not str(proj_entry.get("project_name") or "").strip():
                    proj_entry["project_name"] = eff_name
                elif explicit_name and not had_other_ws and len(ws_list) == 1 and ws_list[0] == ws:
                    proj_entry["project_name"] = explicit_name
                proj_entry["last_seen"] = ts
        return data

    return storage.update_json_locked(cfg.PROJECTS_MAP_PATH, storage.empty_projects_map(), _mutate)



def resolve_project_target(target_workspace: str | None, target_project_id: str | None) -> tuple[str | None, str | None, str | None]:
    """Resolves (project_id, workspace_path, project_name) from the global projects map."""
    pmap = storage.read_json_safe(cfg.PROJECTS_MAP_PATH, storage.empty_projects_map())
    if target_project_id:
        proj = (pmap.get("projects") or {}).get(target_project_id) or {}
        ws_list = proj.get("workspaces") or []
        norm_tws = storage.normalize_path(target_workspace) if target_workspace else None
        ws = norm_tws or (ws_list[0] if ws_list else None)
        ws_specific_name = None
        if norm_tws:
            ws_specific_name = (
                ((proj.get("workspaces_map") or {}).get(norm_tws) or {}).get("project_name")
                or ((pmap.get("workspaces") or {}).get(norm_tws) or {}).get("project_name")
            )
        return (
            target_project_id,
            ws,
            ws_specific_name or proj.get("project_name") or (os.path.basename(ws) if ws else target_project_id[:8]),
        )

    if target_workspace:
        norm_ws = storage.normalize_path(target_workspace)
        entry = (pmap.get("workspaces") or {}).get(norm_ws)
        if entry:
            return entry.get("project_id"), norm_ws, entry.get("project_name") or os.path.basename(norm_ws)
        base = os.path.basename(norm_ws).lower()
        matches = [
            (ws, info) for ws, info in (pmap.get("workspaces") or {}).items()
            if os.path.basename(ws).lower() == base
        ]
        if len(matches) == 1:
            ws, info = matches[0]
            return info.get("project_id"), ws, info.get("project_name") or os.path.basename(ws)
        return None, norm_ws, os.path.basename(norm_ws)
    return None, None, None



def _order_tree_nodes(tree: dict | None, nodes: dict) -> tuple[dict | None, list[dict]]:
    if not tree:
        return None, []
    root_id = tree.get("root_chat_id")
    ordered: list[dict] = []
    visited: set[str] = set()

    def _walk(cid: str, fallback_depth: int) -> None:
        if cid in visited:
            return
        cur = nodes.get(cid)
        if not cur:
            return
        visited.add(cid)
        item = dict(cur)
        item.setdefault("depth", fallback_depth)
        ordered.append(item)
        for child_id in cur.get("children_ids") or []:
            _walk(child_id, fallback_depth + 1)

    active_root = tree.get("active_regia_id") or root_id
    if active_root:
        _walk(active_root, 0)
    for cid, item in nodes.items():
        if cid not in visited and item.get("root_chat_id") == root_id:
            ordered.append(dict(item))
    return tree, ordered



def _lookup_tree_in_archive(chat_id: str) -> tuple[dict | None, list[dict]]:
    """Read-only lookup in archive/YYYY-MM/ for closed trees."""
    if not chat_id or not os.path.isdir(cfg.ARCHIVE_DIR):
        return None, []
    try:
        months = sorted(
            (d for d in os.listdir(cfg.ARCHIVE_DIR) if os.path.isdir(os.path.join(cfg.ARCHIVE_DIR, d))),
            reverse=True,
        )[:4]
        for m in months:
            mdir = os.path.join(cfg.ARCHIVE_DIR, m)
            for fname in sorted(os.listdir(mdir), reverse=True):
                if not fname.endswith(".json"):
                    continue
                arch = storage.read_json_safe(os.path.join(mdir, fname), {})
                nodes = arch.get("nodes") or {}
                if chat_id in nodes:
                    return _order_tree_nodes(arch.get("tree"), nodes)
    except Exception:
        pass
    return None, []



def get_tree_for_chat(reg: dict, chat_id: str | None, include_archive: bool = True) -> tuple[dict | None, list[dict]]:
    """Returns (tree_meta, dfs_ordered_nodes) with optional archive fallback."""
    if not chat_id:
        return None, []
    nodes = reg.get("nodes") or {}
    node = nodes.get(chat_id)
    if node:
        root_id = node.get("root_chat_id") or chat_id
        tree = (reg.get("trees") or {}).get(root_id)
        return _order_tree_nodes(tree, nodes)
    if include_archive:
        return _lookup_tree_in_archive(chat_id)
    return None, []



def get_active_nodes_for_chat(
    reg: dict,
    chat_id: str | None,
    exclude_self: bool = False,
) -> tuple[dict | None, list[dict]]:
    """Returns ONLY active nodes (ACTIVE/WAITING_HUMAN/BLOCKED), excluding DONE, ARCHIVED, and CLOSED trees."""
    tree, ordered = get_tree_for_chat(reg, chat_id, include_archive=False)
    if not tree or tree.get("status") == "CLOSED":
        return tree, []
    active = [
        n for n in ordered
        if n.get("status") in cfg.ACTIVE_NODE_STATUSES
        and (not exclude_self or n.get("chat_id") != chat_id)
    ]
    return tree, active



def get_active_alerts(reg: dict, root_chat_id: str | None = None, include_spool: bool = True) -> list[dict]:
    """Returns unacknowledged WAITING_HUMAN / BLOCKED alerts for non-closed trees (including spooled alerts)."""
    eff_reg = alerts_spool.overlay_spooled_alerts(reg) if include_spool else reg
    alerts: list[dict] = []
    trees = eff_reg.get("trees") or {}
    for cid, node in (eff_reg.get("nodes") or {}).items():
        node_root = node.get("root_chat_id") or ""
        if root_chat_id and node_root != root_chat_id:
            continue
        if (trees.get(node_root) or {}).get("status") == "CLOSED":
            continue
        nh = node.get("needs_human") or {}
        st = str(node.get("status") or "")
        if st in ("WAITING_HUMAN", "BLOCKED") and not nh.get("ack"):
            alerts.append({
                "chat_id": cid,
                "title": node.get("title") or cid[:8],
                "status": st,
                "status_emoji": naming.status_emoji(st),
                "code": nh.get("code") or ("BLOCKED" if st == "BLOCKED" else "ACTION_REQUIRED"),
                "reason": nh.get("reason") or ("Chat blocked" if st == "BLOCKED" else "Human confirmation required"),
                "alerted_at": nh.get("alerted_at") or "",
                "project_name": node.get("project_name") or "",
                "from_spool": bool(nh.get("from_spool")),
            })
    return alerts



def count_active_children(reg: dict, root_chat_id: str) -> int:
    """Counts active non-orchestrator child chats in a Matrioska tree."""
    count = 0
    for node in (reg.get("nodes") or {}).values():
        if node.get("root_chat_id") != root_chat_id:
            continue
        if str(node.get("role") or "").strip().lower() in (
            "regia", "orchestrator", "orch", "release_regia", "rilasci", "release", "director", "direttore"
        ):
            continue
        if node.get("status") in cfg.ACTIVE_NODE_STATUSES:
            count += 1
    return count



def check_owned_paths_conflict(
    reg: dict,
    root_chat_id: str | None,
    project_id: str | None,
    candidate_paths: list[str],
    exclude_chat_id: str | None = None,
    workspace_path: str | None = None,
) -> list[dict]:
    """Detects overlapping owned_paths against active nodes in open trees (resolving relative paths)."""
    conflicts: list[dict] = []
    if not candidate_paths:
        return conflicts
    trees = reg.get("trees") or {}
    norm_candidates = [(p, storage.normalize_path(p, base_dir=workspace_path)) for p in candidate_paths if p]
    for cid, node in (reg.get("nodes") or {}).items():
        if cid == exclude_chat_id:
            continue
        if node.get("status") in ("DONE", "ARCHIVED"):
            continue
        t_meta = trees.get(node.get("root_chat_id") or "") or {}
        if t_meta.get("status") == "CLOSED":
            continue
        same_scope = (root_chat_id and node.get("root_chat_id") == root_chat_id) or (
            project_id and node.get("project_id") == project_id
        )
        if not same_scope:
            continue
        node_ws = node.get("workspace_path") or t_meta.get("workspace_path") or workspace_path
        for raw_existing in node.get("owned_paths") or []:
            norm_existing = storage.normalize_path(raw_existing, base_dir=node_ws)
            for raw_cand, norm_cand in norm_candidates:
                if norm_cand == norm_existing:
                    conflicts.append({"path": raw_cand, "owner_chat_id": cid, "owner_title": node.get("title")})
                    continue
                try:
                    common = os.path.commonpath([norm_cand, norm_existing])
                except ValueError:
                    common = ""
                if common in (norm_cand, norm_existing):
                    conflicts.append({"path": raw_cand, "owner_chat_id": cid, "owner_title": node.get("title")})
    return conflicts



def _archive_single_tree(reg: dict, root_chat_id: str, info_out: dict | None = None) -> str | None:
    trees = reg.get("trees") or {}
    nodes = reg.get("nodes") or {}
    tree = trees.pop(root_chat_id, None)
    if not tree:
        return None
    tree_nodes = {cid: n for cid, n in list(nodes.items()) if n.get("root_chat_id") == root_chat_id}
    for cid in tree_nodes:
        nodes.pop(cid, None)
    month_dir = os.path.join(cfg.ARCHIVE_DIR, time.strftime("%Y-%m"))
    os.makedirs(month_dir, exist_ok=True)
    mid = naming.sanitize_slug(tree.get("matrioska_id") or root_chat_id[:8])
    arch_path = os.path.join(month_dir, f"{mid}_{root_chat_id[:8]}.json")
    storage.write_json_atomic(arch_path, {"archived_at": storage.now_iso(), "tree": tree, "nodes": tree_nodes})
    if info_out is not None:
        info_out["archive_path"] = arch_path
    return arch_path



def close_tree_in_registry(root_chat_id: str, archive_now: bool = False, force: bool = False) -> dict:
    """Marks a Matrioska tree CLOSED and optionally moves it into archive/YYYY-MM/ without overwriting WAITING_HUMAN unless forced."""
    info = {
        "root_chat_id": root_chat_id,
        "closed": False,
        "archive_path": None,
        "preserved_waiting_human": [],
    }

    def _mutate(reg: dict) -> dict:
        trees = reg.setdefault("trees", {})
        nodes = reg.setdefault("nodes", {})
        tree = trees.get(root_chat_id)
        if not tree:
            return reg
        tree["status"] = "CLOSED"
        tree["closed_at"] = storage.now_iso()
        tree["closed_ts"] = time.time()
        tree["locks"] = {}
        info["closed"] = True
        info["matrioska_id"] = tree.get("matrioska_id") or root_chat_id[:8]
        for n in nodes.values():
            if n.get("root_chat_id") == root_chat_id and n.get("status") not in ("DONE", "ARCHIVED"):
                if n.get("status") == "WAITING_HUMAN" and not force:
                    info["preserved_waiting_human"].append(n.get("chat_id"))
                    continue
                n["status"] = "DONE"
                n["updated_at"] = storage.now_iso()
        if archive_now:
            _archive_single_tree(reg, root_chat_id, info)
        from gm_core import entity_director
        entity_director.rebuild_protected_repos(reg)
        return reg

    updated = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    from gm_core import entity_director
    entity_director.write_protected_repos_snapshot(updated)
    return info



def gc_closed_trees(max_age_seconds: int = cfg.ARCHIVE_GRACE_SECONDS) -> list[str]:
    """Archives CLOSED trees older than max_age_seconds into archive/YYYY-MM/."""
    reg = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    now_ts = time.time()
    eligible = [
        rid for rid, t in (reg.get("trees") or {}).items()
        if t.get("status") == "CLOSED" and (now_ts - float(t.get("closed_ts") or 0.0)) >= max_age_seconds
    ]
    if not eligible:
        return []
    archived_paths: list[str] = []

    def _mutate(cur: dict) -> dict:
        for rid in eligible:
            t = (cur.get("trees") or {}).get(rid)
            if t and t.get("status") == "CLOSED":
                ap = _archive_single_tree(cur, rid)
                if ap:
                    archived_paths.append(ap)
        from gm_core import entity_director
        entity_director.rebuild_protected_repos(cur)
        return cur

    updated = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    from gm_core import entity_director
    entity_director.write_protected_repos_snapshot(updated)
    return archived_paths

