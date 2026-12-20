#!/usr/bin/env python3
"""Cross-project disk bridge, topic routing circuit breaker, TTL resource locks, and dormancy evaluation."""

import json
import os
import re
import time
import uuid

from gm_core import adapters
from gm_core import alerts_spool
from gm_core import config as cfg
from gm_core import naming
from gm_core import storage


def get_bridge_inbox_dirs(chat_id: str) -> list[str]:
    """Returns primary and sandbox-safe fallback bridge inbox directories for a chat."""
    if not chat_id:
        return []
    dirs = [os.path.join(cfg.BRIDGE_INBOX_DIR, chat_id)]
    if cfg.BRIDGE_FALLBACK_INBOX_DIR and os.path.abspath(cfg.BRIDGE_FALLBACK_INBOX_DIR) != os.path.abspath(cfg.BRIDGE_INBOX_DIR):
        dirs.append(os.path.join(cfg.BRIDGE_FALLBACK_INBOX_DIR, chat_id))
    return dirs



def _normalize_ports_manifest(raw: object) -> str | dict | list | None:
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw if raw else None
    txt = str(raw).strip()
    if not txt:
        return None
    if txt.startswith("{") or txt.startswith("["):
        try:
            parsed = json.loads(txt)
            if isinstance(parsed, (dict, list)):
                return parsed
        except Exception:
            pass
    return txt


def write_bridge_message(
    from_chat_id: str,
    from_project_id: str,
    to_chat_id: str,
    to_project_id: str,
    kind: str,
    summary: str,
    artifact_paths: list[str] | None = None,
    group_id: str | None = None,
    hop_count: int = 0,
    deploy_env: str | None = None,
    ports_manifest: str | dict | list | None = None,
    deploy_order: str | dict | list | None = None,
    release_gatekeeper: dict | None = None,
) -> dict:
    """Writes a cross-project disk bridge message with hop_count circuit breaker and sandbox-safe temp spool fallback."""
    if int(hop_count) > cfg.MAX_ROUTING_HOPS:
        alert = alerts_spool.record_alert_in_registry(
            from_chat_id,
            "ROUTING_LOOP",
            f"Exceeded {cfg.MAX_ROUTING_HOPS} cross-project routing hops toward {to_chat_id[:8]}: {summary[:120]}",
            notify_mac=True,
        )
        return {"blocked_by_circuit_breaker": True, "hop_count": hop_count, "alert": alert}

    msg_id = f"msg_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
    storage_mode = "primary"
    inbox_dir = os.path.join(cfg.BRIDGE_INBOX_DIR, to_chat_id)
    try:
        os.makedirs(inbox_dir, exist_ok=True)
    except PermissionError:
        storage_mode = "temp_sandbox_spool"
        spool_root = os.path.dirname(cfg.BRIDGE_FALLBACK_INBOX_DIR)
        os.makedirs(spool_root, mode=0o700, exist_ok=True)
        try:
            os.chmod(spool_root, 0o700)
        except OSError:
            pass
        inbox_dir = os.path.join(cfg.BRIDGE_FALLBACK_INBOX_DIR, to_chat_id)
        os.makedirs(inbox_dir, mode=0o700, exist_ok=True)

    payload = {
        "id": msg_id,
        "from_chat_id": from_chat_id,
        "from_project_id": from_project_id,
        "to_chat_id": to_chat_id,
        "to_project_id": to_project_id,
        "group_id": group_id or "",
        "kind": kind.upper(),
        "hop_count": int(hop_count),
        "summary": summary.strip(),
        "artifact_paths": [p for p in (artifact_paths or []) if p],
        "storage": storage_mode,
        "created_at": storage.now_iso(),
        "read_at": None,
    }
    clean_env = str(deploy_env or "").strip().lower()
    if clean_env:
        payload["deploy_env"] = clean_env
    norm_pm = _normalize_ports_manifest(ports_manifest)
    if norm_pm is not None:
        payload["ports_manifest"] = norm_pm
    norm_do = _normalize_ports_manifest(deploy_order)
    if norm_do is not None:
        payload["deploy_order"] = norm_do
    if isinstance(release_gatekeeper, dict) and release_gatekeeper:
        payload["release_gatekeeper"] = dict(release_gatekeeper)
    json_path = os.path.join(inbox_dir, f"{msg_id}.json")
    try:
        storage.write_json_atomic(json_path, payload)
    except PermissionError:
        storage_mode = "temp_sandbox_spool"
        payload["storage"] = storage_mode
        spool_root = os.path.dirname(cfg.BRIDGE_FALLBACK_INBOX_DIR)
        os.makedirs(spool_root, mode=0o700, exist_ok=True)
        try:
            os.chmod(spool_root, 0o700)
        except OSError:
            pass
        inbox_dir = os.path.join(cfg.BRIDGE_FALLBACK_INBOX_DIR, to_chat_id)
        os.makedirs(inbox_dir, mode=0o700, exist_ok=True)
        json_path = os.path.join(inbox_dir, f"{msg_id}.json")
        storage.write_json_atomic(json_path, payload)

    md_path = os.path.join(inbox_dir, f"{msg_id}.md")
    with open(md_path, "w", encoding="utf-8") as fp:
        fp.write(_render_bridge_markdown(payload))
    payload["json_path"] = json_path
    payload["md_path"] = md_path
    return payload



