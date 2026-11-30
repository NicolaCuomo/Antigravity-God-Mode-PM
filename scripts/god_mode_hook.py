#!/usr/bin/env python3
"""
Antigravity God Mode PM Lifecycle Hook Runner.
Features <5ms fast-path bypass for non-God-Mode chats, immediate kill switch,
fail-open error logging (hook_errors.log), anti-collision perimeter enforcement
(.env*, shared manifests, mutative Git/deploy blocks, safe temp/FD redirects),
resource lease heartbeat renewal, and Orchestrator pre-commit integration gate.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile
import time
import traceback

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_LOCAL_CONFIG_PATH = os.path.expanduser("~/.gemini/config/god-mode-local.json")
DEFAULT_RUNTIME_DIR = os.path.expanduser("~/.gemini/god-mode/runtime")
STATUS_BAR_SCRIPT = SCRIPT_DIR / "update_status_bar.py"

FORBIDDEN_CHILD_GIT_DEPLOY_RX = re.compile(
    r"(?:^|[;&|\s])(?:"
    r"git\s+(?:-C\s+\S+\s+)?(?:commit|push|merge|rebase|checkout|restore|reset|clean|stash|switch)"
    r"|firebase\s+deploy"
    r"|gcloud\s+run\s+deploy"
    r"|wrangler\s+deploy"
    r"|vercel\s+(?:deploy|--prod)"
    r")\b",
    re.IGNORECASE,
)

REGIA_COMMIT_DEPLOY_RX = re.compile(
    r"(?:^|[;&|\s])(?:"
    r"git\s+(?:-C\s+\S+\s+)?(?:commit|push)"
    r"|firebase\s+deploy"
    r"|gcloud\s+run\s+deploy"
    r"|wrangler\s+deploy"
    r"|vercel\s+(?:deploy|--prod)"
    r")\b",
    re.IGNORECASE,
)

SAFE_READONLY_CMD_RX = re.compile(
    r"^\s*(?:"
    r"git\s+(?:-C\s+\S+\s+)?(?:status|diff|log|show|branch|rev-parse)"
    r"|ls|cat|head|tail|wc|pwd|which|echo|grep|rg|find|stat"
    r"|pytest|python3?\s+(?:-B\s+)?-m\s+(?:pytest|py_compile|unittest)"
    r"|npm\s+(?:run\s+(?:build|lint|typecheck|test)|test)|npx\s+tsc"
    r")\b",
    re.IGNORECASE,
)

QUOTED_STRINGS_RX = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
HARMLESS_FD_REDIRECT_RX = re.compile(
    r"(?:^|\s)(?:[0-2]?>&[0-2]|(?:[0-2]|&)?>{1,2}\s*/dev/null)(?=\s|$|[;&|])"
)
SHELL_CHAINING_RX = re.compile(r"[;&|`<>]|\$\(")
SHELL_REDIRECT_TARGET_RX = re.compile(r"(?:^|\s)(?:[0-2]|&)?>{1,2}\s*([^\s;&|]+)")
SHELL_TEE_TARGET_RX = re.compile(r"\btee\s+(?:-a\s+)?([^\s;&|]+)")
SHELL_MUTATE_CMD_RX = re.compile(r"(?:^|[;&|])\s*(?:rm|mv|cp)\s+(.+?)(?:[;&|]|$)")

_REG_LIB = None
_COMPUTE_METRICS = None


def _resolve_fast_runtime_dir() -> str:
    env_rt = os.environ.get("GOD_MODE_RUNTIME_DIR", "").strip()
    if env_rt:
        return os.path.abspath(os.path.expanduser(env_rt))
    cfg_path = os.environ.get("GOD_MODE_LOCAL_CONFIG", "").strip()
    cfg_file = os.path.expanduser(cfg_path) if cfg_path else DEFAULT_LOCAL_CONFIG_PATH
    if cfg_file and os.path.exists(cfg_file):
        try:
            with open(cfg_file, "r", encoding="utf-8") as fp:
                cfg = json.load(fp)
            if isinstance(cfg, dict) and str(cfg.get("runtime_dir") or "").strip():
                return os.path.abspath(os.path.expanduser(str(cfg["runtime_dir"])))
        except Exception:
            pass
    return os.path.abspath(DEFAULT_RUNTIME_DIR)


RUNTIME_DIR = _resolve_fast_runtime_dir()
REGISTRY_PATH = os.path.join(RUNTIME_DIR, "registry.json")
DISABLED_SENTINEL = os.path.join(RUNTIME_DIR, "DISABLED")
HOOK_ERRORS_LOG = os.path.join(RUNTIME_DIR, "hook_errors.log")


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
    return os.path.exists(DISABLED_SENTINEL)


def _log_hook_error(event: str, exc: BaseException) -> None:
    try:
        os.makedirs(RUNTIME_DIR, exist_ok=True)
        ts = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        tb = traceback.format_exc().strip().replace("\n", " | ")
        with open(HOOK_ERRORS_LOG, "a", encoding="utf-8") as fp:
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
    if not chat_id or not os.path.exists(REGISTRY_PATH):
        return None
    try:
        with open(REGISTRY_PATH, "r", encoding="utf-8") as fp:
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


def _is_under_dir(path: str, base_dir: str) -> bool:
    if not path or not base_dir:
        return False
    try:
        np = os.path.normpath(os.path.realpath(os.path.expanduser(path.strip())))
        nb = os.path.normpath(os.path.realpath(os.path.expanduser(base_dir.strip())))
        return os.path.commonpath([np, nb]) == nb
    except ValueError:
        return False


def _is_safe_temp_target(raw_target: str) -> bool:
    t = raw_target.strip().strip("'\"")
    if not t or t == "/dev/null":
        return True
    if t.startswith(("/tmp/", "/private/tmp/", "$TMPDIR", "${TMPDIR}", "/var/folders/", "/private/var/folders/")):
        return True
    for cand in (os.environ.get("TMPDIR", "").strip(), tempfile.gettempdir()):
        if cand and _is_under_dir(t, cand):
            return True
    return False


def _is_safe_internal_script_cmd(cmd: str, cwd: str = "") -> bool:
    """Checks if cmd invokes ONLY this plugin's own status bar or orchestrator scripts without shell chaining."""
    unquoted = QUOTED_STRINGS_RX.sub(" ", cmd)
    if SHELL_CHAINING_RX.search(unquoted):
        return False
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return False
    if len(tokens) < 2:
        return False
    exe_base = os.path.basename(tokens[0]).lower()
    if exe_base not in ("python", "python3") and not exe_base.startswith("python3."):
        return False

    idx = 1
    while idx < len(tokens) and tokens[idx].startswith("-"):
        if tokens[idx] == "-m":
            return False
        idx += 1
    if idx >= len(tokens):
        return False

    script_tok = os.path.expanduser(tokens[idx])
    if not os.path.isabs(script_tok):
        base = cwd or str(SCRIPT_DIR.parent)
        script_tok = os.path.join(base, script_tok)
    script_real = os.path.realpath(script_tok)
    allowed_scripts = {
        os.path.realpath(str(SCRIPT_DIR / "update_status_bar.py")),
        os.path.realpath(str(SCRIPT_DIR / "god_mode.py")),
    }
    if script_real not in allowed_scripts:
        return False
    # Child chats should not disable global hooks directly via CLI
    if script_real == os.path.realpath(str(SCRIPT_DIR / "god_mode.py")) and idx + 1 < len(tokens):
        if tokens[idx + 1] == "disable":
            return False
    return True


