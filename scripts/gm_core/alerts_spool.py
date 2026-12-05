#!/usr/bin/env python3
"""Sandbox-safe 0700 alert spooling, read-only alert overlay, and WAITING_HUMAN alert recording."""

import os
import sys
import time
import uuid

from gm_core import adapters
from gm_core import config as cfg
from gm_core import naming
from gm_core import storage


def _update_json_locked(path: str, default_value: dict, mutator) -> dict:
    reg_mod = sys.modules.get("god_mode_registry")
    fn = getattr(reg_mod, "update_json_locked", None) if reg_mod else None
    if callable(fn) and fn is not storage.update_json_locked:
        return fn(path, default_value, mutator)
    return storage.update_json_locked(path, default_value, mutator)


def _lazy_write_bridge_message(*args, **kwargs):
    from gm_core.bridge_locks import write_bridge_message
    return write_bridge_message(*args, **kwargs)


def has_spooled_alerts() -> bool:
    """Fast check for pending sandbox-spooled alerts."""
    if not cfg.ALERT_FALLBACK_SPOOL_DIR or not os.path.isdir(cfg.ALERT_FALLBACK_SPOOL_DIR):
        return False
    try:
        with os.scandir(cfg.ALERT_FALLBACK_SPOOL_DIR) as it:
            return any(
                entry.is_file() and entry.name.endswith(".json") and not entry.name.endswith(".tmp")
                for entry in it
            )
    except OSError:
        return False



def list_spooled_alerts_readonly() -> list[dict]:
    """Reads pending sandbox-spooled alerts without mutating spool files or registry.json."""
    if not has_spooled_alerts():
        return []
    items: list[dict] = []
    try:
        files = sorted(
            f for f in os.listdir(cfg.ALERT_FALLBACK_SPOOL_DIR)
            if f.endswith(".json") and not f.endswith(".tmp")
        )
    except OSError:
        return []
    for fname in files:
        item = storage.read_json_safe(os.path.join(cfg.ALERT_FALLBACK_SPOOL_DIR, fname), {})
        if item and item.get("chat_id"):
            items.append(item)
    items.sort(key=lambda x: (float(x.get("created_ts") or 0.0), str(x.get("id") or "")))
    return items



def overlay_spooled_alerts(reg: dict) -> dict:
    """Returns a shallow-copied registry view with pending sandbox-spooled alerts overlaid read-only."""
    spooled = list_spooled_alerts_readonly()
    if not spooled or not isinstance(reg, dict):
        return reg
    orig_nodes = reg.get("nodes") or {}
    if not orig_nodes:
        return reg
    nodes_copy = dict(orig_nodes)
    changed = False
    for item in spooled:
        cid = str(item.get("chat_id") or "").strip()
        node = nodes_copy.get(cid)
        if not node or node.get("status") in ("DONE", "ARCHIVED"):
            continue
        nh = node.get("needs_human") or {}
        acked_ts = float(nh.get("acked_ts") or 0.0)
        item_ts = float(item.get("created_ts") or 0.0)
        if nh.get("ack") and acked_ts > item_ts > 0.0:
            continue
        node_copy = dict(node)
        node_copy["status"] = "WAITING_HUMAN"
        node_copy["needs_human"] = {
            "code": str(item.get("code") or "ACTION_REQUIRED"),
            "reason": str(item.get("reason") or "")[:220],
            "alerted_at": str(item.get("alerted_at") or item.get("created_at") or ""),
            "alerted_ts": float(item.get("alerted_ts") or item.get("created_ts") or 0.0),
            "ack": False,
            "from_spool": True,
        }
        nodes_copy[cid] = node_copy
        changed = True
    if not changed:
        return reg
    reg_copy = dict(reg)
    reg_copy["nodes"] = nodes_copy
    return reg_copy



def _write_alert_spool(payload: dict) -> str:
    os.makedirs(cfg.ALERT_FALLBACK_SPOOL_DIR, mode=0o700, exist_ok=True)
    try:
        os.chmod(cfg.ALERT_FALLBACK_SPOOL_DIR, 0o700)
    except OSError:
        pass
    spool_path = os.path.join(cfg.ALERT_FALLBACK_SPOOL_DIR, f"{payload['id']}.json")
    storage.write_json_atomic(spool_path, payload)
    try:
        os.chmod(spool_path, 0o600)
    except OSError:
        pass
    return spool_path