def _pop_single_inbox_dir(inbox_dir: str) -> list[dict]:
    if not os.path.isdir(inbox_dir):
        return []
    processed_dir = os.path.join(inbox_dir, "processed")
    messages: list[dict] = []
    with storage.file_lock(os.path.join(inbox_dir, "_inbox")):
        files = sorted(f for f in os.listdir(inbox_dir) if f.endswith(".json") and not f.endswith(".tmp"))
        for fname in files:
            fpath = os.path.join(inbox_dir, fname)
            data = storage.read_json_safe(fpath, {})
            if not data:
                continue
            data["read_at"] = storage.now_iso()
            os.makedirs(processed_dir, exist_ok=True)
            storage.write_json_atomic(os.path.join(processed_dir, fname), data)
            try:
                os.remove(fpath)
            except OSError:
                pass
            messages.append(data)
    return messages



def pop_unread_bridge_messages(chat_id: str) -> list[dict]:
    """Reads and moves unread bridge messages from primary and sandbox spool inboxes into processed/."""
    messages: list[dict] = []
    for inbox_dir in get_bridge_inbox_dirs(chat_id):
        try:
            messages.extend(_pop_single_inbox_dir(inbox_dir))
        except PermissionError:
            continue
    messages.sort(key=lambda m: str(m.get("created_at") or ""))
    return messages



def peek_unread_bridge_messages(chat_id: str) -> list[dict]:
    """Reads pending unread bridge messages in read-only mode without moving or modifying files."""
    messages: list[dict] = []
    for inbox_dir in get_bridge_inbox_dirs(chat_id):
        if not os.path.isdir(inbox_dir):
            continue
        try:
            files = sorted(f for f in os.listdir(inbox_dir) if f.endswith(".json") and not f.endswith(".tmp"))
        except OSError:
            continue
        for fname in files:
            data = storage.read_json_safe(os.path.join(inbox_dir, fname), {})
            if data and not data.get("read_at"):
                messages.append(data)
    messages.sort(key=lambda m: str(m.get("created_at") or ""))
    return messages



