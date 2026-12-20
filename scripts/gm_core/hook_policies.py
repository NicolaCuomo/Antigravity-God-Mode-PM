#!/usr/bin/env python3
"""Lifecycle hook handlers (SessionStart, PreInvocation, PreToolUse 3-level, PostToolUse, Stop)."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback

from gm_core import hook_shell as hs
from gm_core.hook_shell import (
    REGIA_COMMIT_DEPLOY_RX,
    SAFE_READONLY_CMD_RX,
    FORBIDDEN_CHILD_GIT_DEPLOY_RX,
)

SCRIPT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_LOCAL_CONFIG_PATH = os.path.expanduser("~/.gemini/config/god-mode-local.json")
DEFAULT_RUNTIME_DIR = os.path.expanduser("~/.gemini/god-mode/runtime")
STATUS_BAR_SCRIPT = SCRIPT_DIR / "update_status_bar.py"
_ORCH_ROLES = ("regia", "orchestrator", "orch", "release_regia", "rilasci", "release")
_RELEASE_ROLE_TOKENS = frozenset({"release_regia", "rilasci", "release"})
_DIR_ROLES = ("director", "direttore")
_NON_CODE_PROJECT_TYPES = frozenset({
    "marketing_campaign",
    "client_delivery",
    "internal_ops",
    "grafica",
    "documentazione",
    "ricerca",
})
_APP_SOURCE_EXTS = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".vue", ".svelte", ".go", ".rs", ".java", ".kt", ".swift",
    ".rb", ".php", ".cs", ".c", ".cpp", ".h", ".hpp",
    ".sql", ".css", ".scss", ".sass", ".less", ".html", ".sh",
})


def _is_active_release_regia_chat(reg: dict, chat_id: str, root_id: str = "", node: dict | None = None) -> bool:
    if str((node or {}).get("role") or "").strip().lower() in _RELEASE_ROLE_TOKENS:
        return True
    if not isinstance(reg, dict) or not chat_id:
        return False
    rr_map = _resolve_live_release_regias_from_reg(reg)
    for rec in rr_map.values():
        if isinstance(rec, dict) and str(rec.get("active_regia_id") or "").strip() == chat_id:
            return True
    if root_id:
        for rec in (reg.get("release_regias") or {}).values():
            if not isinstance(rec, dict) or rec.get("status") == "CLOSED":
                continue
            if str(rec.get("root_chat_id") or "").strip() == root_id and str(rec.get("active_regia_id") or root_id).strip() == chat_id:
                return True
    return False


def _is_regia_allowed_coordination_or_manifest_path(
    raw_path: str,
    ws_path: str,
    artifact_dir: str,
    own_brain: str,
    handover_path: str,
    reg_lib,
) -> bool:
    if not raw_path:
        return True
    if (
        hs._is_under_dir(raw_path, artifact_dir)
        or hs._is_under_dir(raw_path, own_brain)
        or hs._is_under_dir(raw_path, reg_lib.RUNTIME_DIR)
    ):
        return True
    if handover_path and hs._same_resolved_path(raw_path, handover_path, workspace_root=ws_path):
        return True
    in_ws = bool(ws_path) and hs._is_under_dir(raw_path, ws_path)
    ext_low = os.path.splitext(str(raw_path or "").replace("\\", "/"))[1].lower()
    if not in_ws and hs._is_safe_temp_target(raw_path) and ext_low not in _APP_SOURCE_EXTS:
        return True
    base_low = os.path.basename(str(raw_path).replace("\\", "/")).strip().lower()
    if base_low in ("spec.json", "0_mappa_god_mode.md", "god_mode_state.json", "handover.md", "contract.md", "dev_task_contract.md"):
        return True
    if (
        (base_low.startswith("handover_") and base_low.endswith(".md"))
        or (base_low.startswith("contract_") and base_low.endswith(".md"))
        or (base_low.startswith("dev_task_contract_") and base_low.endswith(".md"))
    ):
        return True
    prot, _ = reg_lib.is_protected_shared_path(raw_path, ws_path or None)
    if prot:
        return True
    return False


def _is_code_tree_or_source_target(
    tree_meta: dict,
    reg: dict,
    root_id: str,
    ws_path: str,
    raw_path: str,
    reg_lib,
) -> bool:
    ext = os.path.splitext(str(raw_path or "").replace("\\", "/"))[1].lower()
    if ext in _APP_SOURCE_EXTS:
        return True
    ptype = str((tree_meta or {}).get("project_type") or "").strip().lower()
    if ptype in ("software_product", "programmazione", "programming"):
        return True
    if root_id and isinstance(reg, dict):
        for nd in (reg.get("nodes") or {}).values():
            if isinstance(nd, dict) and nd.get("root_chat_id") == root_id:
                if str(nd.get("domain") or "").strip().lower() in reg_lib.HEAVY_CODING_DOMAINS:
                    return True
    if ptype and ptype in _NON_CODE_PROJECT_TYPES:
        return False
    is_ws_code, _ = reg_lib.detect_code_workspace(ws_path or None)
    return bool(is_ws_code)


def _build_regia_code_write_deny_reason(raw_path: str, *, via_shell: bool = False) -> str:
    label = os.path.basename(str(raw_path or "").replace("\\", "/")) or str(raw_path or "source file")
    channel = " via shell" if via_shell else ""
    return (
        f"God Mode Orchestrator (*0) code-isolation guard: Primary Orchestrators coordinate architecture and contracts "
        f"and cannot edit application source files directly{channel} ('{label}'). "
        "Spawn dedicated *1 Child Departments (separate 'frontend' and 'backend' rooms with distinct --owned-paths "
        "via 'god_mode.py plan' + 'spawn' or 'spawn-child') instead of coding Frontend + Backend inside *0."
    )


def _hook_path(attr: str, default_val: str) -> str:
    hm = sys.modules.get("god_mode_hook")
    if hm is not None and attr in hm.__dict__:
        return str(hm.__dict__[attr])
    return default_val


def _resolve_fast_runtime_dir_init() -> str:
    env_rt = os.environ.get("GOD_MODE_RUNTIME_DIR", "").strip()
    if env_rt:
        return os.path.abspath(os.path.expanduser(env_rt))
    cfg_path = os.environ.get("GOD_MODE_LOCAL_CONFIG", "").strip()
    candidates = [os.path.expanduser(cfg_path)] if cfg_path else [
        DEFAULT_LOCAL_CONFIG_PATH,
        os.path.join(str(SCRIPT_DIR.parent), "god-mode-local.json"),
    ]
    for cfg_file in candidates:
        if cfg_file:
            try:
                if os.path.isfile(cfg_file):
                    with open(cfg_file, "r", encoding="utf-8") as fp:
                        cfg = json.load(fp)
                    if isinstance(cfg, dict) and str(cfg.get("runtime_dir") or "").strip():
                        return os.path.abspath(os.path.expanduser(str(cfg["runtime_dir"])))
            except Exception:
                continue
    plugin_rt = os.path.join(str(SCRIPT_DIR.parent), "runtime")
    if os.path.isfile(os.path.join(plugin_rt, "registry.json")) and not os.path.isfile(
        os.path.join(DEFAULT_RUNTIME_DIR, "registry.json")
    ):
        return os.path.abspath(plugin_rt)
    return os.path.abspath(DEFAULT_RUNTIME_DIR)


RUNTIME_DIR = _resolve_fast_runtime_dir_init()
REGISTRY_PATH = os.path.join(RUNTIME_DIR, "registry.json")
DISABLED_SENTINEL = os.path.join(RUNTIME_DIR, "DISABLED")
HOOK_ERRORS_LOG = os.path.join(RUNTIME_DIR, "hook_errors.log")
BRIDGE_FALLBACK_INBOX_DIR = os.path.abspath(
    os.path.expanduser(os.environ.get("GOD_MODE_BRIDGE_FALLBACK_DIR", "").strip())
) if os.environ.get("GOD_MODE_BRIDGE_FALLBACK_DIR", "").strip() else os.path.join(
    tempfile.gettempdir(),
    f"antigravity_god_mode_bridge_{os.getuid() if hasattr(os, 'getuid') else 'user'}",
    "inbox",
)
ALERT_FALLBACK_SPOOL_DIR = os.path.abspath(
    os.path.expanduser(os.environ.get("GOD_MODE_ALERT_FALLBACK_DIR", "").strip())
) if os.environ.get("GOD_MODE_ALERT_FALLBACK_DIR", "").strip() else os.path.join(
    tempfile.gettempdir(),
    f"antigravity_god_mode_alerts_{os.getuid() if hasattr(os, 'getuid') else 'user'}",
)
_REG_LIB = None
_COMPUTE_METRICS = None


def _resolve_fast_runtime_dir() -> str:
    env_rt = os.environ.get("GOD_MODE_RUNTIME_DIR", "").strip()
    if env_rt:
        return os.path.abspath(os.path.expanduser(env_rt))
    hm = sys.modules.get("god_mode_hook")
    eff_default_local = str(hm.__dict__.get("DEFAULT_LOCAL_CONFIG_PATH", DEFAULT_LOCAL_CONFIG_PATH)) if hm else DEFAULT_LOCAL_CONFIG_PATH
    eff_script_dir = Path(hm.__dict__.get("SCRIPT_DIR", SCRIPT_DIR)) if hm else SCRIPT_DIR
    cfg_path = os.environ.get("GOD_MODE_LOCAL_CONFIG", "").strip()
    candidates = [os.path.expanduser(cfg_path)] if cfg_path else [
        eff_default_local,
        os.path.join(str(eff_script_dir.parent), "god-mode-local.json"),
    ]
    for cfg_file in candidates:
        if cfg_file:
            try:
                if os.path.isfile(cfg_file):
                    with open(cfg_file, "r", encoding="utf-8") as fp:
                        cfg = json.load(fp)
                    if isinstance(cfg, dict) and str(cfg.get("runtime_dir") or "").strip():
                        return os.path.abspath(os.path.expanduser(str(cfg["runtime_dir"])))
            except Exception:
                continue
    plugin_rt = os.path.join(str(eff_script_dir.parent), "runtime")
    if os.path.isfile(os.path.join(plugin_rt, "registry.json")) and not os.path.isfile(
        os.path.join(DEFAULT_RUNTIME_DIR, "registry.json")
    ):
        return os.path.abspath(plugin_rt)
    return os.path.abspath(DEFAULT_RUNTIME_DIR)



def _has_spooled_alerts_fast() -> bool:
    if not _hook_path("ALERT_FALLBACK_SPOOL_DIR", ALERT_FALLBACK_SPOOL_DIR) or not os.path.isdir(_hook_path("ALERT_FALLBACK_SPOOL_DIR", ALERT_FALLBACK_SPOOL_DIR)):
        return False
    try:
        with os.scandir(_hook_path("ALERT_FALLBACK_SPOOL_DIR", ALERT_FALLBACK_SPOOL_DIR)) as it:
            return any(
                entry.is_file() and entry.name.endswith(".json") and not entry.name.endswith(".tmp")
                for entry in it
            )
    except OSError:
        return False



def _get_reg_lib():
    global _REG_LIB
    if _REG_LIB is None:
        if str(SCRIPT_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR))
        import god_mode_registry as reg_lib  # noqa: E402
        _REG_LIB = reg_lib
    return _REG_LIB



def _get_compute_metrics():
    global _COMPUTE_METRICS
    if _COMPUTE_METRICS is None:
        import importlib.util
        try:
            spec = importlib.util.spec_from_file_location("vibe_status_bar", str(STATUS_BAR_SCRIPT))
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                _COMPUTE_METRICS = mod.compute_memory_metrics
        except Exception:
            _COMPUTE_METRICS = False
    return _COMPUTE_METRICS if callable(_COMPUTE_METRICS) else None



def _is_disabled_fast() -> bool:
    if os.environ.get("GOD_MODE_DISABLED", "").strip().lower() in ("1", "true", "yes"):
        return True
    return os.path.exists(_hook_path("DISABLED_SENTINEL", DISABLED_SENTINEL))



def _log_hook_error(event: str, exc: BaseException) -> None:
    try:
        os.makedirs(_hook_path("RUNTIME_DIR", RUNTIME_DIR), exist_ok=True)
        ts = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        tb = traceback.format_exc().strip().replace("\n", " | ")
        with open(_hook_path("HOOK_ERRORS_LOG", HOOK_ERRORS_LOG), "a", encoding="utf-8") as fp:
            fp.write(f"[{ts}] event={event} error={type(exc).__name__}: {exc} | {tb[:600]}\n")
    except Exception:
        pass



def _read_stdin_json() -> dict:
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return {}
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}



def _fast_load_registry_if_member(chat_id: str) -> dict | None:
    """Returns registry dict only if chat_id is registered; otherwise None in <2ms."""
    if not chat_id or not os.path.exists(_hook_path("REGISTRY_PATH", REGISTRY_PATH)):
        return None
    try:
        with open(_hook_path("REGISTRY_PATH", REGISTRY_PATH), "r", encoding="utf-8") as fp:
            raw = fp.read()
        if chat_id not in raw:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None
        if chat_id not in (data.get("nodes") or {}):
            return None
        return data
    except Exception:
        return None



def _sync_own_metrics(chat_id: str, transcript_path: str | None, model_name: str | None) -> dict | None:
    reg_lib = _get_reg_lib()
    compute_fn = _get_compute_metrics()
    metrics = {}
    if compute_fn and transcript_path and os.path.exists(transcript_path):
        try:
            metrics = compute_fn(
                transcript_path,
                reg_lib.COMPACTION_THRESHOLD,
                system_estimate=reg_lib.SYSTEM_PROMPT_ESTIMATE,
            )
        except Exception:
            metrics = {}

    detected_model = reg_lib.detect_chat_model_from_transcript(chat_id, transcript_path=transcript_path) or model_name
    env_pid = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    cur_ls = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()

    def _mutate(cur: dict) -> dict:
        node = (cur.get("nodes") or {}).get(chat_id)
        if not node:
            return cur
        if metrics:
            node["compactions"] = int(metrics.get("compactions") or 0)
            node["memory_pct"] = metrics.get("pct")
            node["active_tokens"] = metrics.get("active_tokens")
        if detected_model and detected_model.lower() != "auto":
            node["model"] = detected_model
        if cur_ls:
            node["ls_address"] = cur_ls
        node["dormant_after_restart"] = False
        if node.get("dormant_reason") == "dormant_after_restart":
            node.pop("dormant_reason", None)
        if env_pid and node.get("project_id") != env_pid:
            node["project_id"] = env_pid
            if str(node.get("role") or "").strip().lower() in _ORCH_ROLES:
                t_cur = (cur.get("trees") or {}).get(node.get("root_chat_id") or chat_id)
                if t_cur:
                    t_cur["project_id"] = env_pid
        node["updated_at"] = reg_lib.now_iso()
        return cur

    updated = reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _mutate)
    return (updated.get("nodes") or {}).get(chat_id)



def _format_bridge_injection(messages: list[dict]) -> str:
    lines = ["[God Mode Cross-Project Bridge] Messages received for this chat:"]
    for m in messages:
        extra_parts: list[str] = []
        if m.get("deploy_env"):
            extra_parts.append(f"deploy_env={m['deploy_env']}")
        if m.get("deploy_order") is not None:
            do_val = m["deploy_order"]
            do_txt = json.dumps(do_val, ensure_ascii=False) if isinstance(do_val, (dict, list)) else str(do_val)
            extra_parts.append(f"deploy_order={do_txt}")
        if m.get("ports_manifest") is not None:
            pm = m["ports_manifest"]
            pm_txt = json.dumps(pm, ensure_ascii=False) if isinstance(pm, (dict, list)) else str(pm)
            extra_parts.append(f"ports_manifest={pm_txt}")
        sfx = f" [{', '.join(extra_parts)}]" if extra_parts else ""
        lines.append(f"- ({m.get('kind', 'MSG')}) from `{m.get('from_chat_id', '?')}`{sfx}: {m.get('summary', '')}")
        for ap in m.get("artifact_paths") or []:
            lines.append(f"  Artifact: {ap}")
    return "\n".join(lines)


def _format_jarvis_node_meta(status: str, paused: bool = False, memory_pct: object = None) -> str:
    parts = [str(status or "ACTIVE")]
    if paused:
        parts.append("PAUSED")
    if memory_pct is not None:
        try:
            parts.append(f"mem {int(round(float(memory_pct)))}%")
        except (TypeError, ValueError):
            pass
    return ", ".join(parts)


def _format_director_jarvis_section(d_ctx: dict, reg_lib) -> str:
    gates_map = d_ctx.get("gates") or {}
    gates_str = ", ".join(
        f"{gk}={'LOCKED' if (gates_map.get(gk) or {}).get('locked') else 'UNLOCKED'}"
        for gk in ("spend", "deploy", "client_comm")
    )
    d_lines = [
        f"[God Mode Company Director] {d_ctx['entity_name']} ({d_ctx['entity_id']}, tier={d_ctx['isolation_tier']}) | Gates: {gates_str}"
    ]

    priority_alerts: list[str] = []

    def _collect_priority(title: str, status: str, paused: bool, memory_pct: object, active_alert: object) -> None:
        reasons: list[str] = []
        if status in ("WAITING_HUMAN", "BLOCKED"):
            reasons.append(status)
        elif active_alert:
            reasons.append("ALERT")
        if paused:
            reasons.append("PAUSED")
        if memory_pct is not None:
            try:
                mp = float(memory_pct)
                if mp >= 80:
                    reasons.append(f"mem {int(round(mp))}%")
            except (TypeError, ValueError):
                pass
        if reasons:
            priority_alerts.append(f"{title} [{'/'.join(reasons)}]")

    regie = d_ctx.get("linked_regie") or []
    for r in regie:
        _collect_priority(
            str(r.get("title") or r.get("root_chat_id", "")[:8]).strip(),
            str(r.get("node_status") or "ACTIVE"),
            bool(r.get("paused")),
            r.get("memory_pct"),
            r.get("active_alert"),
        )
        for ch in r.get("open_children") or []:
            _collect_priority(
                str(ch.get("title") or ch.get("chat_id", "")[:8]).strip(),
                str(ch.get("status") or "ACTIVE"),
                bool(ch.get("paused")),
                ch.get("memory_pct"),
                ch.get("active_alert"),
            )

    if priority_alerts:
        d_lines.append(f"Avvisi prioritari: {', '.join(priority_alerts)}")

    for r in regie:
        r_status = str(r.get("node_status") or "ACTIVE")
        r_em = reg_lib.status_emoji(r_status)
        r_meta = _format_jarvis_node_meta(r_status, bool(r.get("paused")), r.get("memory_pct"))
        d_lines.append(f"- {r_em} {r['markdown_link']} ({r_meta})")
        for ch in r.get("open_children") or []:
            c_depth = int(ch.get("depth") or 1)
            prefix = "    - --- ---" if c_depth >= 2 else "  - ---"
            c_meta = _format_jarvis_node_meta(
                str(ch.get("status") or "ACTIVE"),
                bool(ch.get("paused")),
                ch.get("memory_pct"),
            )
            d_lines.append(f"{prefix} {ch['markdown_link']} ({c_meta})")

    cs = d_ctx.get("customs_summary") or {}
    if int(cs.get("shared_trees_count") or 0) > 0 or cs.get("has_conflict"):
        s_cnt = int(cs.get("shared_trees_count") or 0)
        ov_cnt = int(cs.get("overlapping_dirty_count") or 0)
        crit_files = [str(f) for f in (cs.get("critical_files") or [])[:3] if str(f).strip()]
        c_part = f", {ov_cnt} conflitti" if ov_cnt > 0 else ""
        f_part = f" | file critici: {', '.join(crit_files)}" if crit_files else ""
        d_lines.append(f"- Dogana: {s_cnt} alberi condivisi{c_part}{f_part}")

    for cv in d_ctx.get("open_convoys") or []:
        d_lines.append(
            f"- 🟢 Convoy `{cv['convoy_id']}` [{cv['status']}] {cv['from_root_id']} -> {cv['to_root_id']}: {cv['title']}"
        )
    return "\n".join(d_lines)



def handle_session_start(payload: dict) -> dict:
    chat_id = str(payload.get("conversationId") or "").strip()
    ws_paths = [str(p) for p in (payload.get("workspacePaths") or []) if p]
    if not ws_paths and payload.get("cwd"):
        ws_paths = [str(payload["cwd"])]
    proj_id = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()

    reg_lib = _get_reg_lib()
    if proj_id and ws_paths:
        reg_lib.register_project_workspace(ws_paths, proj_id)

    try:
        reg_lib.drain_spooled_alerts()
    except Exception:
        pass

    try:
        reg_lib.sync_server_session_restart()
    except Exception:
        pass

    try:
        reg_lib.gc_closed_trees()
    except Exception:
        pass

    if not chat_id:
        return {}
    reg_post = _fast_load_registry_if_member(chat_id)
    is_ret_post, succ_post = _check_retired_node_and_successor(reg_post, chat_id)
    has_inbox = any(os.path.isdir(d) for d in reg_lib.get_bridge_inbox_dirs(chat_id))
    if is_ret_post:
        if has_inbox:
            if succ_post:
                reg_lib.migrate_unread_bridge_messages(chat_id, succ_post)
            else:
                reg_lib.pop_unread_bridge_messages(chat_id)
        return {}
    if not has_inbox:
        return {}

    msgs = reg_lib.pop_unread_bridge_messages(chat_id)
    if not msgs:
        return {}
    return {"injectSteps": [{"systemMessage": {"systemMessage": _format_bridge_injection(msgs)}}]}



def handle_pre_invocation(payload: dict) -> dict:
    chat_id = str(payload.get("conversationId") or "").strip()
    if not chat_id:
        return {}

    inv_num = int(payload.get("invocationNum") or 0)
    is_mid_turn = inv_num > 1

    reg = _fast_load_registry_if_member(chat_id)
    inbox_dir = os.path.join(_hook_path("RUNTIME_DIR", RUNTIME_DIR), "bridge", "inbox", chat_id)
    fallback_inbox_dir = os.path.join(_hook_path("BRIDGE_FALLBACK_INBOX_DIR", BRIDGE_FALLBACK_INBOX_DIR), chat_id)
    has_inbox = os.path.isdir(inbox_dir) or os.path.isdir(fallback_inbox_dir)
    has_alert_spool = _has_spooled_alerts_fast()
    if reg is None and not has_inbox and not has_alert_spool:
        return {}

    reg_lib = _get_reg_lib()
    is_retired_pre, succ_pre = _check_retired_node_and_successor(reg, chat_id)
    if is_retired_pre:
        if has_inbox:
            if succ_pre:
                reg_lib.migrate_unread_bridge_messages(chat_id, succ_pre)
            else:
                reg_lib.pop_unread_bridge_messages(chat_id)
        return {}

    sections: list[str] = []
    if has_alert_spool:
        try:
            reg_lib.drain_spooled_alerts()
        except Exception:
            pass
        if reg is not None:
            reg = _fast_load_registry_if_member(chat_id)

    msgs: list[dict] = []
    if has_inbox:
        msgs = reg_lib.pop_unread_bridge_messages(chat_id)
        if msgs:
            sections.append(_format_bridge_injection(msgs))

    if reg is None:
        return (
            {"injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(sections)}}], "terminationBehavior": ""}
            if sections
            else {}
        )

    try:
        reg_lib.sync_server_session_restart()
    except Exception:
        pass

    node = _sync_own_metrics(chat_id, payload.get("transcriptPath"), payload.get("modelName"))
    if not node:
        return (
            {"injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(sections)}}], "terminationBehavior": ""}
            if sections
            else {}
        )

    # Auto-ACK when the user replies to a chat in WAITING_HUMAN
    if node.get("status") == "WAITING_HUMAN" and inv_num == 1 and payload.get("lastUserInput"):
        def _auto_ack(cur: dict) -> dict:
            n = (cur.get("nodes") or {}).get(chat_id)
            if n and n.get("status") == "WAITING_HUMAN":
                n["status"] = "ACTIVE"
                if n.get("needs_human"):
                    n["needs_human"]["ack"] = True
                    n["needs_human"]["acked_at"] = reg_lib.now_iso()
                    n["needs_human"]["acked_ts"] = time.time()
                n["updated_at"] = reg_lib.now_iso()
            return cur
        reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _auto_ack)
        node["status"] = "ACTIVE"

    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    root_id = node.get("root_chat_id") or chat_id
    tree = (reg.get("trees") or {}).get(root_id) or {}
    soft_c = int(tree.get("soft_compacts") or 2)
    max_c = int(tree.get("max_compacts") or 3)

    if not is_mid_turn:
        cb_banner = _format_pending_callbacks_section(reg, node)
        if cb_banner:
            sections.append(cb_banner)

    if str(node.get("role") or "").strip().lower() in _ORCH_ROLES:
        alerts = reg_lib.get_active_alerts(reg, root_chat_id=root_id)
        alert_ids = {str(a.get("chat_id") or "") for a in alerts if a.get("chat_id")}
        cur_alert_sig = "|".join(
            f"{a['chat_id']}:{a.get('status')}:{a.get('code')}:{a.get('reason')}"
            for a in sorted(alerts, key=lambda x: str(x.get("chat_id") or ""))
        )
        prev_alert_sig = str(node.get("last_injected_alert_sig") or "")
        should_emit_alerts = bool(alerts) and (not is_mid_turn or cur_alert_sig != prev_alert_sig)

        if should_emit_alerts:
            alert_lines = ["[God Mode Action Required] Child chats awaiting user confirmation:"]
            for a in alerts:
                a_title = str(a.get("title") or a["chat_id"][:8]).strip()
                a_emoji = a.get("status_emoji") or reg_lib.status_emoji(a.get("status") or "WAITING_HUMAN")
                alert_lines.append(f"- {a_emoji} [{a_title}](conversation://{a['chat_id']}) [{a['code']}]: {a['reason']}")
            alert_lines.append(
                "Notify the user clearly and include this native clickable conversation link with its minimal status symbol "
                "(🟢 active, 🟡 waiting, ❌ blocked, ✅ done) directly in your chat reply."
            )
            sections.append("\n".join(alert_lines))

        if not is_mid_turn:
            _, active_children = reg_lib.get_active_nodes_for_chat(reg, chat_id, exclude_self=True)
            non_alert_children = [
                c for c in active_children
                if str(c.get("chat_id") or "") not in alert_ids
            ]
            if non_alert_children:
                compute_fn = _get_compute_metrics()
                status_map = {
                    "ACTIVE": "active",
                    "WAITING_HUMAN": "waiting for human",
                    "BLOCKED": "blocked",
                }
                active_lines = [
                    "[God Mode Active Chats] Currently active workstreams linked to this Orchestrator (completed/archived excluded):"
                ]
                for child in non_alert_children:
                    cid_child = str(child.get("chat_id") or "")
                    c_title = str(child.get("title") or cid_child[:8]).strip()
                    c_comp = int(child.get("compactions") or 0)
                    if compute_fn and cid_child:
                        c_tr = reg_lib.get_transcript_path(cid_child)
                        if not os.path.exists(c_tr) and payload.get("transcriptPath"):
                            b_root = reg_lib.resolve_brain_dir_from_transcript(payload.get("transcriptPath"))
                            if b_root:
                                c_tr = os.path.join(b_root, cid_child, ".system_generated", "logs", "transcript.jsonl")
                        if os.path.exists(c_tr):
                            try:
                                c_comp = int(
                                    (compute_fn(c_tr, reg_lib.COMPACTION_THRESHOLD, system_estimate=reg_lib.SYSTEM_PROMPT_ESTIMATE) or {}).get("compactions") or 0
                                )
                            except Exception:
                                pass
                    st_raw = str(child.get("status") or "ACTIVE")
                    c_status = status_map.get(st_raw, "active")
                    c_emoji = reg_lib.status_emoji(st_raw)
                    active_lines.append(f"- {c_emoji} [{c_title}](conversation://{cid_child}) (Compact {c_comp}/{max_c}, {c_status})")
                active_lines.append(
                    "Use these native Markdown links directly in chat text with the 4 minimal status symbols "
                    "(🟢 active, 🟡 waiting, ❌ blocked, ✅ done), never HTML tables or fake HTML buttons, and omit completed/archived chats unless requested. "
                    "To sync live Antigravity titles run `god_mode.py active-links --live-titles`."
                )
                sections.append("\n".join(active_lines))

            if tree.get("entity_id"):
                try:
                    from gm_core.entity_director import get_entity_peer_context
                    peer_ctx = get_entity_peer_context(reg, root_id)
                    if peer_ctx:
                        ent = peer_ctx["entity"]
                        gates_map = ent.get("gates") or {}
                        gates_str = ", ".join(
                            f"{gk}={'LOCKED' if (gates_map.get(gk) or {}).get('locked') else 'UNLOCKED'}"
                            for gk in ("spend", "deploy", "client_comm")
                        )
                        ent_lines = [
                            f"[God Mode Company Entity] {ent.get('entity_name')} ({ent.get('entity_id')}, tier={ent.get('isolation_tier')}) | Gates: {gates_str}"
                        ]
                        if peer_ctx.get("director"):
                            d = peer_ctx["director"]
                            ent_lines.append(f"- {d['status_emoji']} [{d['title']}](conversation://{d['chat_id']}) (Company Director)")
                        for sr in peer_ctx.get("sister_regie") or []:
                            ent_lines.append(f"- {sr['status_emoji']} [{sr['title']}](conversation://{sr['chat_id']}) (Sister Orchestrator)")
                        for cv in peer_ctx.get("open_convoys") or []:
                            step_sfx = f" — {cv['step_note']}" if cv.get("step_note") else ""
                            ent_lines.append(
                                f"- 🟢 Convoy `{cv['convoy_id']}` [{cv['status']}] from `{cv['from_root_id']}`: {cv['title']}{step_sfx}"
                            )
                        sections.append("\n".join(ent_lines))
                except Exception:
                    pass

        if inv_num == 1:
            try:
                from gm_core.doctor import get_validated_access_summary
                acc_sum = get_validated_access_summary(reg_lib)
                if acc_sum.get("services"):
                    sections.append(f"[God Mode Access] {acc_sum['summary_line']}")
            except Exception:
                pass

        if cur_alert_sig != prev_alert_sig:
            def _save_alert_sig(cur: dict) -> dict:
                n = (cur.get("nodes") or {}).get(chat_id)
                if n is not None:
                    n["last_injected_alert_sig"] = cur_alert_sig
                return cur
            reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _save_alert_sig)
    elif str(node.get("role") or "").strip().lower() in _DIR_ROLES:
        dir_status = str(node.get("status") or "").strip().upper()
        is_active_director = not node.get("superseded_by") and dir_status not in ("ARCHIVED", "CLOSED", "DONE")
        if is_active_director and not is_mid_turn:
            try:
                from gm_core.entity_director import get_director_org_context
                d_ctx = get_director_org_context(reg, chat_id)
                if d_ctx and str((d_ctx.get("entity") or {}).get("director_chat_id") or "").strip() == chat_id:
                    sections.append(_format_director_jarvis_section(d_ctx, reg_lib))
            except Exception:
                pass
    else:
        comp = int(node.get("compactions") or 0)
        pct = node.get("memory_pct")
        health = reg_lib.evaluate_chat_health(comp, pct, soft_c, max_c, domain=node.get("domain") or "custom")
        prev_roll_comp = node.get("last_injected_rollover_comp")
        if health == "ROLLOVER_NOW" and (not is_mid_turn or prev_roll_comp != comp):
            sections.append(
                f"[God Mode Critical Context] This chat reached {comp} compactions ({pct}%). "
                "Update your HANDOVER file immediately and trigger rollover before editing more code."
            )
            if prev_roll_comp != comp:
                def _save_roll_comp(cur: dict) -> dict:
                    n = (cur.get("nodes") or {}).get(chat_id)
                    if n is not None:
                        n["last_injected_rollover_comp"] = comp
                    return cur
                reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _save_roll_comp)

    if not sections:
        return {}
    return {
        "injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(sections)}}],
        "terminationBehavior": "",
    }



def _load_protected_repos_snapshot_fast() -> dict:
    snap_path = os.path.join(_hook_path("RUNTIME_DIR", RUNTIME_DIR), "protected_repos.json")
    if not os.path.isfile(snap_path):
        return {}
    try:
        with open(snap_path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _entry_matches_effective_repo(entry: dict, eff_dir: str) -> bool:
    """Checks whether eff_dir belongs to the exact same Git repository / 3-tier env as a Release Regia entry."""
    if not eff_dir:
        return False
    eff_strict_git = hs._find_git_root_strict(eff_dir)
    eff_rk = hs._fast_git_common_root(eff_dir)
    entry_rk = str(entry.get("repo_key") or "").strip()
    if entry_rk and eff_rk and entry_rk == eff_rk:
        return True
    ws_cands = list(entry.get("workspace_paths") or [])
    if entry.get("workspace_path"):
        ws_cands.append(entry["workspace_path"])
    allowed_git_roots: set[str] = {entry_rk} if entry_rk else set()
    for wp in ws_cands:
        wp_str = str(wp or "").strip()
        if wp_str:
            wp_git = hs._find_git_root_strict(wp_str)
            if wp_git:
                allowed_git_roots.add(wp_git)
    if eff_strict_git:
        return eff_strict_git in allowed_git_roots
    for wp in ws_cands:
        if wp and hs._is_under_dir(eff_dir, str(wp)):
            return True
    return False


def _match_release_regia_by_dir(release_regias_map: dict, eff_dir: str) -> dict | None:
    if not isinstance(release_regias_map, dict) or not release_regias_map or not eff_dir:
        return None
    for entry in release_regias_map.values():
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "ACTIVE").upper() == "CLOSED":
            continue
        if _entry_matches_effective_repo(entry, eff_dir):
            return entry
    return None


def _match_release_regia_for_invocation(
    release_regias_map: dict,
    deploy_inv: dict,
    fallback_cwd: str = "",
) -> dict | None:
    """Matches a single deploy invocation against active Release Regias on composite key (effective_repo_key, cloud_target)."""
    if not isinstance(release_regias_map, dict) or not release_regias_map:
        return None
    eff_dir = str(deploy_inv.get("effective_dir") or fallback_cwd or "").strip()
    explicit_cts = {
        str(p).strip().lower()
        for p in (deploy_inv.get("project_args") or [])
        if str(p or "").strip()
    }
    dir_cts = set(hs.extract_cloud_targets_from_dir(eff_dir)) if eff_dir else set()
    all_inv_cts = explicit_cts | dir_cts

    for entry in release_regias_map.values():
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "ACTIVE").upper() == "CLOSED":
            continue
        if not _entry_matches_effective_repo(entry, eff_dir):
            continue
        entry_cts = {str(t).strip().lower() for t in (entry.get("cloud_targets") or []) if str(t).strip()}
        if explicit_cts:
            if not entry_cts or not (explicit_cts <= entry_cts):
                continue
        if all_inv_cts and entry_cts:
            if not (all_inv_cts & entry_cts):
                continue
        return entry
    return None


def _find_cloud_target_owner_for_invocation(
    release_regias_map: dict,
    deploy_inv: dict,
    fallback_cwd: str = "",
) -> dict | None:
    """Finds an active Release Regia owning any cloud_target referenced by a single deploy invocation."""
    if not isinstance(release_regias_map, dict) or not release_regias_map:
        return None
    eff_dir = str(deploy_inv.get("effective_dir") or fallback_cwd or "").strip()
    explicit_cts = {
        str(p).strip().lower()
        for p in (deploy_inv.get("project_args") or [])
        if str(p or "").strip()
    }
    dir_cts = set(hs.extract_cloud_targets_from_dir(eff_dir)) if eff_dir else set()
    inv_cts = explicit_cts | dir_cts
    if not inv_cts:
        return None
    for entry in release_regias_map.values():
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "ACTIVE").upper() == "CLOSED":
            continue
        entry_cts = {str(t).strip().lower() for t in (entry.get("cloud_targets") or []) if str(t).strip()}
        if entry_cts and (inv_cts & entry_cts):
            return entry
    return None


def _match_release_regia_entry(
    release_regias_map: dict,
    cmd: str,
    *candidate_dirs: str,
) -> dict | None:
    """
    Matches an active Release Regia using the mandatory composite key (effective_repo_key, cloud_target),
    with fallback to effective_repo_key within the same repo when no conflicting cloud_target is specified.
    For multi-deploy chains, returns an entry ONLY if EVERY deploy invocation matches that exact entry.
    NEVER authorizes or matches Repo B merely because it shares a cloud_target / --project with Repo A.
    """
    if not isinstance(release_regias_map, dict) or not release_regias_map:
        return None
    start_cwd = next((str(d).strip() for d in candidate_dirs if str(d or "").strip()), "")
    if cmd:
        deploy_hits = hs.detect_all_deploy_commands(cmd, cwd=start_cwd)
        if deploy_hits:
            matched_all: dict | None = None
            for inv in deploy_hits:
                m_inv = _match_release_regia_for_invocation(release_regias_map, inv, fallback_cwd=start_cwd)
                if m_inv is None:
                    return None
                if matched_all is None:
                    matched_all = m_inv
                elif m_inv.get("active_regia_id") != matched_all.get("active_regia_id"):
                    return None
            return matched_all

    eff_dir = hs.resolve_command_effective_dir(cmd, start_cwd) if cmd else start_cwd
    explicit_cts = hs.extract_explicit_project_targets(cmd)
    all_cmd_cts = hs.extract_deploy_cloud_targets(cmd, eff_dir) if eff_dir else set(explicit_cts)

    for entry in release_regias_map.values():
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "ACTIVE").upper() == "CLOSED":
            continue
        if not _entry_matches_effective_repo(entry, eff_dir):
            continue
        entry_cts = {str(t).strip().lower() for t in (entry.get("cloud_targets") or []) if str(t).strip()}
        if explicit_cts:
            if not entry_cts or not (explicit_cts <= entry_cts):
                continue
        if all_cmd_cts and entry_cts:
            if not (all_cmd_cts & entry_cts):
                continue
        return entry
    return None


def _find_cloud_target_owner_entry(
    release_regias_map: dict,
    cmd: str,
    eff_dir: str,
) -> dict | None:
    """Finds an active Release Regia owning any cloud_target referenced by cmd/eff_dir (cross-repo detection)."""
    if not isinstance(release_regias_map, dict) or not release_regias_map:
        return None
    cmd_cts = hs.extract_deploy_cloud_targets(cmd, eff_dir) if eff_dir else hs.extract_explicit_project_targets(cmd)
    if not cmd_cts:
        return None
    for entry in release_regias_map.values():
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "ACTIVE").upper() == "CLOSED":
            continue
        entry_cts = {str(t).strip().lower() for t in (entry.get("cloud_targets") or []) if str(t).strip()}
        if entry_cts and (cmd_cts & entry_cts):
            return entry
    return None


def _build_release_regia_deny_reason(entry: dict) -> str:
    active_id = str(entry.get("active_regia_id") or entry.get("root_chat_id") or "").strip()
    title = str(entry.get("regia_title") or active_id[:8]).strip()
    md_link = str(entry.get("markdown_link") or f"[{title}](conversation://{active_id})").strip()
    return (
        f"God Mode Release Gatekeeper: deploy is reserved exclusively for the Release Regia {md_link}. "
        f"Do NOT deploy directly and do NOT create a new ad-hoc deploy Orchestrator. "
        f"Make a selective Git commit of only your touched files (never `git add .`), wake up the Release Regia live on the same project via "
        f"`send_message(Recipient='{active_id}', Message='<delta>')`, and attach structured deploy metadata "
        f"(`--deploy-env` / `--ports-manifest` / `--deploy-order` or cross-project handoff) via: "
        f"`god_mode.py bridge-send --to {active_id} --kind HANDOFF --summary \"<delta>\"`."
    )


def _find_worktree_toplevel_fast(dir_path: str) -> str:
    if not dir_path:
        return ""
    try:
        cur = os.path.normpath(os.path.realpath(os.path.expanduser(dir_path)))
    except OSError:
        return ""
    if not os.path.isdir(cur):
        cur = os.path.dirname(cur)
    walk = cur
    for _ in range(16):
        ge = os.path.join(walk, ".git")
        if os.path.isdir(ge) or os.path.isfile(ge):
            return walk
        parent = os.path.dirname(walk)
        if parent == walk:
            break
        walk = parent
    return ""


def _read_git_porcelain_fast(repo_dir: str) -> tuple[set[str], set[str]]:
    """Returns (staged_relpaths, unstaged_dirty_relpaths) in <15ms."""
    if not repo_dir or not os.path.isdir(repo_dir):
        return set(), set()
    try:
        res = subprocess.run(
            ["git", "-C", repo_dir, "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=0.8,
        )
        if res.returncode != 0:
            return set(), set()
    except Exception:
        return set(), set()
    staged: set[str] = set()
    unstaged: set[str] = set()
    for raw_ln in res.stdout.splitlines():
        ln = raw_ln.rstrip("\r\n")
        if len(ln) < 4:
            continue
        x_st, y_st = ln[0], ln[1]
        rel = ln[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip()
        if len(rel) >= 2 and rel[0] == '"' and rel[-1] == '"':
            rel = rel[1:-1]
        rel = rel.replace("\\", "/").strip("/")
        if not rel:
            continue
        if x_st not in (" ", "?", "!"):
            staged.add(rel)
        if y_st not in (" ", "?", "!"):
            unstaged.add(rel)
    return staged, unstaged


def _normalize_repo_rel(raw_p: str, base_dir: str, wt_top: str) -> str:
    s = str(raw_p or "").strip().strip("'\"")
    if not s or s.startswith("-"):
        return ""
    try:
        exp = os.path.expanduser(s)
        abs_p = exp if os.path.isabs(exp) else os.path.join(base_dir or wt_top, exp)
        norm_p = os.path.normpath(os.path.realpath(abs_p))
        if wt_top and os.path.commonpath([norm_p, wt_top]) == wt_top:
            rel = os.path.relpath(norm_p, wt_top).replace("\\", "/").strip("/")
            return "" if rel == "." else rel
    except (OSError, ValueError):
        pass
    return s.replace("\\", "/").lstrip("./").strip("/")


def _check_high_conflict_commit_force_ask(
    cmd: str,
    cmd_cwd: str,
    caller_chat_id: str,
    matched_rr: dict,
    reg: dict | None = None,
    snap: dict | None = None,
) -> dict | None:
    """
    When a chat other than the active Release Regia runs `git commit` in a repo with release_regia,
    checks if staged/target files include high-conflict shared entrypoints (main.py, App.tsx, Layout.tsx,
    rbac_modules.json, firebase.json, firestore.rules, apphosting.yaml) that are simultaneously claimed
    by another active chat or dirty outside stage. Never blocks Changelog*.md, *TOPOGRAPHY*.md, graphify-out/*.
    """
    if not matched_rr or caller_chat_id == matched_rr.get("active_regia_id"):
        return None
    commit_ctx = hs.extract_git_commit_context(cmd, base_cwd=cmd_cwd)
    if not commit_ctx:
        return None
    eff_dir = str(commit_ctx.get("effective_dir") or cmd_cwd or "").strip()
    wt_top = _find_worktree_toplevel_fast(eff_dir)
    if not wt_top:
        return None

    staged_porcelain, unstaged_porcelain = _read_git_porcelain_fast(wt_top)
    chain_rels = {
        r for r in (_normalize_repo_rel(p, eff_dir, wt_top) for p in (commit_ctx.get("staged_in_chain") or [])) if r
    }
    commit_arg_rels = {
        r for r in (_normalize_repo_rel(p, eff_dir, wt_top) for p in (commit_ctx.get("commit_paths") or [])) if r
    }
    candidate_files = commit_arg_rels if commit_arg_rels else (staged_porcelain | chain_rels)
    if not candidate_files:
        return None

    high_conflict_targets: list[str] = []
    for rel_p in sorted(candidate_files):
        if hs.is_generated_nonblocking_doc(rel_p):
            continue
        if os.path.basename(rel_p).lower() in hs.HIGH_CONFLICT_SHARED_ENTRYPOINTS:
            high_conflict_targets.append(rel_p)
    if not high_conflict_targets:
        return None

    if reg is None:
        reg_path = _hook_path("REGISTRY_PATH", REGISTRY_PATH)
        if os.path.isfile(reg_path):
            try:
                with open(reg_path, "r", encoding="utf-8") as fp:
                    loaded = json.load(fp)
                if isinstance(loaded, dict):
                    reg = loaded
            except Exception:
                reg = {}
        else:
            reg = {}

    repo_key = hs._fast_git_common_root(wt_top)
    reasons_by_file: list[str] = []

    # Collect sibling worktrees of the same repo to check dirty-outside-stage across worktrees
    sibling_wts: set[str] = set()
    for wp in (matched_rr.get("workspace_paths") or []):
        wt_cand = _find_worktree_toplevel_fast(str(wp))
        if wt_cand and wt_cand != wt_top and hs._fast_git_common_root(wt_cand) == repo_key:
            sibling_wts.add(wt_cand)
    if isinstance(snap, dict):
        pr_entry = (snap.get("protected_repos") or {}).get(repo_key) or {}
        for wp in (pr_entry.get("workspace_paths") or []):
            wt_cand = _find_worktree_toplevel_fast(str(wp))
            if wt_cand and wt_cand != wt_top:
                sibling_wts.add(wt_cand)
    for t_meta in ((reg or {}).get("trees") or {}).values():
        if not isinstance(t_meta, dict) or t_meta.get("status") == "CLOSED":
            continue
        env_c = t_meta.get("environments") if isinstance(t_meta.get("environments"), dict) else {}
        for raw_w in (t_meta.get("workspace_path"), env_c.get("dev_path"), env_c.get("staging_path")):
            wt_cand = _find_worktree_toplevel_fast(str(raw_w or ""))
            if wt_cand and wt_cand != wt_top and hs._fast_git_common_root(wt_cand) == repo_key:
                sibling_wts.add(wt_cand)

    sibling_dirty_union: set[str] = set()
    for swt in sibling_wts:
        st_s, un_s = _read_git_porcelain_fast(swt)
        sibling_dirty_union.update(st_s | un_s)

    nodes_map = (reg or {}).get("nodes") or {}
    trees_map = (reg or {}).get("trees") or {}
    now_ts = time.time()

    for rel_p in high_conflict_targets:
        base_low = os.path.basename(rel_p).lower()
        file_hits: list[str] = []

        # 1. Dirty outside stage (unstaged modifications in current worktree or dirty in sibling worktree)
        if rel_p in unstaged_porcelain and rel_p not in chain_rels and rel_p not in commit_arg_rels:
            file_hits.append("unstaged edits in working tree")
        if rel_p in sibling_dirty_union:
            file_hits.append("dirty in a sibling worktree")

        # 2. Claimed via owned_paths / claims by another active chat
        for ocid, onode in nodes_map.items():
            if not isinstance(onode, dict) or ocid == caller_chat_id:
                continue
            if onode.get("status") not in ("ACTIVE", "WAITING_HUMAN", "BLOCKED"):
                continue
            otree = trees_map.get(str(onode.get("root_chat_id") or "")) or {}
            if otree.get("status") == "CLOSED":
                continue
            ows = str(onode.get("workspace_path") or otree.get("workspace_path") or "").strip()
            owt = _find_worktree_toplevel_fast(ows) if ows else ""
            if owt and hs._fast_git_common_root(owt) != repo_key:
                continue
            raw_claims = list(onode.get("owned_paths") or []) + list(onode.get("claimed_paths") or [])
            for raw_op in raw_claims:
                op_rel = _normalize_repo_rel(str(raw_op), ows or wt_top, owt or wt_top)
                if not op_rel:
                    continue
                if rel_p == op_rel or rel_p.startswith(op_rel + "/") or op_rel.startswith(rel_p + "/"):
                    olbl = str(onode.get("title") or ocid[:8]).strip()
                    file_hits.append(f"claimed by active chat '{olbl}'")
                    break

        # 3. Claimed via active tree locks
        for t_meta in trees_map.values():
            if not isinstance(t_meta, dict) or t_meta.get("status") == "CLOSED":
                continue
            for lk_key, lk_val in (t_meta.get("locks") or {}).items():
                if not isinstance(lk_val, dict):
                    continue
                holder_id = str(lk_val.get("holder_chat_id") or "")
                if not holder_id or holder_id == caller_chat_id:
                    continue
                hnode = nodes_map.get(holder_id) or {}
                if hnode.get("status") in ("DONE", "ARCHIVED"):
                    continue
                if float(lk_val.get("expires_at") or 0.0) <= now_ts and hnode.get("status") != "WAITING_HUMAN":
                    continue
                res_raw = str(lk_val.get("resource") or lk_key).lower().replace("\\", "/").strip("/")
                if res_raw in (rel_p.lower(), base_low, base_low.replace(".", "_")):
                    hlbl = str(lk_val.get("holder_title") or holder_id[:8]).strip()
                    file_hits.append(f"locked by '{hlbl}'")
                    break

        if file_hits:
            reasons_by_file.append(f"'{rel_p}' ({'; '.join(file_hits)})")

    if not reasons_by_file:
        return None

    return {
        "decision": "force_ask",
        "reason": (
            "God Mode Release Gatekeeper: high-conflict shared entrypoint commit requires confirmation — "
            + ", ".join(reasons_by_file)
            + f". Coordinate with Release Regia {matched_rr.get('markdown_link') or matched_rr.get('active_regia_id')}."
        ),
    }


def _resolve_live_release_regias_from_reg(reg: dict) -> dict[str, dict]:
    trees = reg.get("trees") or {}
    nodes = reg.get("nodes") or {}
    out: dict[str, dict] = {}
    for pkey, rec in (reg.get("release_regias") or {}).items():
        if not isinstance(rec, dict):
            continue
        root_id = str(rec.get("root_chat_id") or "").strip()
        tree = trees.get(root_id)
        if not isinstance(tree, dict) or tree.get("status") == "CLOSED":
            continue
        active_id = str(tree.get("active_regia_id") or root_id).strip()
        r_node = nodes.get(active_id) or {}
        if r_node and r_node.get("status") in ("DONE", "ARCHIVED"):
            continue
        title = str(r_node.get("title") or tree.get("project_title") or rec.get("regia_title") or active_id[:8]).strip()
        ws_list: list[str] = []
        env_cfg = tree.get("environments") if isinstance(tree.get("environments"), dict) else {}
        for raw_w in (
            rec.get("workspace_path"),
            rec.get("repo_key"),
            tree.get("workspace_path"),
            env_cfg.get("dev_path"),
            env_cfg.get("staging_path"),
            *(tree.get("prod_paths") or env_cfg.get("prod_paths") or []),
        ):
            if str(raw_w or "").strip():
                try:
                    nw = os.path.normpath(os.path.realpath(os.path.expanduser(str(raw_w).strip())))
                except OSError:
                    nw = str(raw_w).strip()
                if nw not in ws_list:
                    ws_list.append(nw)
        out[pkey] = {
            **rec,
            "active_regia_id": active_id,
            "regia_title": title,
            "workspace_paths": ws_list,
            "markdown_link": f"[{title}](conversation://{active_id})",
            "status": "ACTIVE",
        }
    return out


def _check_unregistered_deploy_fast(cmd: str, cwd: str = "") -> dict | None:
    """Lockless Release Gatekeeper check for unregistered chats via runtime/protected_repos.json."""
    if not cmd:
        return None
    snap = _load_protected_repos_snapshot_fast()
    rr_map = snap.get("release_regias") if isinstance(snap.get("release_regias"), dict) else {}
    prot_map = snap.get("protected_repos") if isinstance(snap.get("protected_repos"), dict) else {}
    all_snap_prods: list[str] = []
    for pe in prot_map.values():
        if isinstance(pe, dict):
            for pp in (pe.get("prod_paths") or []):
                if str(pp or "").strip():
                    all_snap_prods.append(str(pp).strip())

    deploy_hits = hs.detect_all_deploy_commands(cmd, cwd=cwd, prod_paths=all_snap_prods)
    blanket_dirs = hs.extract_blanket_git_add_dirs(cmd, cwd=cwd)
    blanket_add = bool(blanket_dirs)
    git_dangers = hs.detect_all_destructive_or_prod_git(cmd, cwd=cwd)
    commit_ctx = hs.extract_git_commit_context(cmd, base_cwd=cwd) if "commit" in cmd else None

    if not deploy_hits and not blanket_add and not git_dangers and commit_ctx is None:
        return None

    if deploy_hits:
        for inv in deploy_hits:
            inv_rr = _match_release_regia_for_invocation(rr_map, inv, fallback_cwd=cwd) if rr_map else None
            if inv_rr is not None:
                return {"decision": "deny", "reason": _build_release_regia_deny_reason(inv_rr)}
        for inv in deploy_hits:
            cloud_owner = _find_cloud_target_owner_for_invocation(rr_map, inv, fallback_cwd=cwd) if rr_map else None
            if cloud_owner is not None:
                return {"decision": "deny", "reason": _build_release_regia_deny_reason(cloud_owner)}
        for inv in deploy_hits:
            if inv.get("is_cloud_deploy") or inv.get("kind") == "god_mode_promote":
                return {
                    "decision": "deny",
                    "reason": (
                        "God Mode Release Gatekeeper: no Release Regia is designated for this platform yet. "
                        "Designate one first via `god_mode.py init` + `god_mode.py release-regia-set --chat-id <regia_id>` before deploying."
                    ),
                }

    if git_dangers and rr_map:
        for gd in git_dangers:
            gd_rr = _match_release_regia_by_dir(rr_map, str(gd.get("effective_dir") or cwd))
            if gd_rr is not None:
                return {"decision": "deny", "reason": _build_release_regia_deny_reason(gd_rr)}

    if blanket_add and rr_map:
        for bdir in (blanket_dirs or [cwd]):
            if _match_release_regia_by_dir(rr_map, bdir or cwd) is not None:
                return {
                    "decision": "force_ask",
                    "reason": (
                        "God Mode Release Gatekeeper: blanket `git add` / `git commit -a` detected in a repository "
                        "with an active Release Regia. Use selective staging (`git add <file1> <file2>`) to avoid mixing parallel changes."
                    ),
                }

    if commit_ctx is not None and rr_map:
        commit_rr = _match_release_regia_by_dir(rr_map, str(commit_ctx.get("effective_dir") or cwd))
        if commit_rr is not None:
            hc_hit = _check_high_conflict_commit_force_ask(cmd, cwd, "", commit_rr, reg=None, snap=snap)
            if hc_hit is not None:
                return hc_hit
    return None


def _check_unregistered_protected_repos_fast(raw_path: str, cwd: str = "", artifact_dir: str = "") -> dict | None:
    """Sub-millisecond lockless check against runtime/protected_repos.json for unregistered chats."""
    if not raw_path:
        return None
    if artifact_dir and hs._is_under_dir(raw_path, artifact_dir):
        return None
    data = _load_protected_repos_snapshot_fast()
    if not data:
        return None
    repos = data.get("protected_repos") if isinstance(data.get("protected_repos"), dict) else data
    if not isinstance(repos, dict) or not repos:
        return None

    try:
        expanded = os.path.expanduser(raw_path.strip())
        if cwd and not os.path.isabs(expanded):
            expanded = os.path.join(os.path.expanduser(cwd.strip()), expanded)
        cand_norm = os.path.normpath(os.path.realpath(expanded))
    except OSError:
        return None

    for entry in repos.values():
        if not isinstance(entry, dict) or not entry.get("active_roots"):
            continue
        prod_owners = entry.get("prod_owners") if isinstance(entry.get("prod_owners"), dict) else {}
        for raw_pp in entry.get("prod_paths") or []:
            if not str(raw_pp or "").strip():
                continue
            try:
                pp_norm = os.path.normpath(os.path.realpath(os.path.expanduser(str(raw_pp).strip())))
                matched = os.path.commonpath([cand_norm, pp_norm]) == pp_norm
            except (ValueError, OSError):
                matched = False
            if matched:
                proj_title = (
                    prod_owners.get(str(raw_pp))
                    or prod_owners.get(pp_norm)
                    or entry.get("project_title")
                    or (entry.get("active_roots") or ["God Mode"])[0]
                )
                return {
                    "decision": "force_ask",
                    "reason": (
                        f"God Mode Multi-Folder Customs: this file belongs to a repository currently protected "
                        f"by active God Mode Orchestrator '{proj_title}'. Confirm to proceed."
                    ),
                }
    return None


def _is_chat_paused_by_director(reg: dict, node: dict, tree_meta: dict) -> bool:
    if bool((node.get("director_hold") or {}).get("paused")):
        return True
    regia_id = str(tree_meta.get("active_regia_id") or node.get("root_chat_id") or "").strip()
    if regia_id and regia_id != node.get("chat_id"):
        regia_node = (reg.get("nodes") or {}).get(regia_id) or {}
        if bool((regia_node.get("director_hold") or {}).get("paused")):
            return True
    return False


def _is_paused_safe_internal_cmd(cmd: str, cwd: str) -> bool:
    if not hs._is_safe_internal_script_cmd(cmd, cwd=cwd):
        return False
    import shlex
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return False
    idx = 1
    while idx < len(tokens) and tokens[idx].startswith("-"):
        idx += 1
    if idx >= len(tokens):
        return False
    script_name = os.path.basename(tokens[idx]).lower()
    if script_name in ("update_status_bar.py", "reality_census_local.py"):
        return True
    if script_name == "god_mode.py" and idx + 1 < len(tokens):
        sub = tokens[idx + 1].strip().lower()
        return sub in (
            "check",
            "active-links",
            "director-status",
            "config-info",
            "doctor",
            "access-status",
            "env-status",
            "convoy-list",
            "refinery-check",
            "release-regia-status",
            "reality-census",
            "radar",
            "stalled-radar",
            "ack",
        )
    return False


def handle_pre_tool_use(payload: dict) -> dict:
    chat_id = str(payload.get("conversationId") or "").strip()
    reg = _fast_load_registry_if_member(chat_id)
    if reg is None:
        tool = payload.get("toolCall") or {}
        tname = str(tool.get("name") or "").strip()
        if tname in ("write_file", "edit_file"):
            args = tool.get("args") or {}
            raw_path = str(args.get("Path") or args.get("path") or args.get("file_path") or "").strip()
            customs_hit = _check_unregistered_protected_repos_fast(
                raw_path,
                cwd=str(payload.get("cwd") or "").strip(),
                artifact_dir=str(payload.get("artifactDirectoryPath") or "").strip(),
            )
            if customs_hit is not None:
                return customs_hit
        elif tname == "run_command":
            args = tool.get("args") or {}
            cmd = str(args.get("CommandLine") or "").strip()
            deploy_hit = _check_unregistered_deploy_fast(cmd, cwd=str(payload.get("cwd") or "").strip())
            if deploy_hit is not None:
                return deploy_hit
        return {"decision": "allow"}

    node = (reg.get("nodes") or {}).get(chat_id)
    if not node:
        return {"decision": "allow"}

    tool = payload.get("toolCall") or {}
    tname = str(tool.get("name") or "").strip()
    args = tool.get("args") or {}

    reg_lib = _get_reg_lib()
    artifact_dir = str(payload.get("artifactDirectoryPath") or "").strip()
    own_brain = reg_lib.get_brain_chat_dir(chat_id, transcript_path=payload.get("transcriptPath"))
    handover_path = str(node.get("handover_path") or "").strip()
    root_id = node.get("root_chat_id") or ""
    tree_meta = (reg.get("trees") or {}).get(root_id) or {}
    env_cfg = tree_meta.get("environments") or {}
    prod_locked = env_cfg.get("prod_locked", True) is not False
    prod_paths = list(tree_meta.get("prod_paths") or env_cfg.get("prod_paths") or []) if prod_locked else []
    dev_path = str(env_cfg.get("dev_path") or "").strip()
    ws_path = str(node.get("workspace_path") or tree_meta.get("workspace_path") or payload.get("cwd") or "").strip()
    is_regia = str(node.get("role") or "").strip().lower() in _ORCH_ROLES
    is_director = str(node.get("role") or "").strip().lower() in _DIR_ROLES
    owned = node.get("owned_paths") or []

    if tname in ("read_file", "view_file"):
        if is_regia:
            return {"decision": "allow"}
        raw_path = str(args.get("Path") or args.get("path") or args.get("file_path") or args.get("AbsolutePath") or "").strip()
        if raw_path:
            sec_blk, sec_reason = reg_lib.is_secret_file_path(raw_path, ws_path or payload.get("cwd") or None)
            if sec_blk:
                return {"decision": "deny", "reason": f"God Mode secret guard: {sec_reason}"}
        return {"decision": "allow"}

    if _is_chat_paused_by_director(reg, node, tree_meta):
        hold_reason = "God Mode Director Hold: chat is paused by Company Director. Wait for Resume/Approve."
        if tname in ("write_file", "edit_file"):
            return {"decision": "deny", "reason": hold_reason}
        if tname == "run_command":
            cmd = str(args.get("CommandLine") or "").strip()
            cmd_cwd = str(payload.get("cwd") or "").strip() or ws_path
            if not (hs._is_strictly_readonly_for_prod(cmd) or _is_paused_safe_internal_cmd(cmd, cmd_cwd)):
                return {"decision": "deny", "reason": hold_reason}

    if tname in ("write_file", "edit_file"):
        raw_path = str(args.get("Path") or args.get("path") or args.get("file_path") or "").strip()
        if not raw_path:
            return {"decision": "allow"}
        if hs._is_under_dir(raw_path, artifact_dir) or hs._is_under_dir(raw_path, own_brain):
            return {"decision": "allow"}
        if handover_path and hs._same_resolved_path(raw_path, handover_path, workspace_root=ws_path):
            return {"decision": "allow"}

        if is_director:
            return {
                "decision": "deny",
                "reason": (
                    f"God Mode Company Director guard: Director chats (**D) never edit repository files directly "
                    f"('{os.path.basename(raw_path) or raw_path}'). Dispatch a Convoy to a *0 Orchestrator instead."
                ),
            }

        if prod_paths:
            prod_match = reg_lib.is_path_under_prod(raw_path, prod_paths, workspace_root=ws_path or payload.get("cwd"))
            if prod_match:
                return {
                    "decision": "deny",
                    "reason": hs._prod_deny_reason(os.path.basename(raw_path) or raw_path, prod_match, dev_path, reg_lib),
                }

        if is_regia:
            if not _is_active_release_regia_chat(reg, chat_id, root_id, node=node):
                secret_hit_reg = hs._scan_write_payload_for_secrets(args)
                if secret_hit_reg:
                    return {
                        "decision": "deny",
                        "reason": f"God Mode secret guard: blocked literal secret pattern ({secret_hit_reg}) in Orchestrator write/edit payload.",
                    }
                if (
                    not _is_regia_allowed_coordination_or_manifest_path(
                        raw_path, ws_path, artifact_dir, own_brain, handover_path, reg_lib
                    )
                    and _is_code_tree_or_source_target(tree_meta, reg, root_id, ws_path, raw_path, reg_lib)
                ):
                    return {
                        "decision": "deny",
                        "reason": _build_regia_code_write_deny_reason(raw_path),
                    }
            return {"decision": "allow"}

        prot, prot_reason = reg_lib.is_protected_shared_path(raw_path, ws_path or None)
        if prot:
            return {"decision": "deny", "reason": f"God Mode anti-collision: {prot_reason}"}

        if owned and not any(hs._is_under_dir(raw_path, op, workspace_root=ws_path) for op in owned):
            return {
                "decision": "deny",
                "reason": (
                    f"God Mode anti-collision: '{os.path.basename(raw_path)}' is outside your owned_paths boundary. "
                    "Coordinate with the Orchestrator instead of editing another workstream's files."
                ),
            }

        secret_hit = hs._scan_write_payload_for_secrets(args)
        if secret_hit:
            return {
                "decision": "deny",
                "reason": f"God Mode secret guard: blocked literal secret pattern ({secret_hit}) in child write/edit payload.",
            }

    if tname == "run_command":
        cmd = str(args.get("CommandLine") or "").strip()
        raw_cwd = str(payload.get("cwd") or "").strip()
        cmd_cwd = raw_cwd or ws_path
        staging_path = str(env_cfg.get("staging_path") or "").strip()
        rr_live_map = _resolve_live_release_regias_from_reg(reg)
        all_reg_prods: list[str] = list(prod_paths)
        for tm in (reg.get("trees") or {}).values():
            if not isinstance(tm, dict) or tm.get("status") == "CLOSED":
                continue
            tm_env = tm.get("environments") if isinstance(tm.get("environments"), dict) else {}
            if tm_env.get("prod_locked", True) is False:
                continue
            for pp in (tm.get("prod_paths") or tm_env.get("prod_paths") or []):
                if str(pp or "").strip() and str(pp).strip() not in all_reg_prods:
                    all_reg_prods.append(str(pp).strip())

        deploy_hits = hs.detect_all_deploy_commands(
            cmd,
            cwd=cmd_cwd,
            prod_paths=all_reg_prods,
            staging_path=staging_path,
        )
        deploy_info = deploy_hits[0] if deploy_hits else None
        matched_rr = _match_release_regia_entry(rr_live_map, cmd, cmd_cwd) if rr_live_map else None
        blanket_dirs = hs.extract_blanket_git_add_dirs(cmd, cwd=cmd_cwd)
        blanket_add = bool(blanket_dirs)
        git_dangers = hs.detect_all_destructive_or_prod_git(cmd, cwd=cmd_cwd)
        git_danger = git_dangers[0] if git_dangers else None

        for inv in deploy_hits:
            inv_eff_dir = str(inv.get("effective_dir") or cmd_cwd).strip()
            inv_matched_rr = _match_release_regia_for_invocation(rr_live_map, inv, fallback_cwd=cmd_cwd) if rr_live_map else None
            inv_cloud_owner_rr = (
                _find_cloud_target_owner_for_invocation(rr_live_map, inv, fallback_cwd=cmd_cwd)
                if (rr_live_map and inv_matched_rr is None)
                else None
            )
            if inv_matched_rr is not None and chat_id != inv_matched_rr["active_regia_id"]:
                return {"decision": "deny", "reason": _build_release_regia_deny_reason(inv_matched_rr)}
            if inv_matched_rr is None and inv_cloud_owner_rr is not None:
                if chat_id != inv_cloud_owner_rr["active_regia_id"]:
                    return {"decision": "deny", "reason": _build_release_regia_deny_reason(inv_cloud_owner_rr)}
                return {
                    "decision": "deny",
                    "reason": (
                        f"God Mode Release Gatekeeper: cross-repository deploy denied on composite key (repo_key, cloud_target). "
                        f"Release Regia {inv_cloud_owner_rr.get('markdown_link')} is registered for '{inv_cloud_owner_rr.get('repo_key')}', "
                        f"NOT '{inv_eff_dir}'. Designate or switch to the Release Regia for that repository instead of deploying across repos."
                    ),
                }

        entity_id = str(tree_meta.get("entity_id") or node.get("entity_id") or "").strip()
        if entity_id:
            entity_obj = (reg.get("entities") or {}).get(entity_id) or {}
            deploy_gate = ((entity_obj.get("gates") or {}).get("deploy") or {})
            is_live_deploy = hs._matches_commit_or_deploy(hs.ENTITY_LIVE_DEPLOY_RX, cmd) or any(
                bool(inv.get("is_cloud_deploy") or inv.get("kind") == "god_mode_promote")
                for inv in deploy_hits
            )
            if entity_obj and deploy_gate.get("locked") is True and is_live_deploy:
                ent_name = str(entity_obj.get("entity_name") or entity_id)
                return {
                    "decision": "deny",
                    "reason": (
                        f"God Mode Company Director gate: 'deploy' gate is LOCKED for entity '{ent_name}'. "
                        "Unlock via director-gate after human approval."
                    ),
                }

        if is_director:
            if hs._is_director_forbidden_spawn_cmd(cmd):
                return {
                    "decision": "deny",
                    "reason": (
                        "God Mode Company Director guard: Directors coordinate *0 Orchestrators via 'director-attach' "
                        "and 'convoy-create', and cannot run 'spawn' or 'spawn-child' for child workstreams."
                    ),
                }
            prod_deny_dir = hs._check_prod_paths_command(
                cmd, cmd_cwd, ws_path, prod_paths, dev_path, False, env_cfg,
                artifact_dir, own_brain, handover_path, reg_lib,
            )
            if prod_deny_dir:
                return prod_deny_dir
            if not hs._is_safe_internal_script_cmd(cmd, cwd=cmd_cwd):
                if hs._matches_commit_or_deploy(FORBIDDEN_CHILD_GIT_DEPLOY_RX, cmd) or bool(deploy_hits) or bool(git_dangers):
                    return {
                        "decision": "deny",
                        "reason": (
                            "God Mode Company Director guard: Directors coordinate *0 Orchestrators and never run "
                            "mutative Git or deploy commands directly."
                        ),
                    }
                if blanket_add and (
                    matched_rr is not None
                    or any(_match_release_regia_by_dir(rr_live_map, bd or cmd_cwd) is not None for bd in blanket_dirs)
                ):
                    return {
                        "decision": "force_ask",
                        "reason": (
                            "God Mode Release Gatekeeper: blanket `git add .` / `-A` / `--all` detected. "
                            "Prefer selective staging (`git add <file1> <file2>`)."
                        ),
                    }
                if hs.INLINE_SCRIPT_EXEC_RX.search(cmd) or any(
                    hs.INLINE_SCRIPT_EXEC_RX.search(sub) for sub in hs.extract_command_substitutions(cmd)
                ):
                    return {
                        "decision": "deny",
                        "reason": (
                            "God Mode Company Director guard: inline script mutation/execution is forbidden in Director chats."
                        ),
                    }
                eff_dir_cwd = cmd_cwd or ws_path or os.getcwd()
                for target_p in hs._extract_extended_prod_targets(cmd, eff_dir_cwd, ws_path=ws_path):
                    in_repo_cwd = hs._is_under_dir(target_p, eff_dir_cwd) or (
                        bool(ws_path) and hs._is_under_dir(target_p, ws_path)
                    )
                    if (
                        hs._is_under_dir(target_p, artifact_dir)
                        or hs._is_under_dir(target_p, own_brain)
                        or hs._is_under_dir(target_p, reg_lib.RUNTIME_DIR)
                        or (not in_repo_cwd and hs._is_safe_temp_target(target_p))
                    ):
                        continue
                    return {
                        "decision": "deny",
                        "reason": (
                            f"God Mode Company Director guard: shell write to '{os.path.basename(target_p)}' "
                            "is forbidden in Director chats."
                        ),
                    }
            return {"decision": "allow"}

        prod_deny = hs._check_prod_paths_command(
            cmd, cmd_cwd, ws_path, prod_paths, dev_path, is_regia, env_cfg,
            artifact_dir, own_brain, handover_path, reg_lib,
        )
        if prod_deny:
            return prod_deny

        if is_regia:
            for inv in deploy_hits:
                inv_matched_rr = _match_release_regia_for_invocation(rr_live_map, inv, fallback_cwd=cmd_cwd) if rr_live_map else None
                if inv.get("is_cloud_deploy") and inv_matched_rr is None:
                    return {
                        "decision": "deny",
                        "reason": (
                            "God Mode Release Gatekeeper: no Release Regia is designated for this repository/cloud target tuple yet. "
                            "Designate one first via `god_mode.py init` + `god_mode.py release-regia-set --chat-id <regia_id>` before deploying."
                        ),
                    }
            if git_dangers and rr_live_map:
                first_destructive: tuple[dict, dict] | None = None
                for gd in git_dangers:
                    gd_rr = _match_release_regia_by_dir(rr_live_map, str(gd.get("effective_dir") or cmd_cwd)) or matched_rr
                    if gd_rr is not None:
                        if chat_id != gd_rr["active_regia_id"]:
                            return {"decision": "deny", "reason": _build_release_regia_deny_reason(gd_rr)}
                        if gd.get("is_destructive") and first_destructive is None:
                            first_destructive = (gd, gd_rr)
                if first_destructive is not None:
                    gd_hit, _ = first_destructive
                    return {
                        "decision": "force_ask",
                        "reason": (
                            f"God Mode Release Gatekeeper: destructive Git command (`{gd_hit['kind']}`) "
                            "detected on a Release Regia repository. Confirm explicitly before proceeding."
                        ),
                    }
            if blanket_add and rr_live_map:
                has_rr_blanket = matched_rr is not None or any(
                    _match_release_regia_by_dir(rr_live_map, bd or cmd_cwd) is not None
                    for bd in (blanket_dirs or [cmd_cwd])
                )
                if has_rr_blanket:
                    return {
                        "decision": "force_ask",
                        "reason": (
                            "God Mode Release Gatekeeper: blanket `git add` / `git commit -a` detected in a repository "
                            "with an active Release Regia. Use selective staging (`git add <file1> <file2>`) so parallel chats' work is not mixed."
                        ),
                    }
            commit_ctx_reg = hs.extract_git_commit_context(cmd, base_cwd=cmd_cwd) if "commit" in cmd else None
            commit_rr = (
                _match_release_regia_by_dir(rr_live_map, str((commit_ctx_reg or {}).get("effective_dir") or cmd_cwd))
                if (rr_live_map and commit_ctx_reg is not None)
                else matched_rr
            )
            if commit_rr is not None and chat_id != commit_rr["active_regia_id"]:
                hc_hit = _check_high_conflict_commit_force_ask(cmd, cmd_cwd, chat_id, commit_rr, reg=reg)
                if hc_hit is not None:
                    return hc_hit
            gate_deny = hs._check_regia_commit_gate(
                reg,
                node,
                cmd,
                cwd=cmd_cwd,
                prod_paths=all_reg_prods,
                staging_path=staging_path,
            )
            if gate_deny:
                return gate_deny
            if (
                not _is_active_release_regia_chat(reg, chat_id, root_id, node=node)
                and not hs._is_safe_internal_script_cmd(cmd, cwd=cmd_cwd)
                and _is_code_tree_or_source_target(tree_meta, reg, root_id, ws_path, "", reg_lib)
            ):
                eff_reg_cwd = cmd_cwd or ws_path or os.getcwd()
                for target_p in hs._extract_extended_prod_targets(cmd, eff_reg_cwd, ws_path=ws_path):
                    if _is_regia_allowed_coordination_or_manifest_path(
                        target_p, ws_path or eff_reg_cwd, artifact_dir, own_brain, handover_path, reg_lib
                    ):
                        continue
                    in_repo_scope = hs._is_under_dir(target_p, eff_reg_cwd) or (
                        bool(ws_path) and hs._is_under_dir(target_p, ws_path)
                    )
                    if in_repo_scope or _is_code_tree_or_source_target(tree_meta, reg, root_id, ws_path, target_p, reg_lib):
                        return {
                            "decision": "deny",
                            "reason": _build_regia_code_write_deny_reason(target_p, via_shell=True),
                        }
                if hs._has_unverified_inline_exec(cmd, cwd=eff_reg_cwd, ws_path=ws_path, reg_lib=reg_lib):
                    return {
                        "decision": "deny",
                        "reason": _build_regia_code_write_deny_reason("inline script / sed -i", via_shell=True),
                    }
            return {"decision": "allow"}

        cwd = raw_cwd if (raw_cwd and (not ws_path or hs._is_under_dir(raw_cwd, ws_path))) else (ws_path or raw_cwd)
        if not hs._is_safe_internal_script_cmd(cmd, cwd=cwd):
            secret_reads = hs._extract_shell_secret_read_targets(cmd, cwd, ws_path, reg_lib)
            if secret_reads:
                return {
                    "decision": "deny",
                    "reason": (
                        f"God Mode secret guard: reading secret file '{os.path.basename(secret_reads[0])}' "
                        "via shell is forbidden in child chats."
                    ),
                }
            if hs._matches_commit_or_deploy(FORBIDDEN_CHILD_GIT_DEPLOY_RX, cmd) or deploy_info is not None or git_danger is not None:
                regia_id = str(tree_meta.get("active_regia_id") or root_id or "").strip()
                regia_node = (reg.get("nodes") or {}).get(regia_id) or {}
                is_cross = bool(
                    node.get("project_id")
                    and regia_node.get("project_id")
                    and node["project_id"] != regia_node["project_id"]
                )
                handoff_cmd = (
                    f"bridge-send --to {regia_id} --kind REPORT --summary '<ready-to-release summary>'"
                    if is_cross and regia_id
                    else f"send_message(Recipient='{regia_id}', Message='<ready-to-release summary>')"
                )
                return {
                    "decision": "deny",
                    "reason": (
                        "God Mode anti-collision: mutative Git commands (commit, push, checkout, restore, reset, "
                        "clean, stash, switch, merge, rebase) and deployments are forbidden in child chats. "
                        "Your files are yours and verified locally, while Git saves and deployment belong solely to the Orchestrator. "
                        f"Do not stop passively: hand off your ready-to-release report immediately via {handoff_cmd}, "
                        "then close this child chat with `god_mode.py done`."
                    ),
                }
            if blanket_add:
                if node.get("domain") in reg_lib.HEAVY_CODING_DOMAINS:
                    return {
                        "decision": "deny",
                        "reason": (
                            "God Mode Release Gatekeeper: blanket `git add .` / `-A` / `--all` is forbidden in coding child chats. "
                            "Stage selectively only your own files (`git add <file1> <file2>`) so parallel workstreams are never mixed."
                        ),
                    }
                return {
                    "decision": "force_ask",
                    "reason": (
                        "God Mode Release Gatekeeper: blanket `git add .` / `-A` / `--all` detected in child chat. "
                        "Prefer selective staging (`git add <file1> <file2>`)."
                    ),
                }
            for target_p in hs._extract_extended_prod_targets(cmd, cwd, ws_path=ws_path):
                if (
                    hs._is_under_dir(target_p, artifact_dir)
                    or hs._is_under_dir(target_p, own_brain)
                    or (not (ws_path and hs._is_under_dir(target_p, ws_path)) and hs._is_safe_temp_target(target_p))
                ):
                    continue
                if handover_path and hs._same_resolved_path(target_p, handover_path, workspace_root=ws_path):
                    continue
                prot, prot_reason = reg_lib.is_protected_shared_path(target_p, ws_path or None)
                if prot:
                    return {"decision": "deny", "reason": f"God Mode anti-collision (shell): {prot_reason}"}
                if owned and ws_path and hs._is_under_dir(target_p, ws_path) and not any(hs._is_under_dir(target_p, op, workspace_root=ws_path) for op in owned):
                    return {
                        "decision": "deny",
                        "reason": (
                            f"God Mode anti-collision (shell): write to '{os.path.basename(target_p)}' "
                            "is outside your owned_paths boundary."
                        ),
                    }
            if not hs._is_verified_safe_child_shell(cmd, cwd, ws_path, owned, artifact_dir, own_brain, handover_path):
                return {
                    "decision": "force_ask",
                    "reason": (
                        "God Mode policy confirmation: ambiguous or indirect child shell command "
                        "(cannot statically prove strictly read-only or owned_paths scope). Confirm to run."
                    ),
                }

    if is_regia and tname == "invoke_subagent":
        sub_type = str(args.get("TypeName") or "").strip().lower()
        readonly_subagents = {"research", "browser"}
        is_readonly_sub = sub_type in readonly_subagents or sub_type.startswith("egm-")
        if (
            not is_readonly_sub
            and not _is_active_release_regia_chat(reg, chat_id, root_id, node=node)
            and _is_code_tree_or_source_target(tree_meta, reg, root_id, ws_path, "", reg_lib)
        ):
            return {
                "decision": "deny",
                "reason": (
                    f"God Mode Orchestrator (*0) code-isolation guard: delegating code edits to subagent '{sub_type or 'worker'}' "
                    "bypasses persistent *1 Department isolation, 5-box status bars, and owned_paths boundaries. "
                    "Spawn dedicated *1 'frontend' and 'backend' God Mode rooms via 'god_mode.py plan' + 'spawn' or 'spawn-child' instead."
                ),
            }

    if is_regia or is_director:
        return {"decision": "allow"}

    is_browser = tname.startswith("browser_") or (
        tname == "invoke_subagent" and str(args.get("TypeName") or "").strip() == "browser"
    )
    if is_browser:
        root_id = node.get("root_chat_id") or ""
        locks = ((reg.get("trees") or {}).get(root_id) or {}).get("locks") or {}
        b_lock = locks.get("browser")
        if b_lock and b_lock.get("holder_chat_id") != chat_id:
            holder_id = b_lock.get("holder_chat_id")
            holder_node = (reg.get("nodes") or {}).get(holder_id) or {}
            holder_waiting = holder_node.get("status") == "WAITING_HUMAN"
            not_expired = float(b_lock.get("expires_at") or 0.0) > time.time()
            if (not_expired or holder_waiting) and holder_node.get("status") not in ("DONE", "ARCHIVED"):
                holder = b_lock.get("holder_title") or holder_id
                return {
                    "decision": "deny",
                    "reason": f"God Mode resource lock: browser is currently held by '{holder}'.",
                }

    return {"decision": "allow"}



def _format_pending_callbacks_section(reg: dict, node: dict) -> str:
    """Formats single-shot [God Mode Callback Required] banner when unfulfilled return receipts exist on node."""
    cbs = node.get("pending_callbacks")
    if not isinstance(cbs, dict) or not cbs:
        single = node.get("pending_callback")
        if isinstance(single, dict) and single.get("reply_to_chat_id"):
            cbs = {str(single["reply_to_chat_id"]): single}
        else:
            return ""
    nodes = reg.get("nodes") or {}
    own_pid = str(node.get("project_id") or "").strip()
    lines = ["[God Mode Callback Required] Single-shot return receipt pending when your assigned task completes:"]
    for raw_caller, item in cbs.items():
        if not isinstance(item, dict):
            continue
        caller_id = str(item.get("reply_to_chat_id") or raw_caller).strip()
        if not caller_id:
            continue
        # Follow superseded_by chain if caller rolled over
        visited = {caller_id}
        cur_c = caller_id
        while cur_c in nodes and isinstance(nodes[cur_c], dict) and nodes[cur_c].get("superseded_by"):
            nxt = str(nodes[cur_c].get("superseded_by") or "").strip()
            if not nxt or nxt in visited:
                break
            visited.add(nxt)
            cur_c = nxt
        c_node = nodes.get(cur_c) if isinstance(nodes.get(cur_c), dict) else {}
        c_title = str(c_node.get("title") or item.get("reply_to_title") or cur_c[:8]).strip()
        c_pid = str(c_node.get("project_id") or item.get("reply_to_project_id") or "").strip()
        same_p = bool(own_pid and c_pid and own_pid == c_pid)
        wake_sfx = f" AND call `send_message(Recipient='{cur_c}', Message='<outcome>')`" if same_p else ""
        lines.append(
            f"- Return receipt to [{c_title}](conversation://{cur_c}) (`{item.get('kind') or 'DIRECTIVE'}`: {item.get('summary') or ''}): "
            f"run `god_mode.py bridge-send --to {cur_c} --kind REPORT --summary \"<outcome>\"`{wake_sfx}. "
            "Single-shot only: sending REPORT closes this callback automatically (never ping-pong)."
        )
    return "\n".join(lines) if len(lines) > 1 else ""


def _check_retired_node_and_successor(reg: dict | None, chat_id: str) -> tuple[bool, str]:
    """Returns (is_retired, live_successor_id) so archived/superseded/closed chats never receive hook updates."""
    if not isinstance(reg, dict) or not chat_id:
        return False, ""
    nodes = reg.get("nodes") or {}
    trees = reg.get("trees") or {}
    node = nodes.get(chat_id)
    if not isinstance(node, dict):
        return False, ""
    root_id = str(node.get("root_chat_id") or "").strip()
    tree = trees.get(root_id) if root_id else None
    is_retired = bool(
        node.get("superseded_by")
        or str(node.get("status") or "").upper() in ("ARCHIVED", "DONE", "CLOSED")
        or (isinstance(tree, dict) and tree.get("status") == "CLOSED")
    )
    if not is_retired:
        return False, ""
    cur = str(node.get("superseded_by") or "").strip()
    visited = {chat_id}
    while cur and cur not in visited:
        visited.add(cur)
        cn = nodes.get(cur)
        if not isinstance(cn, dict):
            break
        if not cn.get("superseded_by") and str(cn.get("status") or "").upper() not in ("ARCHIVED", "DONE", "CLOSED"):
            return True, cur
        cur = str(cn.get("superseded_by") or "").strip()
    return True, ""


def handle_post_tool_use(payload: dict) -> dict:
    chat_id = str(payload.get("conversationId") or "").strip()
    reg = _fast_load_registry_if_member(chat_id)
    if reg is None:
        return {}

    node = (reg.get("nodes") or {}).get(chat_id) or {}
    root_id = node.get("root_chat_id") or chat_id
    tree = (reg.get("trees") or {}).get(root_id) or {}
    locks = tree.get("locks") or {}
    holds_lock = any(isinstance(lv, dict) and lv.get("holder_chat_id") == chat_id for lv in locks.values())
    needs_inval_check = bool(str(node.get("role") or "").strip().lower() in _ORCH_ROLES and tree.get("integration_verified_at"))
    err = str(payload.get("error") or "")

    # Fast-exit without importing heavy modules or taking file locks when nothing applies
    if not holds_lock and not needs_inval_check and not err:
        return {}

    reg_lib = _get_reg_lib()

    # 1. Renew lease heartbeat ONLY if this chat currently holds a resource lock
    if holds_lock:
        reg_lib.renew_locks_heartbeat(chat_id)

    # 2. Invalidate integration_verified_at if Orchestrator modifies repo files after verification
    if needs_inval_check:
        tool = payload.get("toolCall") or {}
        tname = str(tool.get("name") or "").strip()
        args = tool.get("args") or {}
        artifact_dir = str(payload.get("artifactDirectoryPath") or "").strip()
        own_brain = reg_lib.get_brain_chat_dir(chat_id, transcript_path=payload.get("transcriptPath"))
        should_invalidate = False

        if tname in ("write_file", "edit_file"):
            raw_path = str(args.get("Path") or args.get("path") or args.get("file_path") or "").strip()
            if raw_path and not (
                hs._is_under_dir(raw_path, artifact_dir)
                or hs._is_under_dir(raw_path, own_brain)
                or hs._is_under_dir(raw_path, reg_lib.RUNTIME_DIR)
            ):
                should_invalidate = True
        elif tname == "run_command":
            cmd = str(args.get("CommandLine") or "").strip()
            cwd = str(payload.get("cwd") or "")
            if cmd and not hs.should_preserve_integration_verified(
                cmd,
                cwd=cwd,
                artifact_dir=artifact_dir,
                own_brain=own_brain,
                runtime_dir=reg_lib.RUNTIME_DIR,
                extra_safe_prefixes=reg_lib.EXTRA_SAFE_READONLY_PREFIXES,
            ):
                should_invalidate = True

        if should_invalidate:
            def _inv(cur: dict) -> dict:
                t = (cur.get("trees") or {}).get(root_id)
                if t:
                    t["integration_verified_at"] = None
                return cur
            reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _inv)

    # 3. High-confidence human blocker detection
    if err:
        hit = reg_lib.detect_human_blocker_text(err)
        if hit:
            code, reason = hit
            reg_lib.record_alert_in_registry(chat_id, code, reason, notify_mac=True)
    return {}



def _read_last_planner_text(transcript_path: str | None) -> str:
    if not transcript_path or not os.path.exists(transcript_path):
        return ""
    last_text = ""
    try:
        with open(transcript_path, "r", encoding="utf-8", errors="ignore") as fp:
            lines = fp.readlines()[-25:]
        for line in lines:
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if isinstance(obj, dict) and obj.get("type") == "PLANNER_RESPONSE":
                content = obj.get("content") or ""
                if isinstance(content, str) and content.strip():
                    last_text = content
    except Exception:
        return ""
    return last_text



def handle_stop(payload: dict) -> dict:
    chat_id = str(payload.get("conversationId") or "").strip()
    reg = _fast_load_registry_if_member(chat_id)
    if reg is None:
        return {}

    reg_lib = _get_reg_lib()
    node = _sync_own_metrics(chat_id, payload.get("transcriptPath"), payload.get("modelName"))
    if not node:
        return {}

    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    root_id = node.get("root_chat_id") or chat_id
    tree = (reg.get("trees") or {}).get(root_id) or {}
    soft_c = int(tree.get("soft_compacts") or 2)
    max_c = int(tree.get("max_compacts") or 3)
    comp = int(node.get("compactions") or 0)
    pct = node.get("memory_pct")
    health = reg_lib.evaluate_chat_health(comp, pct, soft_c, max_c, domain=node.get("domain") or "custom")

    if health == "ROLLOVER_NOW" and node.get("compact_alerted_at_count") != comp:
        ok, _ = reg_lib.send_notification(
            reg_lib.BRAND_TITLE,
            f"Context limit on {node.get('title') or chat_id[:8]}",
            f"Reached {comp}/{max_c} compactions: roll over to a fresh chat.",
            priority="normal",
        )
        if ok:
            def _mark_compact(cur: dict) -> dict:
                n = (cur.get("nodes") or {}).get(chat_id)
                if n:
                    n["compact_alerted_at_count"] = comp
                return cur
            reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _mark_compact)

    last_txt = _read_last_planner_text(payload.get("transcriptPath"))
    hit = reg_lib.detect_human_blocker_text(last_txt)
    if hit:
        code, reason = hit
        reg_lib.record_alert_in_registry(chat_id, code, reason, notify_mac=True)
    return {}



def run_hook_cli() -> int:
    parser = argparse.ArgumentParser(description="Antigravity God Mode PM lifecycle hook runner")
    parser.add_argument("--event", required=True, choices=["SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "Stop"])
    args = parser.parse_args()

    hm = sys.modules.get("god_mode_hook")
    disabled_fn = hm.__dict__.get("_is_disabled_fast", _is_disabled_fast) if hm is not None else _is_disabled_fast
    if disabled_fn():
        print(json.dumps({"decision": "allow"} if args.event == "PreToolUse" else {}))
        return 0

    stdin_fn = hm.__dict__.get("_read_stdin_json", _read_stdin_json) if hm is not None else _read_stdin_json
    payload = stdin_fn()
    handlers = {
        "SessionStart": ("handle_session_start", handle_session_start),
        "PreInvocation": ("handle_pre_invocation", handle_pre_invocation),
        "PreToolUse": ("handle_pre_tool_use", handle_pre_tool_use),
        "PostToolUse": ("handle_post_tool_use", handle_post_tool_use),
        "Stop": ("handle_stop", handle_stop),
    }
    fn_name, default_fn = handlers[args.event]
    handler_fn = hm.__dict__.get(fn_name, default_fn) if hm is not None else default_fn
    try:
        out = handler_fn(payload)
    except Exception as exc:
        _log_hook_error(args.event, exc)
        if args.event == "PreToolUse":
            tname = str(((payload.get("toolCall") or {}).get("name")) or "").strip()
            if tname in ("write_file", "edit_file", "run_command", "read_file", "view_file", "invoke_subagent") or tname.startswith("browser_"):
                out = {
                    "decision": "force_ask",
                    "reason": "God Mode safety fallback: PreToolUse validation error; confirm manually before executing.",
                }
            else:
                out = {"decision": "allow"}
        else:
            out = {}

    print(json.dumps(out, ensure_ascii=False))
    return 0

