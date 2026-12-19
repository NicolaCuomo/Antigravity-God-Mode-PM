#!/usr/bin/env python3
"""Monitoring, rollover, topic routing, completion, and pre-commit integration gate."""

import argparse
import json
import os
import subprocess
import sys
import time

from gm_core import adapters
from gm_core import alerts_spool
from gm_core import bridge_locks
from gm_core import config as cfg
from gm_core import handover_docs as hdoc
from gm_core import naming
from gm_core import orchestrator_planning as planning
from gm_core import storage
from gm_core import tree_registry


def _subproc_run(*args, **kwargs):
    gm_mod = sys.modules.get("god_mode")
    sp = getattr(gm_mod, "subprocess", subprocess) if gm_mod else subprocess
    return sp.run(*args, **kwargs)


def _sync_live_titles_and_map(
    title_updates: dict[str, str],
    archived_in_ide: set[str],
    state_dirs_hint: list[str] | None = None,
) -> tuple[dict, bool]:
    """Persists live title/archive updates into registry.json, GOD_MODE_STATE.json, and 0_MAPPA_GOD_MODE.md."""
    reg_after = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    affected_state_dirs: set[str] = {os.path.abspath(d) for d in (state_dirs_hint or []) if d}

    if title_updates or archived_in_ide:
        try:
            def _sync_live(cur: dict) -> dict:
                nodes = cur.get("nodes") or {}
                trees = cur.get("trees") or {}
                for nid, real_t in title_updates.items():
                    if nid in nodes:
                        nodes[nid]["title"] = real_t
                        nodes[nid]["title_source"] = "antigravity_live"
                        nodes[nid]["updated_at"] = storage.now_iso()
                        t_meta = trees.get(nodes[nid].get("root_chat_id") or "") or {}
                        if t_meta.get("state_dir"):
                            affected_state_dirs.add(os.path.abspath(t_meta["state_dir"]))
                for nid in archived_in_ide:
                    if nid in nodes:
                        nodes[nid]["status"] = "ARCHIVED"
                        nodes[nid]["updated_at"] = storage.now_iso()
                        t_meta = trees.get(nodes[nid].get("root_chat_id") or "") or {}
                        if t_meta.get("state_dir"):
                            affected_state_dirs.add(os.path.abspath(t_meta["state_dir"]))
                return cur
            reg_after = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _sync_live)
        except Exception:
            pass

    map_synced = False
    for sdir in sorted(affected_state_dirs):
        st_path = os.path.join(sdir, "GOD_MODE_STATE.json")
        if not os.path.isfile(st_path):
            continue
        try:
            _, st = storage.load_state(sdir)
            changed_state = False
            orch_id = st.get("orchestrator_id")
            if orch_id and orch_id in title_updates and st.get("regia_formatted_title") != title_updates[orch_id]:
                st["regia_formatted_title"] = title_updates[orch_id]
                changed_state = True
            for c in st.get("cantieri", []):
                cid = c.get("chat_id")
                if cid and cid in title_updates and c.get("formatted_title") != title_updates[cid]:
                    c["formatted_title"] = title_updates[cid]
                    changed_state = True
            if changed_state:
                st["updated_at"] = storage.now_iso()
                storage.save_json_atomic(st_path, st)
            hdoc.write_master_map(st, reg=reg_after)
            map_synced = True
        except Exception:
            continue

    return reg_after, map_synced



def _print_check_report(
    tree_meta: dict,
    ordered_nodes: list[dict],
    live_api: bool,
    as_json: bool,
    *,
    sync_titles: bool = False,
    include_self: bool = True,
    self_chat_id: str | None = None,
) -> dict:
    soft_c = int(tree_meta.get("soft_compacts") or 2)
    max_c = int(tree_meta.get("max_compacts") or 3)
    node_reports = []
    title_updates: dict[str, str] = {}
    archived_in_ide: set[str] = set()

    for n in ordered_nodes:
        cid = n["chat_id"]
        if not include_self and self_chat_id and cid == self_chat_id:
            continue
        h = planning.inspect_chat_health(cid, soft_c, max_c, domain=n.get("domain") or "custom", live_api=live_api)
        title = n.get("title")
        if sync_titles and live_api:
            live_info = adapters._resolve_live_conversation_info(cid)
            if live_info:
                if live_info.get("archived"):
                    archived_in_ide.add(cid)
                if live_info.get("title") and live_info["title"] != title:
                    title = live_info["title"]
                    title_updates[cid] = title
        h.update({
            "title": title,
            "role": n.get("role"),
            "depth": n.get("depth", 0),
            "domain": n.get("domain"),
            "status": n.get("status"),
            "model": n.get("model"),
            "project_name": n.get("project_name"),
            "needs_human": n.get("needs_human"),
        })
        node_reports.append(h)

    map_synced = False
    if sync_titles:
        sdir = tree_meta.get("state_dir")
        _, map_synced = _sync_live_titles_and_map(
            title_updates, archived_in_ide, [sdir] if sdir else [],
        )

    report = {
        "project_title": tree_meta.get("project_title"),
        "root_chat_id": tree_meta.get("root_chat_id"),
        "schema_version": storage.get_schema_version(tree_meta),
        "tree_status": tree_meta.get("status", "ACTIVE"),
        "group_id": tree_meta.get("group_id"),
        "integration_verified_at": tree_meta.get("integration_verified_at"),
        "locks": tree_meta.get("locks") or {},
        "synced_live_titles": len(title_updates),
        "map_synced": map_synced,
        "nodes": node_reports,
    }
    if not as_json:
        print(f"Matrioska [{report['tree_status']}]: {report['project_title']} (root {report['root_chat_id']})")
        for h in node_reports:
            indent = "  " * int(h.get("depth") or 0)
            print(
                f"{indent}- [{h['status']}] {h['title']} | {naming.human_model_label(h.get('model'))} | "
                f"{h['action']} (Compact {h['compactions']}/{max_c}) -> {h['chat_id']}"
            )
    return report