def _render_bridge_markdown(payload: dict) -> str:
    lines = [
        f"# Bridge {payload.get('kind', 'MSG')} ({payload.get('id', '')})",
        f"- From chat: `{payload.get('from_chat_id', '')}` (`{payload.get('from_project_id') or 'N/A'}`)",
        f"- To chat: `{payload.get('to_chat_id', '')}` (`{payload.get('to_project_id') or 'N/A'}`)",
        f"- Hop: `{payload.get('hop_count', 0)}/{cfg.MAX_ROUTING_HOPS}` | Created: {payload.get('created_at', '')}",
    ]
    if payload.get("deploy_env"):
        lines.append(f"- Deploy env: `{payload['deploy_env']}`")
    if payload.get("deploy_order") is not None:
        do_val = payload["deploy_order"]
        do_txt = json.dumps(do_val, ensure_ascii=False) if isinstance(do_val, (dict, list)) else str(do_val)
        lines.append(f"- Deploy order: `{do_txt}`")
    if payload.get("ports_manifest") is not None:
        pm = payload["ports_manifest"]
        pm_txt = json.dumps(pm, ensure_ascii=False) if isinstance(pm, (dict, list)) else str(pm)
        lines.append(f"- Ports manifest: `{pm_txt}`")
    if isinstance(payload.get("release_gatekeeper"), dict):
        rg = payload["release_gatekeeper"]
        lines.append(f"- Release Gatekeeper (`{rg.get('mode', 'verified')}`): `{json.dumps(rg, ensure_ascii=False)}`")
    lines.extend(["", str(payload.get("summary") or "")])
    if payload.get("artifact_paths"):
        lines.append("")
        lines.append("Artifacts:")
        lines.extend(f"- `{p}`" for p in payload["artifact_paths"])
    return "\n".join(lines) + "\n"



def migrate_unread_bridge_messages(from_chat_id: str, to_chat_id: str) -> dict:
    """Migrates unread bridge messages from an outgoing chat's inboxes to its rollover replacement."""
    if not from_chat_id or not to_chat_id or from_chat_id == to_chat_id:
        return {"migrated_count": 0, "migrated_ids": []}

    src_dirs = get_bridge_inbox_dirs(from_chat_id)
    migrated_ids: list[str] = []

    for idx, src_dir in enumerate(src_dirs):
        if not os.path.isdir(src_dir):
            continue
        is_fallback = idx > 0
        try:
            with storage.file_lock(os.path.join(src_dir, "_inbox")):
                files = sorted(f for f in os.listdir(src_dir) if f.endswith(".json") and not f.endswith(".tmp"))
                for fname in files:
                    src_json = os.path.join(src_dir, fname)
                    data = storage.read_json_safe(src_json, {})
                    if not data:
                        continue
                    data["original_to_chat_id"] = data.get("original_to_chat_id") or from_chat_id
                    data["migrated_from_chat_id"] = from_chat_id
                    data["migrated_at"] = storage.now_iso()
                    data["to_chat_id"] = to_chat_id
                    data["read_at"] = None

                    dst_base = cfg.BRIDGE_FALLBACK_INBOX_DIR if is_fallback else cfg.BRIDGE_INBOX_DIR
                    dst_dir = os.path.join(dst_base, to_chat_id)
                    try:
                        os.makedirs(dst_dir, mode=0o700 if is_fallback else 0o755, exist_ok=True)
                        with storage.file_lock(os.path.join(dst_dir, "_inbox")):
                            storage.write_json_atomic(os.path.join(dst_dir, fname), data)
                            md_name = f"{fname[:-5]}.md"
                            with open(os.path.join(dst_dir, md_name), "w", encoding="utf-8") as fp:
                                fp.write(_render_bridge_markdown(data))
                    except PermissionError:
                        spool_root = os.path.dirname(cfg.BRIDGE_FALLBACK_INBOX_DIR)
                        os.makedirs(spool_root, mode=0o700, exist_ok=True)
                        dst_dir = os.path.join(cfg.BRIDGE_FALLBACK_INBOX_DIR, to_chat_id)
                        os.makedirs(dst_dir, mode=0o700, exist_ok=True)
                        with storage.file_lock(os.path.join(dst_dir, "_inbox")):
                            storage.write_json_atomic(os.path.join(dst_dir, fname), data)
                            md_name = f"{fname[:-5]}.md"
                            with open(os.path.join(dst_dir, md_name), "w", encoding="utf-8") as fp:
                                fp.write(_render_bridge_markdown(data))

                    for victim in (src_json, os.path.join(src_dir, f"{fname[:-5]}.md")):
                        try:
                            if os.path.exists(victim):
                                os.remove(victim)
                        except OSError:
                            pass
                    migrated_ids.append(str(data.get("id") or fname))
        except PermissionError:
            continue

    return {"migrated_count": len(migrated_ids), "migrated_ids": migrated_ids}