def _extract_shell_write_targets(cmd: str, cwd: str, ws_path: str = "") -> list[str]:
    """Extracts explicit redirect/tee/rm/mv/cp targets while skipping quoted strings, FD redirects, and /dev/null."""
    unquoted = QUOTED_STRINGS_RX.sub(" ", cmd)
    cleaned = HARMLESS_FD_REDIRECT_RX.sub(" ", unquoted)
    targets: list[str] = []

    for m in SHELL_REDIRECT_TARGET_RX.finditer(cleaned):
        raw_t = m.group(1).strip().strip("'\"")
        if raw_t and not raw_t.startswith("&"):
            targets.append(raw_t)

    for m in SHELL_TEE_TARGET_RX.finditer(cleaned):
        raw_t = m.group(1).strip().strip("'\"")
        if raw_t and not raw_t.startswith("-"):
            targets.append(raw_t)

    for m in SHELL_MUTATE_CMD_RX.finditer(cleaned):
        segment = m.group(1)
        try:
            tokens = [tok for tok in shlex.split(segment) if not tok.startswith("-")]
        except ValueError:
            tokens = [tok for tok in segment.split() if not tok.startswith("-")]
        if tokens:
            if re.search(r"\brm\s+", m.group(0)):
                targets.extend(tokens)
            else:
                targets.append(tokens[-1])

    resolved: list[str] = []
    for raw_t in targets:
        if raw_t == "/dev/null" or raw_t.startswith("$"):
            continue
        if os.path.isabs(raw_t) or raw_t.startswith("~"):
            abs_t = os.path.normpath(os.path.realpath(os.path.expanduser(raw_t)))
        elif cwd:
            abs_t = os.path.normpath(os.path.realpath(os.path.join(cwd, raw_t)))
        else:
            continue
        if ws_path and _is_under_dir(abs_t, ws_path):
            resolved.append(abs_t)
            continue
        if _is_safe_temp_target(raw_t) or _is_safe_temp_target(abs_t):
            continue
        resolved.append(abs_t)
    return resolved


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

    detected_model = reg_lib.detect_chat_model_from_transcript(chat_id) or model_name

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
        node["updated_at"] = reg_lib.now_iso()
        return cur

    updated = reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _mutate)
    return (updated.get("nodes") or {}).get(chat_id)