def cmd_check(args: argparse.Namespace) -> int:
    try:
        alerts_spool.drain_spooled_alerts()
    except Exception:
        pass
    try:
        adapters.sync_server_session_restart()
    except Exception:
        pass
    try:
        tree_registry.gc_closed_trees()
    except PermissionError:
        pass
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    live_query = bool(getattr(args, "live_api", False) or getattr(args, "live_titles", False))
    sync_titles = bool(getattr(args, "live_titles", False))
    include_done = bool(getattr(args, "include_done", False) or getattr(args, "include_closed", False))
    include_self = bool(getattr(args, "include_self", True))

    if args.all:
        reports = []
        for root_id, tree in (reg.get("trees") or {}).items():
            if tree.get("status") == "CLOSED" and not args.include_closed:
                continue
            _, ordered = tree_registry.get_tree_for_chat(reg, tree.get("active_regia_id") or root_id, include_archive=False)
            if not include_done:
                ordered = [n for n in ordered if n.get("status") in cfg.ACTIVE_NODE_STATUSES]
            reports.append(_print_check_report(
                tree, ordered, live_query, args.json,
                sync_titles=sync_titles, include_self=include_self,
            ))
        if args.json:
            print(json.dumps({"trees": reports}, ensure_ascii=False, indent=2))
        return 0

    if not args.state_dir:
        cid = (getattr(args, "chat_id", None) or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
        if not cid:
            raise ValueError("Pass --state-dir, --chat-id, or --all.")
        tree, ordered = tree_registry.get_tree_for_chat(reg, cid, include_archive=bool(args.include_closed))
        if not tree:
            raise ValueError(f"Chat '{cid}' not found in Matrioska registry.")
        if not include_done:
            ordered = [n for n in ordered if n.get("status") in cfg.ACTIVE_NODE_STATUSES]
        rep = _print_check_report(
            tree, ordered, live_query, args.json,
            sync_titles=sync_titles, include_self=include_self, self_chat_id=cid,
        )
        if args.json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0

    _, state = storage.load_state(args.state_dir)
    try:
        planning._sync_tree_into_global_registry(state)
    except PermissionError:
        pass
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    soft_c = int(state.get("soft_compacts") or 2)
    max_c = int(state.get("max_compacts") or 3)

    title_updates: dict[str, str] = {}
    archived_in_ide: set[str] = set()
    orch_health = planning.inspect_chat_health(state["orchestrator_id"], soft_c, max_c, live_api=live_query)
    if sync_titles and live_query:
        live_o = adapters._resolve_live_conversation_info(state["orchestrator_id"])
        if live_o and live_o.get("title") and live_o["title"] != state.get("regia_formatted_title"):
            title_updates[state["orchestrator_id"]] = live_o["title"]

    cantieri_health = []
    for c in state.get("cantieri", []):
        if c.get("chat_id"):
            h = planning.inspect_chat_health(c["chat_id"], soft_c, max_c, domain=c["domain"], live_api=live_query)
            h["slug"] = c["slug"]
            h["generation"] = c.get("generation", 1)
            h["model"] = c.get("model")
            if sync_titles and live_query:
                live_c = adapters._resolve_live_conversation_info(c["chat_id"])
                if live_c:
                    if live_c.get("archived"):
                        archived_in_ide.add(c["chat_id"])
                    if live_c.get("title") and live_c["title"] != c.get("formatted_title"):
                        title_updates[c["chat_id"]] = live_c["title"]
        else:
            h = {
                "slug": c["slug"],
                "chat_id": None,
                "generation": c.get("generation", 1),
                "action": "NOT_SPAWNED",
            }
        cantieri_health.append(h)

    map_synced = False
    if sync_titles:
        reg, map_synced = _sync_live_titles_and_map(title_updates, archived_in_ide, [args.state_dir])

    _, active_nodes = tree_registry.get_active_nodes_for_chat(reg, state["orchestrator_id"], exclude_self=False)
    report = {
        "project_title": state["project_title"],
        "schema_version": storage.get_schema_version(state),
        "group_id": state["group_id"],
        "status": state.get("status"),
        "orchestrator": orch_health,
        "cantieri": cantieri_health,
        "active_matrioska_nodes": len(active_nodes),
        "matrioska_nodes": len(active_nodes),
        "synced_live_titles": len(title_updates),
        "map_synced": map_synced,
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



def _notify_children_and_sisters_of_regia_change(
    state: dict,
    old_regia_id: str,
    new_regia_id: str,
    *,
    reason: str = "",
) -> dict[str, int]:
    """Silently notifies active tree descendants and active sister Regie via bridge STATUS_UPDATE."""
    reg = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    nodes = reg.get("nodes") or {}
    root_id = str(state.get("root_orchestrator_id") or new_regia_id).strip()
    tree = (reg.get("trees") or {}).get(root_id) or {}
    group_id = str(tree.get("group_id") or state.get("group_id") or "").strip()
    new_node = nodes.get(new_regia_id) or {}
    new_pid = str(new_node.get("project_id") or state.get("project_id") or "").strip()

    notified_children = 0
    for cid, node in nodes.items():
        if not isinstance(node, dict):
            continue
        if node.get("root_chat_id") != root_id or cid == new_regia_id:
            continue
        if node.get("superseded_by") or node.get("status") in ("DONE", "ARCHIVED"):
            continue
        role_low = str(node.get("role") or "").strip().lower()
        if role_low in (*naming.ORCHESTRATOR_ROLES, *naming.DIRECTOR_ROLES):
            continue
        bridge_locks.write_bridge_message(
            from_chat_id=new_regia_id,
            from_project_id=new_pid,
            to_chat_id=cid,
            to_project_id=str(node.get("project_id") or "").strip(),
            kind="STATUS_UPDATE",
            summary=(
                f"Active Orchestrator changed ({old_regia_id[:8]} -> {new_regia_id[:8]}): "
                f"send all future reports and handoffs to [{new_node.get('title') or new_regia_id[:8]}](conversation://{new_regia_id})."
                + (f" Reason: {reason}" if reason else "")
            ),
            group_id=group_id,
            hop_count=0,
        )
        notified_children += 1

    from gm_core import entity_director
    notified_sisters = entity_director.notify_sister_regie_of_regia_change(
        reg,
        root_id=root_id,
        old_regia_id=old_regia_id,
        new_regia_id=new_regia_id,
        reason=reason,
    )
    return {"notified_children": notified_children, "notified_sisters": notified_sisters}


def _notify_grandchildren_of_parent_change(
    state: dict,
    old_child_id: str,
    new_child_id: str,
) -> int:
    """Silently notifies active grandchildren when their parent child chat rolls over."""
    if not old_child_id or not new_child_id or old_child_id == new_child_id:
        return 0
    reg = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    nodes = reg.get("nodes") or {}
    root_id = str(state.get("root_orchestrator_id") or state.get("orchestrator_id") or "").strip()
    new_node = nodes.get(new_child_id) or {}
    new_pid = str(new_node.get("project_id") or state.get("project_id") or "").strip()
    group_id = str(state.get("group_id") or "").strip()
    count = 0
    for gid, gnode in nodes.items():
        if not isinstance(gnode, dict) or gid == new_child_id:
            continue
        if gnode.get("root_chat_id") != root_id:
            continue
        if gnode.get("superseded_by") or gnode.get("status") in ("DONE", "ARCHIVED"):
            continue
        if gnode.get("parent_chat_id") != new_child_id:
            continue
        bridge_locks.write_bridge_message(
            from_chat_id=new_child_id,
            from_project_id=new_pid,
            to_chat_id=gid,
            to_project_id=str(gnode.get("project_id") or "").strip(),
            kind="STATUS_UPDATE",
            summary=(
                f"Parent workstream rolled over ({old_child_id[:8]} -> {new_child_id[:8]}): "
                f"report to [{new_node.get('title') or new_child_id[:8]}](conversation://{new_child_id})."
            ),
            group_id=group_id,
            hop_count=0,
        )
        count += 1
    return count


def _count_unrelinked_active_children(reg: dict, regia_id: str) -> list[str]:
    """Returns active non-superseded child chat IDs whose parent_chat_id still points to regia_id."""
    out: list[str] = []
    for cid, n in (reg.get("nodes") or {}).items():
        if not isinstance(n, dict) or cid == regia_id:
            continue
        if n.get("parent_chat_id") != regia_id:
            continue
        if n.get("superseded_by") or n.get("status") in ("DONE", "ARCHIVED"):
            continue
        role_low = str(n.get("role") or "").strip().lower()
        if role_low not in (*naming.ORCHESTRATOR_ROLES, *naming.DIRECTOR_ROLES):
            out.append(cid)
    return out


def _execute_self_rollover(args: argparse.Namespace, state_path: str, state: dict, reason: str) -> int:
    handover_orch = os.path.join(state["state_dir"], "HANDOVER_0_orchestrator.md")
    hdoc.verify_handover_non_empty(handover_orch)
    reg_before = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    reg_nodes_before = reg_before.get("nodes") or {}
    root_id_state = state.get("root_orchestrator_id") or state["orchestrator_id"]
    old_id = state["orchestrator_id"]
    old_orch_node = reg_nodes_before.get(old_id) or {}
    caller_cid = str(os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()

    # Anti-twin idempotency guard: block duplicate R2 creation on stale retry or interrupted rollover
    reuse_id = ""
    sup_id = str(old_orch_node.get("superseded_by") or "").strip()
    if sup_id and (reg_nodes_before.get(sup_id) or {}).get("status") not in ("DONE", "ARCHIVED"):
        reuse_id = sup_id
    if not reuse_id:
        last_sr = state.get("last_self_rollover") if isinstance(state.get("last_self_rollover"), dict) else {}
        last_to = str(last_sr.get("to_id") or "").strip()
        last_recent = (time.time() - float(last_sr.get("ts") or 0.0)) < 60.0
        same_reason = str(last_sr.get("reason") or "") == reason
        tr_path = adapters.get_transcript_path(old_id) if old_id else ""
        has_activity = bool(tr_path and os.path.exists(tr_path) and os.path.getsize(tr_path) > 0)
        if last_to and last_to == old_id and last_recent and same_reason and not has_activity:
            reuse_id = old_id
    if reuse_id:
        reuse_node = reg_nodes_before.get(reuse_id) or {}
        print(json.dumps({
            "new_chat_id": reuse_id,
            "archived_chat_id": (reuse_node.get("previous_chat_ids") or [old_id])[-1] if reuse_id == old_id else old_id,
            "orchestrator_id": reuse_id,
            "generation": int(reuse_node.get("generation") or len(state.get("previous_orchestrator_ids") or []) + 1),
            "model": state.get("regia_model") or reuse_node.get("model") or "pro",
            "title": state.get("regia_formatted_title") or reuse_node.get("title") or "",
            "owned_paths": list(state.get("regia_owned_paths") or []),
            "migrated_bridge_messages": 0,
            "idempotent_reuse": True,
        }, ensure_ascii=False))
        return 0

    state["regia_owned_paths"] = hdoc._merge_owned_paths(
        state.get("regia_owned_paths"),
        old_orch_node.get("owned_paths"),
    )
    next_gen = len(state.get("previous_orchestrator_ids") or []) + 2
    inherited_model = naming.resolve_rollover_model(old_id, state.get("regia_model"))
    proj_tag = state.get("project_tag") or naming.make_project_tag(state["project_title"], 16)
    roll_dcode = naming.compact_date_code()
    regia_topic = (
        state.get("regia_topic")
        or state.get("regia_formatted_title")
        or old_orch_node.get("title")
        or state["project_title"]
    )
    from gm_core import entity_director
    is_rel_regia = (
        entity_director.is_root_active_release_regia(reg_before, root_id_state)
        or str(old_orch_node.get("role") or "").strip().lower() in naming.RELEASE_ROLES
    )
    orch_title_role = "release_regia" if is_rel_regia else "regia"
    new_title = naming.format_chat_title(
        state["project_title"],
        orch_title_role,
        "custom",
        regia_topic,
        generation=next_gen,
        project_tag=proj_tag,
        seq_label="*0",
        date_code=roll_dcode,
    )
    tags = naming.format_chat_tags(
        state["group_id"],
        state["project_title"],
        "regia",
        "custom",
        "regia",
        generation=next_gen,
        project_tag=proj_tag,
        seq_label="*0",
        date_code=roll_dcode,
    )

    pending = state.get("pending_self_rollover") if isinstance(state.get("pending_self_rollover"), dict) else {}
    pending_to = str(pending.get("to_id") or "").strip()
    pending_recent = (time.time() - float(pending.get("ts") or 0.0)) < 300.0
    if pending_to and pending.get("from_id") == old_id and pending_recent:
        new_id = pending_to
    else:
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
        created = adapters._conv_rpc("CreateConversation", payload)
        conv = created.get("conversation") or created
        new_id = conv.get("id")
        if not new_id:
            raise RuntimeError(f"Orchestrator rollover failed: {created}")
        state["pending_self_rollover"] = {
            "from_id": old_id,
            "to_id": new_id,
            "generation": next_gen,
            "ts": time.time(),
        }
        storage.save_json_atomic(state_path, state)

    try:
        adapters._conv_rpc("UpdateConversation", {
            "conversationId": new_id,
            "annotations": {"title": new_title, "conversationGroupId": state["group_id"], "tags": tags, "pinned": True},
        })
    except Exception:
        pass

    prev_list = state.setdefault("previous_orchestrator_ids", [])
    if old_id not in prev_list:
        prev_list.append(old_id)
    state["orchestrator_id"] = new_id
    state["regia_formatted_title"] = new_title
    state["regia_model"] = inherited_model
    state.pop("pending_self_rollover", None)
    state["last_self_rollover"] = {
        "from_id": old_id,
        "to_id": new_id,
        "generation": next_gen,
        "reason": reason,
        "ts": time.time(),
    }
    state["updated_at"] = storage.now_iso()

    migrated_info = bridge_locks.migrate_unread_bridge_messages(old_id, new_id)
    storage.save_json_atomic(state_path, state)
    planning._sync_tree_into_global_registry(state, notify_sisters=False)
    hdoc.write_master_map(state)
    notify_counts = _notify_children_and_sisters_of_regia_change(state, old_id, new_id, reason=reason)
    try:
        adapters.send_notification(
            cfg.BRAND_TITLE, f"Orchestrator Rollover R{next_gen}",
            f"Opened new Orchestrator chat ({naming.human_model_label(inherited_model)}).",
            priority="normal",
        )
    except Exception:
        pass

    # Archive old_id ONLY as the very final step inside try/except after verifying all active children were re-linked
    reg_after = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    unrelinked = _count_unrelinked_active_children(reg_after, old_id)
    archive_warning = None
    if unrelinked:
        archive_warning = (
            f"Blocked archiving {old_id[:8]} because active child chats remain linked to it: {', '.join(unrelinked)}"
        )
    else:
        old_arch_title = naming.format_archived_node_title(
            (reg_after.get("nodes") or {}).get(old_id) or old_orch_node,
            (reg_after.get("trees") or {}).get(root_id_state),
            is_release_regia=is_rel_regia,
        )
        try:
            adapters._conv_rpc("UpdateConversation", {
                "conversationId": old_id,
                "annotations": {"title": old_arch_title, "archived": True, "pinned": False, "conversationGroupId": ""},
            })
        except Exception as exc:
            archive_warning = str(exc)

    out_self = {
        "new_chat_id": new_id,
        "archived_chat_id": old_id,
        "orchestrator_id": new_id,
        "generation": next_gen,
        "model": inherited_model,
        "title": new_title,
        "owned_paths": list(state.get("regia_owned_paths") or []),
        "migrated_bridge_messages": migrated_info["migrated_count"],
        "notified_children": notify_counts["notified_children"],
        "notified_sisters": notify_counts["notified_sisters"],
    }
    if archive_warning:
        out_self["archive_warning"] = archive_warning
    print(json.dumps(out_self, ensure_ascii=False))
    return 0


def cmd_rollover(args: argparse.Namespace) -> int:
    state_path = os.path.join(os.path.abspath(os.path.expanduser(args.state_dir)), "GOD_MODE_STATE.json")
    with storage.file_lock(state_path):
        state_path, state = storage.load_state(args.state_dir)
        if args.use_self and args.workstream:
            raise ValueError("Use '--self' OR '--workstream <slug>', not both.")
        if not args.use_self and not args.workstream:
            raise ValueError("Provide '--workstream <slug>' or '--self'.")

        reason = (args.reason or "Context saturation / compaction threshold reached").strip()
        if args.use_self:
            adapters._align_state_project_id(state)
            return _execute_self_rollover(args, state_path, state, reason)

        force_slugs = {args.workstream} if (getattr(args, "align_project", False) and args.workstream) else None
        pid_aligned = adapters._align_state_project_id(state, force_align_slugs=force_slugs)
        reg_before = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
        reg_nodes_before = reg_before.get("nodes") or {}
        root_id_state = state.get("root_orchestrator_id") or state["orchestrator_id"]

        target = next((c for c in state.get("cantieri", []) if c["slug"] == args.workstream), None)
        if target is None:
            reg_match = next(
                (
                    n for n in reg_nodes_before.values()
                    if n.get("root_chat_id") == root_id_state
                    and n.get("slug") == args.workstream
                    and str(n.get("role") or "").strip().lower() not in naming.ORCHESTRATOR_ROLES
                    and not n.get("superseded_by")
                ),
                None,
            )
            if reg_match is not None:
                seq_n = int(reg_match.get("seq_num") or 1)
                target = {
                    "index": seq_n,
                    "slug": reg_match.get("slug") or args.workstream,
                    "domain": reg_match.get("domain") or "custom",
                    "title": reg_match.get("topic_summary") or reg_match.get("title") or args.workstream,
                    "model": reg_match.get("model") or "pro",
                    "owned_paths": list(reg_match.get("owned_paths") or []),
                    "read_paths": [],
                    "skills": [],
                    "forbidden_domains": [],
                    "first_step": reg_match.get("topic_summary") or "Continue workstream inside owned_paths.",
                    "notes": "",
                    "target_project_id": reg_match.get("project_id") or state.get("project_id"),
                    "target_workspace": reg_match.get("workspace_path") or state.get("workspace_path"),
                    "target_project_name": reg_match.get("project_name") or state["project_title"],
                    "project_tag": reg_match.get("project_tag") or state.get("project_tag"),
                    "seq_num": seq_n,
                    "seq_label": reg_match.get("seq_label") or f"*{seq_n}",
                    "date_code": reg_match.get("date_code"),
                    "generation": int(reg_match.get("generation") or 1),
                    "chat_id": reg_match.get("chat_id"),
                    "handover_path": reg_match.get("handover_path") or "",
                    "previous_chat_ids": list(reg_match.get("previous_chat_ids") or []),
                }
                state.setdefault("cantieri", []).append(target)
        if target is None:
            raise ValueError(f"Workstream '{args.workstream}' not found in GOD_MODE_STATE.json")

        old_id = target.get("chat_id")
        old_node = reg_nodes_before.get(old_id) or {}
        reuse_child_id = ""
        if old_id:
            sup_c = str(old_node.get("superseded_by") or "").strip()
            if sup_c and (reg_nodes_before.get(sup_c) or {}).get("status") not in ("DONE", "ARCHIVED"):
                reuse_child_id = sup_c
        if not reuse_child_id and old_id:
            last_cr = target.get("last_rollover") if isinstance(target.get("last_rollover"), dict) else {}
            if (
                last_cr.get("to_id") == old_id
                and (time.time() - float(last_cr.get("ts") or 0.0)) < 60.0
                and str(last_cr.get("reason") or "") == reason
            ):
                tr_c = adapters.get_transcript_path(old_id)
                if not (tr_c and os.path.exists(tr_c) and os.path.getsize(tr_c) > 0):
                    reuse_child_id = old_id
        if reuse_child_id:
            print(json.dumps({
                "new_chat_id": reuse_child_id,
                "archived_chat_id": old_id,
                "orchestrator_id": state["orchestrator_id"],
                "project_id": target.get("target_project_id") or state.get("project_id") or "",
                "generation": int(target.get("generation") or 1),
                "model": target.get("model") or "pro",
                "title": target.get("formatted_title"),
                "owned_paths": list(target.get("owned_paths") or []),
                "git_snapshot_included": False,
                "migrated_bridge_messages": 0,
                "reason": reason,
                "idempotent_reuse": True,
            }, ensure_ascii=False))
            return 0

        target["owned_paths"] = hdoc._merge_owned_paths(
            target.get("owned_paths"),
            old_node.get("owned_paths"),
            *[reg_nodes_before.get(pid_old, {}).get("owned_paths") for pid_old in (target.get("previous_chat_ids") or [])],
        )
        handover_path = target.get("handover_path") or os.path.join(state["state_dir"], f"HANDOVER_{target['index']}_{target['slug']}.md")
        hdoc.verify_handover_non_empty(handover_path)

        git_snap = ""
        if target.get("domain") in cfg.HEAVY_CODING_DOMAINS:
            git_snap = hdoc.collect_git_owned_snapshot(
                target.get("target_workspace") or state.get("workspace_path"),
                target.get("owned_paths") or [],
            )

        target["model"] = naming.resolve_rollover_model(old_id, target.get("model"))
        target["generation"] = int(target.get("generation") or 1) + 1
        if old_id and old_id not in (target.get("previous_chat_ids") or []):
            target.setdefault("previous_chat_ids", []).append(old_id)
        planning._spawn_one_cantiere(state, target, git_snapshot=git_snap)
        migrated_info = bridge_locks.migrate_unread_bridge_messages(old_id, target["chat_id"]) if old_id else {"migrated_count": 0}
        target["last_rollover"] = {
            "from_id": old_id,
            "to_id": target["chat_id"],
            "generation": target["generation"],
            "reason": reason,
            "ts": time.time(),
        }
        state["updated_at"] = storage.now_iso()
        storage.save_json_atomic(state_path, state)
        planning._sync_tree_into_global_registry(state)
        hdoc.write_master_map(state)
        notified_grandchildren = _notify_grandchildren_of_parent_change(state, old_id or "", target["chat_id"])
        try:
            adapters.send_notification(
                cfg.BRAND_TITLE,
                f"Rollover {target['slug']} R{target['generation']}",
                f"Opened replacement window ({naming.human_model_label(target['model'])}).",
                priority="normal",
            )
        except Exception:
            pass

        # Archive old_id ONLY as the very final step inside try/except
        archive_warning = None
        if old_id:
            reg_after = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
            unrelinked_gc = _count_unrelinked_active_children(reg_after, old_id)
            if unrelinked_gc:
                archive_warning = (
                    f"Blocked archiving {old_id[:8]} because active descendants remain linked to it: {', '.join(unrelinked_gc)}"
                )
            else:
                old_c_arch_title = naming.format_archived_node_title(
                    (reg_after.get("nodes") or {}).get(old_id) or old_node,
                    (reg_after.get("trees") or {}).get(state.get("root_orchestrator_id") or state.get("orchestrator_id") or ""),
                )
                try:
                    adapters._conv_rpc("UpdateConversation", {
                        "conversationId": old_id,
                        "annotations": {"title": old_c_arch_title, "archived": True, "pinned": False, "conversationGroupId": ""},
                    })
                except Exception as exc:
                    archive_warning = str(exc)

        out_roll = {
            "new_chat_id": target["chat_id"],
            "archived_chat_id": old_id,
            "orchestrator_id": state["orchestrator_id"],
            "project_id": target.get("target_project_id") or state.get("project_id") or "",
            "generation": target["generation"],
            "model": target["model"],
            "title": target.get("formatted_title"),
            "owned_paths": list(target.get("owned_paths") or []),
            "git_snapshot_included": bool(git_snap),
            "migrated_bridge_messages": migrated_info["migrated_count"],
            "notified_grandchildren": notified_grandchildren,
            "reason": reason,
        }
        if archive_warning:
            out_roll["archive_warning"] = archive_warning
        if pid_aligned:
            out_roll["project_id_aligned"] = pid_aligned
        print(json.dumps(out_roll, ensure_ascii=False))
        return 0



def cmd_route(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    pid = (args.project_id or os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip()
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    decision = bridge_locks.route_topic(reg, cid or None, pid or None, args.topic, hop_count=args.hop_count)
    if args.send_bridge and decision.get("decision") == "FORWARD_CROSS_PROJECT":
        msg = bridge_locks.write_bridge_message(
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
    force = bool(getattr(args, "force", False))
    info = {
        "chat_id": cid,
        "archived": False,
        "cross_project": False,
        "tree_closed": False,
        "superseded_orchestrator": False,
    }

    reg_pre = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    nodes_pre = reg_pre.get("nodes") or {}
    node_pre = nodes_pre.get(cid) or {}
    root_pre = node_pre.get("root_chat_id") or cid
    tree_pre = (reg_pre.get("trees") or {}).get(root_pre) or {}
    is_regia_role = str(node_pre.get("role") or "").strip().lower() in naming.ORCHESTRATOR_ROLES
    is_superseded_orch = bool(
        is_regia_role
        and (
            node_pre.get("superseded_by")
            or (tree_pre and tree_pre.get("active_regia_id") and tree_pre.get("active_regia_id") != cid)
            or node_pre.get("status") == "ARCHIVED"
        )
    )

    if is_superseded_orch:
        info["superseded_orchestrator"] = True
        info["root_chat_id"] = root_pre
        info["role"] = node_pre.get("role")
        info["title"] = node_pre.get("title") or cid[:8]
        info["archived"] = True
        print(json.dumps(info, ensure_ascii=False))
        return 0

    if is_regia_role and not force:
        unrelinked_children = _count_unrelinked_active_children(reg_pre, cid)
        if unrelinked_children:
            raise RuntimeError(
                f"Cannot close/archive Orchestrator '{cid[:8]}' while active child chats remain linked to it "
                f"({', '.join(unrelinked_children[:3])}). Re-link or complete them first, or pass --force."
            )
        waiting_children = [
            n for n in nodes_pre.values()
            if n.get("root_chat_id") == root_pre
            and str(n.get("role") or "").strip().lower() not in naming.ORCHESTRATOR_ROLES
            and not n.get("superseded_by")
            and n.get("status") == "WAITING_HUMAN"
        ]
        if waiting_children:
            names = ", ".join(str(n.get("title") or n["chat_id"][:8]) for n in waiting_children[:3])
            raise RuntimeError(
                f"Cannot mark Orchestrator done while child chats remain WAITING_HUMAN ({names}). "
                "Acknowledge/resolve them first or pass --force."
            )

    if not is_regia_role and node_pre.get("status") == "WAITING_HUMAN" and not force:
        nh = node_pre.get("needs_human") or {}
        if not nh.get("ack"):
            raise RuntimeError(
                f"Cannot mark child chat '{node_pre.get('title') or cid[:8]}' DONE while it is still WAITING_HUMAN. "
                "Run 'ack' first or pass --force."
            )

    unread_msgs = bridge_locks.peek_unread_bridge_messages(cid)
    if unread_msgs and not force:
        latest = unread_msgs[-1]
        sender_lbl = str(latest.get("from_chat_id") or "")[:8] or "unknown"
        raise RuntimeError(
            f"Cannot mark '{node_pre.get('title') or cid[:8]}' done: "
            f"{len(unread_msgs)} unread bridge message(s) still pending in inbox (latest from {sender_lbl}). "
            "Read/handle them first or pass --force."
        )

    git_snap = ""
    if node_pre.get("domain") in cfg.HEAVY_CODING_DOMAINS:
        git_snap = hdoc.collect_git_owned_snapshot(node_pre.get("workspace_path"), node_pre.get("owned_paths") or [])
    full_summary = f"{summary}\n{git_snap}" if git_snap else summary

    def _mutate(reg: dict) -> dict:
        nodes = reg.setdefault("nodes", {})
        node = nodes.get(cid)
        if not node:
            return reg
        is_archiving_child = bool(args.archive and str(node.get("role") or "").strip().lower() not in naming.ORCHESTRATOR_ROLES)
        node["status"] = "ARCHIVED" if is_archiving_child else "DONE"
        if is_archiving_child:
            node.setdefault("original_title", node.get("title") or "")
            node["title"] = naming.format_archived_node_title(
                node, (reg.get("trees") or {}).get(node.get("root_chat_id") or cid)
            )
            node["group_id"] = ""
        p_cid = str(node.get("parent_chat_id") or "").strip()
        if p_cid and isinstance(nodes.get(p_cid), dict) and cid in (nodes[p_cid].get("children_ids") or []):
            nodes[p_cid]["children_ids"] = [x for x in nodes[p_cid]["children_ids"] if x != cid]
        if node.get("needs_human"):
            node["needs_human"]["ack"] = True
            node["needs_human"]["acked_at"] = storage.now_iso()
            node["needs_human"]["acked_ts"] = time.time()
        node.pop("pending_callbacks", None)
        node.pop("pending_callback", None)
        node["done_summary"] = full_summary
        node["updated_at"] = storage.now_iso()
        root_id = node.get("root_chat_id") or cid
        info["root_chat_id"] = root_id
        tree = (reg.get("trees") or {}).get(root_id)
        if tree:
            locks = tree.setdefault("locks", {})
            for k in [lk for lk, lv in locks.items() if lv.get("holder_chat_id") == cid]:
                locks.pop(k, None)
            if node.get("domain") in cfg.HEAVY_CODING_DOMAINS:
                tree["integration_verified_at"] = None
            regia_id = tree.get("active_regia_id") or root_id
            regia_node = nodes.get(regia_id) or {}
            info["regia_id"] = regia_id
            info["regia_project_id"] = regia_node.get("project_id") or ""
            info["regia_dormant"] = bool(regia_node.get("dormant_after_restart"))
            info["group_id"] = tree.get("group_id") or ""
            info["cross_project"] = bool(
                node.get("project_id") and regia_node.get("project_id") and node["project_id"] != regia_node["project_id"]
            )
        info["title"] = node.get("title") or cid[:8]
        info["role"] = node.get("role")
        info["project_id"] = node.get("project_id") or ""
        return reg

    storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)

    if str(info.get("role") or "").strip().lower() in naming.ORCHESTRATOR_ROLES and info.get("root_chat_id"):
        close_res = tree_registry.close_tree_in_registry(info["root_chat_id"], archive_now=False, force=force)
        info["tree_closed"] = close_res.get("closed", False)
        if close_res.get("preserved_waiting_human"):
            info["preserved_waiting_human"] = close_res["preserved_waiting_human"]

    if args.archive and str(info.get("role") or "").strip().lower() not in naming.ORCHESTRATOR_ROLES:
        try:
            adapters._conv_rpc("UpdateConversation", {
                "conversationId": cid,
                "annotations": {"title": info["title"], "archived": True, "pinned": False, "conversationGroupId": ""},
            })
            info["archived"] = True
        except Exception as exc:
            info["archive_warning"] = str(exc)

    if info.get("cross_project") and info.get("regia_id"):
        bridge_locks.write_bridge_message(
            from_chat_id=cid,
            from_project_id=info.get("project_id") or "",
            to_chat_id=info["regia_id"],
            to_project_id=info.get("regia_project_id") or "",
            kind="REPORT",
            summary=f"Completed: {summary} (conversation://{cid})",
            group_id=info.get("group_id"),
            hop_count=0,
        )
        adapters.send_notification(
            cfg.BRAND_TITLE,
            f"Completed: {info.get('title', cid[:8])}",
            summary,
            priority="normal",
        )

    elif info.get("regia_dormant") and info.get("regia_id") and str(info.get("role") or "").strip().lower() not in naming.ORCHESTRATOR_ROLES:
        ok, _ = adapters.send_notification(
            cfg.BRAND_TITLE,
            f"Completed (Orchestrator dormant): {info.get('title', cid[:8])}",
            summary,
            priority="critical",
        )
        info["notified_dormant_regia"] = ok

    print(json.dumps(info, ensure_ascii=False))
    return 0



def cmd_close_tree(args: argparse.Namespace) -> int:
    res = tree_registry.close_tree_in_registry(
        args.root_id.strip(),
        archive_now=args.archive_now,
        force=bool(getattr(args, "force", False)),
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0



def cmd_gc(args: argparse.Namespace) -> int:
    archived = tree_registry.gc_closed_trees(max_age_seconds=int(args.max_age_hours * 3600))
    print(json.dumps({"archived_count": len(archived), "archived_paths": archived}, ensure_ascii=False))
    return 0



def cmd_verify_integration(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    root_id = args.root_id or ((reg.get("nodes") or {}).get(cid) or {}).get("root_chat_id")
    if not root_id:
        raise ValueError("Pass --root-id or run inside a registered Matrioska chat.")

    pending_coding = []
    for n in (reg.get("nodes") or {}).values():
        if n.get("root_chat_id") != root_id or str(n.get("role") or "").strip().lower() in naming.ORCHESTRATOR_ROLES:
            continue
        if n.get("domain") in cfg.HEAVY_CODING_DOMAINS and n.get("status") not in ("DONE", "ARCHIVED"):
            pending_coding.append({"chat_id": n["chat_id"], "title": n.get("title"), "status": n.get("status")})
    if pending_coding and not args.allow_pending:
        raise RuntimeError(f"Cannot verify integration: coding child chats still open: {pending_coding}")

    cmd_result = None
    if args.command:
        ws = ((reg.get("trees") or {}).get(root_id) or {}).get("workspace_path") or os.getcwd()
        res = _subproc_run(args.command, shell=True, cwd=ws, capture_output=True, text=True, timeout=300)
        cmd_result = {"returncode": res.returncode, "stdout_tail": res.stdout[-400:], "stderr_tail": res.stderr[-400:]}
        if res.returncode != 0:
            raise RuntimeError(f"Integration command failed (exit {res.returncode}): {res.stderr[-300:] or res.stdout[-300:]}")

    ts = storage.now_iso()

    def _mutate(cur: dict) -> dict:
        t = (cur.get("trees") or {}).get(root_id)
        if t:
            t["integration_verified_at"] = ts
            t["integration_note"] = args.note or args.command or "manual_verified"
        return cur

    storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    print(json.dumps({
        "status": "INTEGRATION_VERIFIED",
        "root_chat_id": root_id,
        "integration_verified_at": ts,
        "command_result": cmd_result,
    }, ensure_ascii=False))
    return 0