def tokenize_topic(text: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9_]{2,}", (text or "").lower()))
    return {t for t in tokens if t not in cfg.STOPWORDS}



def infer_domain_from_topic(topic: str) -> str:
    low = (topic or "").lower()
    tokens = tokenize_topic(low)
    best_domain = "custom"
    best_hits = 0
    for domain, kws in cfg.DOMAIN_KEYWORDS.items():
        hits = sum(1 for kw in kws if (" " in kw and kw in low) or (kw in tokens))
        if hits > best_hits:
            best_hits = hits
            best_domain = domain
    return best_domain



def route_topic(
    reg: dict,
    current_chat_id: str | None,
    current_project_id: str | None,
    topic: str,
    hop_count: int = 0,
) -> dict:
    """Routes off-topic requests respecting circuit breaker hop_count and skipping CLOSED trees."""
    if int(hop_count) >= cfg.MAX_ROUTING_HOPS:
        if current_chat_id:
            alerts_spool.record_alert_in_registry(
                current_chat_id,
                "ROUTING_LOOP",
                f"Reached {hop_count}/{cfg.MAX_ROUTING_HOPS} consecutive routing hops on topic: {topic[:120]}",
                notify_mac=True,
            )
        return {
            "decision": "WAITING_HUMAN",
            "reason": f"Circuit breaker triggered: reached {hop_count} consecutive routing hops without resolution.",
            "hop_count": int(hop_count),
            "requires_user_confirmation": True,
        }

    topic_tokens = tokenize_topic(topic)
    suggested_domain = infer_domain_from_topic(topic)
    suggested_model = choose_model_for_domain(suggested_domain)
    nodes = reg.get("nodes") or {}
    trees = reg.get("trees") or {}
    current_node = nodes.get(current_chat_id or "") or {}
    root_id = current_node.get("root_chat_id")

    best_match = None
    best_score = 0.0

    for cid, node in nodes.items():
        if cid == current_chat_id:
            continue
        if node.get("status") in ("DONE", "ARCHIVED"):
            continue
        if str(node.get("role") or "").strip().lower() in (
            "regia", "orchestrator", "orch", "release_regia", "rilasci", "release", "director", "direttore"
        ):
            continue
        t_meta = trees.get(node.get("root_chat_id") or "") or {}
        if t_meta.get("status") == "CLOSED":
            continue
        haystack = " ".join([
            str(node.get("title") or ""),
            str(node.get("slug") or ""),
            str(node.get("domain") or ""),
            str(node.get("topic_summary") or ""),
            str(node.get("project_name") or ""),
            " ".join(os.path.basename(p) for p in (node.get("owned_paths") or [])),
        ])
        node_tokens = tokenize_topic(haystack)
        overlap = topic_tokens & node_tokens
        score = float(len(overlap))
        if node.get("domain") == suggested_domain and suggested_domain != "custom":
            score += 2.0
        if root_id and node.get("root_chat_id") == root_id:
            score += 0.5
        if score > best_score:
            best_score = score
            best_match = (node, sorted(overlap))

    if best_match and best_score >= 2.5:
        target_node, matched = best_match
        same_project = bool(
            (current_project_id or current_node.get("project_id"))
            and target_node.get("project_id") == (current_project_id or current_node.get("project_id"))
        )
        return {
            "decision": "FORWARD_SAME_PROJECT" if same_project else "FORWARD_CROSS_PROJECT",
            "target_chat_id": target_node["chat_id"],
            "target_title": target_node.get("title"),
            "target_project_id": target_node.get("project_id"),
            "target_project_name": target_node.get("project_name"),
            "score": round(best_score, 2),
            "matched_terms": matched,
            "hop_count": int(hop_count) + 1,
            "suggested_domain": target_node.get("domain") or suggested_domain,
            "requires_user_confirmation": False,
        }

    needs_confirm = bool(topic_tokens & cfg.RISKY_WORDS) or suggested_domain in cfg.RISKY_DOMAINS
    return {
        "decision": "CREATE_CHILD",
        "parent_chat_id": current_chat_id,
        "hop_count": int(hop_count) + 1,
        "suggested_domain": suggested_domain,
        "suggested_model": suggested_model,
        "requires_user_confirmation": needs_confirm,
    }