def _format_bridge_injection(messages: list[dict]) -> str:
    lines = ["[God Mode Cross-Project Bridge] Messages received for this chat:"]
    for m in messages:
        lines.append(f"- ({m.get('kind', 'MSG')}) from `{m.get('from_chat_id', '?')}`: {m.get('summary', '')}")
        for ap in m.get("artifact_paths") or []:
            lines.append(f"  Artifact: {ap}")
    return "\n".join(lines)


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
        reg_lib.gc_closed_trees()
    except Exception:
        pass

    if not chat_id:
        return {}
    inbox_dir = os.path.join(reg_lib.BRIDGE_INBOX_DIR, chat_id)
    if not os.path.isdir(inbox_dir):
        return {}

    msgs = reg_lib.pop_unread_bridge_messages(chat_id)
    if not msgs:
        return {}
    return {"injectSteps": [{"systemMessage": {"systemMessage": _format_bridge_injection(msgs)}}]}


def handle_pre_invocation(payload: dict) -> dict:
    chat_id = str(payload.get("conversationId") or "").strip()
    if not chat_id:
        return {}

    reg = _fast_load_registry_if_member(chat_id)
    inbox_dir = os.path.join(RUNTIME_DIR, "bridge", "inbox", chat_id)
    has_inbox = os.path.isdir(inbox_dir)
    if reg is None and not has_inbox:
        return {}

    reg_lib = _get_reg_lib()
    injections: list[dict] = []
    if has_inbox:
        msgs = reg_lib.pop_unread_bridge_messages(chat_id)
        if msgs:
            injections.append({"systemMessage": {"systemMessage": _format_bridge_injection(msgs)}})

    if reg is None:
        return {"injectSteps": injections, "terminationBehavior": ""} if injections else {}

    node = _sync_own_metrics(chat_id, payload.get("transcriptPath"), payload.get("modelName"))
    if not node:
        return {"injectSteps": injections, "terminationBehavior": ""} if injections else {}

    # Auto-ACK when the user replies to a chat in WAITING_HUMAN
    if node.get("status") == "WAITING_HUMAN" and int(payload.get("invocationNum") or 0) == 1 and payload.get("lastUserInput"):
        def _auto_ack(cur: dict) -> dict:
            n = (cur.get("nodes") or {}).get(chat_id)
            if n and n.get("status") == "WAITING_HUMAN":
                n["status"] = "ACTIVE"
                if n.get("needs_human"):
                    n["needs_human"]["ack"] = True
                    n["needs_human"]["acked_at"] = reg_lib.now_iso()
                n["updated_at"] = reg_lib.now_iso()
            return cur
        reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _auto_ack)
        node["status"] = "ACTIVE"

    reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
    root_id = node.get("root_chat_id") or chat_id
    tree = (reg.get("trees") or {}).get(root_id) or {}
    soft_c = int(tree.get("soft_compacts") or 2)
    max_c = int(tree.get("max_compacts") or 3)

    if node.get("role") in ("regia", "orchestrator"):
        alerts = reg_lib.get_active_alerts(reg, root_chat_id=root_id)
        if alerts:
            alert_lines = ["[God Mode Action Required] Child chats awaiting user confirmation:"]
            for a in alerts:
                a_title = str(a.get("title") or a["chat_id"][:8]).strip()
                alert_lines.append(f"- [{a_title}](conversation://{a['chat_id']}) [{a['code']}]: {a['reason']}")
            alert_lines.append("Notify the user clearly and include the native conversation link directly in your reply.")
            injections.append({"systemMessage": {"systemMessage": "\n".join(alert_lines)}})

        _, active_children = reg_lib.get_active_nodes_for_chat(reg, chat_id, exclude_self=True)
        if active_children:
            compute_fn = _get_compute_metrics()
            status_map = {
                "ACTIVE": "active",
                "WAITING_HUMAN": "waiting for human",
                "BLOCKED": "blocked",
            }
            active_lines = [
                "[God Mode Active Chats] Currently active workstreams linked to this Orchestrator (completed/archived excluded):"
            ]
            for child in active_children:
                cid_child = str(child.get("chat_id") or "")
                c_title = str(child.get("title") or cid_child[:8]).strip()
                c_comp = int(child.get("compactions") or 0)
                if compute_fn and cid_child:
                    c_tr = reg_lib.get_transcript_path(cid_child)
                    if os.path.exists(c_tr):
                        try:
                            c_comp = int(
                                (compute_fn(c_tr, reg_lib.COMPACTION_THRESHOLD, system_estimate=reg_lib.SYSTEM_PROMPT_ESTIMATE) or {}).get("compactions") or 0
                            )
                        except Exception:
                            pass
                c_status = status_map.get(str(child.get("status") or "ACTIVE"), "active")
                active_lines.append(f"- [{c_title}](conversation://{cid_child}) (Compact {c_comp}/{max_c}, {c_status})")
            active_lines.append(
                "Use these native Markdown links directly when summarizing active chats (never HTML tables) and omit completed/archived chats unless requested. "
                "To sync live Antigravity titles run `god_mode.py active-links --live-titles`."
            )
            injections.append({"systemMessage": {"systemMessage": "\n".join(active_lines)}})
    else:
        comp = int(node.get("compactions") or 0)
        pct = node.get("memory_pct")
        health = reg_lib.evaluate_chat_health(comp, pct, soft_c, max_c, domain=node.get("domain") or "custom")
        if health == "ROLLOVER_NOW":
            injections.append({
                "systemMessage": {
                    "systemMessage": (
                        f"[God Mode Critical Context] This chat reached {comp} compactions ({pct}%). "
                        "Update your HANDOVER file immediately and trigger rollover before editing more code."
                    )
                }
            })

    return {"injectSteps": injections, "terminationBehavior": ""} if injections else {}


