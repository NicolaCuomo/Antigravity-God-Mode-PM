#!/usr/bin/env python3
"""Alerts, bridge messaging, resource locks, active-links, doctor/bootstrap, and local setup."""

import argparse
import contextlib
import io
import json
import os
import time

import security_audit as audit_lib
from gm_core import adapters
from gm_core import alerts_spool
from gm_core import bridge_locks
from gm_core import config as cfg
from gm_core import handover_docs as hdoc
from gm_core import naming
from gm_core import orchestrator_ops as ops
from gm_core import orchestrator_planning as planning
from gm_core import storage
from gm_core import tree_registry
from gm_core.doctor import (
    cmd_access_record as _gm_cmd_access_record,
    cmd_access_status as _gm_cmd_access_status,
    cmd_doctor as _gm_cmd_doctor,
    detect_bootstrap_spec,
)


def _reg_view():
    import god_mode_registry as reg_mod
    return reg_mod


def cmd_alert(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not cid:
        raise ValueError("Pass --chat-id or set ANTIGRAVITY_CONVERSATION_ID.")
    res = alerts_spool.record_alert_in_registry(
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
                node["needs_human"]["acked_at"] = storage.now_iso()
                node["needs_human"]["acked_ts"] = time.time()
            if node.get("status") == "WAITING_HUMAN":
                node["status"] = "ACTIVE"
            node["updated_at"] = storage.now_iso()
        return reg

    storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    print(json.dumps({"status": "ACKED", "chat_id": cid}, ensure_ascii=False))
    return 0



def _resolve_active_recipient(reg: dict, raw_to_id: str) -> tuple[str, dict, str]:
    """Follows superseded_by chain to active recipient; raises ValueError if target is permanently archived with no successor."""
    nodes = reg.get("nodes") or {}
    trees = reg.get("trees") or {}
    entities = reg.get("entities") or {}
    orig_node = nodes.get(raw_to_id)
    if not isinstance(orig_node, dict):
        return raw_to_id, {}, ""

    is_retired = bool(
        orig_node.get("superseded_by")
        or str(orig_node.get("status") or "").upper() in ("ARCHIVED", "DONE", "CLOSED")
    )
    if not is_retired:
        return raw_to_id, orig_node, ""

    cur = str(orig_node.get("superseded_by") or "").strip()
    visited = {raw_to_id}
    while cur and cur not in visited:
        visited.add(cur)
        cn = nodes.get(cur)
        if not isinstance(cn, dict):
            break
        if not cn.get("superseded_by") and str(cn.get("status") or "").upper() not in ("ARCHIVED", "DONE", "CLOSED"):
            return cur, cn, raw_to_id
        cur = str(cn.get("superseded_by") or "").strip()

    role_low = str(orig_node.get("role") or "").strip().lower()
    if role_low in naming.ORCHESTRATOR_ROLES:
        r_id = str(orig_node.get("root_chat_id") or raw_to_id).strip()
        tr = trees.get(r_id) or {}
        aid = str(tr.get("active_regia_id") or "").strip()
        an = nodes.get(aid) if aid else None
        if aid and aid != raw_to_id and tr.get("status") != "CLOSED" and isinstance(an, dict):
            if not an.get("superseded_by") and str(an.get("status") or "").upper() not in ("ARCHIVED", "DONE", "CLOSED"):
                return aid, an, raw_to_id
    elif role_low in naming.DIRECTOR_ROLES:
        eid = str(orig_node.get("entity_id") or "").strip()
        ent = entities.get(eid) or {}
        did = str(ent.get("director_chat_id") or "").strip()
        dn = nodes.get(did) if did else None
        if did and did != raw_to_id and isinstance(dn, dict):
            if not dn.get("superseded_by") and str(dn.get("status") or "").upper() not in ("ARCHIVED", "DONE", "CLOSED"):
                return did, dn, raw_to_id

    raise ValueError(
        f"Target chat '{raw_to_id}' is permanently archived/closed and disconnected from updates (no active successor)."
    )


_CALLBACK_TRIGGER_KINDS = frozenset({"DIRECTIVE", "HANDOFF", "URGENT_DIRECTIVE"})
_CALLBACK_REPLY_KINDS = frozenset({"REPORT", "STATUS_UPDATE", "RELEASE_DONE", "DONE", "ACK"})


def _resolve_node_entity_id_zero_leak(reg: dict, chat_id: str, node: dict) -> str:
    """Resolves the Company Entity ID owning chat_id/node using ONLY direct links or canonical repo_key (never project_id)."""
    if not isinstance(reg, dict) or not chat_id:
        return ""
    direct_eid = str((node or {}).get("entity_id") or "").strip()
    if direct_eid:
        return direct_eid
    entities = reg.get("entities") or {}
    for eid, ent in entities.items():
        if not isinstance(ent, dict):
            continue
        if chat_id == str(ent.get("director_chat_id") or "").strip() or chat_id in (ent.get("previous_director_ids") or []):
            return eid
    trees = reg.get("trees") or {}
    root_id = str((node or {}).get("root_chat_id") or chat_id).strip()
    tree = trees.get(root_id) if isinstance(trees.get(root_id), dict) else {}
    tree_eid = str(tree.get("entity_id") or "").strip()
    if tree_eid:
        return tree_eid
    from gm_core import entity_director as _ed
    matched = _ed._match_entity_for_tree(reg, root_id, tree or {"workspace_path": (node or {}).get("workspace_path") or ""})
    return str(matched or "").strip()


def _enforce_zero_leak_bridge_target(reg: dict, from_id: str, from_node: dict, to_id: str, to_node: dict) -> None:
    """Blocks cross-entity/cross-tier bridge-send violations while suggesting the sender's OWN Company Director (Zero-Leak)."""
    if not isinstance(reg, dict) or not to_node:
        return
    entities = reg.get("entities") or {}
    if not entities:
        return
    from_eid = _resolve_node_entity_id_zero_leak(reg, from_id, from_node)
    to_eid = _resolve_node_entity_id_zero_leak(reg, to_id, to_node)
    if not to_eid or from_eid == to_eid:
        return

    to_role = str(to_node.get("role") or "").strip().lower()
    to_ent = entities.get(to_eid) if isinstance(entities.get(to_eid), dict) else {}
    from_ent = entities.get(from_eid) if (from_eid and isinstance(entities.get(from_eid), dict)) else {}
    to_tier = str(to_ent.get("isolation_tier") or "internal_platform")
    from_tier = str(from_ent.get("isolation_tier") or "internal_platform") if from_eid else ""

    is_wrong_director = to_role in naming.DIRECTOR_ROLES
    tiers_pair = {from_tier, to_tier} if from_eid else set()
    is_cross_tier_violation = bool(
        from_eid
        and (
            ("public_oss" in tiers_pair and "enterprise_client" in tiers_pair)
            or "enterprise_client" in tiers_pair
        )
    )
    if not (is_wrong_director or is_cross_tier_violation):
        return

    nodes = reg.get("nodes") or {}
    if from_eid and from_ent:
        own_name = str(from_ent.get("entity_name") or from_eid).strip()
        own_dir_id = str(from_ent.get("director_chat_id") or "").strip()
        own_dir_node = nodes.get(own_dir_id) if own_dir_id else None
        if own_dir_id and isinstance(own_dir_node, dict) and own_dir_node.get("status") not in ("ARCHIVED", "DONE", "CLOSED"):
            own_dir_title = str(own_dir_node.get("title") or own_name).strip()
            raise ValueError(
                f"Zero-Leak boundary: target chat '{to_id}' belongs to a different Company Entity/isolation tier. "
                f"Your own entity ('{from_eid}' — {own_name}) Company Director is "
                f"[{_safe_md_link_label(own_dir_title)}](conversation://{own_dir_id}) (director_chat_id='{own_dir_id}'). "
                f"Send your message with '--to {own_dir_id}' instead."
            )
        raise ValueError(
            f"Zero-Leak boundary: target chat '{to_id}' belongs to a different Company Entity/isolation tier. "
            f"Your own entity ('{from_eid}' — {own_name}) currently has no active director_chat_id assigned "
            f"(run 'god_mode.py director-init --entity-id {from_eid}')."
        )
    raise ValueError(
        f"Zero-Leak boundary: target chat '{to_id}' belongs to a protected Company Entity/isolation tier "
        f"and your workspace is not attached to any Company Director yet."
    )


def cmd_bridge_send(args: argparse.Namespace) -> int:
    from_id = (args.from_chat or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not from_id or not args.to_chat:
        raise ValueError("Both --from and --to are required.")
    raw_to_id = args.to_chat.strip()
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    from_node = (reg.get("nodes") or {}).get(from_id) or {}
    to_id, to_node, redirected_from = _resolve_active_recipient(reg, raw_to_id)
    _enforce_zero_leak_bridge_target(reg, from_id, from_node, to_id, to_node)
    kind_clean = str(args.kind or "REPORT").strip().upper()
    rg_meta: dict | None = None
    if kind_clean == "DEPLOY_REQUEST" or any(
        getattr(args, attr, None)
        for attr in ("fe_signoff", "be_signoff", "single_owner_ack", "e2e_prod_matrix")
    ):
        from gm_core import deploy as _deploy_mod
        rg_meta = _deploy_mod.validate_hard_release_gatekeeper(
            fe_signoff=getattr(args, "fe_signoff", None),
            be_signoff=getattr(args, "be_signoff", None),
            single_owner_ack=getattr(args, "single_owner_ack", None),
            e2e_prod_matrix=getattr(args, "e2e_prod_matrix", None),
        )
    env_cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    env_pid = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    if args.from_chat and from_node.get("project_id") and (not env_cid or from_id != env_cid):
        from_pid = str(from_node.get("project_id") or "")
    else:
        from_pid = env_pid or str(from_node.get("project_id") or "")
    to_pid = str(to_node.get("project_id") or "")
    msg = bridge_locks.write_bridge_message(
        from_chat_id=from_id,
        from_project_id=from_pid,
        to_chat_id=to_id,
        to_project_id=to_pid,
        kind=args.kind,
        summary=args.summary,
        artifact_paths=args.artifacts,
        group_id=from_node.get("group_id") or to_node.get("group_id"),
        hop_count=args.hop_count,
        deploy_env=getattr(args, "deploy_env", None),
        ports_manifest=getattr(args, "ports_manifest", None),
        deploy_order=getattr(args, "deploy_order", None),
        release_gatekeeper=rg_meta,
    )
    same_project = bool(from_pid and to_pid and from_pid == to_pid)
    to_title = str(to_node.get("title") or to_id[:8]).strip()
    wakeup_link = f"[{_safe_md_link_label(to_title)}](conversation://{to_id})"
    act = bridge_locks.evaluate_chat_activity(
        to_node or {"chat_id": to_id, "project_id": to_pid, "status": "ACTIVE"},
        caller_project_id=from_pid,
        caller_workspace=str(from_node.get("workspace_path") or ""),
    )
    msg["same_project"] = same_project
    if redirected_from:
        msg["redirected_from_chat_id"] = redirected_from

    kind_up = str(args.kind or "REPORT").strip().upper()
    hop_val = int(getattr(args, "hop_count", 0) or 0)
    is_reply_kind = kind_up in _CALLBACK_REPLY_KINDS
    should_fulfill_cb = is_reply_kind or hop_val >= 1
    should_register_cb = (
        hop_val == 0
        and not is_reply_kind
        and from_id != to_id
        and (kind_up in _CALLBACK_TRIGGER_KINDS or bool(getattr(args, "expect_reply", False)))
    )
    cb_holder = {"registered": False, "fulfilled": False}
    if (should_fulfill_cb or should_register_cb) and not msg.get("blocked_by_circuit_breaker"):
        def _mutate_callbacks(cur_reg: dict) -> dict:
            c_nodes = cur_reg.get("nodes") or {}
            if should_fulfill_cb and isinstance(c_nodes.get(from_id), dict):
                fn = c_nodes[from_id]
                cbs = fn.get("pending_callbacks")
                if isinstance(cbs, dict) and cbs:
                    removed = False
                    for cand_k in list(cbs.keys()):
                        if cand_k in (to_id, raw_to_id):
                            cbs.pop(cand_k, None)
                            removed = True
                    if not removed and len(cbs) == 1:
                        only_k = next(iter(cbs.keys()))
                        resolved_only, _, _ = _resolve_active_recipient(cur_reg, only_k) if only_k in c_nodes else (only_k, {}, "")
                        if resolved_only in (to_id, raw_to_id):
                            cbs.pop(only_k, None)
                            removed = True
                    if removed:
                        fn["pending_callback"] = next(iter(cbs.values()), None)
                        fn["updated_at"] = storage.now_iso()
                        cb_holder["fulfilled"] = True
            if should_register_cb and isinstance(c_nodes.get(to_id), dict):
                tn = c_nodes[to_id]
                cbs_to = tn.get("pending_callbacks")
                if not isinstance(cbs_to, dict):
                    cbs_to = {}
                    tn["pending_callbacks"] = cbs_to
                cb_entry = {
                    "reply_to_chat_id": from_id,
                    "reply_to_title": str(from_node.get("title") or from_id[:8]).strip(),
                    "reply_to_project_id": from_pid,
                    "message_id": msg.get("id"),
                    "kind": kind_up,
                    "summary": str(args.summary or "").strip()[:180],
                    "created_at": msg.get("created_at") or storage.now_iso(),
                    "created_ts": time.time(),
                }
                cbs_to[from_id] = cb_entry
                tn["pending_callback"] = next(iter(cbs_to.values()), None)
                tn["updated_at"] = storage.now_iso()
                cb_holder["registered"] = True
            return cur_reg

        try:
            storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate_callbacks)
        except PermissionError:
            pass
    msg["callback_registered"] = cb_holder["registered"]
    msg["callback_fulfilled"] = cb_holder["fulfilled"]
    msg["can_use_send_message"] = same_project
    msg["wakeup_required"] = not same_project
    msg["wakeup_link"] = wakeup_link
    msg["execution_state"] = act["execution_state"]
    if same_project:
        msg["delivery_mode"] = "bridge_queued_call_send_message_now"
        msg["is_dormant"] = False
        safe_sum = str(args.summary or "").replace("'", "\\'")
        msg["immediate_action"] = (
            f"CALL send_message(Recipient='{to_id}', Message='{safe_sum}') NOW to deliver and wake up the chat live"
        )
    else:
        msg["delivery_mode"] = "bridge_on_next_turn"
        msg["is_dormant"] = True
        if act["dormant_reason"]:
            msg["dormant_reason"] = act["dormant_reason"]
        msg["dormant_warning"] = (
            "Attenzione: questa chat ha finito/è dormiente e non risponderà da sola finché non la apri o le mandi un nuovo messaggio."
            if cfg.DEFAULT_LANGUAGE == "it"
            else "Warning: this target chat finished its turn or is dormant/cross-workspace and will not reply until reopened or messaged directly."
        )
        msg["wakeup_hint"] = (
            "Cross-project chat: message queued on the bridge and injected on the next turn. "
            "To wake it up now, open the link and reply 'continue', or run 'rollover --workstream <slug> --align-project' "
            "if it belongs to the same project as the Orchestrator."
        )
    is_dormant_regia = bool(str(to_node.get("role") or "").strip().lower() in naming.ORCHESTRATOR_ROLES and msg["is_dormant"])
    should_notify = bool(getattr(args, "notify", False) or is_dormant_regia)
    if should_notify and not getattr(args, "no_notify", False):
        title_pfx = "Dormant Orchestrator" if is_dormant_regia else "Wakeup needed"
        ok, err = adapters.send_notification(
            cfg.BRAND_TITLE,
            f"{title_pfx}: {to_title}",
            args.summary[:180],
            priority="critical" if is_dormant_regia else "normal",
        )
        msg["notified"] = ok
        if is_dormant_regia:
            msg["auto_notified_dormant_regia"] = ok
        if err:
            msg["notify_error"] = err
    print(json.dumps(msg, ensure_ascii=False))
    return 0



def cmd_bridge_read(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not cid:
        raise ValueError("Pass --chat-id or set ANTIGRAVITY_CONVERSATION_ID.")
    msgs = bridge_locks.pop_unread_bridge_messages(cid)
    print(json.dumps({"chat_id": cid, "count": len(msgs), "messages": msgs}, ensure_ascii=False))
    return 0



def cmd_discover_projects(args: argparse.Namespace) -> int:
    resp = adapters._conv_rpc("ListConversations", {"pageSize": 100, "includeArchived": True})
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

    pmap = storage.read_json_safe(cfg.PROJECTS_MAP_PATH, storage.empty_projects_map())
    for pid, info in projects.items():
        known_ws = ((pmap.get("projects") or {}).get(pid) or {}).get("workspaces") or []
        info["workspaces"] = known_ws
    print(json.dumps({"projects": list(projects.values()), "mapped_workspaces": pmap.get("workspaces") or {}}, ensure_ascii=False, indent=2))
    return 0



def cmd_lock(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    node = (reg.get("nodes") or {}).get(cid) or {}
    root_id = args.root_id or node.get("root_chat_id")
    if not root_id:
        raise ValueError("Pass --root-id or run inside a registered Matrioska chat.")
    if args.action == "status":
        locks = ((reg.get("trees") or {}).get(root_id) or {}).get("locks") or {}
        print(json.dumps({"root_chat_id": root_id, "locks": locks}, ensure_ascii=False))
        return 0
    locks = bridge_locks.manage_resource_lock(
        root_id, args.resource, args.action, cid or "manual",
        title=node.get("title") or "", ttl_seconds=args.ttl,
    )
    print(json.dumps({"root_chat_id": root_id, "locks": locks}, ensure_ascii=False))
    return 0



def cmd_force_unlock(args: argparse.Namespace) -> int:
    cid = (args.chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "manual").strip()
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    root_id = args.root_id or ((reg.get("nodes") or {}).get(cid) or {}).get("root_chat_id")
    if not root_id:
        raise ValueError("Pass --root-id for force-unlock.")
    locks = bridge_locks.manage_resource_lock(root_id, args.resource, "force_unlock", cid)
    print(json.dumps({"status": "UNLOCKED", "root_chat_id": root_id, "resource": args.resource, "locks": locks}, ensure_ascii=False))
    return 0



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



def _collect_active_links_for_tree(
    reg: dict,
    cid: str,
    *,
    include_self: bool,
    include_done: bool,
    live_titles: bool,
    status_map: dict[str, str],
    title_updates: dict[str, str],
    archived_in_ide: set[str],
    caller_project_id: str = "",
    caller_workspace: str = "",
) -> tuple[dict | None, list[dict], list[str]]:
    if include_done:
        tree, all_nodes = tree_registry.get_tree_for_chat(reg, cid, include_archive=False)
        active_nodes = [
            n for n in all_nodes
            if (include_self or n.get("chat_id") != cid)
        ] if tree else []
    else:
        tree, active_nodes = tree_registry.get_active_nodes_for_chat(reg, cid, exclude_self=not include_self)

    max_c = int((tree or {}).get("max_compacts") or 3)
    items: list[dict] = []
    md_lines: list[str] = []

    for n in active_nodes:
        nid = str(n.get("chat_id") or "")
        if not nid:
            continue
        title = str(n.get("title") or nid[:8]).strip()
        title_source = str(n.get("title_source") or "registry")
        live_info = None

        if live_titles:
            live_info = adapters._resolve_live_conversation_info(nid)
            if live_info:
                if live_info.get("archived"):
                    archived_in_ide.add(nid)
                    continue
                if live_info.get("title"):
                    title = live_info["title"]
                    title_source = "antigravity_live"
                    if title != n.get("title"):
                        title_updates[nid] = title

        transcript = adapters.get_transcript_path(nid)
        comp = int(n.get("compactions") or 0)
        pct = n.get("memory_pct")
        if os.path.exists(transcript):
            try:
                m = planning.compute_memory_metrics(
                    transcript,
                    cfg.COMPACTION_THRESHOLD,
                    system_estimate=cfg.SYSTEM_PROMPT_ESTIMATE,
                )
                comp = int(m.get("compactions") or 0)
                pct = m.get("pct")
            except Exception:
                pass

        act = bridge_locks.evaluate_chat_activity(
            n,
            live_info=live_info,
            caller_project_id=caller_project_id,
            caller_workspace=caller_workspace,
        )
        status_raw = str(n.get("status") or "ACTIVE")
        status_lbl = status_map.get(status_raw, status_map["ACTIVE"])
        if status_raw == "ACTIVE" and act["is_dormant"]:
            if cfg.DEFAULT_LANGUAGE == "it":
                if act["dormant_reason"] == "dormant_after_restart":
                    status_lbl = "dormiente dopo riavvio IDE - va riaperta"
                elif act["dormant_reason"] == "run_state_idle":
                    status_lbl = "in pausa dopo fine turno"
                elif act["execution_state"] == "cross_workspace":
                    status_lbl = "altro progetto - dormiente"
                else:
                    status_lbl = "dormiente - va riaperta"
            else:
                if act["dormant_reason"] == "dormant_after_restart":
                    status_lbl = "dormant after server restart - reopen needed"
                elif act["dormant_reason"] == "run_state_idle":
                    status_lbl = "paused after turn end"
                elif act["execution_state"] == "cross_workspace":
                    status_lbl = "cross-workspace - dormant"
                else:
                    status_lbl = "dormant - reopen needed"

        emoji = naming.status_emoji(status_raw)
        label = _safe_md_link_label(title)
        md_link = f"[{label}](conversation://{nid})"
        line = f"- {emoji} {md_link} (Compact {comp}/{max_c}, {status_lbl})"
        md_lines.append(line)
        items.append({
            "chat_id": nid,
            "title": title,
            "title_source": title_source,
            "role": n.get("role"),
            "domain": n.get("domain"),
            "seq_label": n.get("seq_label"),
            "status": status_raw,
            "status_label": status_lbl,
            "status_emoji": emoji,
            "execution_state": act["execution_state"],
            "run_state": act["run_state"],
            "is_dormant": act["is_dormant"],
            "dormant_reason": act["dormant_reason"],
            "unread_bridge_count": act["unread_bridge_count"],
            "transcript_age_seconds": act["transcript_age_seconds"],
            "compactions": comp,
            "max_compacts": max_c,
            "memory_pct": pct,
            "markdown_link": md_link,
            "markdown_line": line,
        })
    return tree, items, md_lines



def cmd_active_links(args: argparse.Namespace) -> int:
    """Returns ONLY active chats formatted as native Markdown links [Title](conversation://<id>)."""
    try:
        alerts_spool.drain_spooled_alerts()
    except Exception:
        pass
    try:
        adapters.sync_server_session_restart()
    except Exception:
        pass

    state_dirs_hint: list[str] = []
    cid = (getattr(args, "chat_id", None) or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if getattr(args, "state_dir", None):
        state_dirs_hint.append(args.state_dir)
        _, st_loaded = storage.load_state(args.state_dir)
        try:
            planning._sync_tree_into_global_registry(st_loaded)
        except PermissionError:
            pass
        if not cid:
            cid = str(st_loaded.get("orchestrator_id") or "").strip()

    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    live_titles = bool(getattr(args, "live_titles", False) or getattr(args, "live_api", False))
    include_done = bool(getattr(args, "include_done", False) or getattr(args, "include_closed", False))

    if cfg.DEFAULT_LANGUAGE == "it":
        status_map = {"ACTIVE": "attiva", "WAITING_HUMAN": "in attesa di conferma", "BLOCKED": "bloccata", "DONE": "completata", "ARCHIVED": "completata"}
        empty_msg = "Nessuna altra chat attiva in questo momento."
    else:
        status_map = {"ACTIVE": "active", "WAITING_HUMAN": "waiting for human", "BLOCKED": "blocked", "DONE": "completed", "ARCHIVED": "completed"}
        empty_msg = "No other active chats right now."

    title_updates: dict[str, str] = {}
    archived_in_ide: set[str] = set()
    caller_node = (reg.get("nodes") or {}).get(cid) or {}
    caller_pid = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip() or str(caller_node.get("project_id") or "")
    caller_ws = str(caller_node.get("workspace_path") or "")

    if getattr(args, "all", False):
        all_items: list[dict] = []
        all_md_lines: list[str] = []
        seen_cids: set[str] = set()
        for root_id, t_meta in (reg.get("trees") or {}).items():
            if t_meta.get("status") == "CLOSED" and not getattr(args, "include_closed", False):
                continue
            target_cid = t_meta.get("active_regia_id") or root_id
            if t_meta.get("state_dir"):
                state_dirs_hint.append(t_meta["state_dir"])
            _, t_items, t_lines = _collect_active_links_for_tree(
                reg, target_cid,
                include_self=True if args.include_self else False,
                include_done=include_done,
                live_titles=live_titles,
                status_map=status_map,
                title_updates=title_updates,
                archived_in_ide=archived_in_ide,
                caller_project_id=caller_pid,
                caller_workspace=caller_ws,
            )
            for item, line in zip(t_items, t_lines):
                item_cid = item["chat_id"]
                if item_cid in seen_cids:
                    continue
                seen_cids.add(item_cid)
                all_items.append(item)
                all_md_lines.append(line)
        _, map_synced = ops._sync_live_titles_and_map(title_updates, archived_in_ide, state_dirs_hint)
        if args.json:
            print(json.dumps({
                "all": True,
                "count": len(all_items),
                "synced_live_titles": len(title_updates),
                "auto_archived": sorted(archived_in_ide),
                "map_synced": map_synced,
                "items": all_items,
                "markdown": "\n".join(all_md_lines),
            }, ensure_ascii=False, indent=2))
        else:
            print("\n".join(all_md_lines) if all_md_lines else empty_msg)
        return 0

    if not cid:
        raise ValueError("Pass --chat-id, --state-dir, --all, or set ANTIGRAVITY_CONVERSATION_ID.")

    tree, items, md_lines = _collect_active_links_for_tree(
        reg, cid,
        include_self=bool(args.include_self),
        include_done=include_done,
        live_titles=live_titles,
        status_map=status_map,
        title_updates=title_updates,
        archived_in_ide=archived_in_ide,
        caller_project_id=caller_pid,
        caller_workspace=caller_ws,
    )
    if tree and tree.get("state_dir"):
        state_dirs_hint.append(tree["state_dir"])

    map_synced = False
    if title_updates or archived_in_ide or (live_titles and state_dirs_hint):
        _, map_synced = ops._sync_live_titles_and_map(title_updates, archived_in_ide, state_dirs_hint)

    peer_ctx = None
    is_regia_caller = (not caller_node) or str(caller_node.get("role") or "").strip().lower() in naming.ORCHESTRATOR_ROLES
    if tree and tree.get("entity_id") and is_regia_caller:
        from gm_core.entity_director import get_entity_peer_context
        peer_ctx = get_entity_peer_context(reg, tree["root_chat_id"])
        if peer_ctx:
            existing_ids = {it["chat_id"] for it in items}
            if peer_ctx.get("director"):
                d = peer_ctx["director"]
                d_lbl = _safe_md_link_label(d["title"])
                d_link = f"[{d_lbl}](conversation://{d['chat_id']})"
                d_line = f"- {d['status_emoji']} {d_link} (Company Director)"
                md_lines.append(d_line)
                if d["chat_id"] not in existing_ids:
                    existing_ids.add(d["chat_id"])
                    items.append({
                        "chat_id": d["chat_id"],
                        "title": d["title"],
                        "title_source": "registry",
                        "role": "director",
                        "relation": "director",
                        "seq_label": "**D",
                        "status": d["status"],
                        "status_emoji": d["status_emoji"],
                        "markdown_link": d_link,
                        "markdown_line": d_line,
                    })
            for sr in peer_ctx.get("sister_regie") or []:
                s_lbl = _safe_md_link_label(sr["title"])
                s_link = f"[{s_lbl}](conversation://{sr['chat_id']})"
                s_line = f"- {sr['status_emoji']} {s_link} (Sister Orchestrator)"
                md_lines.append(s_line)
                if sr["chat_id"] not in existing_ids:
                    existing_ids.add(sr["chat_id"])
                    items.append({
                        "chat_id": sr["chat_id"],
                        "root_chat_id": sr["root_chat_id"],
                        "title": sr["title"],
                        "title_source": "registry",
                        "role": "regia",
                        "relation": "sister_regia",
                        "seq_label": "*0",
                        "status": sr["status"],
                        "status_emoji": sr["status_emoji"],
                        "markdown_link": s_link,
                        "markdown_line": s_line,
                    })
            for cv in peer_ctx.get("open_convoys") or []:
                step_sfx = f" — {cv['step_note']}" if cv.get("step_note") else ""
                md_lines.append(f"- 🟢 Convoy {cv['convoy_id']} [{cv['status']}]: {cv['title']}{step_sfx}")

    if args.json:
        out_payload = {
            "chat_id": cid,
            "root_chat_id": (tree or {}).get("root_chat_id"),
            "count": len(items),
            "synced_live_titles": len(title_updates),
            "auto_archived": sorted(archived_in_ide),
            "map_synced": map_synced,
            "items": items,
            "markdown": "\n".join(md_lines),
        }
        if peer_ctx is not None:
            out_payload["entity_id"] = peer_ctx["entity_id"]
            out_payload["director"] = peer_ctx.get("director")
            out_payload["sister_regie"] = peer_ctx.get("sister_regie") or []
            out_payload["open_convoys"] = peer_ctx.get("open_convoys") or []
        print(json.dumps(out_payload, ensure_ascii=False, indent=2))
    else:
        print("\n".join(md_lines) if md_lines else empty_msg)
    return 0



def cmd_doctor(args: argparse.Namespace) -> int:
    return _gm_cmd_doctor(args, _reg_view())


def cmd_access_record(args: argparse.Namespace) -> int:
    return _gm_cmd_access_record(args, _reg_view(), audit_lib)


def cmd_access_status(args: argparse.Namespace) -> int:
    return _gm_cmd_access_status(args, _reg_view())


def cmd_bootstrap(args: argparse.Namespace) -> int:
    info = detect_bootstrap_spec(
        args.workspace or os.getcwd(),
        _reg_view(),
        project_title=getattr(args, "project_title", None),
        project_type=getattr(args, "project_type", None),
    )
    proj_slug = naming.sanitize_slug(info["project_title"])
    state_dir = os.path.abspath(
        os.path.expanduser(args.state_dir)
        if getattr(args, "state_dir", None)
        else os.path.join(cfg.RUNTIME_DIR, "projects", proj_slug)
    )
    spec_path = os.path.abspath(
        os.path.expanduser(args.out)
        if getattr(args, "out", None)
        else os.path.join(state_dir, "spec.json")
    )

    if not getattr(args, "apply", False):
        out = {
            "status": "DRY_RUN_PREVIEW",
            **info,
            "proposed_state_dir": state_dir,
            "proposed_spec_path": spec_path,
        }
        if getattr(args, "json", False):
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(f"Bootstrap preview for '{info['project_title']}' ({info['project_type']}, mode={info['recommended_env_mode']}):")
            for w in info["spec"]["workstreams"]:
                print(f"  - {w['slug']} [{w['domain']}]: {w['owned_paths']}")
            print(f"Run with '--apply --state-dir \"{state_dir}\"' to write spec.json and prepare state.")
        return 0

    storage.save_json_atomic(spec_path, info["spec"])
    orch_id = (getattr(args, "orchestrator_id", None) or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    state_file = os.path.join(state_dir, "GOD_MODE_STATE.json")
    planned = False
    if not os.path.isfile(state_file) and orch_id:
        init_ns = argparse.Namespace(
            state_dir=state_dir,
            project_title=info["project_title"],
            project_tag=None,
            project_type=info["project_type"],
            topic=info["project_title"],
            orchestrator_id=orch_id,
            project_id=os.environ.get("ANTIGRAVITY_PROJECT_ID") or None,
            workspace=info["workspace"],
            soft_compacts=2,
            max_compacts=3,
        )
        buf_sub = io.StringIO()
        with contextlib.redirect_stdout(buf_sub):
            planning.cmd_init(init_ns)
    if os.path.isfile(state_file):
        buf_plan = io.StringIO()
        with contextlib.redirect_stdout(buf_plan):
            planning.cmd_plan(argparse.Namespace(state_dir=state_dir, spec=spec_path))
        planned = True

    out = {
        "status": "APPLIED" if planned else "SPEC_WRITTEN",
        "workspace": info["workspace"],
        "project_title": info["project_title"],
        "project_type": info["project_type"],
        "spec_path": spec_path,
        "state_dir": state_dir,
        "planned": planned,
        "workstreams": info["spec"]["workstreams"],
    }
    if not planned:
        out["next_command"] = (
            f"python3 scripts/god_mode.py init --state-dir \"{state_dir}\" --project-title \"{info['project_title']}\" "
            f"&& python3 scripts/god_mode.py plan --state-dir \"{state_dir}\" --spec \"{spec_path}\""
        )
    print(json.dumps(out, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(out, ensure_ascii=False))
    return 0



def cmd_config_info(args: argparse.Namespace) -> int:
    sb_cfg = cfg.STATUS_BAR_CFG
    print(json.dumps({
        "brand_title": cfg.BRAND_TITLE,
        "language": cfg.DEFAULT_LANGUAGE,
        "status_bar_lang": cfg.STATUS_BAR_LANG,
        "status_bar_project_type": (sb_cfg.get("project_type") if isinstance(sb_cfg, dict) else None) or "programmazione",
        "runtime_dir": cfg.RUNTIME_DIR,
        "brain_dir": cfg.BRAIN_DIR,
        "local_config_path": cfg.LOCAL_CONFIG_PATH,
        "local_config_loaded": bool(cfg.LOCAL_CONFIG),
        "valid_domains": sorted(cfg.VALID_DOMAINS),
        "heavy_coding_domains": sorted(cfg.HEAVY_CODING_DOMAINS),
        "flash_default_domains": sorted(cfg.FLASH_DEFAULT_DOMAINS),
        "kill_switch_active": storage.is_kill_switch_active(),
    }, ensure_ascii=False, indent=2))
    return 0



def cmd_setup_local(args: argparse.Namespace) -> int:
    """Guided or preset-based local configuration writer for ~/.gemini/config/god-mode-local.json."""
    target_path = os.path.abspath(os.path.expanduser(args.out or cfg.resolve_local_config_path()))
    existing = storage.read_json_safe(target_path, {})
    if not isinstance(existing, dict):
        existing = {}

    preset = args.preset
    lang = args.lang
    project_type = args.project_type
    brand_title = args.brand_title

    if not args.non_interactive and not preset and not project_type:
        print("God Mode Local Setup")
        print("Presets: 1) software  2) creative  3) marketing  4) research")
        choice_raw = input("Choose preset [1-4, default 1]: ").strip() or "1"
        choice_map = {"1": "software", "2": "creative", "3": "marketing", "4": "research"}
        preset = choice_map.get(choice_raw, choice_raw if choice_raw in cfg.LOCAL_SETUP_PRESETS else "software")
        if not lang:
            lang_in = input("Language (en/it, default en): ").strip().lower()
            lang = "it" if lang_in == "it" else "en"
        if not brand_title:
            bt_in = input("Brand title (Enter to keep default): ").strip()
            if bt_in:
                brand_title = bt_in

    preset = preset or "software"
    preset_cfg = cfg.LOCAL_SETUP_PRESETS.get(preset, cfg.LOCAL_SETUP_PRESETS["software"])
    resolved_ptype = project_type or preset_cfg["project_type"]
    resolved_lang = lang or str(existing.get("language") or cfg.DEFAULT_LANGUAGE or "en")

    local_cfg = dict(existing)
    if brand_title:
        local_cfg["brand_title"] = brand_title.strip()
    elif "brand_title" not in local_cfg:
        local_cfg["brand_title"] = cfg.BRAND_TITLE
    local_cfg["language"] = "it" if resolved_lang == "it" else "en"

    sb_cfg = dict(local_cfg.get("status_bar") or {})
    sb_cfg["lang"] = local_cfg["language"]
    sb_cfg["project_type"] = resolved_ptype
    custom_titles = dict(sb_cfg.get("custom_titles") or {})
    for raw_pair in getattr(args, "custom_box", None) or []:
        if "=" not in raw_pair:
            continue
        bkey, bval = raw_pair.split("=", 1)
        bkey = bkey.strip().lower()
        bval = bval.strip()
        if bkey in ("locale", "git", "build", "live", "argomento") and bval:
            custom_titles[bkey] = bval
    if custom_titles:
        sb_cfg["custom_titles"] = custom_titles
    local_cfg["status_bar"] = sb_cfg

    extra_domains = dict(local_cfg.get("extra_domains") or {})
    for dkey, dval in preset_cfg.get("extra_domains", {}).items():
        extra_domains.setdefault(dkey, dval)
    local_cfg["extra_domains"] = extra_domains

    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    storage.write_json_atomic(target_path, local_cfg)
    try:
        os.chmod(target_path, 0o600)
    except OSError:
        pass
    cfg.reload_config(target_path)

    out = {
        "status": "SAVED",
        "path": target_path,
        "preset": preset,
        "project_type": resolved_ptype,
        "language": local_cfg["language"],
        "custom_titles": custom_titles,
        "extra_domains": sorted(extra_domains.keys()),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(out, ensure_ascii=False))
    return 0



def cmd_disable(args: argparse.Namespace) -> int:
    os.makedirs(os.path.dirname(cfg.DISABLED_SENTINEL_PATH), exist_ok=True)
    with open(cfg.DISABLED_SENTINEL_PATH, "w", encoding="utf-8") as fp:
        fp.write(f"Disabled at {storage.now_iso()}: {args.reason or 'manual kill switch'}\n")
    print(json.dumps({"status": "DISABLED", "sentinel": cfg.DISABLED_SENTINEL_PATH}, ensure_ascii=False))
    return 0



def cmd_enable(args: argparse.Namespace) -> int:
    if os.path.exists(cfg.DISABLED_SENTINEL_PATH):
        os.remove(cfg.DISABLED_SENTINEL_PATH)
    print(json.dumps({"status": "ENABLED"}, ensure_ascii=False))
    return 0