def detect_human_blocker_text(text: str) -> tuple[str, str] | None:
    """Detects high-confidence human blocker markers (CAPTCHA, 2FA, payment, hub window)."""
    if not text:
        return None
    for code, rx in cfg.HUMAN_BLOCKER_PATTERNS:
        if rx.search(text):
            snippet = text.strip().replace("\n", " ")
            return code, snippet[:180]
    return None



def manage_resource_lock(
    root_chat_id: str,
    resource: str,
    action: str,
    chat_id: str,
    title: str = "",
    ttl_seconds: int = cfg.DEFAULT_LOCK_TTL_SECONDS,
) -> dict:
    """Manages exclusive resource lease locks with TTL, heartbeat, WAITING_HUMAN protection, and force_unlock."""
    res_key = naming.sanitize_slug(resource)

    def _mutate(reg: dict) -> dict:
        tree = (reg.get("trees") or {}).get(root_chat_id)
        if not tree:
            raise ValueError(f"Matrioska tree not found for root_chat_id={root_chat_id}")
        locks = tree.setdefault("locks", {})
        cur = locks.get(res_key)
        now_ts = time.time()

        if action == "force_unlock":
            if cur:
                storage.append_runtime_log(
                    cfg.LOCK_EVENTS_LOG,
                    f"FORCE_UNLOCK resource={resource} root={root_chat_id} prev_holder={cur.get('holder_chat_id')} by={chat_id}",
                )
                locks.pop(res_key, None)
            return reg

        if cur:
            holder_id = cur.get("holder_chat_id")
            holder_node = (reg.get("nodes") or {}).get(holder_id) or {}
            holder_waiting = holder_node.get("status") == "WAITING_HUMAN"
            holder_done = holder_node.get("status") in ("DONE", "ARCHIVED")
            last_hb = float(cur.get("heartbeat_ts") or cur.get("acquired_ts") or 0.0)
            expired = (now_ts > float(cur.get("expires_at") or 0.0)) or ((now_ts - last_hb) > ttl_seconds)

            if holder_done or (expired and not holder_waiting):
                storage.append_runtime_log(
                    cfg.LOCK_EVENTS_LOG,
                    f"AUTO_EVICT resource={resource} root={root_chat_id} prev_holder={holder_id} done={holder_done} expired={expired}",
                )
                locks.pop(res_key, None)
                cur = None

        if action == "acquire":
            if cur and cur.get("holder_chat_id") != chat_id:
                raise RuntimeError(
                    f"Resource '{resource}' is currently locked by '{cur.get('holder_title') or cur['holder_chat_id']}'."
                )
            locks[res_key] = {
                "resource": resource,
                "holder_chat_id": chat_id,
                "holder_title": title or chat_id[:8],
                "acquired_at": (cur or {}).get("acquired_at") or storage.now_iso(),
                "acquired_ts": (cur or {}).get("acquired_ts") or now_ts,
                "heartbeat_at": storage.now_iso(),
                "heartbeat_ts": now_ts,
                "expires_at": now_ts + ttl_seconds,
            }
        elif action == "release":
            if cur and cur.get("holder_chat_id") == chat_id:
                locks.pop(res_key, None)
        return reg

    updated = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    return (updated.get("trees") or {}).get(root_chat_id, {}).get("locks", {})