def _check_regia_commit_gate(reg: dict, node: dict, cmd: str) -> dict | None:
    """Blocks git commit/deploy in Orchestrator while coding child chats remain open or unverified."""
    if not REGIA_COMMIT_DEPLOY_RX.search(cmd):
        return None
    reg_lib = _get_reg_lib()
    root_id = node.get("root_chat_id") or node["chat_id"]
    tree = (reg.get("trees") or {}).get(root_id) or {}
    coding_children = [
        n for n in (reg.get("nodes") or {}).values()
        if n.get("root_chat_id") == root_id
        and n.get("role") not in ("regia", "orchestrator")
        and n.get("domain") in reg_lib.HEAVY_CODING_DOMAINS
    ]
    if not coding_children:
        return None

    open_children = [n for n in coding_children if n.get("status") not in ("DONE", "ARCHIVED")]
    if open_children:
        names = ", ".join(str(n.get("title") or n["chat_id"][:8]) for n in open_children[:3])
        return {
            "decision": "deny",
            "reason": (
                f"God Mode integration gate: coding child chats are still open ({names}). "
                "Wait for them to finish before running git commit or deploy."
            ),
        }

    if not tree.get("integration_verified_at"):
        return {
            "decision": "deny",
            "reason": (
                "God Mode integration gate: run unified build/tests and record pass via "
                "'god_mode.py verify-integration' before git commit or deploy."
            ),
        }
    return None