def drain_spooled_alerts() -> list[dict]:
    """Drains sandbox-spooled alerts from the 0700 temp spool into registry.json."""
    if not has_spooled_alerts():
        return []
    processed_dir = os.path.join(cfg.ALERT_FALLBACK_SPOOL_DIR, "processed")
    drained: list[dict] = []
    try:
        with storage.file_lock(os.path.join(cfg.ALERT_FALLBACK_SPOOL_DIR, "_alerts")):
            files = sorted(
                f for f in os.listdir(cfg.ALERT_FALLBACK_SPOOL_DIR)
                if f.endswith(".json") and not f.endswith(".tmp")
            )
            for fname in files:
                fpath = os.path.join(cfg.ALERT_FALLBACK_SPOOL_DIR, fname)
                item = storage.read_json_safe(fpath, {})
                if not item or not item.get("chat_id"):
                    continue
                cid = str(item["chat_id"]).strip()
                forward_meta: dict = {}

                def _apply(reg: dict) -> dict:
                    nodes = reg.setdefault("nodes", {})
                    node = nodes.get(cid)
                    if not node:
                        return reg
                    if node.get("status") in ("DONE", "ARCHIVED"):
                        return reg
                    nh = node.get("needs_human") or {}
                    acked_ts = float(nh.get("acked_ts") or 0.0)
                    item_ts = float(item.get("created_ts") or 0.0)
                    if nh.get("ack") and acked_ts > item_ts > 0.0:
                        return reg
                    node["status"] = "WAITING_HUMAN"
                    node["needs_human"] = {
                        "code": str(item.get("code") or "ACTION_REQUIRED"),
                        "reason": str(item.get("reason") or "")[:220],
                        "alerted_at": str(item.get("alerted_at") or item.get("created_at") or storage.now_iso()),
                        "alerted_ts": float(item.get("alerted_ts") or item.get("created_ts") or time.time()),
                        "ack": False,
                        "from_spool": True,
                    }
                    node["updated_at"] = storage.now_iso()
                    root_id = node.get("root_chat_id") or ""
                    tree = (reg.get("trees") or {}).get(root_id) or {}
                    regia_id = tree.get("active_regia_id") or root_id
                    if regia_id and regia_id != cid and not item.get("bridge_forwarded"):
                        regia_node = nodes.get(regia_id) or {}
                        forward_meta.update({
                            "regia_id": regia_id,
                            "regia_project_id": regia_node.get("project_id") or "",
                            "project_id": node.get("project_id") or "",
                            "group_id": tree.get("group_id") or "",
                            "title": node.get("title") or cid[:8],
                        })
                    return reg

                storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _apply)
                if forward_meta.get("regia_id"):
                    try:
                        _lazy_write_bridge_message(
                            from_chat_id=cid,
                            from_project_id=forward_meta.get("project_id") or "",
                            to_chat_id=forward_meta["regia_id"],
                            to_project_id=forward_meta.get("regia_project_id") or "",
                            kind="ALERT",
                            summary=(
                                f"[{item.get('code', 'ACTION_REQUIRED')}] "
                                f"{forward_meta.get('title', cid[:8])}: {item.get('reason', '')} "
                                f"(conversation://{cid})"
                            ),
                            group_id=forward_meta.get("group_id"),
                            hop_count=0,
                        )
                    except Exception:
                        pass

                item["drained_at"] = storage.now_iso()
                os.makedirs(processed_dir, mode=0o700, exist_ok=True)
                storage.write_json_atomic(os.path.join(processed_dir, fname), item)
                try:
                    os.remove(fpath)
                except OSError:
                    pass
                drained.append(item)
    except PermissionError:
        return []
    return drained



