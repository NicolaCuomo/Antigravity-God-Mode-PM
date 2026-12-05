#!/usr/bin/env python3
"""Antigravity ConversationService RPC client, transcript/brain adapters, server restart tracking, and notifications."""

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

from gm_core import config as cfg
from gm_core import naming
from gm_core import storage


def _conv_rpc(method: str, payload: dict) -> dict:
    gm_mod = sys.modules.get("god_mode")
    fn = getattr(gm_mod, "call_conversation_service", None) if gm_mod else None
    if callable(fn) and fn is not call_conversation_service:
        return fn(method, payload)
    return call_conversation_service(method, payload)


class ExternalTerminalError(RuntimeError):
    """Raised when live Antigravity RPC/session env vars are missing (e.g., external terminal)."""



def call_conversation_service(method: str, payload: dict) -> dict:
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not ls_addr or not csrf:
        if cfg.DEFAULT_LANGUAGE == "it":
            raise ExternalTerminalError(
                "Sessione live Antigravity non rilevata (ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN assenti da terminale esterno).\n"
                "Esegui il comando da una chat Antigravity oppure lancia 'python3 scripts/god_mode.py doctor' per verificare l'ambiente."
            )
        raise ExternalTerminalError(
            "Live Antigravity session not detected (ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN missing in external terminal).\n"
            "Run this command inside an active Antigravity chat, or run 'python3 scripts/god_mode.py doctor' to inspect your setup."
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



def _resolve_live_project_id(chat_id: str | None) -> str:
    """Reads the immutable projectId of a conversation from ConversationService.GetConversation (with env fallback)."""
    if not chat_id:
        return ""
    try:
        resp = _conv_rpc("GetConversation", {"conversationId": chat_id})
        conv = resp.get("conversation") or resp
        if isinstance(conv, dict):
            meta = conv.get("metadata") or {}
            pid = str(meta.get("projectId") or "").strip()
            if pid:
                return pid
    except Exception:
        pass
    env_cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    env_pid = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    if env_pid and env_cid and env_cid == chat_id:
        return env_pid
    return ""



def _align_state_project_id(state: dict, force_align_slugs: set[str] | None = None) -> dict | None:
    """Aligns state['project_id'] and non-cross-project workstreams to the Orchestrator's real projectId."""
    orch_id = str(state.get("orchestrator_id") or "").strip()
    live_pid = _resolve_live_project_id(orch_id)
    if not live_pid:
        return None
    old_pid = str(state.get("project_id") or "").strip()
    state_ws = storage.normalize_path(state["workspace_path"]) if state.get("workspace_path") else ""
    aligned_slugs: list[str] = []
    changed = False
    if live_pid != old_pid:
        state["project_id"] = live_pid
        changed = True
    for c in state.get("cantieri") or []:
        c_slug = str(c.get("slug") or "")
        explicit_cross = bool(c.get("explicit_cross_project"))
        c_ws = storage.normalize_path(c["target_workspace"]) if c.get("target_workspace") else state_ws
        same_ws = bool(state_ws and c_ws and c_ws == state_ws)
        should_align = (force_align_slugs and c_slug in force_align_slugs) or (
            not explicit_cross and (same_ws or not c.get("target_project_id") or c.get("target_project_id") == old_pid)
        )
        if should_align and c.get("target_project_id") != live_pid:
            c["target_project_id"] = live_pid
            c["explicit_cross_project"] = False
            aligned_slugs.append(c_slug)
            changed = True
    if not changed:
        return None
    return {"from": old_pid, "to": live_pid, "aligned_workstreams": aligned_slugs}



def _resolve_live_conversation_info(chat_id: str) -> dict | None:
    """Queries GetConversation for the real live title and archived flag."""
    if not chat_id:
        return None
    try:
        resp = _conv_rpc("GetConversation", {"conversationId": chat_id})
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



def resolve_brain_dir_from_transcript(transcript_path: str | None) -> str | None:
    """Extracts the parent brain directory from a transcriptPath across Antigravity editions."""
    raw = str(transcript_path or "").strip()
    if not raw:
        return None
    norm = os.path.abspath(os.path.expanduser(raw)).replace("\\", "/")
    m = re.match(r"^(.*?/brain)/[^/]+/", norm)
    if m:
        return os.path.normpath(m.group(1))
    return None



def _candidate_brain_dirs() -> list[str]:
    dirs = [cfg.BRAIN_DIR]
    explicit_env = (os.environ.get("GOD_MODE_BRAIN_DIR") or os.environ.get("ANTIGRAVITY_BRAIN_DIR") or "").strip()
    cfg_brain = str((cfg.LOCAL_CONFIG or {}).get("brain_dir") or "").strip()
    if not explicit_env and not cfg_brain and os.path.normpath(cfg.BRAIN_DIR) == os.path.normpath(os.path.abspath(cfg.DEFAULT_BRAIN_DIR)):
        for edition in ("antigravity-cli", "antigravity-ide"):
            cand = os.path.abspath(os.path.expanduser(f"~/.gemini/{edition}/brain"))
            if cand not in dirs:
                dirs.append(cand)
    return dirs



def get_brain_chat_dir(chat_id: str, transcript_path: str | None = None) -> str:
    bdir = resolve_brain_dir_from_transcript(transcript_path)
    if bdir:
        return os.path.join(bdir, chat_id)
    for cand_bdir in _candidate_brain_dirs():
        cand = os.path.join(cand_bdir, chat_id)
        if os.path.isdir(cand):
            return cand
    return os.path.join(cfg.BRAIN_DIR, chat_id)



def get_transcript_path(chat_id: str, transcript_path: str | None = None) -> str:
    explicit = str(transcript_path or "").strip()
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    for cand_bdir in _candidate_brain_dirs():
        cand = os.path.join(cand_bdir, chat_id, ".system_generated", "logs", "transcript.jsonl")
        if os.path.isfile(cand):
            return cand
    return os.path.join(cfg.BRAIN_DIR, chat_id, ".system_generated", "logs", "transcript.jsonl")



def detect_chat_model_from_transcript(chat_id: str | None, transcript_path: str | None = None) -> str | None:
    """Reads the active model from the latest PLANNER_RESPONSE entry in transcript.jsonl."""
    if not chat_id and not transcript_path:
        return None
    transcript = get_transcript_path(chat_id or "", transcript_path=transcript_path)
    if not os.path.exists(transcript):
        return None
    last_model = None
    try:
        with open(transcript, "r", encoding="utf-8", errors="ignore") as fp:
            for line in fp:
                if "PLANNER_RESPONSE" not in line or '"model"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict) and obj.get("type") == "PLANNER_RESPONSE" and obj.get("model"):
                    last_model = str(obj["model"]).strip()
    except Exception:
        return None
    return last_model



def inspect_transcript_activity(chat_id: str, transcript_path: str | None = None) -> dict:
    """Inspects transcript.jsonl last event timestamp/type and file age for dormant detection."""
    tr_path = (transcript_path or "").strip() or (get_transcript_path(chat_id) if chat_id else "")
    if not tr_path or not os.path.isfile(tr_path):
        return {"exists": False, "last_event_ts": None, "age_seconds": None, "last_event_type": None}
    last_ts: float | None = None
    last_type: str | None = None
    try:
        with open(tr_path, "r", encoding="utf-8", errors="ignore") as fp:
            lines = fp.readlines()[-10:]
        for line in reversed(lines):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except Exception:
                continue
            if isinstance(obj, dict):
                last_type = str(obj.get("type") or "").strip() or None
                for key in ("timestamp", "createdAt", "created_at", "ts"):
                    if obj.get(key) is not None:
                        last_ts = storage._parse_iso_ts(obj.get(key))
                        if last_ts is not None:
                            break
                break
        if last_ts is None:
            last_ts = os.path.getmtime(tr_path)
    except OSError:
        return {"exists": True, "last_event_ts": None, "age_seconds": None, "last_event_type": last_type}
    age = max(0.0, time.time() - last_ts) if last_ts is not None else None
    return {
        "exists": True,
        "last_event_ts": last_ts,
        "age_seconds": round(age, 1) if age is not None else None,
        "last_event_type": last_type,
    }



def sync_server_session_restart(current_ls_address: str | None = None) -> dict:
    """Passively detects language-server restarts via ANTIGRAVITY_LS_ADDRESS changes (zero timers)."""
    ls_addr = (
        current_ls_address
        if current_ls_address is not None
        else os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    ).strip()
    if not ls_addr:
        return {"restarted": False, "ls_address": "", "marked_dormant": 0}

    session_path = cfg.SERVER_SESSION_PATH or os.path.join(cfg.RUNTIME_DIR, "server_session.json")
    prev = storage.read_json_safe(session_path, {})
    prev_addr = str(prev.get("last_ls_address") or "").strip()

    if not prev_addr:
        try:
            storage.write_json_atomic(session_path, {
                "last_ls_address": ls_addr,
                "session_started_at": storage.now_iso(),
                "updated_at": storage.now_iso(),
            })
        except PermissionError:
            pass
        return {"restarted": False, "ls_address": ls_addr, "marked_dormant": 0}

    if prev_addr == ls_addr:
        return {"restarted": False, "ls_address": ls_addr, "marked_dormant": 0}

    marked_count = 0
    try:
        storage.write_json_atomic(session_path, {
            "last_ls_address": ls_addr,
            "previous_ls_address": prev_addr,
            "restarted_at": storage.now_iso(),
            "updated_at": storage.now_iso(),
        })
    except PermissionError:
        pass

    def _mark_dormant(cur: dict) -> dict:
        nonlocal marked_count
        nodes = cur.get("nodes") or {}
        for n in nodes.values():
            if n.get("status") == "ACTIVE" and str(n.get("ls_address") or "").strip() != ls_addr:
                if not n.get("dormant_after_restart"):
                    n["dormant_after_restart"] = True
                    n["dormant_reason"] = "dormant_after_restart"
                    n["restart_detected_at"] = storage.now_iso()
                    marked_count += 1
        return cur

    try:
        if os.path.isfile(cfg.REGISTRY_PATH):
            storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mark_dormant)
    except PermissionError:
        pass

    return {
        "restarted": True,
        "ls_address": ls_addr,
        "previous_ls_address": prev_addr,
        "marked_dormant": marked_count,
    }