def handle_pre_tool_use(payload: dict) -> dict:
    chat_id = str(payload.get("conversationId") or "").strip()
    reg = _fast_load_registry_if_member(chat_id)
    if reg is None:
        return {"decision": "allow"}

    node = (reg.get("nodes") or {}).get(chat_id)
    if not node:
        return {"decision": "allow"}

    tool = payload.get("toolCall") or {}
    tname = str(tool.get("name") or "").strip()
    args = tool.get("args") or {}

    if node.get("role") in ("regia", "orchestrator"):
        if tname == "run_command":
            gate_deny = _check_regia_commit_gate(reg, node, str(args.get("CommandLine") or ""))
            if gate_deny:
                return gate_deny
        return {"decision": "allow"}

    reg_lib = _get_reg_lib()
    artifact_dir = str(payload.get("artifactDirectoryPath") or "").strip()
    own_brain = reg_lib.get_brain_chat_dir(chat_id)
    handover_path = str(node.get("handover_path") or "").strip()
    ws_path = str(node.get("workspace_path") or payload.get("cwd") or "").strip()
    owned = node.get("owned_paths") or []

    if tname in ("write_file", "edit_file"):
        raw_path = str(args.get("Path") or args.get("path") or args.get("file_path") or "").strip()
        if not raw_path:
            return {"decision": "allow"}
        if _is_under_dir(raw_path, artifact_dir) or _is_under_dir(raw_path, own_brain):
            return {"decision": "allow"}
        if handover_path and reg_lib.normalize_path(raw_path) == reg_lib.normalize_path(handover_path):
            return {"decision": "allow"}

        prot, prot_reason = reg_lib.is_protected_shared_path(raw_path, ws_path or None)
        if prot:
            return {"decision": "deny", "reason": f"God Mode anti-collision: {prot_reason}"}

        if owned and not any(_is_under_dir(raw_path, op) for op in owned):
            return {
                "decision": "deny",
                "reason": (
                    f"God Mode anti-collision: '{os.path.basename(raw_path)}' is outside your owned_paths boundary. "
                    "Coordinate with the Orchestrator instead of editing another workstream's files."
                ),
            }

    if tname == "run_command":
        cmd = str(args.get("CommandLine") or "").strip()
        cwd = str(payload.get("cwd") or ws_path or "")
        if not _is_safe_internal_script_cmd(cmd, cwd=cwd):
            if FORBIDDEN_CHILD_GIT_DEPLOY_RX.search(cmd):
                return {
                    "decision": "deny",
                    "reason": (
                        "God Mode anti-collision: mutative Git commands (commit, push, checkout, restore, reset, "
                        "clean, stash, switch, merge, rebase) and deployments are forbidden in child chats."
                    ),
                }
            for target_p in _extract_shell_write_targets(cmd, cwd, ws_path=ws_path):
                if _is_under_dir(target_p, artifact_dir) or _is_under_dir(target_p, own_brain):
                    continue
                if handover_path and target_p == reg_lib.normalize_path(handover_path):
                    continue
                prot, prot_reason = reg_lib.is_protected_shared_path(target_p, ws_path or None)
                if prot:
                    return {"decision": "deny", "reason": f"God Mode anti-collision (shell): {prot_reason}"}
                if owned and ws_path and _is_under_dir(target_p, ws_path) and not any(_is_under_dir(target_p, op) for op in owned):
                    return {
                        "decision": "deny",
                        "reason": (
                            f"God Mode anti-collision (shell): write to '{os.path.basename(target_p)}' "
                            "is outside your owned_paths boundary."
                        ),
                    }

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


