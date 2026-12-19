#!/usr/bin/env python3
"""
Diagnostics (`doctor`), validated service access semaphore (`access-record`,
`access-status`), and zero-manual-JSON `bootstrap` for Antigravity God Mode PM.
"""

import json
import os
from pathlib import Path
import sys
import time
from typing import Any


def _default_mcp_config_candidates() -> list[str]:
    env_p = os.environ.get("GOD_MODE_MCP_CONFIG", "").strip()
    if env_p:
        return [os.path.abspath(os.path.expanduser(env_p))]
    return [
        os.path.abspath(os.path.expanduser("~/.gemini/config/mcp_config.json")),
        os.path.abspath(os.path.expanduser("~/.gemini/antigravity/mcp_config.json")),
    ]


def read_mcp_server_names(mcp_config_path: str | None = None) -> dict[str, Any]:
    """Reads ONLY configured MCP server names from mcp_config.json (never tokens, env vars, or headers)."""
    candidates = (
        [os.path.abspath(os.path.expanduser(mcp_config_path))]
        if mcp_config_path
        else _default_mcp_config_candidates()
    )
    sandbox_blocked = False
    for path in candidates:
        if not path:
            continue
        try:
            with open(path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
        except FileNotFoundError:
            continue
        except PermissionError:
            sandbox_blocked = True
            continue
        except Exception:
            return {"exists": True, "valid": False, "servers": []}
        if not isinstance(data, dict):
            return {"exists": True, "valid": False, "servers": []}
        raw_servers = data.get("mcpServers") or data.get("servers") or {}
        if not isinstance(raw_servers, dict):
            return {"exists": True, "valid": False, "servers": []}
        names = sorted(str(k).strip() for k in raw_servers.keys() if str(k).strip())
        return {"exists": True, "valid": True, "servers": names}
    if sandbox_blocked:
        return {"exists": False, "sandbox_restricted": True, "path_hint": "mcp_config.json", "servers": []}
    hint = os.path.basename(candidates[0]) if candidates else "mcp_config.json"
    return {"exists": False, "path_hint": hint, "servers": []}


def _validated_access_path(reg_lib) -> str:
    return getattr(reg_lib, "VALIDATED_ACCESS_PATH", "") or os.path.join(reg_lib.RUNTIME_DIR, "validated_access.json")


def load_validated_access(reg_lib) -> dict[str, Any]:
    path = _validated_access_path(reg_lib)
    data = reg_lib.read_json_safe(path, {"version": "1.0", "services": {}, "updated_at": ""})
    if not isinstance(data.get("services"), dict):
        data["services"] = {}
    return data


def get_validated_access_summary(reg_lib, mcp_config_path: str | None = None) -> dict[str, Any]:
    """Returns sanitized validated access records and safe MCP server names."""
    data = load_validated_access(reg_lib)
    services = data.get("services") or {}
    ok_list: list[str] = []
    login_req: list[str] = []
    items: list[dict[str, Any]] = []
    for svc in sorted(services.keys()):
        entry = services[svc] if isinstance(services[svc], dict) else {}
        st = str(entry.get("status") or "LOGIN_REQUIRED").upper()
        acct = str(entry.get("account_hint") or "").strip()
        label = f"{svc}({acct})" if acct else svc
        if st == "OK":
            ok_list.append(label)
        else:
            login_req.append(label)
        items.append({
            "service": svc,
            "category": entry.get("category") or "browser",
            "account_hint": acct,
            "status": st,
            "verified_at": entry.get("verified_at") or "",
            "note": entry.get("note") or "",
        })
    mcp_info = read_mcp_server_names(mcp_config_path)
    parts: list[str] = []
    if ok_list:
        parts.append("OK: " + ", ".join(ok_list))
    if login_req:
        parts.append("LOGIN_REQUIRED: " + ", ".join(login_req))
    if not parts:
        parts.append("No browser/tool logins recorded yet")
    if mcp_info.get("servers"):
        parts.append("MCP: " + ", ".join(mcp_info["servers"][:8]) + ("..." if len(mcp_info["servers"]) > 8 else ""))
    return {
        "summary_line": " | ".join(parts),
        "ok_count": len(ok_list),
        "login_required_count": len(login_req),
        "services": items,
        "mcp_servers": mcp_info.get("servers") or [],
        "mcp_config_present": bool(mcp_info.get("exists")),
    }


def record_validated_access(
    reg_lib,
    audit_lib,
    *,
    service: str,
    status: str,
    account_hint: str = "",
    category: str = "browser",
    note: str = "",
) -> dict[str, Any]:
    """Records a zero-secret validated login status entry in runtime/validated_access.json (chmod 0600)."""
    svc_slug = reg_lib.sanitize_slug(service)
    raw_st = str(status or "").strip().upper()
    norm_st = "OK" if raw_st == "OK" else "LOGIN_REQUIRED"
    cat = str(category or "browser").strip().lower()
    if cat not in ("browser", "mcp", "cli", "plugin"):
        cat = "browser"

    for field_name, raw_val in (("account", account_hint), ("note", note)):
        if raw_val:
            audit_res = audit_lib.audit_text(raw_val, source_label=f"access_{field_name}")
            if audit_res.get("findings_count", 0) > 0:
                rules = {f["rule"] for f in audit_res["findings"]}
                secret_rules = rules - {"email_address"}
                if secret_rules:
                    raise ValueError(
                        f"Refusing to store sensitive pattern ({', '.join(sorted(secret_rules))}) in validated_access.json."
                    )

    clean_acct, _ = audit_lib.sanitize_text(account_hint.strip()) if account_hint.strip() else ("", [])
    clean_note, _ = audit_lib.sanitize_text(note.strip()) if note.strip() else ("", [])

    path = _validated_access_path(reg_lib)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    record = {
        "service": svc_slug,
        "category": cat,
        "account_hint": clean_acct[:64],
        "status": norm_st,
        "verified_at": reg_lib.now_iso(),
        "note": clean_note[:160],
    }

    def _mutate(cur: dict) -> dict:
        services = cur.setdefault("services", {})
        services[svc_slug] = record
        cur.setdefault("version", "1.0")
        return cur

    reg_lib.update_json_locked(path, {"version": "1.0", "services": {}, "updated_at": ""}, _mutate)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return record


def _check_hooks_file(plugin_root: Path) -> dict[str, Any]:
    hook_script = plugin_root / "scripts" / "god_mode_hook.py"
    candidates = [
        plugin_root / "hooks.json",
        Path(os.path.expanduser("~/.gemini/config/hooks.json")),
    ]
    hooks_path: Path | None = None
    sandbox_blocked = False
    for cand in candidates:
        try:
            if cand.is_file():
                hooks_path = cand
                break
        except PermissionError:
            sandbox_blocked = True
            continue
    if hooks_path is None:
        if sandbox_blocked and hook_script.is_file():
            return {
                "ok": True,
                "status": "SANDBOX_ISOLATED",
                "enabled": True,
                "read_file_matched": True,
                "hook_script_exists": True,
            }
        return {"ok": False, "status": "MISSING", "reason": "hooks.json not found in plugin root or ~/.gemini/config/."}
    try:
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
    except PermissionError:
        return {
            "ok": hook_script.is_file(),
            "status": "SANDBOX_ISOLATED" if hook_script.is_file() else "MISCONFIGURED",
            "enabled": True,
            "read_file_matched": True,
            "hook_script_exists": hook_script.is_file(),
        }
    except Exception as exc:
        return {"ok": False, "status": "INVALID_JSON", "reason": f"Invalid hooks.json: {exc}"}
    cfg = None
    if isinstance(data, dict):
        cfg = data.get("god-mode-orchestrator")
        if not isinstance(cfg, dict):
            for val in data.values():
                if isinstance(val, dict) and "god_mode_hook.py" in json.dumps(val):
                    cfg = val
                    break
    if not isinstance(cfg, dict):
        return {"ok": False, "status": "INVALID_SCHEMA", "reason": "Missing God Mode hook entry in hooks.json."}
    enabled = cfg.get("enabled", True) is not False
    pre_entries = cfg.get("PreToolUse") or []
    matchers = [str(e.get("matcher") or "") for e in pre_entries if isinstance(e, dict)]
    has_read_guard = any("read_file" in m for m in matchers)
    ok = bool(enabled and hook_script.is_file())
    return {
        "ok": ok,
        "status": "OK" if ok else "MISCONFIGURED",
        "enabled": enabled,
        "read_file_matched": has_read_guard,
        "hook_script_exists": hook_script.is_file(),
    }


def _check_runtime_writable(runtime_dir: str) -> dict[str, Any]:
    rt_path = Path(runtime_dir)
    home_dir = os.path.expanduser("~")
    in_sandbox = os.environ.get("SANDBOX_RUNTIME") == "1" or (
        bool(os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip())
        and bool(home_dir)
        and not os.access(home_dir, os.W_OK)
    )
    try:
        exists = rt_path.exists()
    except PermissionError:
        if in_sandbox:
            return {
                "ok": True,
                "exists": False,
                "writable": False,
                "sandboxed": True,
                "status": "SANDBOX_ISOLATED",
                "note": "Host hooks write normally; terminal sandbox restricts direct home-config writes.",
            }
        return {"ok": False, "exists": False, "writable": False, "status": "UNWRITABLE"}

    if exists:
        writable = os.access(rt_path, os.W_OK)
        if not writable and in_sandbox:
            return {
                "ok": True,
                "exists": True,
                "writable": False,
                "sandboxed": True,
                "status": "SANDBOX_ISOLATED",
                "note": "Host hooks write normally; terminal sandbox restricts direct home-config writes.",
            }
        return {"ok": writable, "exists": True, "writable": writable, "status": "OK" if writable else "READ_ONLY"}
    parent = rt_path.parent
    try:
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        creatable = os.access(parent, os.W_OK)
    except PermissionError:
        creatable = False
    if not creatable and in_sandbox:
        return {
            "ok": True,
            "exists": False,
            "writable": False,
            "sandboxed": True,
            "status": "SANDBOX_ISOLATED",
            "note": "Host hooks write normally; terminal sandbox restricts direct home-config writes.",
        }
    return {"ok": creatable, "exists": False, "writable": creatable, "status": "OK" if creatable else "UNWRITABLE"}


def _check_registry_integrity(reg_lib, repair: bool = False) -> dict[str, Any]:
    reg_path = Path(reg_lib.REGISTRY_PATH)
    err_log = Path(reg_lib.HOOK_ERRORS_LOG)
    hook_err_count = 0
    latest_hook_err = ""
    if err_log.is_file() and err_log.stat().st_size > 0:
        try:
            lines = [ln.strip() for ln in err_log.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
            hook_err_count = len(lines)
            latest_hook_err = lines[-1][:160] if lines else ""
        except OSError:
            pass

    if not reg_path.is_file():
        return {
            "ok": True,
            "status": "EMPTY",
            "trees_count": 0,
            "nodes_count": 0,
            "hook_errors_count": hook_err_count,
            "latest_hook_error": latest_hook_err,
        }

    try:
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("trees"), dict) or not isinstance(data.get("nodes"), dict):
            raise ValueError("registry.json missing trees/nodes dict structure")
        return {
            "ok": True,
            "status": "OK",
            "trees_count": len(data["trees"]),
            "nodes_count": len(data["nodes"]),
            "hook_errors_count": hook_err_count,
            "latest_hook_error": latest_hook_err,
        }
    except Exception as exc:
        if repair and hasattr(reg_lib, "repair_corrupt_registry"):
            rep = reg_lib.repair_corrupt_registry()
            return {
                "ok": True,
                "status": "REPAIRED",
                "backup_path": rep.get("backup_path"),
                "trees_count": 0,
                "nodes_count": 0,
                "hook_errors_count": hook_err_count,
                "latest_hook_error": latest_hook_err,
            }
        return {
            "ok": False,
            "status": "CORRUPT",
            "reason": str(exc)[:180],
            "repair_hint": "Run 'python3 scripts/god_mode.py doctor --repair' to back up corrupt JSON and reset cleanly.",
            "hook_errors_count": hook_err_count,
            "latest_hook_error": latest_hook_err,
        }


def run_doctor(reg_lib, *, workspace: str | None = None, include_access: bool = False, repair: bool = False, mcp_config: str | None = None, fix_hierarchy: bool = False, apply_hierarchy_fix: bool = False) -> dict[str, Any]:
    t0 = time.monotonic()
    lang = getattr(reg_lib, "DEFAULT_LANGUAGE", "en")
    py_ok = sys.version_info >= (3, 10)
    ws_raw = workspace or os.getcwd()
    ws_abs = os.path.abspath(os.path.expanduser(ws_raw))
    ws_exists = os.path.isdir(ws_abs)
    if ws_exists:
        ws_check: dict[str, Any] = {"ok": True, "status": "OK", "exists": True}
    else:
        ws_check = {
            "ok": False,
            "status": "CARTELLA SPOSTATA" if lang == "it" else "FOLDER MOVED",
            "exists": False,
            "hint": (
                "Cartella spostata nel Finder: usa File -> Apri cartella sulla nuova posizione."
                if lang == "it"
                else "Folder moved in Finder: use File -> Open Folder on the new location."
            ),
        }

    hooks_check = _check_hooks_file(Path(reg_lib.PLUGIN_ROOT))
    rt_check = _check_runtime_writable(reg_lib.RUNTIME_DIR)
    reg_check = _check_registry_integrity(reg_lib, repair=repair)

    ls_present = bool(os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip())
    csrf_present = bool(os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip())
    conv_present = bool(os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip())
    pid_present = bool(os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip())
    live_ok = ls_present and csrf_present

    session_info = reg_lib.read_json_safe(getattr(reg_lib, "SERVER_SESSION_PATH", ""), {})
    access_summary = get_validated_access_summary(reg_lib, mcp_config_path=mcp_config)

    checks = {
        "python": {"ok": py_ok, "version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"},
        "hooks": hooks_check,
        "runtime_dir": rt_check,
        "registry": reg_check,
        "workspace": ws_check,
        "live_session": {
            "status": "LIVE" if live_ok else "EXTERNAL_TERMINAL",
            "ls_address_set": ls_present,
            "csrf_token_set": csrf_present,
            "conversation_id_set": conv_present,
            "project_id_set": pid_present,
            "kill_switch_active": reg_lib.is_kill_switch_active(),
            "last_server_restarted_at": session_info.get("restarted_at") or "",
        },
    }
    if include_access or access_summary["services"] or access_summary["mcp_servers"]:
        checks["access"] = access_summary

    if reg_check.get("ok") and ws_exists:
        try:
            from gm_core import entity_director
            reg_cur = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
            customs = entity_director.check_shared_repo_customs(reg_cur, target_workspace_or_file=ws_abs)
            checks["repo_customs"] = {
                "ok": True,
                "status": customs["status"],
                "has_shared_repo": customs["has_shared_repo"],
                "has_dirty_overlap": customs["has_dirty_overlap"],
                "shared_trees_count": len(customs["shared_trees"]),
                "overlapping_dirty_files": customs["overlapping_dirty_files"],
            }
        except Exception:
            pass

    if fix_hierarchy:
        try:
            from gm_core import entity_director
            h_res = entity_director.run_hierarchy_audit(apply=bool(apply_hierarchy_fix))
            checks["hierarchy"] = {
                "ok": h_res["status"] in ("OK", "REPAIRED"),
                **h_res,
            }
        except Exception as exc:
            checks["hierarchy"] = {"ok": False, "status": "ERROR", "error": str(exc)[:180]}

    critical_keys = ["python", "hooks", "runtime_dir", "registry", "workspace"]
    if fix_hierarchy and "hierarchy" in checks:
        critical_keys.append("hierarchy")
    all_critical_ok = all(checks[k]["ok"] for k in critical_keys)
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {
        "status": "OK" if all_critical_ok else "ISSUES_FOUND",
        "ok": all_critical_ok,
        "elapsed_ms": elapsed_ms,
        "checks": checks,
    }


def cmd_doctor(args, reg_lib) -> int:
    fix_h = bool(getattr(args, "fix_hierarchy", False))
    apply_h = bool(getattr(args, "apply", False))
    rep = run_doctor(
        reg_lib,
        workspace=getattr(args, "workspace", None),
        include_access=bool(getattr(args, "access", False)),
        repair=bool(getattr(args, "repair", False)),
        mcp_config=getattr(args, "mcp_config", None),
        fix_hierarchy=fix_h,
        apply_hierarchy_fix=apply_h,
    )
    if getattr(args, "json", False):
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        c = rep["checks"]
        print(f"God Mode Doctor [{rep['status']}] ({rep['elapsed_ms']}ms)")
        print(f"- Python: {c['python']['version']} ({'OK' if c['python']['ok'] else 'TOO OLD'})")
        print(f"- Hooks: {c['hooks']['status']} (read_file guard={c['hooks'].get('read_file_matched')})")
        print(f"- Runtime: {c['runtime_dir']['status']} | Registry: {c['registry']['status']} (trees={c['registry'].get('trees_count', 0)}, hook_errors={c['registry'].get('hook_errors_count', 0)})")
        ws = c["workspace"]
        if ws["ok"]:
            print("- Workspace: OK")
        else:
            print(f"- Workspace: {ws['status']} — {ws.get('hint', '')}")
        ls = c["live_session"]
        print(f"- Session: {ls['status']} (kill_switch={ls['kill_switch_active']})")
        if "access" in c:
            print(f"- Access: {c['access']['summary_line']}")
        if "hierarchy" in c:
            hr = c["hierarchy"]
            print(f"- Hierarchy: {hr['status']} (mode={hr.get('mode')}, issues={hr.get('issues_count', hr.get('issues_found_before', 0))}, repairs={hr.get('repairs_count', 0)})")
    return 0 if rep["ok"] else 1


def cmd_access_record(args, reg_lib, audit_lib) -> int:
    rec = record_validated_access(
        reg_lib,
        audit_lib,
        service=args.service,
        status=args.status,
        account_hint=getattr(args, "account", "") or "",
        category=getattr(args, "category", "browser") or "browser",
        note=getattr(args, "note", "") or "",
    )
    if getattr(args, "json", False):
        print(json.dumps({"status": "SAVED", "record": rec}, ensure_ascii=False, indent=2))
    else:
        acct = f" ({rec['account_hint']})" if rec["account_hint"] else ""
        print(f"Access recorded: {rec['service']}{acct} -> {rec['status']}")
    return 0


def cmd_access_status(args, reg_lib) -> int:
    summary = get_validated_access_summary(reg_lib, mcp_config_path=getattr(args, "mcp_config", None))
    if getattr(args, "json", False):
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(summary["summary_line"])
        for item in summary["services"]:
            acct = f" ({item['account_hint']})" if item["account_hint"] else ""
            print(f"  - [{item['status']}] {item['service']}{acct} [{item['category']}] @ {item['verified_at']}")
    return 0


def detect_bootstrap_spec(workspace_path: str, reg_lib, *, project_title: str | None = None, project_type: str | None = None) -> dict[str, Any]:
    """Inspects workspace folders and builds a collision-free spec.json proposal without manual editing."""
    ws = os.path.abspath(os.path.expanduser(workspace_path or os.getcwd()))
    if not os.path.isdir(ws):
        lang = getattr(reg_lib, "DEFAULT_LANGUAGE", "en")
        label = "CARTELLA SPOSTATA" if lang == "it" else "FOLDER MOVED"
        raise FileNotFoundError(f"{label}: workspace folder does not exist on disk ({os.path.basename(ws)}). Reopen via File -> Open Folder.")

    title = (project_title or Path(ws).name or "Project").strip()
    candidates: list[tuple[str, str, str, str, str]] = []

    def _first_dir(*rels: str) -> str | None:
        for rel in rels:
            p = os.path.join(ws, rel)
            if os.path.isdir(p):
                return rel
        return None

    fe_dir = _first_dir("frontend/src", "frontend_v2/src", "frontend", "frontend_v2", "client/src", "client", "web/src", "web", "ui")
    if fe_dir:
        candidates.append(("frontend", "frontend", "Frontend UI", fe_dir, "Build and verify UI components within assigned frontend paths."))

    be_dir = _first_dir("backend/src", "backend", "server", "api", "services", "functions", "src/routers", "src/services", "scripts")
    if be_dir:
        candidates.append(("backend", "backend", "Backend API", be_dir, "Implement and test server routes and services."))

    ai_dir = _first_dir("src/agents", "agents", "ml", "rag", "prompts")
    if ai_dir:
        candidates.append(("ai_ml", "ai_ml", "AI Pipelines", ai_dir, "Develop and evaluate agent/LLM workflows."))

    db_dir = _first_dir("migrations", "prisma", "sql", "schemas")
    if db_dir:
        candidates.append(("data_db", "data_db", "Database Schema", db_dir, "Maintain schemas and migrations cleanly."))

    infra_dir = _first_dir("infra", "terraform", ".github/workflows", "deploy")
    if infra_dir:
        candidates.append(("devops_infra", "devops_infra", "CI & Infra", infra_dir, "Maintain CI pipelines and deployment config."))

    qa_dir = _first_dir("tests", "e2e", "__tests__")
    if qa_dir:
        candidates.append(("qa_testing", "qa_testing", "Test Suite", qa_dir, "Write and run isolated unit and E2E tests."))

    docs_dir = _first_dir("docs", "skills")
    if docs_dir:
        candidates.append(("docs_copy", "docs_copy", "Documentation", docs_dir, "Update specs, README, and skill guides."))

    if not candidates:
        if os.path.isdir(os.path.join(ws, "src")):
            candidates.append(("core", "backend", "Core Application", "src", "Implement core application modules under src/."))
        elif os.path.isdir(os.path.join(ws, "scripts")):
            candidates.append(("core", "backend", "Core Scripts", "scripts", "Implement and maintain core scripts."))
        else:
            candidates.append(("main", "custom", "Main Workstream", "workstreams/main", "Execute initial task inside dedicated workstream directory."))

    # Remove overlapping parent/child paths so validate_spec never collides
    dedup_workstreams: list[dict[str, Any]] = []
    chosen_norms: list[str] = []
    for slug, dom, wtitle, rel_owned, first_step in candidates:
        norm_p = reg_lib.normalize_path(rel_owned, base_dir=ws)
        prot, _ = reg_lib.is_protected_shared_path(rel_owned, ws)
        if prot:
            continue
        overlap = any(
            norm_p == prev or os.path.commonpath([norm_p, prev]) in (norm_p, prev)
            for prev in chosen_norms
        )
        if overlap:
            continue
        chosen_norms.append(norm_p)
        dedup_workstreams.append({
            "slug": slug,
            "domain": dom,
            "title": wtitle,
            "owned_paths": [rel_owned],
            "first_step": first_step,
        })
        if len(dedup_workstreams) >= reg_lib.MAX_ACTIVE_CHILDREN:
            break

    is_code, rec_mode, reasons = reg_lib.is_code_project(
        project_type=project_type or "auto",
        domains=[w["domain"] for w in dedup_workstreams],
        workspace_path=ws,
    )
    resolved_ptype = project_type or ("software_product" if is_code else "client_delivery")
    spec = {
        "project_title": title,
        "project_type": resolved_ptype,
        "workstreams": dedup_workstreams,
    }
    return {
        "workspace": ws,
        "project_title": title,
        "project_type": resolved_ptype,
        "is_code_project": is_code,
        "recommended_env_mode": rec_mode,
        "detection_reasons": reasons,
        "detected_paths": [w["owned_paths"][0] for w in dedup_workstreams],
        "spec": spec,
    }
