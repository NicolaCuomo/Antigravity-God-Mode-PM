#!/usr/bin/env python3
"""
Read-only, deterministic (<2.5s), 100% Zero-Leak Local Reality Census for God Mode & CTO Sesto Senso:
1. Cloud-Twin & Port-Twin Detector (.firebaserc, firebase.json, apphosting.yaml, .env.example, deploy scripts)
2. Blast-Radius & Historical Guardrail Check (graphify-out/graph.json + fast import scan + git log -n 5)
3. Multi-Chat Active Bridge Check (registry.json, protected_repos.json, active locks/claims, bridge notices)
4. Optional Zero-Token Local Ollama Pre-Mortem (--ollama-premortem, Gary Klein 3-bucket filter + deterministic fallback)
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any
import urllib.error
import urllib.request

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import security_audit as audit_lib  # noqa: E402
from gm_core import bridge_locks  # noqa: E402
from gm_core import config as cfg  # noqa: E402
from gm_core import entity_director  # noqa: E402
from gm_core import hook_shell as hs  # noqa: E402
from gm_core import storage  # noqa: E402

SKIP_SIBLING_DIR_NAMES = frozenset({
    "library",
    "desktop",
    "documents",
    "downloads",
    "pictures",
    "music",
    "movies",
    "public",
    "applications",
    "trash",
    ".trash",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".git",
    "dist",
    "build",
    ".next",
    "target",
})

SKIP_SOURCE_WALK_DIRS = frozenset({
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "dist",
    "build",
    ".next",
    "coverage",
    "graphify-out",
    "runtime",
})

SOURCE_SCAN_EXTS = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".vue", ".svelte", ".go", ".rs", ".json", ".yaml", ".yml", ".sh",
})

GUARDRAIL_COMMIT_RX = re.compile(
    r"\b(?:fix|hotfix|sec|security|guard|guardrail|cve|vuln|leak|zero[-_ ]?leak|"
    r"auth|lock|prevent|block|regression|rollback|gatekeeper|hardening|ssrf|xss|csrf)\b",
    re.IGNORECASE,
)

PLACEHOLDER_TARGET_RX = re.compile(
    r"^(?:your[-_]|example|demo[-_]?placeholder|changeme|todo|xxx|test[-_]?proj|<|\$|none$|null$|default$)",
    re.IGNORECASE,
)

DEPLOY_PROJECT_FLAG_RX = re.compile(
    r"(?:--project(?:\s+|=)|gcloud\s+config\s+set\s+project\s+)['\"]?([a-z][a-z0-9-]{3,61})['\"]?",
    re.IGNORECASE,
)
PORT_LITERAL_RX = re.compile(
    r"(?:--port(?:\s+|=)|127\.0\.0\.1:|localhost:)(\d{4,5})\b",
    re.IGNORECASE,
)
ENV_PORT_LINE_RX = re.compile(
    r"^\s*(?:export\s+)?([A-Z0-9_]*PORT)\s*=\s*['\"]?(\d{4,5})['\"]?\s*(?:#.*)?$"
)
ENV_PROJECT_LINE_RX = re.compile(
    r"^\s*(?:export\s+)?(?:GCLOUD_PROJECT|GOOGLE_CLOUD_PROJECT|FIREBASE_PROJECT_ID|GCP_PROJECT_ID)\s*=\s*['\"]?([a-z][a-z0-9-]{3,61})['\"]?\s*(?:#.*)?$",
    re.IGNORECASE,
)
APPHOSTING_META_RX = re.compile(
    r"^\s*(?:project|projectId|backendId|serviceId)\s*:\s*['\"]?([a-zA-Z0-9_-]{3,64})['\"]?\s*(?:#.*)?$"
)

VALID_PREMORTEM_CATEGORIES = (
    "true_danger",
    "paper_tiger_covered",
    "cross_chat_or_cloud_collision",
)

PREFERRED_OLLAMA_MODELS = (
    "llama3.2:latest",
    "llama3.2:3b",
    "llama3.2:1b",
    "gemma3:4b",
    "gemma4:latest",
    "qwen2.5-coder:7b",
    "qwen2.5-coder:14b",
    "deepseek-coder-v2:lite",
)


def _clean_cloud_id(raw: object) -> str:
    val = str(raw or "").strip().strip("'\"").lower()
    if not val or len(val) < 3 or len(val) > 64:
        return ""
    if PLACEHOLDER_TARGET_RX.search(val):
        return ""
    if not re.match(r"^[a-z0-9][a-z0-9._:-]*[a-z0-9]$", val):
        return ""
    return val


def _valid_port(raw_port: object) -> int | None:
    try:
        p = int(str(raw_port).strip())
        if 1024 <= p <= 65535:
            return p
    except (TypeError, ValueError):
        pass
    return None


def _find_worktree_root_strict(path: str | None) -> str:
    """Lockless Git worktree toplevel resolver (stops at `.git` file or directory without following commondir)."""
    raw = str(path or "").strip()
    if not raw:
        return ""
    try:
        real_p = os.path.normpath(os.path.realpath(os.path.expanduser(raw)))
    except OSError:
        return ""
    cur = real_p if os.path.isdir(real_p) else os.path.dirname(real_p)
    while cur and not os.path.isdir(cur):
        parent = os.path.dirname(cur)
        if parent == cur:
            return ""
        cur = parent
    walk = cur
    for _ in range(16):
        git_entry = os.path.join(walk, ".git")
        if os.path.isdir(git_entry) or os.path.isfile(git_entry):
            return os.path.normpath(os.path.realpath(walk))
        parent = os.path.dirname(walk)
        if parent == walk:
            break
        walk = parent
    return ""


def inspect_repo_cloud_and_ports(repo_dir: str) -> dict[str, Any]:
    """
    Read-only extraction of non-secret cloud targets, hosting sites, and local dev ports
    from .firebaserc, firebase.json, apphosting*.yaml, .env.example, package.json, and deploy scripts.
    NEVER reads .env / .env.local or prints secret values.
    """
    norm_dir = storage.normalize_path(repo_dir)
    wt_strict = _find_worktree_root_strict(norm_dir)
    scan_dir = wt_strict or norm_dir
    repo_key = hs._fast_git_common_root(scan_dir)

    cloud_targets: set[str] = set()
    hosting_sites: set[str] = set()
    local_ports: set[int] = set()
    sources_found: list[str] = []

    if not scan_dir or not os.path.isdir(scan_dir):
        return {
            "repo_path": norm_dir,
            "repo_name": os.path.basename(norm_dir),
            "repo_key": repo_key,
            "is_git_repo": False,
            "cloud_targets": [],
            "hosting_sites": [],
            "local_ports": [],
            "detected_from": [],
        }

    # 1. .firebaserc
    fb_rc = os.path.join(scan_dir, ".firebaserc")
    if os.path.isfile(fb_rc):
        sources_found.append(".firebaserc")
        data = storage.read_json_safe(fb_rc, {})
        if isinstance(data, dict):
            projs = data.get("projects")
            if isinstance(projs, dict):
                for v in projs.values():
                    cid = _clean_cloud_id(v)
                    if cid:
                        cloud_targets.add(cid)
            tgts = data.get("targets")
            if isinstance(tgts, dict):
                for pk, pv in tgts.items():
                    cid = _clean_cloud_id(pk)
                    if cid:
                        cloud_targets.add(cid)
                    if isinstance(pv, dict):
                        h_map = pv.get("hosting")
                        if isinstance(h_map, dict):
                            for sites in h_map.values():
                                items = sites if isinstance(sites, list) else [sites]
                                for s in items:
                                    sid = _clean_cloud_id(s)
                                    if sid:
                                        hosting_sites.add(sid)
                                        cloud_targets.add(sid)

    # 2. firebase.json
    fb_json = os.path.join(scan_dir, "firebase.json")
    if os.path.isfile(fb_json):
        sources_found.append("firebase.json")
        data = storage.read_json_safe(fb_json, {})
        if isinstance(data, dict):
            pid = _clean_cloud_id(data.get("project"))
            if pid:
                cloud_targets.add(pid)
            hosting = data.get("hosting")
            h_list = hosting if isinstance(hosting, list) else ([hosting] if isinstance(hosting, dict) else [])
            for item in h_list:
                if isinstance(item, dict):
                    sid = _clean_cloud_id(item.get("site"))
                    if sid:
                        hosting_sites.add(sid)
                        cloud_targets.add(sid)
            emus = data.get("emulators")
            if isinstance(emus, dict):
                for em_cfg in emus.values():
                    if isinstance(em_cfg, dict):
                        p = _valid_port(em_cfg.get("port"))
                        if p:
                            local_ports.add(p)

    # 3. apphosting.yaml / apphosting.*.yaml (structural metadata & PORT only; zero secret values)
    try:
        top_entries = sorted(os.listdir(scan_dir))
    except OSError:
        top_entries = []

    for fname in top_entries:
        low = fname.lower()
        if low == "apphosting.yaml" or (low.startswith("apphosting.") and low.endswith((".yaml", ".yml"))):
            fpath = os.path.join(scan_dir, fname)
            if not os.path.isfile(fpath):
                continue
            sources_found.append(fname)
            try:
                with open(fpath, "r", encoding="utf-8", errors="ignore") as fp:
                    lines = fp.readlines()[:300]
                last_var_is_port = False
                for ln in lines:
                    m_meta = APPHOSTING_META_RX.match(ln)
                    if m_meta:
                        cid = _clean_cloud_id(m_meta.group(1))
                        if cid:
                            cloud_targets.add(cid)
                    m_var = re.match(r"^\s*-?\s*variable\s*:\s*['\"]?([A-Za-z0-9_]+)['\"]?\s*$", ln)
                    if m_var:
                        last_var_is_port = m_var.group(1).upper().endswith("PORT")
                        continue
                    if last_var_is_port:
                        m_val = re.match(r"^\s*value\s*:\s*['\"]?(\d{4,5})['\"]?\s*$", ln)
                        if m_val:
                            p = _valid_port(m_val.group(1))
                            if p:
                                local_ports.add(p)
                        if not ln.strip() or not ln.startswith(" "):
                            last_var_is_port = False
            except OSError:
                pass

    # 4. Safe env templates ONLY (.env.example / .env.sample / .env.template / .env.dist)
    for env_tpl in sorted(cfg.SAFE_ENV_TEMPLATE_NAMES):
        epath = os.path.join(scan_dir, env_tpl)
        if not os.path.isfile(epath):
            continue
        sources_found.append(env_tpl)
        try:
            with open(epath, "r", encoding="utf-8", errors="ignore") as fp:
                for ln in fp.readlines()[:300]:
                    mp = ENV_PORT_LINE_RX.match(ln)
                    if mp:
                        p = _valid_port(mp.group(2))
                        if p:
                            local_ports.add(p)
                    mproj = ENV_PROJECT_LINE_RX.match(ln)
                    if mproj:
                        cid = _clean_cloud_id(mproj.group(1))
                        if cid:
                            cloud_targets.add(cid)
        except OSError:
            pass

    # 5. package.json scripts & deploy scripts (root and scripts/ subdir)
    for pkg_rel in ("package.json", os.path.join("frontend", "package.json"), os.path.join("frontend_v2", "package.json")):
        pkg_p = os.path.join(scan_dir, pkg_rel)
        if os.path.isfile(pkg_p):
            pkg_data = storage.read_json_safe(pkg_p, {})
            scripts_map = pkg_data.get("scripts") if isinstance(pkg_data, dict) else None
            if isinstance(scripts_map, dict):
                for sc_cmd in scripts_map.values():
                    if not isinstance(sc_cmd, str):
                        continue
                    for m in DEPLOY_PROJECT_FLAG_RX.finditer(sc_cmd):
                        cid = _clean_cloud_id(m.group(1))
                        if cid:
                            cloud_targets.add(cid)
                    for m in PORT_LITERAL_RX.finditer(sc_cmd):
                        p = _valid_port(m.group(1))
                        if p:
                            local_ports.add(p)

    script_dirs = [scan_dir]
    sub_scripts = os.path.join(scan_dir, "scripts")
    if os.path.isdir(sub_scripts):
        script_dirs.append(sub_scripts)
    for sdir in script_dirs:
        try:
            s_entries = sorted(os.listdir(sdir))[:80]
        except OSError:
            continue
        for fname in s_entries:
            if not (hs._DEPLOY_SCRIPT_NAME_RX.match(fname) or fname in ("Makefile", "docker-compose.yml", "docker-compose.yaml")):
                continue
            fpath = os.path.join(sdir, fname)
            if not os.path.isfile(fpath):
                continue
            try:
                if os.path.getsize(fpath) > 131_072:
                    continue
                with open(fpath, "r", encoding="utf-8", errors="ignore") as fp:
                    txt = fp.read(65_536)
                rel_lbl = os.path.relpath(fpath, scan_dir).replace("\\", "/")
                if rel_lbl not in sources_found:
                    sources_found.append(rel_lbl)
                for m in DEPLOY_PROJECT_FLAG_RX.finditer(txt):
                    cid = _clean_cloud_id(m.group(1))
                    if cid:
                        cloud_targets.add(cid)
                for m in PORT_LITERAL_RX.finditer(txt):
                    p = _valid_port(m.group(1))
                    if p:
                        local_ports.add(p)
            except OSError:
                continue

    return {
        "repo_path": scan_dir,
        "repo_name": os.path.basename(scan_dir),
        "repo_key": repo_key,
        "is_git_repo": bool(wt_strict),
        "cloud_targets": sorted(cloud_targets),
        "hosting_sites": sorted(hosting_sites),
        "local_ports": sorted(local_ports),
        "detected_from": sources_found,
    }


def _collect_candidate_peer_dirs(target_repo_dir: str, reg: dict, snap: dict, scan_root: str | None = None) -> list[str]:
    seen: set[str] = {storage.normalize_path(target_repo_dir)}
    peers: list[str] = []

    def _add(raw_p: object) -> None:
        s = str(raw_p or "").strip()
        if not s:
            return
        np = storage.normalize_path(s)
        if np and np not in seen and os.path.isdir(np):
            seen.add(np)
            peers.append(np)

    for entry in ((snap.get("protected_repos") or {}).values() if isinstance(snap, dict) else ()):
        if isinstance(entry, dict):
            _add(entry.get("repo_key"))
            for wp in entry.get("workspace_paths") or []:
                _add(wp)
    for rr in ((snap.get("release_regias") or {}).values() if isinstance(snap, dict) else ()):
        if isinstance(rr, dict):
            _add(rr.get("repo_key"))
            _add(rr.get("workspace_path"))
            for wp in rr.get("workspace_paths") or []:
                _add(wp)
    for tree in ((reg.get("trees") or {}).values() if isinstance(reg, dict) else ()):
        if not isinstance(tree, dict) or tree.get("status") == "CLOSED":
            continue
        _add(tree.get("workspace_path"))
        env_c = tree.get("environments") if isinstance(tree.get("environments"), dict) else {}
        _add(env_c.get("dev_path"))
        _add(env_c.get("staging_path"))
        for pp in (tree.get("prod_paths") or env_c.get("prod_paths") or []):
            _add(pp)

    roots_to_scan: list[str] = []
    if scan_root and str(scan_root).strip():
        sr_norm = storage.normalize_path(str(scan_root).strip())
        if os.path.isdir(sr_norm):
            roots_to_scan.append(sr_norm)
    else:
        parent_d = os.path.dirname(storage.normalize_path(target_repo_dir))
        if parent_d and os.path.isdir(parent_d) and parent_d != "/":
            roots_to_scan.append(parent_d)

    for rdir in roots_to_scan:
        try:
            entries = sorted(os.scandir(rdir), key=lambda e: e.name)
        except OSError:
            continue
        inspected = 0
        for ent in entries:
            if inspected >= 60:
                break
            if ent.name.startswith(".") or ent.name.lower() in SKIP_SIBLING_DIR_NAMES:
                continue
            try:
                if not ent.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            inspected += 1
            markers = (".git", ".firebaserc", "firebase.json", "apphosting.yaml", "package.json")
            if any(os.path.exists(os.path.join(ent.path, m)) for m in markers):
                _add(ent.path)

    return peers


def _load_graphify_inbound_map(repo_dir: str) -> dict[str, set[str]]:
    """Parses graphify-out/graph.json (if present and <25MB) into target_relpath -> set(source_relpaths)."""
    gpath = os.path.join(repo_dir, "graphify-out", "graph.json")
    inbound: dict[str, set[str]] = {}
    if not os.path.isfile(gpath):
        return inbound
    try:
        if os.path.getsize(gpath) > 25 * 1024 * 1024:
            return inbound
        data = storage.read_json_safe(gpath, {})
    except OSError:
        return inbound
    if not isinstance(data, dict):
        return inbound

    nodes = data.get("nodes")
    edges = data.get("links") if isinstance(data.get("links"), list) else data.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return inbound

    node_file: dict[str, str] = {}
    for n in nodes:
        if not isinstance(n, dict):
            continue
        nid = str(n.get("id") or "")
        if not nid:
            continue
        raw_f = str(n.get("file") or n.get("path") or n.get("source_file") or n.get("rel_path") or "").strip()
        if not raw_f and ("/" in nid or nid.endswith(tuple(SOURCE_SCAN_EXTS))):
            raw_f = nid.split("::", 1)[0].split("#", 1)[0]
        if raw_f:
            if os.path.isabs(raw_f):
                try:
                    if os.path.commonpath([raw_f, repo_dir]) == repo_dir:
                        raw_f = os.path.relpath(raw_f, repo_dir)
                except ValueError:
                    pass
            node_file[nid] = raw_f.replace("\\", "/").strip("/")

    for e in edges:
        if not isinstance(e, dict):
            continue
        src_id = str(e.get("source") or "")
        tgt_id = str(e.get("target") or "")
        sf = node_file.get(src_id, "")
        tf = node_file.get(tgt_id, "")
        if sf and tf and sf != tf:
            inbound.setdefault(tf, set()).add(sf)
    return inbound


def _collect_repo_source_files(repo_dir: str, max_files: int = 1200) -> list[tuple[str, str]]:
    """Returns [(rel_path, abs_path)] for source files <= 256KB inside repo_dir."""
    collected: list[tuple[str, str]] = []
    for root, dirs, files in os.walk(repo_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_SOURCE_WALK_DIRS)
        for fname in sorted(files):
            if len(collected) >= max_files:
                return collected
            ext = os.path.splitext(fname)[1].lower()
            if ext not in SOURCE_SCAN_EXTS:
                continue
            abs_p = os.path.join(root, fname)
            try:
                if os.path.getsize(abs_p) > 262_144:
                    continue
            except OSError:
                continue
            rel_p = os.path.relpath(abs_p, repo_dir).replace("\\", "/").strip("/")
            collected.append((rel_p, abs_p))
    return collected


def _build_file_reference_regex(rel_path: str) -> re.Pattern:
    norm = rel_path.replace("\\", "/").strip("/")
    base = os.path.basename(norm)
    stem, ext = os.path.splitext(base)
    no_ext = norm[:-len(ext)] if ext else norm
    dotted = no_ext.replace("/", ".")

    patterns: list[str] = [re.escape(base)]
    if no_ext and "/" in no_ext:
        patterns.append(re.escape(no_ext))
    if dotted and "." in dotted:
        patterns.append(r"\b" + re.escape(dotted) + r"\b")
    if stem and stem != "__init__" and len(stem) >= 3:
        if ext == ".py":
            patterns.append(r"\b(?:import|from)\s+[A-Za-z0-9_.]*\b" + re.escape(stem) + r"\b")
        else:
            patterns.append(r"['\"./]" + re.escape(stem) + r"(?:['\".]|$)")
    return re.compile("|".join(patterns))


def inspect_blast_radius_and_history(repo_dir: str, target_files: list[str]) -> list[dict[str, Any]]:
    """Computes inbound reference blast-radius and last 5 Git commits guardrail check for each file."""
    if not target_files:
        return []
    norm_repo = storage.normalize_path(repo_dir)
    wt_top = _find_worktree_root_strict(norm_repo) or norm_repo
    graph_inbound = _load_graphify_inbound_map(wt_top)
    has_graphify = os.path.isfile(os.path.join(wt_top, "graphify-out", "graph.json"))
    source_files = _collect_repo_source_files(wt_top)

    file_contents_cache: dict[str, str] = {}
    results: list[dict[str, Any]] = []

    for raw_f in target_files:
        clean_raw = str(raw_f or "").strip()
        if not clean_raw:
            continue
        abs_f = storage.normalize_path(clean_raw, base_dir=wt_top)
        try:
            if os.path.commonpath([abs_f, wt_top]) == wt_top:
                rel_p = os.path.relpath(abs_f, wt_top).replace("\\", "/").strip("/")
            else:
                rel_p = clean_raw.replace("\\", "/").strip("/")
        except ValueError:
            rel_p = clean_raw.replace("\\", "/").strip("/")

        exists = os.path.exists(os.path.join(wt_top, rel_p))
        referrers: set[str] = set(graph_inbound.get(rel_p, set()))
        rx = _build_file_reference_regex(rel_p)

        for src_rel, src_abs in source_files:
            if src_rel == rel_p:
                continue
            txt = file_contents_cache.get(src_rel)
            if txt is None:
                try:
                    with open(src_abs, "r", encoding="utf-8", errors="ignore") as fp:
                        txt = fp.read()
                except OSError:
                    txt = ""
                file_contents_cache[src_rel] = txt
            if txt and rx.search(txt):
                referrers.add(src_rel)

        ref_sorted = sorted(referrers)
        ref_count = len(ref_sorted)
        is_hc = os.path.basename(rel_p).lower() in hs.HIGH_CONFLICT_SHARED_ENTRYPOINTS
        if is_hc or ref_count >= 10:
            level = "HIGH"
        elif ref_count >= 3:
            level = "MEDIUM"
        else:
            level = "LOW"

        recent_commits: list[str] = []
        guardrail_commits: list[str] = []
        if os.path.isdir(wt_top):
            try:
                res = subprocess.run(
                    ["git", "-C", wt_top, "log", "-n", "5", "--oneline", "--", rel_p],
                    capture_output=True,
                    text=True,
                    timeout=0.8,
                )
                if res.returncode == 0:
                    for raw_ln in res.stdout.splitlines():
                        clean_ln, _ = audit_lib.sanitize_text(raw_ln.strip())
                        if clean_ln:
                            recent_commits.append(clean_ln)
                            if GUARDRAIL_COMMIT_RX.search(clean_ln):
                                guardrail_commits.append(clean_ln)
            except Exception:
                pass

        results.append({
            "file": rel_p,
            "exists": exists,
            "is_high_conflict_entrypoint": is_hc,
            "inbound_refs_count": ref_count,
            "blast_radius_level": level,
            "reference_source": "graphify+static_scan" if has_graphify else "static_scan",
            "sample_referrers": ref_sorted[:10],
            "recent_commits": recent_commits,
            "has_historical_guardrails": bool(guardrail_commits),
            "historical_guardrails": guardrail_commits,
        })

    return results


def inspect_multichat_bridge_state(
    repo_profile: dict[str, Any],
    target_files_info: list[dict[str, Any]],
    reg: dict,
    snap: dict,
    caller_chat_id: str = "",
) -> dict[str, Any]:
    """Inspects active God Mode chats, Release Regia, locks/claims, and recent bridge messages on this repo."""
    repo_key = str(repo_profile.get("repo_key") or "")
    repo_path = str(repo_profile.get("repo_path") or "")
    cloud_targets = set(repo_profile.get("cloud_targets") or [])

    active_rr_map = entity_director.sync_release_regias(reg) if isinstance(reg, dict) else {}
    snap_rr_map = (snap.get("release_regias") or {}) if isinstance(snap, dict) else {}
    combined_rr = {**snap_rr_map, **active_rr_map}

    matched_rr: dict[str, Any] | None = None
    cross_repo_cloud_rr: dict[str, Any] | None = None
    for entry in combined_rr.values():
        if not isinstance(entry, dict) or str(entry.get("status") or "ACTIVE").upper() == "CLOSED":
            continue
        erk = str(entry.get("repo_key") or "")
        ects = {str(t).strip().lower() for t in (entry.get("cloud_targets") or []) if str(t).strip()}
        if erk and repo_key and erk == repo_key:
            matched_rr = entry
            break
        if cloud_targets and ects and (cloud_targets & ects):
            cross_repo_cloud_rr = entry

    nodes_map = (reg.get("nodes") or {}) if isinstance(reg, dict) else {}
    trees_map = (reg.get("trees") or {}) if isinstance(reg, dict) else {}
    active_chats: list[dict[str, Any]] = []
    relevant_chat_ids: set[str] = set()

    for cid, node in sorted(nodes_map.items()):
        if not isinstance(node, dict) or cid == caller_chat_id:
            continue
        if node.get("status") not in cfg.ACTIVE_NODE_STATUSES:
            continue
        t_meta = trees_map.get(str(node.get("root_chat_id") or "")) or {}
        if t_meta.get("status") == "CLOSED":
            continue
        n_ws = str(node.get("workspace_path") or t_meta.get("workspace_path") or "").strip()
        if not n_ws:
            continue
        n_rk = hs._fast_git_common_root(n_ws)
        if (repo_key and n_rk == repo_key) or storage._paths_overlap(n_ws, repo_path):
            relevant_chat_ids.add(cid)
            active_chats.append({
                "chat_id": cid,
                "title": str(node.get("title") or cid[:8]).strip(),
                "role": str(node.get("role") or ""),
                "domain": str(node.get("domain") or ""),
                "status": str(node.get("status") or "ACTIVE"),
                "workspace_path": n_ws,
                "owned_paths": list(node.get("owned_paths") or []),
            })

    if matched_rr and matched_rr.get("active_regia_id"):
        relevant_chat_ids.add(str(matched_rr["active_regia_id"]))

    target_rels = [it["file"] for it in target_files_info]
    file_collisions: list[dict[str, Any]] = []
    now_ts = time.time()

    for rel_f in target_rels:
        for ch in active_chats:
            ch_wt = _find_worktree_root_strict(ch["workspace_path"]) or ch["workspace_path"]
            for raw_op in ch["owned_paths"]:
                op_norm = storage.normalize_path(str(raw_op), base_dir=ch_wt)
                try:
                    if os.path.commonpath([op_norm, ch_wt]) == ch_wt:
                        op_rel = os.path.relpath(op_norm, ch_wt).replace("\\", "/").strip("/")
                    else:
                        op_rel = str(raw_op).replace("\\", "/").strip("/")
                except ValueError:
                    op_rel = str(raw_op).replace("\\", "/").strip("/")
                if op_rel and op_rel != "." and (
                    rel_f == op_rel or rel_f.startswith(op_rel + "/") or op_rel.startswith(rel_f + "/")
                ):
                    file_collisions.append({
                        "file": rel_f,
                        "type": "owned_paths_claim",
                        "holder_chat_id": ch["chat_id"],
                        "holder_title": ch["title"],
                        "claimed_path": op_rel,
                    })

    active_locks: list[dict[str, Any]] = []
    for root_id, t_meta in sorted(trees_map.items()):
        if not isinstance(t_meta, dict) or t_meta.get("status") == "CLOSED":
            continue
        t_ws = str(t_meta.get("workspace_path") or "").strip()
        if t_ws and hs._fast_git_common_root(t_ws) != repo_key and not storage._paths_overlap(t_ws, repo_path):
            continue
        for lk_key, lk in (t_meta.get("locks") or {}).items():
            if not isinstance(lk, dict):
                continue
            holder_id = str(lk.get("holder_chat_id") or "")
            if not holder_id or holder_id == caller_chat_id:
                continue
            hnode = nodes_map.get(holder_id) or {}
            if hnode.get("status") in ("DONE", "ARCHIVED"):
                continue
            if float(lk.get("expires_at") or 0.0) <= now_ts and hnode.get("status") != "WAITING_HUMAN":
                continue
            active_locks.append({
                "root_chat_id": root_id,
                "resource": lk.get("resource") or lk_key,
                "holder_chat_id": holder_id,
                "holder_title": lk.get("holder_title") or holder_id[:8],
            })

    recent_bridge: list[dict[str, Any]] = []
    seen_msg_ids: set[str] = set()
    for cid in sorted(relevant_chat_ids):
        for msg in bridge_locks.peek_unread_bridge_messages(cid):
            mid = str(msg.get("id") or "")
            if mid and mid not in seen_msg_ids:
                seen_msg_ids.add(mid)
                clean_sum, _ = audit_lib.sanitize_text(str(msg.get("summary") or "")[:200])
                recent_bridge.append({
                    "id": mid,
                    "to_chat_id": cid,
                    "from_chat_id": msg.get("from_chat_id"),
                    "kind": msg.get("kind"),
                    "unread": True,
                    "deploy_env": msg.get("deploy_env"),
                    "deploy_order": msg.get("deploy_order"),
                    "ports_manifest": msg.get("ports_manifest"),
                    "summary": clean_sum,
                })
        for inbox_dir in bridge_locks.get_bridge_inbox_dirs(cid):
            proc_dir = os.path.join(inbox_dir, "processed")
            if not os.path.isdir(proc_dir):
                continue
            try:
                pfiles = sorted(
                    (f for f in os.listdir(proc_dir) if f.endswith(".json") and not f.endswith(".tmp")),
                    reverse=True,
                )[:4]
            except OSError:
                continue
            for fn in pfiles:
                data = storage.read_json_safe(os.path.join(proc_dir, fn), {})
                mid = str(data.get("id") or "")
                if data and mid and mid not in seen_msg_ids:
                    seen_msg_ids.add(mid)
                    clean_sum, _ = audit_lib.sanitize_text(str(data.get("summary") or "")[:200])
                    recent_bridge.append({
                        "id": mid,
                        "to_chat_id": cid,
                        "from_chat_id": data.get("from_chat_id"),
                        "kind": data.get("kind"),
                        "unread": False,
                        "deploy_env": data.get("deploy_env"),
                        "deploy_order": data.get("deploy_order"),
                        "ports_manifest": data.get("ports_manifest"),
                        "summary": clean_sum,
                    })

    return {
        "active_release_regia": (
            {
                "active_regia_id": matched_rr.get("active_regia_id"),
                "regia_title": matched_rr.get("regia_title"),
                "platform_key": matched_rr.get("platform_key"),
                "cloud_targets": matched_rr.get("cloud_targets") or [],
                "cross_repo_cloud_owner": False,
            }
            if matched_rr
            else (
                {
                    "active_regia_id": cross_repo_cloud_rr.get("active_regia_id"),
                    "regia_title": cross_repo_cloud_rr.get("regia_title"),
                    "platform_key": cross_repo_cloud_rr.get("platform_key"),
                    "repo_key": cross_repo_cloud_rr.get("repo_key"),
                    "cloud_targets": cross_repo_cloud_rr.get("cloud_targets") or [],
                    "cross_repo_cloud_owner": True,
                }
                if cross_repo_cloud_rr
                else None
            )
        ),
        "active_chats_count": len(active_chats),
        "active_chats_on_repo": active_chats,
        "active_locks": active_locks,
        "file_collisions": file_collisions,
        "recent_bridge_notices": recent_bridge[:10],
    }


def _check_mac_memory_ok_for_ollama() -> bool:
    """Returns True unless macOS vm_stat indicates critical memory pressure (>85% wired+compressor)."""
    if sys.platform != "darwin":
        return True
    try:
        res = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=0.5)
        if res.returncode != 0:
            return True
        pages: dict[str, int] = {}
        for ln in res.stdout.splitlines():
            if ":" not in ln:
                continue
            k, v = ln.split(":", 1)
            m = re.search(r"(\d+)", v)
            if m:
                pages[k.strip().lower()] = int(m.group(1))
        free_like = (
            pages.get("pages free", 0)
            + pages.get("pages inactive", 0)
            + pages.get("pages speculative", 0)
            + pages.get("pages purgeable", 0)
        )
        active_like = (
            pages.get("pages active", 0)
            + pages.get("pages wired down", 0)
            + pages.get("pages occupied by compressor", 0)
        )
        total = free_like + active_like
        if total > 0 and (free_like / total) < 0.08:
            return False
    except Exception:
        pass
    return True


def _build_deterministic_premortem(census: dict[str, Any], idea: str = "") -> list[dict[str, str]]:
    """Synthesizes up to 3 deterministic Gary Klein Pre-Mortem risks when Ollama is offline or skipped."""
    risks: list[dict[str, str]] = []
    twins = census.get("cloud_twins") or []
    ports = census.get("port_twins") or []
    bridge = census.get("bridge") or {}
    files_info = census.get("files") or []

    if twins or ports or bridge.get("file_collisions") or (bridge.get("active_release_regia") or {}).get("cross_repo_cloud_owner"):
        parts: list[str] = []
        if twins:
            t0 = twins[0]
            parts.append(f"sibling repo '{t0['repo_name']}' shares cloud target(s) {t0['shared_cloud_targets']}")
        if ports:
            p0 = ports[0]
            parts.append(f"repo '{p0['repo_name']}' shares local port(s) {p0['shared_ports']}")
        if bridge.get("file_collisions"):
            c0 = bridge["file_collisions"][0]
            parts.append(f"file '{c0['file']}' is claimed by '{c0['holder_title']}'")
        risks.append({
            "category": "cross_chat_or_cloud_collision",
            "title": "Shared cloud target, local port, or parallel chat claim detected",
            "mitigation": "; ".join(parts) + ". Route release via designated Release Regia with composite (repo_key, cloud_target) and --ports-manifest.",
        })

    high_blast = [f for f in files_info if f.get("blast_radius_level") == "HIGH" or f.get("has_historical_guardrails")]
    if high_blast:
        f0 = high_blast[0]
        g_note = f" and {len(f0.get('historical_guardrails') or [])} past fix/security commit(s)" if f0.get("has_historical_guardrails") else ""
        risks.append({
            "category": "true_danger",
            "title": f"High blast-radius file '{f0['file']}' ({f0['inbound_refs_count']} inbound refs{g_note})",
            "mitigation": "Preserve backward-compatible signatures and existing security guardrails; run unit tests before staging.",
        })
    elif idea:
        risks.append({
            "category": "true_danger",
            "title": "State or regression drift relative to current change scope",
            "mitigation": "Verify affected entrypoints with targeted unit tests and selective git staging before handoff.",
        })

    if len(risks) < 3:
        rr = bridge.get("active_release_regia")
        if rr:
            risks.append({
                "category": "paper_tiger_covered",
                "title": "Accidental direct cloud deploy or blanket git add from operational chat",
                "mitigation": f"Already blocked by PreToolUse Release Gatekeeper ({rr.get('regia_title') or rr.get('active_regia_id')}).",
            })
        else:
            risks.append({
                "category": "paper_tiger_covered",
                "title": "Secret or .env leak during local census and code edits",
                "mitigation": "Already covered by read-only template-only scanning and PreToolUse/Zero-Leak security_audit.py guards.",
            })

    return risks[:3]


def run_ollama_premortem(
    census: dict[str, Any],
    idea: str = "",
    ollama_url: str = "http://127.0.0.1:11434",
    preferred_model: str = "",
    allow_cold_ollama: bool = False,
    _budget_start_ts: float | None = None,
) -> dict[str, Any]:
    """
    Executes 1 zero-context JSON Pre-Mortem request against local Ollama (127.0.0.1:11434)
    strictly within the <2.5s Reality Census budget:
    - Polls /api/ps with timeout=0.8s; uses an already warm VRAM model with timeout=2.2s.
    - Never cold-loads unloaded 9-38GB disk models unless allow_cold_ollama=True (--allow-cold-ollama),
      falling back immediately at zero latency to _build_deterministic_premortem.
    """
    t_start = _budget_start_ts if _budget_start_ts is not None else time.perf_counter()
    base_url = str(ollama_url or "http://127.0.0.1:11434").rstrip("/")
    fallback_risks = _build_deterministic_premortem(census, idea=idea)

    if not _check_mac_memory_ok_for_ollama():
        return {
            "ollama_available": False,
            "mode": "deterministic_fallback",
            "reason": "mac_memory_pressure_high",
            "model": None,
            "risks": fallback_risks,
        }

    try:
        req_ps = urllib.request.Request(f"{base_url}/api/ps", method="GET")
        with urllib.request.urlopen(req_ps, timeout=0.8) as resp_ps:
            ps_data = json.loads(resp_ps.read().decode("utf-8", errors="ignore") or "{}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {
            "ollama_available": False,
            "mode": "deterministic_fallback",
            "reason": "ollama_unreachable",
            "model": None,
            "risks": fallback_risks,
        }

    running = [
        str(m.get("name") or m.get("model") or "").strip()
        for m in (ps_data.get("models") or [])
        if isinstance(m, dict)
        and str(m.get("name") or m.get("model") or "").strip()
        and "embed" not in str(m.get("name") or m.get("model") or "").lower()
    ]

    req_model = str(preferred_model or "").strip()
    chosen_model = ""
    is_warm = False

    if req_model:
        for rm in running:
            if rm == req_model or ("." not in req_model and ":" not in req_model and rm.split(":", 1)[0] == req_model):
                chosen_model = rm
                is_warm = True
                break
        if not chosen_model and allow_cold_ollama:
            chosen_model = req_model
    else:
        for cand in PREFERRED_OLLAMA_MODELS:
            if cand in running:
                chosen_model = cand
                is_warm = True
                break
        if not chosen_model and running:
            chosen_model = running[0]
            is_warm = True

    if not chosen_model and not allow_cold_ollama:
        return {
            "ollama_available": False,
            "mode": "deterministic_fallback",
            "reason": "no_warm_ollama_model_in_vram",
            "model": None,
            "risks": fallback_risks,
        }

    if not chosen_model and allow_cold_ollama:
        try:
            req_tags = urllib.request.Request(f"{base_url}/api/tags", method="GET")
            with urllib.request.urlopen(req_tags, timeout=0.8) as resp_tags:
                tags_data = json.loads(resp_tags.read().decode("utf-8", errors="ignore") or "{}")
            installed = [
                str(m.get("name") or "").strip()
                for m in (tags_data.get("models") or [])
                if isinstance(m, dict)
                and str(m.get("name") or "").strip()
                and "embed" not in str(m.get("name") or "").lower()
            ]
            for cand in PREFERRED_OLLAMA_MODELS:
                if cand in installed:
                    chosen_model = cand
                    break
            if not chosen_model and installed:
                chosen_model = installed[0]
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            chosen_model = ""

    if not chosen_model:
        return {
            "ollama_available": False,
            "mode": "deterministic_fallback",
            "reason": "no_local_ollama_model_found",
            "model": None,
            "risks": fallback_risks,
        }

    compact_ctx = {
        "idea": str(idea or "")[:400],
        "cloud_targets": (census.get("target_repo") or {}).get("cloud_targets") or [],
        "cloud_twins_count": len(census.get("cloud_twins") or []),
        "port_twins_count": len(census.get("port_twins") or []),
        "files": [
            {
                "file": f.get("file"),
                "inbound_refs": f.get("inbound_refs_count"),
                "blast_radius": f.get("blast_radius_level"),
                "guardrails": f.get("historical_guardrails") or [],
            }
            for f in (census.get("files") or [])[:6]
        ],
        "active_chats_count": (census.get("bridge") or {}).get("active_chats_count", 0),
        "file_collisions_count": len((census.get("bridge") or {}).get("file_collisions") or []),
    }
    prompt = (
        "You are a Gary Klein Pre-Mortem reviewer with strict false-positive filtering. "
        "Assume this change failed in production 24 hours from now. "
        "Based ONLY on this local census JSON, return JSON {\"risks\": [{\"category\": ..., \"title\": ..., \"mitigation\": ...}]} "
        "with AT MOST 3 risks. Each category MUST be one of: "
        "\"true_danger\", \"paper_tiger_covered\", \"cross_chat_or_cloud_collision\". "
        "NEVER propose new product features or scope expansion.\n"
        f"CENSUS={json.dumps(compact_ctx, ensure_ascii=False)}"
    )
    body = json.dumps({
        "model": chosen_model,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1, "num_predict": 380},
    }).encode("utf-8")

    if allow_cold_ollama and not is_warm:
        gen_timeout = 20.0
    else:
        elapsed_so_far = time.perf_counter() - t_start
        gen_timeout = 2.2 if elapsed_so_far < 0.15 else round(max(0.2, min(2.2, 2.35 - elapsed_so_far)), 3)

    try:
        req_gen = urllib.request.Request(
            f"{base_url}/api/generate",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_gen, timeout=gen_timeout) as resp_gen:
            gen_raw = json.loads(resp_gen.read().decode("utf-8", errors="ignore") or "{}")
        parsed = json.loads(str(gen_raw.get("response") or "{}"))
        raw_risks = parsed.get("risks") if isinstance(parsed, dict) else None
        if not isinstance(raw_risks, list) or not raw_risks:
            raise ValueError("Empty risks list from Ollama")

        norm_risks: list[dict[str, str]] = []
        for item in raw_risks[:3]:
            if not isinstance(item, dict):
                continue
            cat = str(item.get("category") or "").strip().lower()
            if cat not in VALID_PREMORTEM_CATEGORIES:
                cat = "true_danger"
            title_c, _ = audit_lib.sanitize_text(str(item.get("title") or "").strip()[:160])
            mit_c, _ = audit_lib.sanitize_text(str(item.get("mitigation") or "").strip()[:240])
            if title_c:
                norm_risks.append({"category": cat, "title": title_c, "mitigation": mit_c})
        if not norm_risks:
            raise ValueError("No valid normalized risks")
        return {
            "ollama_available": True,
            "mode": "ollama_local_zero_token",
            "model": chosen_model,
            "risks": norm_risks,
        }
    except Exception as exc:
        return {
            "ollama_available": False,
            "mode": "deterministic_fallback",
            "reason": f"ollama_fallback:{type(exc).__name__}",
            "model": chosen_model,
            "risks": fallback_risks,
        }


def run_reality_census(
    repo_path: str | None = None,
    files: list[str] | None = None,
    idea: str = "",
    scan_root: str | None = None,
    ollama_premortem: bool = False,
    ollama_url: str = "http://127.0.0.1:11434",
    ollama_model: str = "",
    allow_cold_ollama: bool = False,
    caller_chat_id: str = "",
) -> dict[str, Any]:
    """Runs the complete read-only Local Reality Census (<2.5s) and returns a structured dict."""
    t0 = time.perf_counter()
    eff_repo = storage.normalize_path(repo_path or os.getcwd())
    if not os.path.isdir(eff_repo):
        raise FileNotFoundError(f"Repository directory not found: {eff_repo}")

    reg = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    snap_path = cfg.PROTECTED_REPOS_PATH or os.path.join(cfg.RUNTIME_DIR, "protected_repos.json")
    snap = storage.read_json_safe(snap_path, {})

    target_profile = inspect_repo_cloud_and_ports(eff_repo)
    target_rk = target_profile["repo_key"]
    target_cts = set(target_profile["cloud_targets"])
    target_ports = set(target_profile["local_ports"])

    peer_dirs = _collect_candidate_peer_dirs(target_profile["repo_path"], reg, snap, scan_root=scan_root)
    cloud_twins: list[dict[str, Any]] = []
    port_twins: list[dict[str, Any]] = []
    sibling_worktrees: list[dict[str, Any]] = []
    seen_twin_rks: set[str] = set()

    for pdir in peer_dirs:
        p_prof = inspect_repo_cloud_and_ports(pdir)
        p_rk = p_prof["repo_key"]
        shared_cts = sorted(target_cts & set(p_prof["cloud_targets"]))
        shared_ports = sorted(target_ports & set(p_prof["local_ports"]))

        if target_rk and p_rk == target_rk:
            if p_prof["repo_path"] != target_profile["repo_path"]:
                sibling_worktrees.append({
                    "worktree_path": p_prof["repo_path"],
                    "worktree_name": p_prof["repo_name"],
                    "cloud_targets": p_prof["cloud_targets"],
                    "local_ports": p_prof["local_ports"],
                })
            continue

        dedup_key = p_rk or p_prof["repo_path"]
        if shared_cts and dedup_key not in seen_twin_rks:
            seen_twin_rks.add(dedup_key)
            cloud_twins.append({
                "repo_path": p_prof["repo_path"],
                "repo_name": p_prof["repo_name"],
                "repo_key": p_rk,
                "same_git_repo": False,
                "shared_cloud_targets": shared_cts,
                "shared_ports": shared_ports,
                "detected_from": p_prof["detected_from"],
            })
        elif shared_ports:
            port_twins.append({
                "repo_path": p_prof["repo_path"],
                "repo_name": p_prof["repo_name"],
                "repo_key": p_rk,
                "shared_ports": shared_ports,
            })

    flat_files: list[str] = []
    for item in (files or []):
        if isinstance(item, (list, tuple)):
            flat_files.extend(str(x).strip() for x in item if str(x).strip())
        elif str(item).strip():
            flat_files.append(str(item).strip())

    files_report = inspect_blast_radius_and_history(target_profile["repo_path"], flat_files)
    eff_caller = caller_chat_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    bridge_report = inspect_multichat_bridge_state(
        target_profile,
        files_report,
        reg,
        snap,
        caller_chat_id=eff_caller,
    )

    warnings: list[str] = []
    if cloud_twins:
        names = ", ".join(f"{t['repo_name']} ({'+'.join(t['shared_cloud_targets'])})" for t in cloud_twins[:3])
        warnings.append(f"CLOUD_TWIN_DETECTED: separate local repo(s) share the same cloud target: {names}")
    if port_twins:
        pnames = ", ".join(f"{p['repo_name']} ({p['shared_ports']})" for p in port_twins[:3])
        warnings.append(f"PORT_COLLISION_RISK: local port(s) shared with: {pnames}")
    if bridge_report["file_collisions"]:
        cnames = ", ".join(f"{c['file']} -> {c['holder_title']}" for c in bridge_report["file_collisions"][:3])
        warnings.append(f"ACTIVE_CHAT_CLAIM_COLLISION: {cnames}")
    for fr in files_report:
        if fr["has_historical_guardrails"]:
            warnings.append(f"HISTORICAL_GUARDRAIL_FILE: '{fr['file']}' has past fix/security commits — preserve invariants")

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    report: dict[str, Any] = {
        "status": "WARN" if warnings else "OK",
        "elapsed_ms": elapsed_ms,
        "idea": str(idea or "").strip() or None,
        "target_repo": target_profile,
        "cloud_twins_count": len(cloud_twins),
        "cloud_twins": cloud_twins,
        "port_twins_count": len(port_twins),
        "port_twins": port_twins,
        "sibling_worktrees": sibling_worktrees,
        "files": files_report,
        "bridge": bridge_report,
        "warnings": warnings,
    }
    if ollama_premortem:
        report["premortem"] = run_ollama_premortem(
            report,
            idea=idea,
            ollama_url=ollama_url,
            preferred_model=ollama_model,
            allow_cold_ollama=allow_cold_ollama,
            _budget_start_ts=t0,
        )
        report["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    return report


def add_reality_census_arguments(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.add_argument("--repo", "--workspace", dest="repo", default=None, help="Target repository directory (defaults to cwd)")
    parser.add_argument("--files", "--file", dest="files", action="extend", nargs="*", default=[], help="Target file(s) to check for blast-radius and git history")
    parser.add_argument("--idea", default="", help="Brief summary of proposed architectural change for pre-mortem")
    parser.add_argument("--scan-root", default=None, help="Optional parent folder to scan at depth 1 for Cloud-Twin repositories")
    parser.add_argument("--ollama-premortem", action="store_true", help="Run 1 zero-token local Ollama Gary Klein Pre-Mortem (<2.5s warm-only budget) with deterministic fallback")
    parser.add_argument("--allow-cold-ollama", action="store_true", help="Allow cold-loading an unloaded Ollama model from disk instead of immediate deterministic fallback")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434", help="Local Ollama base URL")
    parser.add_argument("--ollama-model", default="", help="Optional local Ollama model override")
    parser.add_argument("--chat-id", default="", help="Optional caller chat_id to exclude self from active chat collision count")
    parser.add_argument("--json", action="store_true", help="Output structured JSON report")
    return parser


def cmd_reality_census(args: argparse.Namespace) -> int:
    report = run_reality_census(
        repo_path=getattr(args, "repo", None),
        files=getattr(args, "files", None) or [],
        idea=getattr(args, "idea", "") or "",
        scan_root=getattr(args, "scan_root", None),
        ollama_premortem=bool(getattr(args, "ollama_premortem", False)),
        ollama_url=getattr(args, "ollama_url", "http://127.0.0.1:11434"),
        ollama_model=getattr(args, "ollama_model", ""),
        allow_cold_ollama=bool(getattr(args, "allow_cold_ollama", False)),
        caller_chat_id=getattr(args, "chat_id", ""),
    )
    if getattr(args, "json", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    tr = report["target_repo"]
    print(
        f"Reality Census [{report['status']}] ({report['elapsed_ms']} ms) — "
        f"repo={tr['repo_name']} | cloud_targets={tr['cloud_targets'] or 'none'} | "
        f"ports={tr['local_ports'] or 'none'}"
    )
    print(
        f"- Cloud twins: {report['cloud_twins_count']} | Port twins: {report['port_twins_count']} | "
        f"Active chats on repo: {report['bridge']['active_chats_count']}"
    )
    for fr in report["files"]:
        print(
            f"- File {fr['file']}: blast_radius={fr['blast_radius_level']} "
            f"(inbound_refs={fr['inbound_refs_count']}, guardrails={len(fr['historical_guardrails'])})"
        )
    for w in report["warnings"]:
        print(f"  ! {w}")
    if "premortem" in report:
        pm = report["premortem"]
        print(f"- Pre-Mortem ({pm['mode']}):")
        for rk in pm.get("risks") or []:
            print(f"  * [{rk['category']}] {rk['title']} -> {rk['mitigation']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Local Reality Census (Cloud-Twins, Blast-Radius, Bridge Collisions, Pre-Mortem)")
    add_reality_census_arguments(parser)
    args = parser.parse_args()
    try:
        return cmd_reality_census(args)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        if getattr(args, "json", False):
            print(json.dumps({"status": "ERROR", "error": str(exc)}, ensure_ascii=False))
        else:
            print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