def renew_locks_heartbeat(chat_id: str, ttl_seconds: int = cfg.DEFAULT_LOCK_TTL_SECONDS) -> int:
    """Refreshes heartbeat_at and expires_at for any resource locks held by chat_id."""
    if not chat_id:
        return 0
    reg = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    node = (reg.get("nodes") or {}).get(chat_id)
    if not node:
        return 0
    root_id = node.get("root_chat_id")
    locks = ((reg.get("trees") or {}).get(root_id) or {}).get("locks") or {}
    if not any(v.get("holder_chat_id") == chat_id for v in locks.values()):
        return 0

    renewed = {"count": 0}

    def _mutate(cur_reg: dict) -> dict:
        t_locks = ((cur_reg.get("trees") or {}).get(root_id) or {}).get("locks") or {}
        now_ts = time.time()
        for lv in t_locks.values():
            if lv.get("holder_chat_id") == chat_id:
                lv["heartbeat_at"] = storage.now_iso()
                lv["heartbeat_ts"] = now_ts
                lv["expires_at"] = now_ts + ttl_seconds
                renewed["count"] += 1
        return cur_reg

    storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    return renewed["count"]



def evaluate_chat_activity(
    node: dict,
    *,
    live_info: dict | None = None,
    caller_project_id: str = "",
    caller_workspace: str = "",
    idle_seconds: int = cfg.DORMANT_IDLE_SECONDS,
    ack_timeout_seconds: int = cfg.BRIDGE_ACK_TIMEOUT_SECONDS,
) -> dict:
    """Combines registry status, GetConversation run_state, transcript age, and unread bridge queue."""
    cid = str(node.get("chat_id") or "").strip()
    status_raw = str(node.get("status") or "ACTIVE").upper()
    run_state = str((live_info or {}).get("run_state") or "").strip()
    tr_act = adapters.inspect_transcript_activity(cid)
    unread_msgs = peek_unread_bridge_messages(cid) if cid else []

    oldest_unread_age: float | None = None
    now_t = time.time()
    for msg in unread_msgs:
        mts = storage._parse_iso_ts(msg.get("created_at"))
        if mts is not None:
            age = max(0.0, now_t - mts)
            if oldest_unread_age is None or age > oldest_unread_age:
                oldest_unread_age = age

    node_pid = str(node.get("project_id") or "").strip()
    node_ws = str(node.get("workspace_path") or "").strip()
    pid_mismatch = bool(caller_project_id and node_pid and caller_project_id != node_pid)
    ws_mismatch = bool(
        caller_workspace and node_ws
        and storage.normalize_path(caller_workspace) != storage.normalize_path(node_ws)
    )
    cross_ws = pid_mismatch or ws_mismatch

    dormant_reason = ""
    if status_raw == "WAITING_HUMAN":
        exec_state = "waiting"
    elif status_raw == "BLOCKED":
        exec_state = "blocked"
    elif status_raw in ("DONE", "ARCHIVED"):
        exec_state = "done"
    else:
        rs_up = run_state.upper()
        if rs_up in ("RUNNING", "EXECUTING", "IN_PROGRESS", "STREAMING", "RUN_STATE_RUNNING"):
            exec_state = "running"
        elif rs_up in ("IDLE", "PAUSED", "STOPPED", "DONE", "COMPLETED", "FINISHED", "WAITING", "RUN_STATE_IDLE", "RUN_STATE_DONE"):
            exec_state = "dormant"
            dormant_reason = "run_state_idle"
        elif node.get("dormant_after_restart"):
            exec_state = "dormant"
            dormant_reason = "dormant_after_restart"
        elif oldest_unread_age is not None and oldest_unread_age >= ack_timeout_seconds:
            exec_state = "dormant"
            dormant_reason = "unacked_bridge_timeout"
        elif cross_ws:
            exec_state = "cross_workspace"
            dormant_reason = "cross_workspace"
        elif tr_act.get("age_seconds") is not None and float(tr_act["age_seconds"]) >= idle_seconds:
            exec_state = "dormant"
            dormant_reason = "transcript_idle"
        else:
            exec_state = "active"

    return {
        "execution_state": exec_state,
        "run_state": run_state or None,
        "transcript_age_seconds": tr_act.get("age_seconds"),
        "last_event_type": tr_act.get("last_event_type"),
        "unread_bridge_count": len(unread_msgs),
        "oldest_unread_age_seconds": round(oldest_unread_age, 1) if oldest_unread_age is not None else None,
        "cross_workspace": cross_ws,
        "is_dormant": exec_state in ("dormant", "cross_workspace"),
        "dormant_reason": dormant_reason,
    }