def _find_terminal_notifier() -> str | None:
    for cand in cfg.TERMINAL_NOTIFIER_CANDIDATES:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    found = shutil.which("terminal-notifier")
    return found if found else None



def _tn_safe_text(raw: str, max_len: int) -> str:
    txt = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw or "")).strip()[:max_len]
    if txt.startswith("["):
        return "\\" + txt
    if txt.startswith("-"):
        return " " + txt
    return txt or " "



def escape_applescript_string(raw: str, max_len: int = 240) -> str:
    """Escapes backslashes, double quotes, and control chars for safe AppleScript strings."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw or "")).strip()[:max_len]
    return cleaned.replace("\\", "\\\\").replace('"', '\\"')



def _as_argv_text(raw: str, max_len: int) -> str:
    """Normalizes text passed as osascript argv items so control characters never break AppleScript."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw or "")).strip()
    return cleaned[:max_len] or " "



def send_notification(
    title: str,
    subtitle: str,
    message: str,
    sound: str = "Glass",
    priority: str = "normal",
    debounce_seconds: int = cfg.GLOBAL_NOTIFY_DEBOUNCE_SECONDS,
) -> tuple[bool, str]:
    """
    Sends a native desktop notification with global debounce:
    - macOS: terminal-notifier (-activate com.google.antigravity) with osascript fallback.
    - Linux: notify-send (best-effort).
    - Other / headless: clean no-op without raising.
    """
    for _mod_name in ("god_mode_registry", "god_mode"):
        _m = sys.modules.get(_mod_name)
        _fn = _m.__dict__.get("send_notification") if _m is not None else None
        if callable(_fn) and _fn is not send_notification:
            return _fn(title, subtitle, message, sound=sound, priority=priority, debounce_seconds=debounce_seconds)

    backend_pref = os.environ.get("GOD_MODE_NOTIFY_BACKEND", "auto").strip().lower()
    if backend_pref in ("noop", "none", "off", "disabled"):
        return False, "disabled_by_env"

    now_ts = time.time()
    last_info = storage.read_json_safe(cfg.LAST_NOTIFY_PATH, {"ts": 0.0, "priority": "normal"})
    within_debounce = (now_ts - float(last_info.get("ts") or 0.0)) < debounce_seconds
    is_critical = priority == "critical"

    if within_debounce and not is_critical:
        return False, "debounced_global"

    play_sound = bool(sound) and not within_debounce
    safe_sound = re.sub(r"[^A-Za-z0-9 _.-]", "", str(sound or "")).strip()[:40] or "Glass"
    sent_ok = False
    last_err = ""

    if sys.platform == "darwin":
        tn_bin = None if backend_pref == "osascript" else _find_terminal_notifier()
        if tn_bin:
            tn_cmd = [
                tn_bin,
                "-title", _tn_safe_text(title, 80),
                "-subtitle", _tn_safe_text(subtitle, 100),
                "-message", _tn_safe_text(message, 220),
                "-activate", cfg.ANTIGRAVITY_BUNDLE_ID,
            ]
            if play_sound:
                tn_cmd.extend(["-sound", safe_sound])
            try:
                res = subprocess.run(tn_cmd, capture_output=True, text=True, timeout=6.0)
                if res.returncode == 0:
                    sent_ok = True
                else:
                    last_err = (res.stderr or res.stdout or f"terminal-notifier exit {res.returncode}").strip()
            except Exception as exc:
                last_err = str(exc)

        if not sent_ok:
            safe_msg = _as_argv_text(message, 220)
            safe_title = _as_argv_text(title, 80)
            safe_sub = _as_argv_text(subtitle, 100)
            attempts: list[list[str]] = []
            if play_sound:
                script_snd = (
                    "on run argv\n"
                    "display notification (item 1 of argv) with title (item 2 of argv) "
                    "subtitle (item 3 of argv) sound name (item 4 of argv)\n"
                    "end run"
                )
                attempts.append(["/usr/bin/osascript", "-e", script_snd, safe_msg, safe_title, safe_sub, safe_sound])
            script_plain = (
                "on run argv\n"
                "display notification (item 1 of argv) with title (item 2 of argv) "
                "subtitle (item 3 of argv)\n"
                "end run"
            )
            attempts.append(["/usr/bin/osascript", "-e", script_plain, safe_msg, safe_title, safe_sub])
            for cmd in attempts:
                try:
                    res = subprocess.run(cmd, capture_output=True, text=True, timeout=4.0)
                    if res.returncode == 0:
                        sent_ok = True
                        break
                    last_err = (res.stderr or res.stdout or f"exit {res.returncode}").strip()
                except Exception as exc:
                    last_err = str(exc) or last_err
            if not sent_ok:
                return False, last_err

    elif sys.platform.startswith("linux"):
        notify_bin = shutil.which("notify-send")
        if not notify_bin:
            return False, "notify_send_unavailable"
        urgency = "critical" if is_critical else "normal"
        cmd = [notify_bin, "-u", urgency, "-a", title[:80], subtitle[:100], message[:220]]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=4.0)
            if res.returncode != 0:
                return False, (res.stderr or res.stdout or f"notify-send exit {res.returncode}").strip()
            sent_ok = True
        except Exception as exc:
            return False, str(exc)
    else:
        return False, "notifier_unavailable"

    if sent_ok:
        try:
            storage.update_json_locked(
                cfg.LAST_NOTIFY_PATH,
                {"ts": 0.0},
                lambda _: {"ts": now_ts, "priority": priority, "title": subtitle[:80]},
            )
        except Exception:
            pass

        if sys.platform == "darwin" and play_sound and os.environ.get("GOD_MODE_AUDIO_FALLBACK", "").strip() == "1":
            sound_file = f"/System/Library/Sounds/{sound}.aiff"
            if os.path.exists(sound_file) and os.path.exists("/usr/bin/afplay"):
                try:
                    subprocess.Popen(
                        ["/usr/bin/afplay", sound_file],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except Exception:
                    pass
        return True, ""
    return False, last_err