def record_alert_in_registry(
    chat_id: str,
    code: str,
    reason: str,
    notify_mac: bool = True,
    cooldown_seconds: int = 120,
) -> dict:
    """Marks WAITING_HUMAN on node (with 0700 temp spool fallback in sandboxes), notifies, and forwards alert."""
    alert_info = {
        "chat_id": chat_id,
        "code": code,
        "reason": reason,
        "notified": False,
        "regia_id": None,
        "storage": "primary",
    }

    def _stage(reg: dict) -> dict:
        nodes = reg.setdefault("nodes", {})
        node = nodes.get(chat_id)
        if not node:
            return reg
        prev = node.get("needs_human") or {}
        prev_ts = float(prev.get("alerted_ts") or 0.0)
        same_recent = (
            prev.get("code") == code
            and not prev.get("ack")
            and prev_ts > 0.0
            and (time.time() - prev_ts) < cooldown_seconds
        )
        node["status"] = "WAITING_HUMAN"
        node["needs_human"] = {
            "code": code,
            "reason": reason.strip()[:220],
            "alerted_at": prev.get("alerted_at") if same_recent else "",
            "alerted_ts": prev_ts if same_recent else 0.0,
            "ack": False,
        }
        node["updated_at"] = storage.now_iso()
        alert_info["should_notify"] = not same_recent
        alert_info["title"] = node.get("title") or chat_id[:8]
        alert_info["root_chat_id"] = node.get("root_chat_id")
        alert_info["project_id"] = node.get("project_id") or ""
        tree = (reg.get("trees") or {}).get(node.get("root_chat_id") or "")
        if tree:
            alert_info["regia_id"] = tree.get("active_regia_id") or node.get("root_chat_id")
            regia_node = nodes.get(alert_info["regia_id"] or "") or {}
            alert_info["regia_project_id"] = regia_node.get("project_id") or ""
            alert_info["group_id"] = tree.get("group_id") or ""
        return reg

    spooled = False
    try:
        _update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _stage)
    except PermissionError:
        spooled = True
        alert_info["storage"] = "temp_sandbox_spool"
        alert_info["should_notify"] = True
        reg_ro = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
        node_ro = (reg_ro.get("nodes") or {}).get(chat_id) or {}
        alert_info["title"] = node_ro.get("title") or chat_id[:8]
        alert_info["root_chat_id"] = node_ro.get("root_chat_id")
        alert_info["project_id"] = node_ro.get("project_id") or ""
        tree_ro = (reg_ro.get("trees") or {}).get(node_ro.get("root_chat_id") or "") or {}
        if tree_ro:
            alert_info["regia_id"] = tree_ro.get("active_regia_id") or node_ro.get("root_chat_id")
            regia_ro = (reg_ro.get("nodes") or {}).get(alert_info["regia_id"] or "") or {}
            alert_info["regia_project_id"] = regia_ro.get("project_id") or ""
            alert_info["group_id"] = tree_ro.get("group_id") or ""

    if notify_mac and alert_info.get("should_notify"):
        try:
            ok, err = adapters.send_notification(
                cfg.BRAND_TITLE,
                f"Action required: {alert_info.get('title', chat_id[:8])}",
                reason,
                priority="critical",
            )
        except Exception as exc:
            ok, err = False, str(exc)
        alert_info["notified"] = ok
        if err:
            alert_info["notify_error"] = err
        if ok and not spooled:
            def _mark_emitted(reg: dict) -> dict:
                n = (reg.get("nodes") or {}).get(chat_id)
                if n and n.get("needs_human"):
                    n["needs_human"]["alerted_at"] = storage.now_iso()
                    n["needs_human"]["alerted_ts"] = time.time()
                return reg
            try:
                storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mark_emitted)
            except PermissionError:
                pass

    regia_id = alert_info.get("regia_id")
    bridge_sent = False
    if alert_info.get("should_notify") and regia_id and regia_id != chat_id:
        _lazy_write_bridge_message(
            from_chat_id=chat_id,
            from_project_id=alert_info.get("project_id") or "",
            to_chat_id=regia_id,
            to_project_id=alert_info.get("regia_project_id") or "",
            kind="ALERT",
            summary=f"[{code}] {alert_info.get('title', chat_id[:8])}: {reason} (conversation://{chat_id})",
            group_id=alert_info.get("group_id"),
            hop_count=0,
        )
        bridge_sent = True

    if spooled:
        now_ts = time.time()
        spool_payload = {
            "id": f"alert_{int(now_ts * 1000)}_{uuid.uuid4().hex[:6]}",
            "chat_id": chat_id,
            "code": code,
            "reason": reason.strip()[:220],
            "notified": bool(alert_info.get("notified")),
            "alerted_at": storage.now_iso() if alert_info.get("notified") else "",
            "alerted_ts": now_ts if alert_info.get("notified") else 0.0,
            "created_at": storage.now_iso(),
            "created_ts": now_ts,
            "bridge_forwarded": bridge_sent,
        }
        alert_info["spool_path"] = _write_alert_spool(spool_payload)

    return alert_info

