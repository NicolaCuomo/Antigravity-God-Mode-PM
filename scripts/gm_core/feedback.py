#!/usr/bin/env python3
"""Zero-Leak operational feedback capture and pre-filled GitHub Issue export."""

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
import urllib.parse

import security_audit as audit_lib
from gm_core import alerts_spool
from gm_core import bridge_locks
from gm_core import config as cfg
from gm_core import storage


def _subproc_run(*args, **kwargs):
    gm_mod = sys.modules.get("god_mode")
    sp = getattr(gm_mod, "subprocess", subprocess) if gm_mod else subprocess
    return sp.run(*args, **kwargs)


FEEDBACK_CATEGORY_MAP = {
    "ux": "Bug",
    "status": "Dormant chat / status mismatch",
    "routing": "Bridge / handover",
    "domains": "Custom domains / lights",
}
DEFAULT_FEEDBACK_REPO_URL = "https://github.com/your-org/Antigravity-God-Mode-PM"



def _get_plugin_version() -> str:
    manifest_path = cfg.PLUGIN_ROOT / "plugin.json"
    if manifest_path.is_file():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            ver = str(data.get("version") or "").strip()
            if ver:
                return ver
        except Exception:
            pass
    return "1.3.0"



def _feedback_dir() -> str:
    path = os.path.join(cfg.RUNTIME_DIR, "feedback")
    os.makedirs(path, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path



def _normalize_github_repo_url(raw: str | None) -> str:
    val = str(raw or "").strip().rstrip("/")
    if not val:
        return DEFAULT_FEEDBACK_REPO_URL
    if val.endswith(".git"):
        val = val[:-4]
    git_ssh_prefix = "git@" + "github.com:"
    ssh_scheme_prefix = "ssh://git@" + "github.com/"
    if val.startswith(git_ssh_prefix):
        val = "https://github.com/" + val[len(git_ssh_prefix):].lstrip("/")
    elif val.startswith(ssh_scheme_prefix):
        val = "https://github.com/" + val[len(ssh_scheme_prefix):].lstrip("/")
    elif re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", val):
        val = f"https://github.com/{val}"
    if val.startswith("https://github.com/") or val.startswith("http://github.com/"):
        return val.rstrip("/")
    return DEFAULT_FEEDBACK_REPO_URL



def _resolve_feedback_repo_url(explicit_url: str | None = None) -> str:
    if explicit_url and str(explicit_url).strip():
        return _normalize_github_repo_url(explicit_url)
    env_repo = os.environ.get("GOD_MODE_FEEDBACK_REPO", "").strip()
    if env_repo:
        return _normalize_github_repo_url(env_repo)
    cfg_repo = str(cfg.LOCAL_CONFIG.get("feedback_repo_url") or "").strip()
    if cfg_repo:
        return _normalize_github_repo_url(cfg_repo)
    try:
        proc = _subproc_run(
            ["git", "-C", str(cfg.PLUGIN_ROOT), "config", "--get", "remote.origin.url"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0 and "github.com" in proc.stdout:
            return _normalize_github_repo_url(proc.stdout.strip())
    except Exception:
        pass
    return DEFAULT_FEEDBACK_REPO_URL



def _github_owner_repo(repo_url: str) -> str:
    parsed = urllib.parse.urlparse(repo_url)
    parts = [p for p in parsed.path.strip("/").split("/") if p]
    if len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return "your-org/Antigravity-God-Mode-PM"



def _anonymize_chat_ref(chat_id: str | None) -> str:
    cid = str(chat_id or "").strip()
    if not cid:
        return ""
    return f"chat_{hashlib.sha256(cid.encode('utf-8')).hexdigest()[:8]}"



def _collect_anonymized_diagnostics(chat_id: str | None, extra_terms: list[str]) -> dict:
    reg_raw = storage.read_json_safe(cfg.REGISTRY_PATH, {"trees": {}, "nodes": {}})
    if not isinstance(reg_raw, dict):
        reg_raw = {"trees": {}, "nodes": {}}
    reg = alerts_spool.overlay_spooled_alerts(reg_raw)
    trees = reg.get("trees") if isinstance(reg.get("trees"), dict) else {}
    nodes = reg.get("nodes") if isinstance(reg.get("nodes"), dict) else {}

    active_trees = sum(1 for t in trees.values() if isinstance(t, dict) and str(t.get("status") or "").upper() != "ARCHIVED")
    status_counts: dict[str, int] = {}
    dormant_count = 0
    active_alerts = 0
    for node in nodes.values():
        if not isinstance(node, dict):
            continue
        st = str(node.get("status") or "ACTIVE").upper()
        status_counts[st] = status_counts.get(st, 0) + 1
        if node.get("active_alert") or st == "WAITING_HUMAN":
            active_alerts += 1
        if st in cfg.ACTIVE_NODE_STATUSES:
            act = bridge_locks.evaluate_chat_activity(node)
            if act.get("is_dormant"):
                dormant_count += 1

    sb_preset = str(
        cfg.STATUS_BAR_CFG.get("project_type")
        or cfg.LOCAL_CONFIG.get("project_type")
        or "default"
    ).strip()

    diag: dict = {
        "plugin_version": _get_plugin_version(),
        "schema_version": cfg.CURRENT_SCHEMA_VERSION,
        "python_version": platform.python_version(),
        "os_platform": platform.system(),
        "os_release": platform.release(),
        "language": cfg.DEFAULT_LANGUAGE,
        "status_bar_preset": sb_preset,
        "active_trees_count": active_trees,
        "total_nodes_count": len(nodes),
        "status_counts": status_counts,
        "active_alerts_count": active_alerts,
        "dormant_nodes_count": dormant_count,
    }

    cid = str(chat_id or "").strip()
    if cid:
        node = nodes.get(cid)
        if isinstance(node, dict):
            act = bridge_locks.evaluate_chat_activity(node)
            diag["target_node"] = {
                "chat_ref": _anonymize_chat_ref(cid),
                "role": str(node.get("role") or ""),
                "domain": str(node.get("domain") or ""),
                "status": str(node.get("status") or ""),
                "depth": int(node.get("depth") or 0),
                "run_state": act.get("run_state") or "",
                "execution_state": act.get("execution_state") or "",
                "is_dormant": bool(act.get("is_dormant")),
                "dormant_reason": str(act.get("dormant_reason") or ""),
                "unread_bridge_count": int(act.get("unread_bridge_count") or 0),
                "transcript_age_seconds": act.get("transcript_age_seconds"),
            }
        else:
            diag["target_node"] = {"chat_ref": _anonymize_chat_ref(cid), "found_in_registry": False}

    cleaned, _ = audit_lib.sanitize_structure(diag, extra_terms=extra_terms)
    return cleaned



def cmd_feedback_log(args: argparse.Namespace) -> int:
    """Collects operational diagnostics, scrubs all sensitive data, and saves an anonymized feedback JSON locally."""
    extra_terms = audit_lib.load_extra_terms(getattr(args, "extra_term", None) or [], None)
    category = str(args.category or "ux").strip().lower()
    issue_category = FEEDBACK_CATEGORY_MAP.get(category, "Bug")
    raw_summary = str(args.summary or "").strip()
    if not raw_summary:
        raise ValueError("Summary cannot be empty.")

    diagnostics = _collect_anonymized_diagnostics(getattr(args, "chat_id", None), extra_terms)
    ts_compact = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    digest = hashlib.sha256(f"{ts_compact}:{category}:{raw_summary}".encode("utf-8")).hexdigest()[:8]
    feedback_id = f"fb_{ts_compact}_{digest}"

    raw_record = {
        "feedback_id": feedback_id,
        "created_at": storage.now_iso(),
        "category": category,
        "issue_category": issue_category,
        "summary": raw_summary,
        "diagnostics": diagnostics,
    }
    clean_record, redactions = audit_lib.sanitize_structure(raw_record, extra_terms=extra_terms)
    clean_record["redactions_applied"] = redactions

    serialized = json.dumps(clean_record, ensure_ascii=False, indent=2)
    audit_res = audit_lib.audit_text(serialized, extra_terms=extra_terms, source_label="feedback_log")
    if audit_res["findings_count"] > 0:
        print(json.dumps({
            "status": "BLOCKED_BY_AUDIT",
            "audit": audit_res,
        }, ensure_ascii=False, indent=2))
        return 2

    fb_dir = _feedback_dir()
    out_path = os.path.join(fb_dir, f"feedback_{ts_compact}_{digest}.json")
    storage.write_json_atomic(out_path, clean_record)
    try:
        os.chmod(out_path, 0o600)
    except OSError:
        pass

    result = {
        "status": "LOGGED",
        "feedback_id": feedback_id,
        "category": category,
        "issue_category": issue_category,
        "file_path": out_path,
        "redactions_applied": redactions,
        "audit": audit_res,
        "record": clean_record,
    }
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(
            f"Saved anonymized feedback ({feedback_id}, category={category}) to {out_path}. "
            f"Redactions={len(redactions)}, audit={audit_res['status']}."
        )
    return 0



def _resolve_feedback_file(file_arg: str | None, use_latest: bool) -> str | None:
    if file_arg:
        return os.path.abspath(os.path.expanduser(file_arg))
    fb_dir = _feedback_dir()
    if not os.path.isdir(fb_dir):
        return None
    candidates = [
        os.path.join(fb_dir, fname)
        for fname in os.listdir(fb_dir)
        if fname.startswith("feedback_") and fname.endswith(".json") and os.path.isfile(os.path.join(fb_dir, fname))
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: (os.path.getmtime(p), os.path.basename(p)), reverse=True)
    return candidates[0]



def cmd_feedback_export(args: argparse.Namespace) -> int:
    """Validates an anonymized feedback bundle via security_audit and emits a pre-filled GitHub Issue URL (dry-run default)."""
    target_path = _resolve_feedback_file(getattr(args, "file", None), bool(getattr(args, "latest", False)))
    if not target_path or not os.path.isfile(target_path):
        err = {"status": "NO_FEEDBACK_FILE", "message": "No feedback bundle found. Run 'god_mode.py feedback-log' first."}
        print(json.dumps(err, ensure_ascii=False, indent=2) if getattr(args, "json", False) else err["message"])
        return 1

    with open(target_path, "r", encoding="utf-8") as fp:
        raw_text = fp.read()

    extra_terms = audit_lib.load_extra_terms(getattr(args, "extra_term", None) or [], None)
    raw_audit = audit_lib.audit_text(raw_text, extra_terms=extra_terms, source_label="feedback_file")

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        err = {"status": "INVALID_JSON", "file_path": target_path, "message": str(exc)}
        print(json.dumps(err, ensure_ascii=False, indent=2) if getattr(args, "json", False) else f"Invalid feedback JSON: {exc}")
        return 1

    cat_key = str(payload.get("category") or "ux").strip().lower()
    issue_cat = str(payload.get("issue_category") or FEEDBACK_CATEGORY_MAP.get(cat_key, "Bug")).strip()
    summary_txt = str(payload.get("summary") or "").strip()
    diag_obj = payload.get("diagnostics") if isinstance(payload.get("diagnostics"), dict) else {}

    title_snippet = " ".join(summary_txt.split())[:72]
    if len(" ".join(summary_txt.split())) > 72:
        title_snippet = title_snippet.rstrip() + "..."
    issue_title = f"[Feedback]: [{issue_cat}] {title_snippet}"

    diag_json = json.dumps(diag_obj, ensure_ascii=False, indent=2)
    if len(diag_json) > 4000:
        diag_json = diag_json[:3970] + "\n... [truncated]"

    issue_body = (
        f"### Category\n{issue_cat}\n\n"
        f"### Observed vs Expected Behavior\n{summary_txt}\n\n"
        f"### Anonymized Diagnostic Bundle\n```json\n{diag_json}\n```\n"
    )

    body_audit = audit_lib.audit_text(issue_title + "\n" + issue_body, extra_terms=extra_terms, source_label="issue_payload")
    all_findings = list(raw_audit["findings"]) + list(body_audit["findings"])
    combined_audit = {
        "status": "PASS" if not all_findings else "FAIL",
        "findings_count": len(all_findings),
        "findings": all_findings,
    }

    do_send = bool(getattr(args, "send", False)) and not bool(getattr(args, "dry_run", False))
    if combined_audit["findings_count"] > 0:
        blocked = {
            "status": "BLOCKED_BY_AUDIT",
            "dry_run": not do_send,
            "file_path": target_path,
            "audit": combined_audit,
            "message": "Export blocked: Zero-Leak audit detected sensitive patterns in feedback payload.",
        }
        if getattr(args, "json", False):
            print(json.dumps(blocked, ensure_ascii=False, indent=2))
        else:
            print(f"{blocked['message']} (findings={combined_audit['findings_count']})")
        return 2

    repo_url = _resolve_feedback_repo_url(getattr(args, "repo_url", None))
    owner_repo = _github_owner_repo(repo_url)
    query = urllib.parse.urlencode({
        "template": "ux_feedback.yml",
        "title": issue_title,
        "category": issue_cat,
        "summary": summary_txt,
        "diagnostics": diag_json,
    })
    issue_url = f"{repo_url}/issues/new?{query}"

    if do_send and not bool(getattr(args, "confirm_send", False)):
        confirm_res = {
            "status": "CONFIRMATION_REQUIRED",
            "dry_run": True,
            "send_requested": True,
            "confirm_flag": "--confirm-send",
            "file_path": target_path,
            "repo_url": repo_url,
            "owner_repo": owner_repo,
            "issue_title": issue_title,
            "issue_url": issue_url,
            "audit": combined_audit,
            "message": "Explicit consent required: inspect the preview URL and re-run with --send --confirm-send to create the GitHub issue.",
        }
        if getattr(args, "json", False):
            print(json.dumps(confirm_res, ensure_ascii=False, indent=2))
        else:
            print(f"{confirm_res['message']}\nPreview URL: {issue_url}")
        return 2

    if do_send and bool(getattr(args, "confirm_send", False)):
        cmd = [
            "gh", "issue", "create",
            "--repo", owner_repo,
            "--title", issue_title,
            "--body", issue_body,
            "--label", "feedback",
            "--label", "ux",
        ]
        try:
            proc = _subproc_run(cmd, capture_output=True, text=True, timeout=30)
        except FileNotFoundError:
            err = {
                "status": "GH_CLI_MISSING",
                "dry_run": False,
                "file_path": target_path,
                "issue_url": issue_url,
                "audit": combined_audit,
                "message": "GitHub CLI ('gh') is not installed. Use the pre-filled issue_url manually.",
            }
            print(json.dumps(err, ensure_ascii=False, indent=2) if getattr(args, "json", False) else f"{err['message']}\n{issue_url}")
            return 1
        if proc.returncode != 0:
            err = {
                "status": "GH_SEND_FAILED",
                "dry_run": False,
                "returncode": proc.returncode,
                "stderr": (proc.stderr or "").strip(),
                "issue_url": issue_url,
                "audit": combined_audit,
            }
            print(json.dumps(err, ensure_ascii=False, indent=2) if getattr(args, "json", False) else f"gh issue create failed: {err['stderr']}")
            return 1

        sent = {
            "status": "SENT",
            "dry_run": False,
            "file_path": target_path,
            "repo_url": repo_url,
            "owner_repo": owner_repo,
            "issue_title": issue_title,
            "created_issue_url": (proc.stdout or "").strip(),
            "issue_url": issue_url,
            "audit": combined_audit,
        }
        if getattr(args, "json", False):
            print(json.dumps(sent, ensure_ascii=False, indent=2))
        else:
            print(f"Created GitHub issue: {sent['created_issue_url'] or issue_url}")
        return 0

    dry_res = {
        "status": "DRY_RUN_READY",
        "dry_run": True,
        "file_path": target_path,
        "repo_url": repo_url,
        "owner_repo": owner_repo,
        "issue_title": issue_title,
        "issue_url": issue_url,
        "issue_body": issue_body,
        "audit": combined_audit,
    }
    if getattr(args, "json", False):
        print(json.dumps(dry_res, ensure_ascii=False, indent=2))
    else:
        print(f"Zero-Leak Audit: {combined_audit['status']} (findings=0)\nPre-filled Issue URL:\n{issue_url}")
    return 0