def handle_post_tool_use(payload: dict) -> dict:
    chat_id = str(payload.get("conversationId") or "").strip()
    reg = _fast_load_registry_if_member(chat_id)
    if reg is None:
        return {}

    reg_lib = _get_reg_lib()
    node = (reg.get("nodes") or {}).get(chat_id) or {}

    # 1. Renew lease heartbeat for any resource locks held by this chat
    reg_lib.renew_locks_heartbeat(chat_id)

    # 2. Invalidate integration_verified_at if Orchestrator modifies repo files after verification
    root_id = node.get("root_chat_id") or chat_id
    tree = (reg.get("trees") or {}).get(root_id) or {}
    if node.get("role") in ("regia", "orchestrator") and tree.get("integration_verified_at"):
        tool = payload.get("toolCall") or {}
        tname = str(tool.get("name") or "").strip()
        args = tool.get("args") or {}
        artifact_dir = str(payload.get("artifactDirectoryPath") or "").strip()
        own_brain = reg_lib.get_brain_chat_dir(chat_id)
        should_invalidate = False

        if tname in ("write_file", "edit_file"):
            raw_path = str(args.get("Path") or args.get("path") or args.get("file_path") or "").strip()
            if raw_path and not (
                _is_under_dir(raw_path, artifact_dir)
                or _is_under_dir(raw_path, own_brain)
                or _is_under_dir(raw_path, reg_lib.RUNTIME_DIR)
            ):
                should_invalidate = True
        elif tname == "run_command":
            cmd = str(args.get("CommandLine") or "").strip()
            cwd = str(payload.get("cwd") or "")
            is_safe_extra = any(cmd.startswith(pfx) for pfx in reg_lib.EXTRA_SAFE_READONLY_PREFIXES)
            if (
                cmd
                and not SAFE_READONLY_CMD_RX.search(cmd)
                and not REGIA_COMMIT_DEPLOY_RX.search(cmd)
                and not _is_safe_internal_script_cmd(cmd, cwd=cwd)
                and not is_safe_extra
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
    err = str(payload.get("error") or "")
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Antigravity God Mode PM lifecycle hook runner")
    parser.add_argument("--event", required=True, choices=["SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "Stop"])
    args = parser.parse_args()

    if _is_disabled_fast():
        print(json.dumps({"decision": "allow"} if args.event == "PreToolUse" else {}))
        return 0

    payload = _read_stdin_json()
    try:
        if args.event == "SessionStart":
            out = handle_session_start(payload)
        elif args.event == "PreInvocation":
            out = handle_pre_invocation(payload)
        elif args.event == "PreToolUse":
            out = handle_pre_tool_use(payload)
        elif args.event == "PostToolUse":
            out = handle_post_tool_use(payload)
        else:
            out = handle_stop(payload)
    except Exception as exc:
        _log_hook_error(args.event, exc)
        out = {"decision": "allow"} if args.event == "PreToolUse" else {}

    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
