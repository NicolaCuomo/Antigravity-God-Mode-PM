#!/usr/bin/env python3
"""
Company Director (`**D`), Zero-Leak Isolation Tiers, Cross-Orchestrator Convoys,
Approval Gates, and Multi-Folder Repository Customs for Antigravity God Mode PM v2.0.0.
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any
import uuid

from gm_core import adapters
from gm_core import alerts_spool
from gm_core import bridge_locks
from gm_core import config as cfg
from gm_core import handover_docs as hdoc
from gm_core import hook_shell
from gm_core import naming
from gm_core import storage
from gm_core import tree_registry

VALID_ISOLATION_TIERS = ("public_oss", "enterprise_client", "internal_platform")
VALID_GATES = ("spend", "deploy", "client_comm")
VALID_CONVOY_STATUSES = ("OPEN", "IN_PROGRESS", "READY_FOR_REVIEW", "CLOSED")


def _subproc_run(*args, **kwargs):
    gm_mod = sys.modules.get("god_mode")
    sp = getattr(gm_mod, "subprocess", subprocess) if gm_mod else subprocess
    return sp.run(*args, **kwargs)


def normalize_entity_id(raw_entity_id: str | None, entity_name: str = "") -> str:
    """Normalizes an entity identifier into canonical 'ent-<slug>' format."""
    raw = str(raw_entity_id or "").strip().lower()
    if raw.startswith("ent-"):
        raw = raw[4:]
    elif raw.startswith("ent_"):
        raw = raw[4:]
    base = raw or str(entity_name or "").strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", base).strip("-")
    if not slug:
        slug = f"org-{uuid.uuid4().hex[:6]}"
    return f"ent-{slug[:32]}"


def _default_gates(ts: str) -> dict[str, dict[str, Any]]:
    note = "Locked by default (human approval required)"
    return {
        "spend": {"locked": True, "note": note, "updated_at": ts},
        "deploy": {"locked": True, "note": note, "updated_at": ts},
        "client_comm": {"locked": True, "note": note, "updated_at": ts},
    }


def resolve_tree_root_id(reg: dict, root_or_regia_id: str | None) -> str | None:
    """Resolves a root_chat_id or active_regia_id into its canonical tree root_chat_id."""
    cand = str(root_or_regia_id or "").strip()
    if not cand:
        return None
    trees = reg.get("trees") or {}
    if cand in trees:
        return cand
    for rid, t_meta in trees.items():
        if isinstance(t_meta, dict) and t_meta.get("active_regia_id") == cand:
            return rid
    node = (reg.get("nodes") or {}).get(cand)
    if isinstance(node, dict):
        n_root = str(node.get("root_chat_id") or "").strip()
        if n_root in trees:
            return n_root
    return None


def resolve_canonical_repo_key(path: str | None) -> str:
    """Resolves realpath and git --git-common-dir (<0.5s) so sibling worktrees share one key."""
    raw = str(path or "").strip()
    if not raw:
        return ""
    real_p = os.path.normpath(os.path.realpath(os.path.expanduser(raw)))
    git_dir = real_p if os.path.isdir(real_p) else os.path.dirname(real_p)
    while git_dir and not os.path.isdir(git_dir):
        parent = os.path.dirname(git_dir)
        if parent == git_dir:
            git_dir = ""
            break
        git_dir = parent

    if git_dir and os.path.isdir(git_dir):
        try:
            res = _subproc_run(
                ["git", "-C", git_dir, "rev-parse", "--git-common-dir"],
                capture_output=True,
                text=True,
                timeout=0.45,
            )
            if res.returncode == 0:
                common_raw = res.stdout.strip()
                if common_raw:
                    if not os.path.isabs(common_raw):
                        common_raw = os.path.join(git_dir, common_raw)
                    common_norm = os.path.normpath(os.path.realpath(common_raw))
                    if os.path.basename(common_norm) == ".git":
                        return os.path.dirname(common_norm)
                    return common_norm
        except Exception:
            pass

    if os.path.isdir(real_p) or not os.path.splitext(real_p)[1]:
        return real_p
    return os.path.dirname(real_p)


def _resolve_git_relpath(file_path: str) -> str | None:
    """Returns normalized repo-relative path for a file inside a Git worktree, or None."""
    if not file_path:
        return None
    norm_f = os.path.normpath(os.path.realpath(os.path.expanduser(file_path)))
    cur_dir = norm_f if os.path.isdir(norm_f) else os.path.dirname(norm_f)
    while cur_dir and not os.path.isdir(cur_dir):
        parent = os.path.dirname(cur_dir)
        if parent == cur_dir:
            return None
        cur_dir = parent
    if not cur_dir:
        return None
    try:
        res = _subproc_run(
            ["git", "-C", cur_dir, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=0.45,
        )
        if res.returncode == 0 and res.stdout.strip():
            top = os.path.normpath(os.path.realpath(res.stdout.strip()))
            if not os.path.isdir(norm_f):
                rel = os.path.relpath(norm_f, top).replace("\\", "/")
                if rel and not rel.startswith("..") and rel != ".":
                    return rel
    except Exception:
        pass
    return None


def _inspect_git_dirty_files(dir_path: str) -> list[str]:
    """Runs 'git status --porcelain' (1s timeout) and returns normalized dirty relative file paths."""
    if not dir_path or not os.path.isdir(dir_path):
        return []
    try:
        res = _subproc_run(
            ["git", "-C", dir_path, "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=1.0,
        )
        if res.returncode != 0:
            return []
    except Exception:
        return []

    dirty: set[str] = set()
    for raw_ln in res.stdout.splitlines():
        ln = raw_ln.rstrip("\r\n")
        if len(ln) < 4:
            continue
        rel = ln[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip()
        if len(rel) >= 2 and rel[0] == '"' and rel[-1] == '"':
            rel = rel[1:-1]
        rel = rel.replace("\\", "/").strip("/")
        if rel:
            dirty.add(rel)
    return sorted(dirty)


def _collect_tree_repo_profile(
    reg: dict,
    root_id: str,
    tree: dict,
    inspect_dirty: bool = True,
) -> dict[str, Any]:
    """Collects all normalized directories, canonical repo keys, and optional dirty files for one active tree."""
    env_cfg = tree.get("environments") if isinstance(tree.get("environments"), dict) else {}
    prod_locked = env_cfg.get("prod_locked", True) is not False
    raw_prods = list(tree.get("prod_paths") or env_cfg.get("prod_paths") or [])
    norm_prods: list[str] = []
    for p in raw_prods:
        if str(p or "").strip():
            np = storage.normalize_path(str(p))
            if np not in norm_prods:
                norm_prods.append(np)
    locked_prods = list(norm_prods) if prod_locked else []

    ws_main = storage.normalize_path(tree["workspace_path"]) if str(tree.get("workspace_path") or "").strip() else ""
    dev_p = storage.normalize_path(env_cfg["dev_path"]) if str(env_cfg.get("dev_path") or "").strip() else ""
    stg_p = storage.normalize_path(env_cfg["staging_path"]) if str(env_cfg.get("staging_path") or "").strip() else ""

    all_paths: list[str] = []
    for cand in (ws_main, dev_p, stg_p, *norm_prods):
        if cand and cand not in all_paths:
            all_paths.append(cand)

    for node in (reg.get("nodes") or {}).values():
        if node.get("root_chat_id") == root_id and node.get("status") in cfg.ACTIVE_NODE_STATUSES:
            n_ws = str(node.get("workspace_path") or "").strip()
            if n_ws:
                nn = storage.normalize_path(n_ws)
                if nn not in all_paths:
                    all_paths.append(nn)

    working_dirs: list[str] = []
    for wd in (dev_p, stg_p):
        if wd and os.path.isdir(wd) and wd not in working_dirs:
            working_dirs.append(wd)
    if ws_main and os.path.isdir(ws_main) and ws_main not in working_dirs:
        if not (dev_p and os.path.isdir(dev_p) and ws_main in locked_prods):
            working_dirs.append(ws_main)
    for extra_p in all_paths:
        if extra_p not in working_dirs and extra_p not in locked_prods and os.path.isdir(extra_p):
            working_dirs.append(extra_p)

    repo_keys: list[str] = []
    for p in all_paths:
        rk = resolve_canonical_repo_key(p)
        if rk and rk not in repo_keys:
            repo_keys.append(rk)

    dirty_set: set[str] = set()
    if inspect_dirty:
        for wd in working_dirs:
            dirty_set.update(_inspect_git_dirty_files(wd))

    entity_id = tree.get("entity_id")
    entity = ((reg.get("entities") or {}).get(entity_id) or {}) if entity_id else {}
    return {
        "root_chat_id": root_id,
        "active_regia_id": tree.get("active_regia_id") or root_id,
        "project_title": tree.get("project_title") or root_id[:8],
        "project_tag": tree.get("project_tag") or naming.make_project_tag(tree.get("project_title") or "Project", 12),
        "entity_id": entity_id,
        "entity_name": entity.get("entity_name") or "",
        "isolation_tier": entity.get("isolation_tier") or "",
        "workspace_path": ws_main,
        "all_paths": all_paths,
        "working_dirs": working_dirs,
        "locked_prod_paths": locked_prods,
        "repo_keys": repo_keys,
        "dirty_files": sorted(dirty_set),
    }


def detect_cloud_targets(workspace_path: str | None) -> list[str]:
    """Read-only detection of non-secret cloud project/site targets (.firebaserc / firebase.json)."""
    raw = str(workspace_path or "").strip()
    if not raw:
        return []
    ws_norm = storage.normalize_path(raw)
    if not os.path.isdir(ws_norm):
        return []
    candidates = [ws_norm]
    repo_key = resolve_canonical_repo_key(ws_norm)
    if repo_key and os.path.isdir(repo_key) and repo_key not in candidates:
        candidates.append(repo_key)
    found: list[str] = []
    seen: set[str] = set()
    for d in candidates:
        for item in hook_shell.extract_cloud_targets_from_dir(d, stop_at=repo_key or None):
            if item not in seen:
                seen.add(item)
                found.append(item)
    return found


def _normalize_cloud_targets(*target_groups: object) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for grp in target_groups:
        items = grp if isinstance(grp, (list, tuple, set)) else [grp]
        for item in items:
            if isinstance(item, (list, tuple, set)):
                sub_items = list(item)
            else:
                sub_items = [item]
            for raw in sub_items:
                clean = str(raw or "").strip().lower()
                if clean and clean not in seen:
                    seen.add(clean)
                    out.append(clean)
    return out


def _build_platform_key(repo_key: str, cloud_targets: list[str]) -> str:
    rk = str(repo_key or "").strip()
    cts = sorted({str(t).strip().lower() for t in (cloud_targets or []) if str(t).strip()})
    if rk and cts:
        return f"{rk}::{'+'.join(cts)}"
    if rk:
        return rk
    if cts:
        return f"cloud::{'+'.join(cts)}"
    return ""


def _safe_markdown_link(title: str, chat_id: str) -> str:
    clean = " ".join(str(title or chat_id[:8]).split()).strip() or chat_id[:8]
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
    return f"[{clean}](conversation://{chat_id})"


def _collect_release_regia_workspace_paths(reg: dict, rec: dict, tree: dict | None) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()

    def _add(raw_p: object) -> None:
        s = str(raw_p or "").strip()
        if not s:
            return
        np = storage.normalize_path(s)
        if np and np not in seen:
            seen.add(np)
            paths.append(np)

    _add(rec.get("workspace_path"))
    _add(rec.get("repo_key"))
    if isinstance(tree, dict):
        _add(tree.get("workspace_path"))
        env_cfg = tree.get("environments") if isinstance(tree.get("environments"), dict) else {}
        _add(env_cfg.get("dev_path"))
        _add(env_cfg.get("staging_path"))
        for pp in (tree.get("prod_paths") or env_cfg.get("prod_paths") or []):
            _add(pp)
    root_id = str(rec.get("root_chat_id") or "").strip()
    if root_id:
        for node in (reg.get("nodes") or {}).values():
            if not isinstance(node, dict) or node.get("root_chat_id") != root_id:
                continue
            if node.get("status") in cfg.ACTIVE_NODE_STATUSES:
                _add(node.get("workspace_path"))
    return paths


def _is_release_regia_active(reg: dict, rec: dict) -> bool:
    if not isinstance(rec, dict):
        return False
    root_id = str(rec.get("root_chat_id") or "").strip()
    tree = (reg.get("trees") or {}).get(root_id)
    if not isinstance(tree, dict) or tree.get("status") == "CLOSED":
        return False
    active_id = str(tree.get("active_regia_id") or root_id).strip()
    r_node = (reg.get("nodes") or {}).get(active_id) or {}
    if r_node and r_node.get("status") in ("DONE", "ARCHIVED"):
        return False
    return True


def is_root_active_release_regia(reg: dict | None, root_chat_id: str | None) -> bool:
    """Returns True when root_chat_id currently owns an active designated Release Regia."""
    if not isinstance(reg, dict) or not root_chat_id:
        return False
    rid = str(root_chat_id).strip()
    if not rid:
        return False
    for rec in (reg.get("release_regias") or {}).values():
        if isinstance(rec, dict) and str(rec.get("root_chat_id") or "").strip() == rid:
            if _is_release_regia_active(reg, rec):
                return True
    return False


def sync_release_regias(reg: dict, *, changes_out: list[tuple[str, str, str]] | None = None) -> dict[str, dict[str, Any]]:
    """Synchronizes reg['release_regias'] active_regia_id/title from trees and returns active snapshot dict."""
    storage.normalize_registry_schema(reg)
    trees = reg.get("trees") or {}
    nodes = reg.get("nodes") or {}
    release_regias = reg.get("release_regias") or {}
    active_snapshot: dict[str, dict[str, Any]] = {}
    ts = storage.now_iso()

    for pkey, rec in release_regias.items():
        if not isinstance(rec, dict):
            continue
        root_id = str(rec.get("root_chat_id") or "").strip()
        tree = trees.get(root_id)
        if not isinstance(tree, dict) or tree.get("status") == "CLOSED":
            if rec.get("status") != "CLOSED":
                rec["status"] = "CLOSED"
                rec["updated_at"] = ts
            continue
        active_id = str(tree.get("active_regia_id") or root_id).strip()
        r_node = nodes.get(active_id) or {}
        if r_node and r_node.get("status") in ("DONE", "ARCHIVED"):
            if rec.get("status") != "CLOSED":
                rec["status"] = "CLOSED"
                rec["updated_at"] = ts
            continue

        r_title = str(
            r_node.get("title")
            or tree.get("project_title")
            or rec.get("regia_title")
            or active_id[:8]
        ).strip()
        new_eid = tree.get("entity_id") or None
        cts = _normalize_cloud_targets(rec.get("cloud_targets") or [])
        prev_active_id = str(rec.get("active_regia_id") or "").strip()
        if prev_active_id and active_id and prev_active_id != active_id and changes_out is not None:
            changes_out.append((root_id, prev_active_id, active_id))
        changed = (
            prev_active_id != active_id
            or rec.get("regia_title") != r_title
            or rec.get("entity_id") != new_eid
            or rec.get("status") != "ACTIVE"
            or rec.get("cloud_targets") != cts
        )
        rec["platform_key"] = str(rec.get("platform_key") or pkey)
        rec["active_regia_id"] = active_id
        rec["regia_title"] = r_title
        rec["entity_id"] = new_eid
        rec["cloud_targets"] = cts
        rec["status"] = "ACTIVE"
        if changed:
            rec["updated_at"] = ts

        ws_paths = _collect_release_regia_workspace_paths(reg, rec, tree)
        rk_val = str(rec.get("repo_key") or "")
        comp_keys = (
            [[rk_val, ct] for ct in cts]
            if (rk_val and cts)
            else ([[rk_val, ""]] if rk_val else [["", ct] for ct in cts])
        )
        active_snapshot[pkey] = {
            "platform_key": rec["platform_key"],
            "repo_key": rk_val,
            "composite_keys": comp_keys,
            "workspace_path": str(rec.get("workspace_path") or ""),
            "workspace_paths": ws_paths,
            "root_chat_id": root_id,
            "active_regia_id": active_id,
            "regia_title": r_title,
            "cloud_targets": cts,
            "entity_id": new_eid,
            "markdown_link": _safe_markdown_link(r_title, active_id),
        }

    return active_snapshot


def rebuild_protected_repos(reg: dict, *, changes_out: list[tuple[str, str, str]] | None = None) -> dict[str, dict[str, Any]]:
    """Recomputes protected_repos and syncs release_regias inside reg from all active non-closed trees."""
    storage.normalize_registry_schema(reg)
    sync_release_regias(reg, changes_out=changes_out)
    ts = storage.now_iso()
    protected: dict[str, dict[str, Any]] = {}

    for root_id, tree in (reg.get("trees") or {}).items():
        if not isinstance(tree, dict) or tree.get("status") == "CLOSED":
            continue
        env_cfg = tree.get("environments") if isinstance(tree.get("environments"), dict) else {}
        prod_locked = env_cfg.get("prod_locked", True) is not False
        raw_prods = list(tree.get("prod_paths") or env_cfg.get("prod_paths") or []) if prod_locked else []
        locked_prods = []
        for p in raw_prods:
            if str(p or "").strip():
                np = storage.normalize_path(str(p))
                if np not in locked_prods:
                    locked_prods.append(np)

        ws_list: list[str] = []
        for raw_w in (
            tree.get("workspace_path"),
            env_cfg.get("dev_path"),
            env_cfg.get("staging_path"),
            *locked_prods,
        ):
            if str(raw_w or "").strip():
                nw = storage.normalize_path(str(raw_w))
                if nw not in ws_list:
                    ws_list.append(nw)

        if not ws_list:
            continue

        keys_for_tree: list[str] = []
        for w in ws_list:
            rk = resolve_canonical_repo_key(w)
            if rk and rk not in keys_for_tree:
                keys_for_tree.append(rk)

        proj_title = str(tree.get("project_title") or root_id[:8]).strip()
        for rk in keys_for_tree:
            entry = protected.setdefault(rk, {
                "repo_key": rk,
                "workspace_paths": [],
                "active_roots": [],
                "prod_paths": [],
                "project_title": proj_title,
                "prod_owners": {},
                "updated_at": ts,
            })
            for w in ws_list:
                if w not in entry["workspace_paths"]:
                    entry["workspace_paths"].append(w)
            if root_id not in entry["active_roots"]:
                entry["active_roots"].append(root_id)
            for pp in locked_prods:
                if pp not in entry["prod_paths"]:
                    entry["prod_paths"].append(pp)
                entry["prod_owners"].setdefault(pp, proj_title)
            entry["updated_at"] = ts

    reg["protected_repos"] = protected
    return protected


def write_protected_repos_snapshot(reg: dict) -> dict[str, dict[str, Any]]:
    """Updates reg['protected_repos'] / release_regias and writes lockless runtime/protected_repos.json snapshot."""
    protected = rebuild_protected_repos(reg)
    release_regias_snap = sync_release_regias(reg)
    snap_path = getattr(cfg, "PROTECTED_REPOS_PATH", "") or os.path.join(cfg.RUNTIME_DIR, "protected_repos.json")
    try:
        storage.write_json_atomic(snap_path, {
            "version": "2.0.0",
            "updated_at": storage.now_iso(),
            "protected_repos": protected,
            "release_regias": release_regias_snap,
        })
    except OSError:
        pass
    return protected


def refresh_protected_repos_from_disk() -> dict[str, dict[str, Any]]:
    """Reloads registry.json under lock, refreshes protected_repos, and writes runtime/protected_repos.json."""
    holder: dict[str, Any] = {}

    def _mutate(reg: dict) -> dict:
        holder["protected"] = rebuild_protected_repos(reg)
        return reg

    try:
        updated = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
        return write_protected_repos_snapshot(updated)
    except OSError:
        reg_ro = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
        return rebuild_protected_repos(reg_ro)


def _trees_share_repo_or_paths(prof_a: dict, prof_b: dict) -> tuple[bool, list[str]]:
    shared_keys = sorted(set(prof_a["repo_keys"]) & set(prof_b["repo_keys"]))
    if shared_keys:
        return True, shared_keys
    for pa in prof_a["all_paths"]:
        for pb in prof_b["all_paths"]:
            if storage._paths_overlap(pa, pb):
                return True, [pa]
    return False, []


def check_shared_repo_customs(
    reg: dict,
    target_workspace_or_file: str | None = None,
    caller_root_id: str | None = None,
) -> dict[str, Any]:
    """
    Multi-Folder Repository Customs: scans all active trees across all folders and entities
    to detect shared underlying Git repositories (including worktrees) and dirty-file overlaps.
    """
    storage.normalize_registry_schema(reg)
    eff_caller = resolve_tree_root_id(reg, caller_root_id) if caller_root_id else None

    profiles: dict[str, dict[str, Any]] = {}
    for root_id, tree in (reg.get("trees") or {}).items():
        if not isinstance(tree, dict) or tree.get("status") == "CLOSED":
            continue
        profiles[root_id] = _collect_tree_repo_profile(reg, root_id, tree)

    norm_target = storage.normalize_path(target_workspace_or_file) if str(target_workspace_or_file or "").strip() else ""
    target_repo_key = resolve_canonical_repo_key(norm_target) if norm_target else ""

    # Targeted mode: caller_root_id and/or target_workspace_or_file specified
    if norm_target or eff_caller:
        if not eff_caller and norm_target:
            direct_owners = [
                rid for rid, p in profiles.items()
                if any(norm_target == wd or storage._paths_overlap(norm_target, wd) for wd in p["working_dirs"])
            ]
            if len(direct_owners) == 1:
                eff_caller = direct_owners[0]

        caller_prof = profiles.get(eff_caller) if eff_caller else None
        target_keys: set[str] = set()
        target_paths: list[str] = []
        caller_dirty: set[str] = set()

        if caller_prof:
            target_keys.update(caller_prof["repo_keys"])
            target_paths.extend(caller_prof["all_paths"])
            caller_dirty.update(caller_prof["dirty_files"])

        if norm_target:
            if target_repo_key:
                target_keys.add(target_repo_key)
            if norm_target not in target_paths:
                target_paths.append(norm_target)
            if os.path.isdir(norm_target):
                caller_dirty.update(_inspect_git_dirty_files(norm_target))
            else:
                rel_f = _resolve_git_relpath(norm_target)
                if rel_f:
                    caller_dirty.add(rel_f)
                parent_d = os.path.dirname(norm_target)
                if os.path.isdir(parent_d):
                    caller_dirty.update(_inspect_git_dirty_files(parent_d))

        shared_trees: list[dict[str, Any]] = []
        other_dirty: set[str] = set()
        overlapping_dirty: set[str] = set()

        for rid, prof in profiles.items():
            if eff_caller and rid == eff_caller:
                continue
            matched_keys = sorted(target_keys & set(prof["repo_keys"]))
            path_hit = any(
                storage._paths_overlap(tp, op)
                for tp in target_paths
                for op in prof["all_paths"]
            )
            if not matched_keys and not path_hit:
                continue

            prof_dirty = set(prof["dirty_files"])
            overlap_with_caller = sorted(caller_dirty & prof_dirty)
            other_dirty.update(prof_dirty)
            overlapping_dirty.update(overlap_with_caller)
            shared_trees.append({
                "root_chat_id": rid,
                "active_regia_id": prof["active_regia_id"],
                "project_title": prof["project_title"],
                "project_tag": prof["project_tag"],
                "entity_id": prof["entity_id"],
                "entity_name": prof["entity_name"],
                "isolation_tier": prof["isolation_tier"],
                "workspace_path": prof["workspace_path"],
                "shared_repo_keys": matched_keys or prof["repo_keys"],
                "dirty_files": prof["dirty_files"],
                "overlapping_dirty_files": overlap_with_caller,
            })

        # If no single caller was inferred (e.g. external folder check across >=2 active trees), also include pairwise overlaps
        if not eff_caller and len(shared_trees) >= 2:
            seen_d: set[str] = set()
            for st in shared_trees:
                cur_d = set(st["dirty_files"])
                overlapping_dirty.update(seen_d & cur_d)
                seen_d.update(cur_d)

        status = "OVERLAP_DETECTED" if overlapping_dirty else ("SHARED_REPO" if shared_trees else "CLEAN")
        return {
            "status": status,
            "target": norm_target or None,
            "target_repo_key": target_repo_key or ( sorted(target_keys)[0] if target_keys else None ),
            "caller_root_id": eff_caller,
            "has_shared_repo": bool(shared_trees),
            "has_dirty_overlap": bool(overlapping_dirty),
            "shared_trees": shared_trees,
            "overlapping_dirty_files": sorted(overlapping_dirty),
            "other_dirty_files": sorted(other_dirty),
            "caller_dirty_files": sorted(caller_dirty),
        }

    # Machine-wide scan across all active trees
    by_repo_key: dict[str, list[dict[str, Any]]] = {}
    for prof in profiles.values():
        keys = prof["repo_keys"] or prof["all_paths"][:1]
        for rk in keys:
            by_repo_key.setdefault(rk, []).append(prof)

    shared_groups: list[dict[str, Any]] = []
    shared_trees_map: dict[str, dict[str, Any]] = {}
    all_overlapping: set[str] = set()
    all_other_dirty: set[str] = set()

    # Also detect path-overlapping trees even if repo_keys differed
    rids = sorted(profiles.keys())
    pair_shared_rids: set[str] = set()
    for i, r_a in enumerate(rids):
        for r_b in rids[i + 1:]:
            shared, skeys = _trees_share_repo_or_paths(profiles[r_a], profiles[r_b])
            if shared:
                pair_shared_rids.add(r_a)
                pair_shared_rids.add(r_b)
                ov = set(profiles[r_a]["dirty_files"]) & set(profiles[r_b]["dirty_files"])
                all_overlapping.update(ov)

    for rk, group_profs in sorted(by_repo_key.items()):
        if len(group_profs) < 2:
            continue
        seen_files: set[str] = set()
        group_overlap: set[str] = set()
        for gp in group_profs:
            g_dirty = set(gp["dirty_files"])
            group_overlap.update(seen_files & g_dirty)
            seen_files.update(g_dirty)
            all_other_dirty.update(g_dirty)
        all_overlapping.update(group_overlap)
        shared_groups.append({
            "repo_key": rk,
            "active_roots": [gp["root_chat_id"] for gp in group_profs],
            "project_titles": [gp["project_title"] for gp in group_profs],
            "entities": sorted({gp["entity_id"] for gp in group_profs if gp["entity_id"]}),
            "overlapping_dirty_files": sorted(group_overlap),
            "dirty_files": sorted(seen_files),
        })

    for rid in sorted(pair_shared_rids):
        prof = profiles[rid]
        peers = [p for oid, p in profiles.items() if oid != rid and _trees_share_repo_or_paths(prof, p)[0]]
        peer_dirty = set().union(*(set(p["dirty_files"]) for p in peers)) if peers else set()
        ov_here = sorted(set(prof["dirty_files"]) & peer_dirty)
        all_other_dirty.update(prof["dirty_files"])
        shared_trees_map[rid] = {
            "root_chat_id": rid,
            "active_regia_id": prof["active_regia_id"],
            "project_title": prof["project_title"],
            "project_tag": prof["project_tag"],
            "entity_id": prof["entity_id"],
            "entity_name": prof["entity_name"],
            "isolation_tier": prof["isolation_tier"],
            "workspace_path": prof["workspace_path"],
            "shared_repo_keys": prof["repo_keys"],
            "dirty_files": prof["dirty_files"],
            "overlapping_dirty_files": ov_here,
        }

    shared_list = list(shared_trees_map.values())
    status = "OVERLAP_DETECTED" if all_overlapping else ("SHARED_REPO" if shared_list else "CLEAN")
    return {
        "status": status,
        "target": None,
        "target_repo_key": None,
        "caller_root_id": None,
        "has_shared_repo": bool(shared_list),
        "has_dirty_overlap": bool(all_overlapping),
        "shared_trees": shared_list,
        "overlapping_dirty_files": sorted(all_overlapping),
        "other_dirty_files": sorted(all_other_dirty),
        "caller_dirty_files": [],
        "shared_repo_groups": shared_groups,
    }


def validate_tier_attachment(reg: dict, entity: dict, tree: dict, force_tier: bool = False) -> None:
    """
    Enforces Zero-Leak tier boundaries when attaching a Matrioska tree to a Company Entity:
    - NEVER allow public_oss and enterprise_client to mix (even with --force-tier).
    - Refuse mixing public_oss with internal_platform unless --force-tier is explicitly passed.
    """
    target_eid = str(entity.get("entity_id") or "")
    target_tier = str(entity.get("isolation_tier") or "internal_platform")
    prev_eid = str(tree.get("entity_id") or "").strip()
    if not prev_eid or prev_eid == target_eid:
        return

    prev_entity = (reg.get("entities") or {}).get(prev_eid)
    if not isinstance(prev_entity, dict):
        return
    prev_tier = str(prev_entity.get("isolation_tier") or "internal_platform")
    if prev_tier == target_tier:
        return

    tiers_pair = {prev_tier, target_tier}
    if tiers_pair == {"public_oss", "enterprise_client"}:
        raise ValueError(
            f"Zero-Leak tier violation: tree '{tree.get('project_title') or tree.get('root_chat_id')}' belongs to "
            f"'{prev_eid}' ({prev_tier}) and can NEVER be attached to '{target_eid}' ({target_tier}), even with --force-tier."
        )

    if "public_oss" in tiers_pair and not force_tier:
        raise ValueError(
            f"Zero-Leak tier boundary: refusing to move tree '{tree.get('project_title') or tree.get('root_chat_id')}' "
            f"between '{prev_tier}' ('{prev_eid}') and '{target_tier}' ('{target_eid}') without explicit --force-tier."
        )


def _attach_root_in_reg(
    reg: dict,
    entity: dict,
    raw_root_id: str,
    *,
    summary: str = "",
    force_tier: bool = False,
    ts: str = "",
) -> str:
    root_id = resolve_tree_root_id(reg, raw_root_id)
    if not root_id:
        raise ValueError(f"Matrioska tree '{raw_root_id}' not found in registry.json.")
    tree = reg["trees"][root_id]
    validate_tier_attachment(reg, entity, tree, force_tier=force_tier)

    now_ts = ts or storage.now_iso()
    entity_id = entity["entity_id"]
    prev_eid = str(tree.get("entity_id") or "").strip()
    if prev_eid and prev_eid != entity_id:
        prev_ent = (reg.get("entities") or {}).get(prev_eid)
        if isinstance(prev_ent, dict):
            prev_roots = prev_ent.get("regia_roots") or []
            if root_id in prev_roots:
                prev_roots.remove(root_id)
            prev_dir_id = str(prev_ent.get("director_chat_id") or "").strip()
            if prev_dir_id and prev_dir_id in (reg.get("nodes") or {}):
                reg["nodes"][prev_dir_id]["children_ids"] = list(prev_roots)
            prev_ent["updated_at"] = now_ts

    tree["entity_id"] = entity_id
    roots = entity.setdefault("regia_roots", [])
    if root_id not in roots:
        roots.append(root_id)

    rollups = entity.setdefault("rollups", {})
    clean_sum = str(summary or "").strip()
    if clean_sum or root_id not in rollups:
        default_sum = clean_sum or f"Attached Orchestrator '{tree.get('project_title') or root_id}'."
        rollups[root_id] = {"summary": default_sum, "updated_at": now_ts}

    dir_cid = str(entity.get("director_chat_id") or "").strip()
    if dir_cid and dir_cid in (reg.get("nodes") or {}):
        reg["nodes"][dir_cid]["children_ids"] = list(roots)
        reg["nodes"][dir_cid]["updated_at"] = now_ts

    entity["updated_at"] = now_ts
    return root_id


def _sync_state_file_entity_id(state_dir: str | None, entity_id: str | None) -> None:
    if not state_dir:
        return
    st_path = os.path.join(os.path.abspath(state_dir), "GOD_MODE_STATE.json")
    if not os.path.isfile(st_path):
        return
    try:
        _, st = storage.load_state(state_dir)
        if st.get("entity_id") != entity_id:
            st["entity_id"] = entity_id
            storage.save_json_atomic(st_path, st)
    except OSError:
        pass


def get_entity_peer_context(reg: dict, root_chat_id: str) -> dict[str, Any] | None:
    """
    Returns strictly entity-scoped Director, active Sister Regie, and open Convoys
    for a given Matrioska tree root_chat_id (never leaks other entities).
    """
    storage.normalize_registry_schema(reg)
    trees = reg.get("trees") or {}
    nodes = reg.get("nodes") or {}
    tree = trees.get(root_chat_id)
    if not isinstance(tree, dict):
        return None
    entity_id = str(tree.get("entity_id") or "").strip()
    if not entity_id:
        return None
    entity = (reg.get("entities") or {}).get(entity_id)
    if not isinstance(entity, dict):
        return None

    director_info: dict[str, Any] | None = None
    dir_cid = str(entity.get("director_chat_id") or "").strip()
    if dir_cid:
        dir_node = nodes.get(dir_cid) or {}
        dir_status = str(dir_node.get("status") or "ACTIVE")
        if dir_status not in ("DONE", "ARCHIVED"):
            dir_title = str(
                dir_node.get("title")
                or naming.format_chat_title(
                    entity["entity_name"],
                    "director",
                    "operations",
                    entity["entity_name"],
                    project_tag=entity.get("entity_tag"),
                    seq_label="**D",
                )
            ).strip()
            director_info = {
                "chat_id": dir_cid,
                "title": dir_title,
                "role": "director",
                "seq_label": "**D",
                "status": dir_status,
                "status_emoji": naming.status_emoji(dir_status),
                "entity_id": entity_id,
            }

    sister_regie: list[dict[str, Any]] = []
    seen_sister_cids: set[str] = set()
    for s_root in entity.get("regia_roots") or []:
        if s_root == root_chat_id:
            continue
        if dir_cid and s_root == dir_cid:
            continue
        s_tree = trees.get(s_root)
        if not isinstance(s_tree, dict) or s_tree.get("status") == "CLOSED":
            continue
        if s_tree.get("entity_id") != entity_id:
            continue
        s_cid = str(s_tree.get("active_regia_id") or s_root).strip()
        if not s_cid or s_cid == root_chat_id or (dir_cid and s_cid == dir_cid) or s_cid in seen_sister_cids:
            continue
        s_node = nodes.get(s_cid) or {}
        if str(s_node.get("role") or "").strip().lower() in naming.DIRECTOR_ROLES:
            continue
        s_status = str(s_node.get("status") or "ACTIVE")
        if s_status in ("DONE", "ARCHIVED"):
            continue
        seen_sister_cids.add(s_cid)
        s_role = "release_regia" if is_root_active_release_regia(reg, s_root) else "regia"
        s_title = str(
            s_node.get("title")
            or naming.format_chat_title(
                s_tree.get("project_title") or "Project",
                s_role,
                "custom",
                s_tree.get("project_title") or "Project",
                project_tag=s_tree.get("project_tag"),
                seq_label="*0",
            )
        ).strip()
        sister_regie.append({
            "root_chat_id": s_root,
            "chat_id": s_cid,
            "title": s_title,
            "project_title": s_tree.get("project_title") or "",
            "project_tag": s_tree.get("project_tag") or "",
            "role": "sister_regia",
            "seq_label": "*0",
            "status": s_status,
            "status_emoji": naming.status_emoji(s_status),
            "entity_id": entity_id,
        })

    incoming_convoys: list[dict[str, Any]] = []
    outgoing_convoys: list[dict[str, Any]] = []
    for cv in (reg.get("convoys") or {}).values():
        if not isinstance(cv, dict) or cv.get("entity_id") != entity_id:
            continue
        if cv.get("status") == "CLOSED":
            continue
        if cv.get("to_root_id") == root_chat_id:
            incoming_convoys.append(dict(cv))
        elif cv.get("from_root_id") == root_chat_id:
            outgoing_convoys.append(dict(cv))

    incoming_convoys.sort(key=lambda c: str(c.get("created_at") or ""))
    outgoing_convoys.sort(key=lambda c: str(c.get("created_at") or ""))
    return {
        "entity": entity,
        "entity_id": entity_id,
        "director": director_info,
        "sister_regie": sister_regie,
        "open_convoys": incoming_convoys,
        "outgoing_convoys": outgoing_convoys,
    }


def notify_sister_regie_of_regia_change(
    reg: dict,
    *,
    root_id: str,
    old_regia_id: str,
    new_regia_id: str,
    reason: str = "",
) -> int:
    """Silently sends STATUS_UPDATE on bridge to active sister Regie sharing the same entity or workspace."""
    if not new_regia_id:
        return 0
    storage.normalize_registry_schema(reg)
    trees = reg.get("trees") or {}
    nodes = reg.get("nodes") or {}
    entities = reg.get("entities") or {}
    src_tree = trees.get(root_id) or {}
    src_node = nodes.get(new_regia_id) or {}
    src_eid = str(src_tree.get("entity_id") or "").strip()
    src_ws = storage.normalize_path(str(src_tree.get("workspace_path") or src_node.get("workspace_path") or ""))
    src_rk = resolve_canonical_repo_key(src_ws) if src_ws else ""
    src_pid = str(src_node.get("project_id") or src_tree.get("project_id") or "").strip()
    src_title = str(src_node.get("title") or src_tree.get("project_title") or new_regia_id[:8]).strip()

    candidate_roots: list[str] = []
    if src_eid and isinstance(entities.get(src_eid), dict):
        for rr in entities[src_eid].get("regia_roots") or []:
            if rr and rr != root_id and rr not in candidate_roots:
                candidate_roots.append(rr)
    for tid, t in trees.items():
        if not isinstance(t, dict) or tid == root_id or tid in candidate_roots:
            continue
        if t.get("status") == "CLOSED":
            continue
        if src_eid and t.get("entity_id") == src_eid:
            candidate_roots.append(tid)
            continue
        t_ws = storage.normalize_path(str(t.get("workspace_path") or ""))
        t_rk = resolve_canonical_repo_key(t_ws) if t_ws else ""
        if src_rk and t_rk and src_rk == t_rk:
            candidate_roots.append(tid)

    notified = 0
    seen_targets: set[str] = set()
    for s_root in candidate_roots:
        s_tree = trees.get(s_root) or {}
        if s_tree.get("status") == "CLOSED":
            continue
        s_active = str(s_tree.get("active_regia_id") or s_root).strip()
        if not s_active or s_active in (old_regia_id, new_regia_id) or s_active in seen_targets:
            continue
        s_node = nodes.get(s_active) or {}
        if s_node.get("superseded_by") or s_node.get("status") in ("DONE", "ARCHIVED"):
            continue
        seen_targets.add(s_active)
        old_lbl = old_regia_id[:8] if old_regia_id else "previous"
        bridge_locks.write_bridge_message(
            from_chat_id=new_regia_id,
            from_project_id=src_pid,
            to_chat_id=s_active,
            to_project_id=str(s_node.get("project_id") or s_tree.get("project_id") or "").strip(),
            kind="STATUS_UPDATE",
            summary=(
                f"Sister Regia switched ({old_lbl} -> {new_regia_id[:8]}): "
                f"[{src_title}](conversation://{new_regia_id}) is now active."
                + (f" ({reason})" if reason else "")
            ),
            group_id=str(s_tree.get("group_id") or src_tree.get("group_id") or ""),
            hop_count=0,
        )
        notified += 1
    return notified


def get_director_org_context(reg: dict, director_chat_id: str) -> dict[str, Any] | None:
    """Returns entity org summary ONLY for the current active non-superseded **D Company Director chat."""
    storage.normalize_registry_schema(reg)
    cid = str(director_chat_id or "").strip()
    if not cid:
        return None
    node = (reg.get("nodes") or {}).get(cid)
    if isinstance(node, dict):
        if node.get("superseded_by"):
            return None
        if str(node.get("status") or "").strip().upper() in ("ARCHIVED", "CLOSED", "DONE"):
            return None
    else:
        node = {}
    entity_id = str(node.get("entity_id") or "").strip()
    entities = reg.get("entities") or {}
    entity = entities.get(entity_id) if entity_id else None
    if not isinstance(entity, dict):
        entity = next(
            (e for e in entities.values() if isinstance(e, dict) and e.get("director_chat_id") == cid),
            None,
        )
    if not isinstance(entity, dict):
        return None
    if str(entity.get("director_chat_id") or "").strip() != cid:
        return None
    return build_single_entity_status(reg, entity["entity_id"], include_customs=False)


def _collect_open_children_for_regia(
    reg: dict,
    root_id: str,
    active_cid: str,
    alerts_by_cid: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Returns open non-regia descendants (*1, *1.1) ordered hierarchically under their parent."""
    nodes = reg.get("nodes") or {}
    children_by_parent: dict[str, list[str]] = {}
    for cid, n in nodes.items():
        if not isinstance(n, dict) or n.get("root_chat_id") != root_id:
            continue
        for k_cid in n.get("children_ids") or []:
            if k_cid in nodes and k_cid not in children_by_parent.setdefault(cid, []):
                children_by_parent[cid].append(k_cid)
    for cid, n in nodes.items():
        if not isinstance(n, dict) or n.get("root_chat_id") != root_id:
            continue
        pid = str(n.get("parent_chat_id") or "").strip()
        if pid and cid not in children_by_parent.setdefault(pid, []):
            children_by_parent[pid].append(cid)

    open_children: list[dict[str, Any]] = []
    visited: set[str] = set()

    def _walk(cid: str, fallback_depth: int) -> None:
        if cid in visited:
            return
        n = nodes.get(cid)
        if not isinstance(n, dict):
            return
        visited.add(cid)
        raw_depth = n.get("depth")
        eff_depth = int(raw_depth) if raw_depth is not None else fallback_depth
        st = str(n.get("status") or "ACTIVE")
        role = str(n.get("role") or "")
        if cid != active_cid and st not in ("DONE", "ARCHIVED") and role.lower() not in (*naming.ORCHESTRATOR_ROLES, *naming.DIRECTOR_ROLES):
            hold_d = n.get("director_hold") if isinstance(n.get("director_hold"), dict) else {}
            c_title = str(n.get("title") or cid[:8]).strip()
            al = alerts_by_cid.get(cid)
            if al:
                active_alert: bool | str = str(al.get("reason") or al.get("code") or st).strip() or True
            else:
                active_alert = False
            open_children.append({
                "chat_id": cid,
                "parent_chat_id": str(n.get("parent_chat_id") or ""),
                "depth": eff_depth,
                "title": c_title,
                "markdown_link": f"[{c_title}](conversation://{cid})",
                "role": role or ("nipote" if eff_depth >= 2 else "cantiere"),
                "status": st,
                "paused": bool(hold_d.get("paused")),
                "hold_reason": str(hold_d.get("reason") or ""),
                "memory_pct": n.get("memory_pct"),
                "compactions": int(n.get("compactions") or 0),
                "active_alert": active_alert,
            })
        for kid_id in children_by_parent.get(cid, []):
            _walk(kid_id, eff_depth + 1)

    if active_cid in nodes:
        _walk(active_cid, 0)
    if root_id and root_id != active_cid and root_id in nodes:
        _walk(root_id, 0)
    for cid, n in nodes.items():
        if cid not in visited and isinstance(n, dict) and n.get("root_chat_id") == root_id:
            _walk(cid, int(n.get("depth") or 1))
    return open_children


def _build_entity_customs_summary(reg: dict, regia_roots: list[str]) -> dict[str, Any]:
    """Fast entity-scoped Repo Customs summary: runs git status only when trees actually share repos."""
    trees = reg.get("trees") or {}
    active_entity_roots = [
        rid for rid in regia_roots
        if isinstance(trees.get(rid), dict) and trees[rid].get("status") != "CLOSED"
    ]
    if not active_entity_roots:
        return {
            "shared_trees_count": 0,
            "overlapping_dirty_count": 0,
            "has_conflict": False,
            "critical_files": [],
        }

    profiles: dict[str, dict[str, Any]] = {}
    for root_id, tree in trees.items():
        if not isinstance(tree, dict) or tree.get("status") == "CLOSED":
            continue
        profiles[root_id] = _collect_tree_repo_profile(reg, root_id, tree, inspect_dirty=False)

    shared_peer_ids: set[str] = set()
    shared_pairs: list[tuple[str, str]] = []
    all_rids = sorted(profiles.keys())
    for erid in active_entity_roots:
        prof_a = profiles.get(erid)
        if not prof_a:
            continue
        for orid in all_rids:
            if orid == erid:
                continue
            shared, _ = _trees_share_repo_or_paths(prof_a, profiles[orid])
            if shared:
                shared_peer_ids.add(orid)
                shared_pairs.append((erid, orid))

    if not shared_pairs:
        return {
            "shared_trees_count": 0,
            "overlapping_dirty_count": 0,
            "has_conflict": False,
            "critical_files": [],
        }

    dirty_cache: dict[str, set[str]] = {}
    involved_ids = {erid for erid, _ in shared_pairs} | {orid for _, orid in shared_pairs}
    for tid in involved_ids:
        dset: set[str] = set()
        for wd in profiles[tid]["working_dirs"]:
            dset.update(_inspect_git_dirty_files(wd))
        dirty_cache[tid] = dset

    overlapping_set: set[str] = set()
    all_shared_dirty: set[str] = set()
    for erid, orid in shared_pairs:
        da = dirty_cache.get(erid, set())
        db = dirty_cache.get(orid, set())
        overlapping_set.update(da & db)
        all_shared_dirty.update(da)
        all_shared_dirty.update(db)

    overlapping_sorted = sorted(overlapping_set)
    other_dirty_sorted = sorted(all_shared_dirty - overlapping_set)
    critical_files = (overlapping_sorted + other_dirty_sorted)[:3]
    return {
        "shared_trees_count": len(shared_peer_ids),
        "overlapping_dirty_count": len(overlapping_sorted),
        "has_conflict": bool(overlapping_sorted),
        "critical_files": critical_files,
    }


def build_single_entity_status(reg: dict, entity_id: str, include_customs: bool = True) -> dict[str, Any]:
    storage.normalize_registry_schema(reg)
    entities = reg.get("entities") or {}
    entity = entities.get(entity_id)
    if not isinstance(entity, dict):
        raise ValueError(f"Entity '{entity_id}' not found in registry.json.")

    trees = reg.get("trees") or {}
    nodes = reg.get("nodes") or {}
    regia_roots = list(entity.get("regia_roots") or [])
    linked_regie: list[dict[str, Any]] = []
    for root_id in regia_roots:
        t_meta = trees.get(root_id)
        if not isinstance(t_meta, dict):
            continue
        active_cid = str(t_meta.get("active_regia_id") or root_id)
        r_node = nodes.get(active_cid) or {}
        r_title = str(r_node.get("title") or t_meta.get("project_title") or root_id[:8]).strip()
        active_kids = tree_registry.count_active_children(reg, root_id)
        rollup = (entity.get("rollups") or {}).get(root_id) or {}
        alerts_by_cid = {
            a["chat_id"]: a
            for a in tree_registry.get_active_alerts(reg, root_chat_id=root_id, include_spool=True)
            if a.get("chat_id")
        }
        r_hold = r_node.get("director_hold") if isinstance(r_node.get("director_hold"), dict) else {}
        r_al = alerts_by_cid.get(active_cid)
        r_alert: bool | str = (
            str(r_al.get("reason") or r_al.get("code") or r_node.get("status") or "WAITING_HUMAN").strip() or True
            if r_al
            else False
        )
        open_children = _collect_open_children_for_regia(reg, root_id, active_cid, alerts_by_cid)
        linked_regie.append({
            "root_chat_id": root_id,
            "active_regia_id": active_cid,
            "title": r_title,
            "project_title": t_meta.get("project_title") or "",
            "project_tag": t_meta.get("project_tag") or "",
            "status": t_meta.get("status") or "ACTIVE",
            "node_status": r_node.get("status") or "ACTIVE",
            "workspace_path": t_meta.get("workspace_path") or "",
            "active_children_count": active_kids,
            "rollup": rollup,
            "markdown_link": f"[{r_title}](conversation://{active_cid})",
            "paused": bool(r_hold.get("paused")),
            "hold_reason": str(r_hold.get("reason") or ""),
            "memory_pct": r_node.get("memory_pct"),
            "compactions": int(r_node.get("compactions") or 0),
            "active_alert": r_alert,
            "open_children": open_children,
        })

    all_convoys = [
        dict(cv) for cv in (reg.get("convoys") or {}).values()
        if isinstance(cv, dict) and cv.get("entity_id") == entity_id
    ]
    all_convoys.sort(key=lambda c: str(c.get("updated_at") or c.get("created_at") or ""), reverse=True)
    open_convoys = [cv for cv in all_convoys if cv.get("status") != "CLOSED"]

    dir_cid = str(entity.get("director_chat_id") or "").strip()
    dir_node = nodes.get(dir_cid) if dir_cid else None
    customs_summary = _build_entity_customs_summary(reg, regia_roots)
    out: dict[str, Any] = {
        "entity_id": entity_id,
        "entity_name": entity.get("entity_name") or entity_id,
        "entity_tag": entity.get("entity_tag") or "",
        "isolation_tier": entity.get("isolation_tier") or "internal_platform",
        "mission_goal": entity.get("mission_goal") or "",
        "director_chat_id": dir_cid,
        "director_title": (dir_node or {}).get("title") or "",
        "gates": entity.get("gates") or {},
        "rollups": entity.get("rollups") or {},
        "regia_roots": regia_roots,
        "linked_regie": linked_regie,
        "active_regie_count": sum(1 for r in linked_regie if r["status"] != "CLOSED"),
        "open_convoys": open_convoys,
        "open_convoys_count": len(open_convoys),
        "all_convoys_count": len(all_convoys),
        "customs_summary": customs_summary,
        "entity": entity,
    }
    if include_customs:
        out["customs"] = check_shared_repo_customs(reg)
    return out


def cmd_director_init(args: argparse.Namespace) -> int:
    entity_name = str(args.entity_name or "").strip()
    if not entity_name:
        raise ValueError("--entity-name must be non-empty.")
    tier = str(args.tier or "internal_platform").strip()
    if tier not in VALID_ISOLATION_TIERS:
        raise ValueError(f"Invalid --tier '{tier}'. Choose from {VALID_ISOLATION_TIERS}.")

    entity_id = normalize_entity_id(getattr(args, "entity_id", None), entity_name)
    raw_entity_tag = str(getattr(args, "entity_tag", None) or "").strip()
    entity_tag = naming.make_project_tag(raw_entity_tag or entity_name, 12)
    goal = str(getattr(args, "goal", "") or "").strip()
    dir_cid = str(getattr(args, "director_chat_id", "") or "").strip()
    raw_roots = [str(r).strip() for r in (getattr(args, "attach_roots", None) or []) if str(r).strip()]
    force_tier = bool(getattr(args, "force_tier", False))

    result_holder: dict[str, Any] = {}
    synced_state_dirs: list[tuple[str, str]] = []

    def _mutate(reg: dict) -> dict:
        ts = storage.now_iso()
        entities = reg.setdefault("entities", {})
        nodes = reg.setdefault("nodes", {})
        existing = entities.get(entity_id) if isinstance(entities.get(entity_id), dict) else {}

        prev_dir_cid = str(existing.get("director_chat_id") or "").strip()
        eff_dir_cid = dir_cid or prev_dir_cid
        prev_dir_ids = list(existing.get("previous_director_ids") or [])
        if prev_dir_cid and eff_dir_cid and prev_dir_cid != eff_dir_cid:
            if prev_dir_cid not in prev_dir_ids:
                prev_dir_ids.append(prev_dir_cid)
            if isinstance(nodes.get(prev_dir_cid), dict):
                nodes[prev_dir_cid].setdefault("original_title", nodes[prev_dir_cid].get("title") or "")
                nodes[prev_dir_cid]["superseded_by"] = eff_dir_cid
                nodes[prev_dir_cid]["status"] = "ARCHIVED"
                nodes[prev_dir_cid]["title"] = naming.format_archived_node_title(nodes[prev_dir_cid])
                nodes[prev_dir_cid]["updated_at"] = ts
                result_holder["superseded_director"] = (prev_dir_cid, nodes[prev_dir_cid]["title"])

        entity = {
            "entity_id": entity_id,
            "entity_name": entity_name,
            "entity_tag": entity_tag,
            "isolation_tier": tier,
            "mission_goal": goal if goal else str(existing.get("mission_goal") or ""),
            "director_chat_id": eff_dir_cid,
            "previous_director_ids": prev_dir_ids,
            "regia_roots": list(existing.get("regia_roots") or []),
            "gates": existing.get("gates") if isinstance(existing.get("gates"), dict) else _default_gates(ts),
            "rollups": existing.get("rollups") if isinstance(existing.get("rollups"), dict) else {},
            "created_at": existing.get("created_at") or ts,
            "updated_at": ts,
        }
        for gk, gdef in _default_gates(ts).items():
            entity["gates"].setdefault(gk, gdef)
        entities[entity_id] = entity

        attached_now: list[str] = []
        for r_id in raw_roots:
            resolved_rid = _attach_root_in_reg(reg, entity, r_id, force_tier=force_tier, ts=ts)
            attached_now.append(resolved_rid)
            t_sdir = (reg["trees"].get(resolved_rid) or {}).get("state_dir")
            if t_sdir:
                synced_state_dirs.append((t_sdir, entity_id))

        director_title = ""
        if eff_dir_cid:
            prev_dnode = nodes.get(eff_dir_cid) or {}
            old_dnode = nodes.get(prev_dir_cid) or {}
            d_prev_list = list(prev_dnode.get("previous_chat_ids") or [])
            if prev_dir_cid and prev_dir_cid != eff_dir_cid and prev_dir_cid not in d_prev_list:
                d_prev_list.append(prev_dir_cid)
            d_gen = int(
                prev_dnode.get("generation")
                or ((int(old_dnode.get("generation") or 1) + 1) if (prev_dir_cid and prev_dir_cid != eff_dir_cid) else 1)
            )
            d_created = prev_dnode.get("created_at") or ts
            d_code = prev_dnode.get("date_code") or naming.compact_date_code(d_created)
            director_title = naming.format_chat_title(
                entity_name,
                "director",
                "operations",
                entity_name,
                generation=d_gen,
                project_tag=raw_entity_tag or entity_tag,
                seq_label="**D",
                date_code=d_code,
            )
            nodes[eff_dir_cid] = {
                **prev_dnode,
                "chat_id": eff_dir_cid,
                "root_chat_id": eff_dir_cid,
                "parent_chat_id": None,
                "children_ids": list(entity["regia_roots"]),
                "depth": 0,
                "role": "director",
                "entity_id": entity_id,
                "slug": "director",
                "domain": "operations",
                "project_tag": entity_tag,
                "seq_num": 0,
                "seq_label": "**D",
                "created_at": d_created,
                "date_code": d_code,
                "title": director_title,
                "model": prev_dnode.get("model") or "pro",
                "project_id": os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip() or prev_dnode.get("project_id") or "",
                "project_name": entity_name,
                "workspace_path": prev_dnode.get("workspace_path") or "",
                "owned_paths": [],
                "generation": d_gen,
                "previous_chat_ids": d_prev_list,
                "status": "ACTIVE",
                "updated_at": ts,
            }

        rebuild_protected_repos(reg)
        result_holder["entity"] = entity
        result_holder["attached_roots"] = attached_now
        result_holder["director_title"] = director_title
        return reg

    updated = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    write_protected_repos_snapshot(updated)
    for sdir, eid in synced_state_dirs:
        _sync_state_file_entity_id(sdir, eid)
    if result_holder.get("superseded_director") and os.environ.get("ANTIGRAVITY_LS_ADDRESS") and os.environ.get("ANTIGRAVITY_CSRF_TOKEN"):
        sup_id, sup_title = result_holder["superseded_director"]
        try:
            adapters._conv_rpc("UpdateConversation", {
                "conversationId": sup_id,
                "annotations": {"title": sup_title, "archived": True, "pinned": False, "conversationGroupId": ""},
            })
        except Exception:
            pass

    out = {
        "status": "DIRECTOR_INITIALIZED",
        "entity_id": entity_id,
        "entity": result_holder["entity"],
        "attached_roots": result_holder["attached_roots"],
    }
    if result_holder.get("director_title"):
        out["director_title"] = result_holder["director_title"]
    print(json.dumps(out, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(out, ensure_ascii=False))
    return 0


def cmd_director_attach(args: argparse.Namespace) -> int:
    entity_id = normalize_entity_id(args.entity_id) if not str(args.entity_id).startswith("ent-") else str(args.entity_id).strip()
    raw_root = str(args.root_id or "").strip()
    summary = str(getattr(args, "summary", "") or "").strip()
    force_tier = bool(getattr(args, "force_tier", False))

    holder: dict[str, Any] = {}

    def _mutate(reg: dict) -> dict:
        entities = reg.get("entities") or {}
        if entity_id not in entities:
            raise ValueError(f"Entity '{entity_id}' not found. Run 'director-init' first.")
        entity = entities[entity_id]
        resolved_rid = _attach_root_in_reg(reg, entity, raw_root, summary=summary, force_tier=force_tier)
        rebuild_protected_repos(reg)
        holder["root_chat_id"] = resolved_rid
        holder["entity"] = entity
        holder["state_dir"] = (reg["trees"].get(resolved_rid) or {}).get("state_dir")
        return reg

    updated = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    write_protected_repos_snapshot(updated)
    _sync_state_file_entity_id(holder.get("state_dir"), entity_id)

    out = {
        "status": "ATTACHED",
        "entity_id": entity_id,
        "root_chat_id": holder["root_chat_id"],
        "isolation_tier": holder["entity"]["isolation_tier"],
        "regia_roots": holder["entity"]["regia_roots"],
        "rollup": holder["entity"]["rollups"].get(holder["root_chat_id"]),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(out, ensure_ascii=False))
    return 0


def cmd_director_detach(args: argparse.Namespace) -> int:
    entity_id = normalize_entity_id(args.entity_id) if not str(args.entity_id).startswith("ent-") else str(args.entity_id).strip()
    raw_root = str(args.root_id or "").strip()
    holder: dict[str, Any] = {}

    def _mutate(reg: dict) -> dict:
        entities = reg.get("entities") or {}
        if entity_id not in entities:
            raise ValueError(f"Entity '{entity_id}' not found.")
        entity = entities[entity_id]
        resolved_rid = resolve_tree_root_id(reg, raw_root) or raw_root
        ts = storage.now_iso()

        roots = entity.setdefault("regia_roots", [])
        was_present = resolved_rid in roots
        while resolved_rid in roots:
            roots.remove(resolved_rid)

        t_meta = (reg.get("trees") or {}).get(resolved_rid)
        if isinstance(t_meta, dict) and t_meta.get("entity_id") == entity_id:
            t_meta["entity_id"] = None
            holder["state_dir"] = t_meta.get("state_dir")

        dir_cid = str(entity.get("director_chat_id") or "").strip()
        if dir_cid and dir_cid in (reg.get("nodes") or {}):
            reg["nodes"][dir_cid]["children_ids"] = list(roots)
            reg["nodes"][dir_cid]["updated_at"] = ts

        entity["updated_at"] = ts
        rebuild_protected_repos(reg)
        holder["root_chat_id"] = resolved_rid
        holder["detached"] = was_present
        holder["regia_roots"] = list(roots)
        return reg

    updated = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    write_protected_repos_snapshot(updated)
    if holder.get("state_dir"):
        _sync_state_file_entity_id(holder["state_dir"], None)

    out = {
        "status": "DETACHED",
        "entity_id": entity_id,
        "root_chat_id": holder["root_chat_id"],
        "detached": holder["detached"],
        "regia_roots": holder["regia_roots"],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(out, ensure_ascii=False))
    return 0


def cmd_director_gate(args: argparse.Namespace) -> int:
    entity_id = normalize_entity_id(args.entity_id) if not str(args.entity_id).startswith("ent-") else str(args.entity_id).strip()
    gate = str(args.gate or "").strip().lower()
    if gate not in VALID_GATES:
        raise ValueError(f"Invalid --gate '{gate}'. Choose from {VALID_GATES}.")
    state_str = str(args.state or "").strip().lower()
    if state_str not in ("locked", "unlocked"):
        raise ValueError("Invalid --state: choose 'locked' or 'unlocked'.")
    locked_val = state_str == "locked"
    note = str(getattr(args, "note", "") or "").strip()

    holder: dict[str, Any] = {}

    def _mutate(reg: dict) -> dict:
        entities = reg.get("entities") or {}
        if entity_id not in entities:
            raise ValueError(f"Entity '{entity_id}' not found.")
        entity = entities[entity_id]
        ts = storage.now_iso()
        gates = entity.setdefault("gates", _default_gates(ts))
        gates[gate] = {
            "locked": locked_val,
            "note": note or ("Gate locked" if locked_val else "Approved by human"),
            "updated_at": ts,
        }
        entity["updated_at"] = ts
        holder["gate_entry"] = gates[gate]
        holder["entity_name"] = entity.get("entity_name") or entity_id
        return reg

    storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    out = {
        "status": "GATE_UPDATED",
        "entity_id": entity_id,
        "entity_name": holder["entity_name"],
        "gate": gate,
        "locked": locked_val,
        "state": state_str,
        "gate_entry": holder["gate_entry"],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(out, ensure_ascii=False))
    return 0


def cmd_director_status(args: argparse.Namespace) -> int:
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    raw_eid = str(getattr(args, "entity_id", "") or "").strip()
    if raw_eid:
        eid = raw_eid if raw_eid in (reg.get("entities") or {}) else normalize_entity_id(raw_eid)
        report = build_single_entity_status(reg, eid, include_customs=True)
        if getattr(args, "json", False):
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(f"Company Director [{report['entity_name']}] ({report['entity_id']} | tier={report['isolation_tier']})")
            gates_txt = ", ".join(
                f"{gk}={'LOCKED' if gv.get('locked') else 'UNLOCKED'}"
                for gk, gv in (report.get("gates") or {}).items()
            )
            print(f"- Gates: {gates_txt}")
            for r in report["linked_regie"]:
                print(f"- Regia {r['markdown_link']} [{r['status']}] (active children={r['active_children_count']})")
            print(f"- Open Convoys: {report['open_convoys_count']} | Customs: {report['customs']['status']}")
        return 0

    entities_map = reg.get("entities") or {}
    summaries = [build_single_entity_status(reg, eid, include_customs=False) for eid in sorted(entities_map.keys())]
    customs = check_shared_repo_customs(reg)
    report_all = {
        "entities_count": len(summaries),
        "open_convoys_count": sum(s["open_convoys_count"] for s in summaries),
        "entities": summaries,
        "customs": customs,
    }
    if getattr(args, "json", False):
        print(json.dumps(report_all, ensure_ascii=False, indent=2))
    else:
        print(f"God Mode Company Directors: {report_all['entities_count']} entity(s), open_convoys={report_all['open_convoys_count']}, customs={customs['status']}")
        for s in summaries:
            print(f"- {s['entity_name']} ({s['entity_id']}, {s['isolation_tier']}): regie={len(s['linked_regie'])}, open_convoys={s['open_convoys_count']}")
    return 0


def cmd_convoy_create(args: argparse.Namespace) -> int:
    raw_eid = str(args.entity_id or "").strip()
    title = str(args.title or "").strip()
    if not title:
        raise ValueError("--title must be non-empty.")
    goal = str(getattr(args, "goal", "") or "").strip()
    step_note = str(getattr(args, "step_note", "") or "").strip()
    artifacts = [str(p).strip() for p in (getattr(args, "artifacts", None) or []) if str(p).strip()]

    holder: dict[str, Any] = {}

    def _mutate(reg: dict) -> dict:
        entities = reg.get("entities") or {}
        eid = raw_eid if raw_eid in entities else normalize_entity_id(raw_eid)
        if eid not in entities:
            raise ValueError(f"Entity '{raw_eid}' not found in registry.json.")
        entity = entities[eid]

        from_root = resolve_tree_root_id(reg, args.from_root)
        to_root = resolve_tree_root_id(reg, args.to_root)
        if not from_root or from_root not in reg["trees"]:
            raise ValueError(f"--from-root '{args.from_root}' not found in registry.json.")
        if not to_root or to_root not in reg["trees"]:
            raise ValueError(f"--to-root '{args.to_root}' not found in registry.json.")
        if from_root == to_root:
            raise ValueError("--from-root and --to-root must reference two distinct Orchestrator trees.")

        from_tree = reg["trees"][from_root]
        to_tree = reg["trees"][to_root]
        regia_roots = set(entity.get("regia_roots") or [])
        if from_tree.get("entity_id") != eid or from_root not in regia_roots:
            raise ValueError(
                f"Zero-Leak command-chain violation: source tree '{from_root}' does not belong to entity '{eid}'."
            )
        if to_tree.get("entity_id") != eid or to_root not in regia_roots:
            raise ValueError(
                f"Zero-Leak command-chain violation: target tree '{to_root}' does not belong to entity '{eid}'."
            )

        ts = storage.now_iso()
        convoy_id = f"cv-{uuid.uuid4().hex[:8]}"
        while convoy_id in (reg.get("convoys") or {}):
            convoy_id = f"cv-{uuid.uuid4().hex[:8]}"

        eff_goal = goal or str(entity.get("mission_goal") or "")
        convoy = {
            "convoy_id": convoy_id,
            "entity_id": eid,
            "title": title,
            "mission_goal": eff_goal,
            "from_root_id": from_root,
            "to_root_id": to_root,
            "status": "OPEN",
            "step_note": step_note,
            "artifact_paths": artifacts,
            "created_at": ts,
            "updated_at": ts,
        }
        reg.setdefault("convoys", {})[convoy_id] = convoy

        from_tag = from_tree.get("project_tag") or from_tree.get("project_title") or from_root[:8]
        to_tag = to_tree.get("project_tag") or to_tree.get("project_title") or to_root[:8]
        note_sfx = f" — {step_note}" if step_note else ""
        rollups = entity.setdefault("rollups", {})
        rollups[from_root] = {
            "summary": f"[Convoy {convoy_id} -> {to_tag}] Dispatched: {title}{note_sfx}",
            "updated_at": ts,
        }
        rollups[to_root] = {
            "summary": f"[Convoy {convoy_id} OPEN from {from_tag}] {title}{note_sfx}",
            "updated_at": ts,
        }
        entity["updated_at"] = ts

        holder["convoy"] = convoy
        holder["from_chat_id"] = str(from_tree.get("active_regia_id") or from_root)
        holder["from_project_id"] = str(from_tree.get("project_id") or "")
        holder["to_chat_id"] = str(to_tree.get("active_regia_id") or to_root)
        holder["to_project_id"] = str(to_tree.get("project_id") or "")
        return reg

    storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    cv = holder["convoy"]
    msg_parts = [f"[Convoy {cv['convoy_id']}] {cv['title']}"]
    if cv["step_note"]:
        msg_parts.append(f"Step: {cv['step_note']}")
    if cv["mission_goal"]:
        msg_parts.append(f"Goal: {cv['mission_goal']}")
    cv_summary = " | ".join(msg_parts)
    bridge_msg = bridge_locks.write_bridge_message(
        from_chat_id=holder["from_chat_id"],
        from_project_id=holder["from_project_id"],
        to_chat_id=holder["to_chat_id"],
        to_project_id=holder["to_project_id"],
        kind="DISPATCH",
        summary=cv_summary,
        artifact_paths=cv["artifact_paths"],
        hop_count=0,
    )
    same_proj = bool(
        holder["from_project_id"]
        and holder["to_project_id"]
        and holder["from_project_id"] == holder["to_project_id"]
    )
    out = {
        "status": "CONVOY_CREATED",
        "convoy_id": cv["convoy_id"],
        "convoy": cv,
        "dispatched_to_chat_id": holder["to_chat_id"],
        "same_project": same_proj,
        "delivery_mode": "bridge_queued_call_send_message_now" if same_proj else "bridge_on_next_turn",
        "bridge_message_id": bridge_msg.get("id"),
        "bridge_message": bridge_msg,
    }
    if same_proj:
        safe_cv_sum = cv_summary.replace("'", "\\'")
        out["immediate_action"] = (
            f"CALL send_message(Recipient='{holder['to_chat_id']}', Message='{safe_cv_sum}') NOW to deliver and wake up the chat live"
        )
    print(json.dumps(out, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(out, ensure_ascii=False))
    return 0


def cmd_convoy_advance(args: argparse.Namespace) -> int:
    convoy_id = str(args.convoy_id or "").strip()
    new_status = str(args.status or "").strip().upper()
    if new_status not in VALID_CONVOY_STATUSES:
        raise ValueError(f"Invalid --status '{new_status}'. Choose from {VALID_CONVOY_STATUSES}.")
    step_note = str(getattr(args, "step_note", "") or "").strip()
    notify_back = bool(getattr(args, "notify_back", False))
    extra_artifacts = [str(p).strip() for p in (getattr(args, "artifacts", None) or []) if str(p).strip()]
    should_report_back = notify_back or new_status in ("READY_FOR_REVIEW", "CLOSED")

    holder: dict[str, Any] = {}

    def _mutate(reg: dict) -> dict:
        convoys = reg.get("convoys") or {}
        if convoy_id not in convoys:
            raise ValueError(f"Convoy '{convoy_id}' not found in registry.json.")
        cv = convoys[convoy_id]
        ts = storage.now_iso()
        cv["status"] = new_status
        if step_note:
            cv["step_note"] = step_note
        existing_arts = list(cv.get("artifact_paths") or [])
        for ap in extra_artifacts:
            if ap not in existing_arts:
                existing_arts.append(ap)
        cv["artifact_paths"] = existing_arts
        cv["updated_at"] = ts

        eid = cv.get("entity_id")
        entity = (reg.get("entities") or {}).get(eid) if eid else None
        from_root = cv.get("from_root_id") or ""
        to_root = cv.get("to_root_id") or ""
        from_tree = (reg.get("trees") or {}).get(from_root) or {}
        to_tree = (reg.get("trees") or {}).get(to_root) or {}

        eff_note = cv.get("step_note") or new_status
        if isinstance(entity, dict):
            rollups = entity.setdefault("rollups", {})
            if to_root:
                rollups[to_root] = {
                    "summary": f"[Convoy {convoy_id} {new_status}] {cv['title']} — {eff_note}",
                    "updated_at": ts,
                }
            if should_report_back and from_root:
                to_tag = to_tree.get("project_tag") or to_tree.get("project_title") or to_root[:8]
                rollups[from_root] = {
                    "summary": f"[Convoy {convoy_id} {new_status} from {to_tag}] {cv['title']} — {eff_note}",
                    "updated_at": ts,
                }
            entity["updated_at"] = ts

        holder["convoy"] = dict(cv)
        holder["from_chat_id"] = str(from_tree.get("active_regia_id") or from_root)
        holder["from_project_id"] = str(from_tree.get("project_id") or "")
        holder["to_chat_id"] = str(to_tree.get("active_regia_id") or to_root)
        holder["to_project_id"] = str(to_tree.get("project_id") or "")
        return reg

    storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    cv = holder["convoy"]
    bridge_msg = None
    if should_report_back and holder.get("from_chat_id"):
        note_txt = f" — {cv['step_note']}" if cv.get("step_note") else ""
        bridge_msg = bridge_locks.write_bridge_message(
            from_chat_id=holder["to_chat_id"] or cv["to_root_id"],
            from_project_id=holder["to_project_id"],
            to_chat_id=holder["from_chat_id"],
            to_project_id=holder["from_project_id"],
            kind="REPORT",
            summary=f"[Convoy {convoy_id} {new_status}] {cv['title']}{note_txt}",
            artifact_paths=cv.get("artifact_paths") or [],
            hop_count=0,
        )

    out: dict[str, Any] = {
        "status": "CONVOY_UPDATED",
        "convoy_id": convoy_id,
        "convoy": cv,
        "reported_back": bool(bridge_msg),
    }
    if bridge_msg:
        same_proj_back = bool(
            holder.get("to_project_id")
            and holder.get("from_project_id")
            and holder["to_project_id"] == holder["from_project_id"]
        )
        out["same_project"] = same_proj_back
        out["delivery_mode"] = "bridge_queued_call_send_message_now" if same_proj_back else "bridge_on_next_turn"
        if same_proj_back:
            safe_rep = str(bridge_msg.get("summary") or "").replace("'", "\\'")
            out["immediate_action"] = (
                f"CALL send_message(Recipient='{holder['from_chat_id']}', Message='{safe_rep}') NOW to deliver and wake up the chat live"
            )
        out["reported_to_chat_id"] = holder["from_chat_id"]
        out["bridge_message_id"] = bridge_msg.get("id")
        out["bridge_message"] = bridge_msg
    print(json.dumps(out, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(out, ensure_ascii=False))
    return 0


def cmd_convoy_list(args: argparse.Namespace) -> int:
    reg = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    raw_eid = str(getattr(args, "entity_id", "") or "").strip()
    eid_filter = ""
    if raw_eid:
        eid_filter = raw_eid if raw_eid in (reg.get("entities") or {}) else normalize_entity_id(raw_eid)
    st_filter = str(getattr(args, "status", "") or "").strip().upper()

    items: list[dict[str, Any]] = []
    for cv in (reg.get("convoys") or {}).values():
        if not isinstance(cv, dict):
            continue
        if eid_filter and cv.get("entity_id") != eid_filter:
            continue
        if st_filter and str(cv.get("status") or "").upper() != st_filter:
            continue
        items.append(dict(cv))
    items.sort(key=lambda c: str(c.get("updated_at") or c.get("created_at") or ""), reverse=True)

    out = {
        "entity_id": eid_filter or None,
        "count": len(items),
        "open_count": sum(1 for c in items if c.get("status") != "CLOSED"),
        "convoys": items,
    }
    if getattr(args, "json", False):
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif not items:
        print("No convoys found.")
    else:
        for c in items:
            print(f"- {c['convoy_id']} [{c['status']}] ({c['entity_id']}) {c['from_root_id']} -> {c['to_root_id']}: {c['title']}")
    return 0


def cmd_refinery_check(args: argparse.Namespace) -> int:
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    refresh_protected_repos_from_disk()
    report = check_shared_repo_customs(
        reg,
        target_workspace_or_file=getattr(args, "workspace", None),
        caller_root_id=getattr(args, "root_id", None),
    )
    if getattr(args, "json", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"God Mode Refinery Customs [{report['status']}]: "
            f"shared_trees={len(report['shared_trees'])}, "
            f"overlapping_dirty={len(report['overlapping_dirty_files'])}"
        )
        for st in report["shared_trees"]:
            print(f"- {st['project_title']} ({st['root_chat_id']}): dirty={len(st['dirty_files'])}, overlap={st['overlapping_dirty_files']}")
    return 0


def _resolve_hold_target(reg: dict, chat_id: str) -> tuple[str, dict]:
    """Resolves a node chat_id or tree root_chat_id (via active_regia_id) into (chat_id, node_dict)."""
    cid = str(chat_id or "").strip()
    if not cid:
        raise ValueError("chat_id must be non-empty.")
    nodes = reg.setdefault("nodes", {})
    trees = reg.get("trees") or {}
    if cid in trees and isinstance(trees[cid], dict):
        active_id = str(trees[cid].get("active_regia_id") or cid).strip()
        node = nodes.get(cid)
        if isinstance(node, dict) and node.get("status") not in ("DONE", "ARCHIVED"):
            return cid, node
        if active_id in nodes and isinstance(nodes[active_id], dict):
            return active_id, nodes[active_id]
        if isinstance(node, dict):
            return cid, node
    if cid in nodes and isinstance(nodes[cid], dict):
        return cid, nodes[cid]
    raise ValueError(f"Chat '{cid}' not found in registry.json.")


def set_chat_hold(reg: dict, chat_id: str, paused: bool, reason: str = "") -> dict[str, Any]:
    """Sets or clears director_hold pause state on a registered chat (or tree active Regia)."""
    storage.normalize_registry_schema(reg)
    resolved_cid, node = _resolve_hold_target(reg, chat_id)
    ts = storage.now_iso()
    clean_reason = str(reason or "").strip()
    node["director_hold"] = {
        "paused": bool(paused),
        "reason": clean_reason if paused else "",
        "updated_at": ts,
    }
    node["updated_at"] = ts
    reg["updated_at"] = ts
    return {
        "ok": True,
        "chat_id": resolved_cid,
        "paused": bool(paused),
        "reason": node["director_hold"]["reason"],
        "updated_at": ts,
    }


def resolve_director_decision(reg: dict, chat_id: str, decision: str, note: str = "") -> dict[str, Any]:
    """Applies a Company Director SÌ ('approve') or NO ('reject') decision to a chat."""
    storage.normalize_registry_schema(reg)
    dec = str(decision or "").strip().lower()
    if dec not in ("approve", "reject"):
        raise ValueError("Invalid decision: choose 'approve' or 'reject'.")
    resolved_cid, node = _resolve_hold_target(reg, chat_id)
    ts = storage.now_iso()
    clean_note = str(note or "").strip()

    if dec == "approve":
        node["director_hold"] = {"paused": False, "reason": "", "updated_at": ts}
        if node.get("status") == "WAITING_HUMAN":
            node["status"] = "ACTIVE"
        if isinstance(node.get("needs_human"), dict):
            node["needs_human"]["ack"] = True
            node["needs_human"]["acked_at"] = ts
            node["needs_human"]["acked_ts"] = time.time()
    else:
        hold_reason = clean_note or "Paused by Director (NO)"
        node["director_hold"] = {"paused": True, "reason": hold_reason, "updated_at": ts}

    node["last_director_decision"] = {
        "decision": dec,
        "note": clean_note,
        "updated_at": ts,
    }
    node["updated_at"] = ts
    reg["updated_at"] = ts
    return {
        "ok": True,
        "chat_id": resolved_cid,
        "decision": dec,
        "paused": bool(node["director_hold"]["paused"]),
        "status": str(node.get("status") or "ACTIVE"),
        "note": clean_note,
        "updated_at": ts,
    }


def cmd_director_hold(args: argparse.Namespace) -> int:
    chat_id = str(args.chat_id or "").strip()
    paused = bool(getattr(args, "pause", False)) and not bool(getattr(args, "resume", False))
    reason = str(getattr(args, "reason", "") or "").strip()
    holder: dict[str, Any] = {}

    def _mutate(reg: dict) -> dict:
        holder["res"] = set_chat_hold(reg, chat_id, paused=paused, reason=reason)
        return reg

    storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    res = holder["res"]
    if getattr(args, "json", False):
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        state_lbl = "PAUSED" if res["paused"] else "RESUMED"
        sfx = f" ({res['reason']})" if res["reason"] else ""
        print(f"Director Hold [{state_lbl}]: {res['chat_id']}{sfx}")
    return 0


def cmd_director_decide(args: argparse.Namespace) -> int:
    chat_id = str(args.chat_id or "").strip()
    decision = str(args.decision or "").strip().lower()
    note = str(getattr(args, "note", "") or "").strip()
    holder: dict[str, Any] = {}

    def _mutate(reg: dict) -> dict:
        holder["res"] = resolve_director_decision(reg, chat_id, decision, note=note)
        return reg

    storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    res = holder["res"]
    if getattr(args, "json", False):
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"Director Decision [{res['decision']}]: {res['chat_id']} (paused={res['paused']}, status={res['status']})")
    return 0


def _resolve_standalone_server_path() -> Path:
    repo_candidate = (
        Path(__file__).resolve().parent.parent.parent
        / "ui_plugin"
        / "god-mode-panel"
        / "sidecars"
        / "director"
        / "standalone_server.mjs"
    )
    plugin_candidates = [
        repo_candidate,
        Path(os.path.expanduser("~/.gemini/antigravity/plugins/god-mode-panel/sidecars/director/standalone_server.mjs")),
        Path(os.path.expanduser("~/.gemini/config/plugins/god-mode-panel/sidecars/director/standalone_server.mjs")),
    ]
    for cand in plugin_candidates:
        if cand.is_file():
            return cand
    raise FileNotFoundError("standalone_server.mjs not found in repo or installed god-mode-panel plugin.")


def cmd_tablet_serve(args: argparse.Namespace) -> int:
    server_path = _resolve_standalone_server_path()
    host = str(getattr(args, "host", "127.0.0.1") or "127.0.0.1").strip()
    port = int(getattr(args, "port", 4517) or 4517)
    pin = str(getattr(args, "pin", "") or "").strip()
    cmd = ["node", str(server_path), "--host", host, "--port", str(port)]
    if pin:
        cmd.extend(["--pin", pin])
    proc = _subproc_run(cmd)
    return int(proc.returncode)


def cmd_release_regia_set(args: argparse.Namespace) -> int:
    chat_id = str(getattr(args, "chat_id", None) or "").strip()
    if not chat_id:
        raise ValueError("--chat-id is required.")
    raw_ws = str(getattr(args, "workspace", None) or "").strip()
    explicit_targets = _normalize_cloud_targets(getattr(args, "cloud_targets", None) or [])
    force = bool(getattr(args, "force", False))

    holder: dict[str, Any] = {}

    def _mutate(reg: dict) -> dict:
        storage.normalize_registry_schema(reg)
        nodes = reg.get("nodes") or {}
        trees = reg.get("trees") or {}

        node = nodes.get(chat_id)
        if isinstance(node, dict):
            role = str(node.get("role") or "").strip().lower()
            if role not in naming.ORCHESTRATOR_ROLES:
                raise ValueError(
                    f"Chat '{chat_id}' has role '{role or 'unknown'}': only a *0 Orchestrator (regia) "
                    "can be designated as Release Regia, never a child or **D Director."
                )
            root_id = str(node.get("root_chat_id") or chat_id).strip()
        elif chat_id in trees and isinstance(trees.get(chat_id), dict):
            root_id = chat_id
            active_cand = str(trees[root_id].get("active_regia_id") or root_id).strip()
            node = nodes.get(active_cand) or nodes.get(root_id) or {}
            n_role = str(node.get("role") or "").strip().lower() if isinstance(node, dict) else ""
            if isinstance(node, dict) and n_role not in (*naming.ORCHESTRATOR_ROLES, ""):
                raise ValueError(
                    f"Chat '{chat_id}' has role '{node.get('role')}': only a *0 Orchestrator can be Release Regia."
                )
        else:
            raise ValueError(f"Orchestrator chat '{chat_id}' not found in registry.json. Run 'god_mode.py init' first.")

        tree = trees.get(root_id)
        if not isinstance(tree, dict):
            raise ValueError(f"Matrioska tree '{root_id}' not found in registry.json.")
        if tree.get("status") == "CLOSED":
            raise ValueError(f"Cannot designate Release Regia on CLOSED tree '{root_id}'.")

        active_id = str(tree.get("active_regia_id") or root_id).strip()
        active_node = nodes.get(active_id) or node or {}
        if active_node.get("status") in ("DONE", "ARCHIVED"):
            raise ValueError(f"Active Orchestrator '{active_id}' is already {active_node.get('status')}.")

        regia_title = str(
            active_node.get("title")
            or tree.get("project_title")
            or active_id[:8]
        ).strip()

        ws_cand = raw_ws or str(active_node.get("workspace_path") or tree.get("workspace_path") or "").strip()
        ws_norm = storage.normalize_path(ws_cand) if ws_cand else ""
        repo_key = resolve_canonical_repo_key(ws_norm) if ws_norm else ""
        detected_targets = detect_cloud_targets(ws_norm) if ws_norm else []
        cloud_targets = _normalize_cloud_targets(explicit_targets, detected_targets)
        platform_key = _build_platform_key(repo_key, cloud_targets)
        if not platform_key:
            raise ValueError("Cannot determine platform_key: pass --workspace or --cloud-target.")

        sync_release_regias(reg)
        release_regias = reg.setdefault("release_regias", {})
        conflicts: list[tuple[str, dict[str, Any], list[str]]] = []
        same_root_keys: list[str] = []
        prev_created = ""

        for ex_key, ex_rec in list(release_regias.items()):
            if not isinstance(ex_rec, dict):
                continue
            ex_root = str(ex_rec.get("root_chat_id") or "").strip()
            if ex_root == root_id:
                same_root_keys.append(ex_key)
                if not prev_created and ex_rec.get("created_at"):
                    prev_created = str(ex_rec["created_at"])
                continue
            if not _is_release_regia_active(reg, ex_rec):
                continue
            ex_repo = str(ex_rec.get("repo_key") or "").strip()
            ex_targets = {str(t).strip().lower() for t in (ex_rec.get("cloud_targets") or []) if str(t).strip()}
            overlap_targets = sorted(set(cloud_targets) & ex_targets)
            if ex_key == platform_key or (repo_key and ex_repo and ex_repo == repo_key) or overlap_targets:
                conflicts.append((ex_key, ex_rec, overlap_targets))

        if conflicts and not force:
            ex_key, ex_rec, overlap_targets = conflicts[0]
            ex_active = str(ex_rec.get("active_regia_id") or ex_rec.get("root_chat_id") or "").strip()
            ex_title = str(ex_rec.get("regia_title") or ex_active[:8]).strip()
            ex_link = _safe_markdown_link(ex_title, ex_active)
            ov_sfx = f", shared_targets={overlap_targets}" if overlap_targets else ""
            raise ValueError(
                f"Release Regia already active for this platform: {ex_link} "
                f"(root={ex_rec.get('root_chat_id')}, platform_key={ex_key}{ov_sfx}). "
                f"Do NOT create a duplicate deploy Orchestrator; wake up the active Release Regia live on the same project via "
                f"\"send_message(Recipient='{ex_active}', Message='<delta>')\" (pairing 'god_mode.py bridge-send --to {ex_active} --kind HANDOFF --summary ...' "
                f"for --ports-manifest/--deploy-order metadata or cross-project queues) or pass --force to reassign."
            )

        for k in same_root_keys:
            release_regias.pop(k, None)
        reverted_state_titles: list[tuple[str, str]] = []
        if force:
            for ex_key, ex_rec, _ in conflicts:
                release_regias.pop(ex_key, None)
                ex_root = str(ex_rec.get("root_chat_id") or "").strip()
                ex_tree = trees.get(ex_root) if isinstance(trees.get(ex_root), dict) else {}
                ex_aid = str(ex_tree.get("active_regia_id") or ex_rec.get("active_regia_id") or "").strip()
                if ex_aid and ex_aid != active_id and isinstance(nodes.get(ex_aid), dict):
                    ex_node = nodes[ex_aid]
                    if ex_node.get("title_source") != "antigravity_live":
                        ex_proj = ex_tree.get("project_title") or ex_node.get("project_name") or "Project"
                        ex_raw_t = ex_node.get("title") or ex_proj
                        if naming.parse_chat_title(ex_raw_t).get("topic", "").lower() == "deploy":
                            ex_raw_t = ex_proj
                        rev_t = naming.format_chat_title(
                            ex_proj,
                            "regia",
                            "custom",
                            ex_raw_t,
                            generation=int(ex_node.get("generation") or 1),
                            project_tag=ex_tree.get("project_tag"),
                            seq_label="*0",
                        )
                        ex_node["title"] = rev_t
                        if ex_tree.get("state_dir"):
                            reverted_state_titles.append((str(ex_tree["state_dir"]), rev_t))

        ts = storage.now_iso()
        if active_id in nodes and isinstance(nodes[active_id], dict) and nodes[active_id].get("title_source") != "antigravity_live":
            proj_label = tree.get("project_title") or nodes[active_id].get("project_name") or "Project"
            regia_title = naming.format_chat_title(
                proj_label,
                "release_regia",
                "devops_infra",
                nodes[active_id].get("title") or proj_label,
                generation=int(nodes[active_id].get("generation") or 1),
                project_tag=tree.get("project_tag"),
                seq_label="*0",
            )
            nodes[active_id]["title"] = regia_title
            nodes[active_id]["updated_at"] = ts
            if tree.get("state_dir"):
                reverted_state_titles.append((str(tree["state_dir"]), regia_title))
        holder["state_title_syncs"] = reverted_state_titles
        comp_keys = (
            [[repo_key, ct] for ct in cloud_targets]
            if (repo_key and cloud_targets)
            else ([[repo_key, ""]] if repo_key else [["", ct] for ct in cloud_targets])
        )
        prev_rec_active = str((release_regias.get(platform_key) or {}).get("active_regia_id") or "").strip()
        if not prev_rec_active and conflicts:
            prev_rec_active = str(conflicts[0][1].get("active_regia_id") or "").strip()
        record = {
            "platform_key": platform_key,
            "repo_key": repo_key,
            "composite_keys": comp_keys,
            "workspace_path": ws_norm,
            "root_chat_id": root_id,
            "active_regia_id": active_id,
            "regia_title": regia_title,
            "cloud_targets": cloud_targets,
            "entity_id": tree.get("entity_id") or None,
            "status": "ACTIVE",
            "created_at": prev_created or ts,
            "updated_at": ts,
        }
        release_regias[platform_key] = record
        rebuild_protected_repos(reg)
        holder["record"] = dict(record)
        holder["markdown_link"] = _safe_markdown_link(regia_title, active_id)
        holder["overridden"] = [k for k, _, _ in conflicts]
        holder["regia_change_notice"] = (root_id, prev_rec_active, active_id) if (prev_rec_active and prev_rec_active != active_id) else None
        return reg

    updated = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _mutate)
    write_protected_repos_snapshot(updated)
    if holder.get("regia_change_notice"):
        n_root, n_old, n_new = holder["regia_change_notice"]
        notify_sister_regie_of_regia_change(
            updated,
            root_id=n_root,
            old_regia_id=n_old,
            new_regia_id=n_new,
            reason="RELEASE_REGIA_SET",
        )
    for sdir, new_rtitle in holder.get("state_title_syncs") or []:
        st_file = os.path.join(sdir, "GOD_MODE_STATE.json")
        if os.path.isfile(st_file):
            try:
                _, st_cur = storage.load_state(sdir)
                if st_cur.get("regia_formatted_title") != new_rtitle:
                    st_cur["regia_formatted_title"] = new_rtitle
                    st_cur["updated_at"] = storage.now_iso()
                    storage.save_json_atomic(st_file, st_cur)
            except Exception:
                pass
    out = {
        "status": "RELEASE_REGIA_SET",
        "platform_key": holder["record"]["platform_key"],
        "markdown_link": holder["markdown_link"],
        "record": holder["record"],
        "overridden_keys": holder["overridden"],
    }
    if getattr(args, "json", False):
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"Release Regia SET: {holder['markdown_link']} | platform={holder['record']['platform_key']}")
    return 0


def cmd_release_regia_status(args: argparse.Namespace) -> int:
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    active_map = sync_release_regias(reg)

    ws_filter = str(getattr(args, "workspace", None) or "").strip()
    ws_norm = storage.normalize_path(ws_filter) if ws_filter else ""
    ws_rk = resolve_canonical_repo_key(ws_norm) if ws_norm else ""
    ct_filter = str(getattr(args, "cloud_target", None) or "").strip().lower()

    items: list[dict[str, Any]] = []
    for pkey in sorted(active_map.keys()):
        entry = dict(active_map[pkey])
        if ws_norm:
            rk_match = bool(ws_rk and entry.get("repo_key") == ws_rk)
            ws_match = any(
                storage._paths_overlap(ws_norm, wp)
                for wp in (entry.get("workspace_paths") or [])
                if wp
            )
            if not (rk_match or ws_match):
                continue
        if ct_filter and ct_filter not in (entry.get("cloud_targets") or []):
            continue

        active_id = entry["active_regia_id"]
        root_id = entry["root_chat_id"]
        unread_raw = list(bridge_locks.peek_unread_bridge_messages(active_id))
        if root_id and root_id != active_id:
            seen_ids = {m.get("id") for m in unread_raw if m.get("id")}
            for rm in bridge_locks.peek_unread_bridge_messages(root_id):
                if rm.get("id") not in seen_ids:
                    unread_raw.append(rm)
        unread_list = [
            {
                "id": m.get("id"),
                "kind": m.get("kind"),
                "from_chat_id": m.get("from_chat_id"),
                "summary": m.get("summary"),
                "deploy_env": m.get("deploy_env"),
                "deploy_order": m.get("deploy_order"),
                "ports_manifest": m.get("ports_manifest"),
                "release_gatekeeper": m.get("release_gatekeeper"),
                "created_at": m.get("created_at"),
            }
            for m in unread_raw
        ]
        entry["unread_count"] = len(unread_list)
        entry["unread_inbox"] = unread_list
        items.append(entry)

    out = {"count": len(items), "release_regias": items}
    if getattr(args, "json", False):
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif not items:
        print("No active Release Regias found.")
    else:
        for item in items:
            cts = ", ".join(item.get("cloud_targets") or []) or "none"
            print(
                f"- {item['markdown_link']} | repo={item['repo_key'] or '-'} | "
                f"targets={cts} | unread_inbox={item['unread_count']}"
            )
    return 0


def cmd_director_rollover(args: argparse.Namespace) -> int:
    raw_eid = str(getattr(args, "entity_id", None) or "").strip()
    entity_id = raw_eid if raw_eid.startswith("ent-") else normalize_entity_id(raw_eid)
    handover_path = os.path.abspath(os.path.expanduser(str(getattr(args, "handover", None) or "").strip()))
    hdoc.verify_handover_non_empty(handover_path)
    reason = str(getattr(args, "reason", "") or "Director context rollover").strip()
    archive_old = bool(getattr(args, "archive_old", True))
    explicit_model = str(getattr(args, "model", None) or "").strip()

    reg_before = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    storage.normalize_registry_schema(reg_before)
    entities_before = reg_before.get("entities") or {}
    nodes_before = reg_before.get("nodes") or {}
    entity_before = entities_before.get(entity_id)
    if not isinstance(entity_before, dict):
        raise ValueError(f"Entity '{entity_id}' not found in registry.json.")

    old_id = str(entity_before.get("director_chat_id") or "").strip()
    caller_cid = str(os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if caller_cid and caller_cid != old_id:
        caller_node = nodes_before.get(caller_cid) or {}
        if caller_cid in (entity_before.get("previous_director_ids") or []) or caller_node.get("superseded_by"):
            out_dup = {
                "status": "DIRECTOR_ROLLED_OVER",
                "entity_id": entity_id,
                "new_director_id": old_id,
                "old_director_id": caller_cid,
                "migrated_bridge_messages": 0,
                "notified_regie": 0,
                "archived_old": False,
                "idempotent_reuse": True,
            }
            print(json.dumps(out_dup, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(out_dup, ensure_ascii=False))
            return 0

    old_node = nodes_before.get(old_id) or {}
    next_gen = int(old_node.get("generation") or 1) + 1 if old_id else 1
    inherited_model = explicit_model or naming.resolve_rollover_model(old_id, old_node.get("model") or "pro")
    entity_name = str(entity_before.get("entity_name") or entity_id).strip()
    entity_tag = str(entity_before.get("entity_tag") or naming.make_project_tag(entity_name, 12)).strip()
    d_code = naming.compact_date_code()
    new_title = naming.format_chat_title(
        entity_name,
        "director",
        "operations",
        entity_name,
        generation=next_gen,
        project_tag=entity_tag,
        seq_label="**D",
        date_code=d_code,
    )
    tags = naming.format_chat_tags(
        entity_id,
        entity_name,
        "director",
        "operations",
        "director",
        generation=next_gen,
        project_tag=entity_tag,
        seq_label="**D",
        date_code=d_code,
    )

    pending = entity_before.get("pending_director_rollover") if isinstance(entity_before.get("pending_director_rollover"), dict) else {}
    pending_to = str(pending.get("to_id") or "").strip()
    pending_recent = (time.time() - float(pending.get("ts") or 0.0)) < 300.0
    if pending_to and pending.get("from_id") == old_id and pending_recent:
        new_id = pending_to
    else:
        payload: dict[str, Any] = {
            "title": new_title,
            "model": inherited_model,
            "tags": tags,
            "prompt": [{"text": (
                f"[GOD MODE ROLLOVER DIRECTOR R{next_gen}] Entity: {entity_name} ({entity_id}) | Reason: {reason}\n"
                f"Read ONLY: {handover_path}\n"
                f"Run `god_mode.py director-status --entity-id {entity_id} --json` and update the status bar on every reply."
            )}],
        }
        pid_hint = str(old_node.get("project_id") or os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip()
        if pid_hint:
            payload["projectId"] = pid_hint
        created = adapters._conv_rpc("CreateConversation", payload)
        conv = created.get("conversation") or created
        new_id = str(conv.get("id") or "").strip()
        if not new_id:
            raise RuntimeError(f"Director rollover failed: {created}")

        def _save_pending(reg: dict) -> dict:
            ent = (reg.get("entities") or {}).get(entity_id)
            if isinstance(ent, dict):
                ent["pending_director_rollover"] = {
                    "from_id": old_id,
                    "to_id": new_id,
                    "generation": next_gen,
                    "ts": time.time(),
                }
            return reg

        storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _save_pending)

    try:
        adapters._conv_rpc("UpdateConversation", {
            "conversationId": new_id,
            "annotations": {"title": new_title, "tags": tags, "pinned": True},
        })
    except Exception:
        pass

    holder: dict[str, Any] = {}

    def _commit_director_switch(reg: dict) -> dict:
        storage.normalize_registry_schema(reg)
        ts = storage.now_iso()
        entities = reg.setdefault("entities", {})
        nodes = reg.setdefault("nodes", {})
        trees = reg.get("trees") or {}
        ent = entities.get(entity_id)
        if not isinstance(ent, dict):
            raise ValueError(f"Entity '{entity_id}' disappeared from registry.")

        prev_ids = list(ent.get("previous_director_ids") or [])
        if old_id and old_id not in prev_ids:
            prev_ids.append(old_id)
        ent["previous_director_ids"] = prev_ids
        ent["director_chat_id"] = new_id
        ent["updated_at"] = ts
        ent.pop("pending_director_rollover", None)

        old_n = nodes.get(old_id) if old_id else None
        if isinstance(old_n, dict):
            old_n.setdefault("original_title", old_n.get("title") or "")
            old_n["superseded_by"] = new_id
            old_n["status"] = "ARCHIVED"
            old_n["title"] = naming.format_archived_node_title(old_n)
            old_n["updated_at"] = ts
            holder["old_archived_title"] = old_n["title"]

        prev_chat_list = list((old_n or {}).get("previous_chat_ids") or [])
        if old_id and old_id not in prev_chat_list:
            prev_chat_list.append(old_id)

        existing_new = nodes.get(new_id) or {}
        nodes[new_id] = {
            **existing_new,
            "chat_id": new_id,
            "root_chat_id": new_id,
            "parent_chat_id": None,
            "children_ids": list(ent.get("regia_roots") or []),
            "depth": 0,
            "role": "director",
            "entity_id": entity_id,
            "slug": "director",
            "domain": "operations",
            "project_tag": entity_tag,
            "seq_num": 0,
            "seq_label": "**D",
            "created_at": existing_new.get("created_at") or ts,
            "date_code": d_code,
            "title": new_title,
            "model": inherited_model,
            "project_id": str((old_n or {}).get("project_id") or os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip(),
            "project_name": entity_name,
            "workspace_path": str((old_n or {}).get("workspace_path") or "").strip(),
            "owned_paths": [],
            "generation": next_gen,
            "previous_chat_ids": prev_chat_list,
            "status": "ACTIVE",
            "updated_at": ts,
        }
        rebuild_protected_repos(reg)
        holder["entity"] = dict(ent)
        holder["regia_targets"] = []
        for rr in ent.get("regia_roots") or []:
            t = trees.get(rr) or {}
            if not isinstance(t, dict) or t.get("status") == "CLOSED":
                continue
            aid = str(t.get("active_regia_id") or rr).strip()
            anode = nodes.get(aid) or {}
            if aid and not anode.get("superseded_by") and anode.get("status") not in ("DONE", "ARCHIVED"):
                holder["regia_targets"].append((aid, str(anode.get("project_id") or t.get("project_id") or "").strip(), str(t.get("group_id") or "").strip()))
        return reg

    updated = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _commit_director_switch)
    write_protected_repos_snapshot(updated)

    migrated_info = bridge_locks.migrate_unread_bridge_messages(old_id, new_id) if old_id else {"migrated_count": 0}
    new_pid = str((updated.get("nodes") or {}).get(new_id, {}).get("project_id") or "").strip()
    notified_regie = 0
    for target_cid, target_pid, target_gid in holder.get("regia_targets") or []:
        bridge_locks.write_bridge_message(
            from_chat_id=new_id,
            from_project_id=new_pid,
            to_chat_id=target_cid,
            to_project_id=target_pid,
            kind="STATUS_UPDATE",
            summary=(
                f"Company Director rollover complete for {entity_name} ({entity_id}): "
                f"new active Director is [{new_title}](conversation://{new_id}) (previous {old_id[:8] if old_id else 'none'})."
            ),
            group_id=target_gid,
            hop_count=0,
        )
        notified_regie += 1

    try:
        adapters.send_notification(
            cfg.BRAND_TITLE,
            f"Director Rollover R{next_gen}",
            f"Opened replacement Company Director for {entity_name}.",
            priority="normal",
        )
    except Exception:
        pass

    archived_old = False
    archive_warning = None
    if archive_old and old_id:
        old_arch_title = holder.get("old_archived_title") or naming.format_archived_chat_title(
            old_node.get("title") or entity_name,
            project_title=entity_name,
            project_tag=entity_tag,
            role="director",
            generation=int(old_node.get("generation") or 1),
        )
        try:
            adapters._conv_rpc("UpdateConversation", {
                "conversationId": old_id,
                "annotations": {"title": old_arch_title, "archived": True, "pinned": False, "conversationGroupId": ""},
            })
            archived_old = True
        except Exception as exc:
            archive_warning = str(exc)

    out = {
        "status": "DIRECTOR_ROLLED_OVER",
        "entity_id": entity_id,
        "new_director_id": new_id,
        "old_director_id": old_id,
        "generation": next_gen,
        "model": inherited_model,
        "title": new_title,
        "regia_roots": list(holder["entity"].get("regia_roots") or []),
        "gates": dict(holder["entity"].get("gates") or {}),
        "rollups": dict(holder["entity"].get("rollups") or {}),
        "migrated_bridge_messages": migrated_info["migrated_count"],
        "notified_regie": notified_regie,
        "archived_old": archived_old,
    }
    if archive_warning:
        out["archive_warning"] = archive_warning
    print(json.dumps(out, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(out, ensure_ascii=False))
    return 0


def _discover_state_files(reg: dict, extra_state_dirs: list[str] | None = None) -> list[str]:
    """Discovers GOD_MODE_STATE.json paths referenced in registry, runtime/projects, brain gm_* dirs, or explicit extras."""
    seen: set[str] = set()
    found: list[str] = []

    def _add(p: str) -> None:
        if not p:
            return
        ap = os.path.abspath(p)
        if ap not in seen and os.path.isfile(ap):
            seen.add(ap)
            found.append(ap)

    for sdir in extra_state_dirs or []:
        _add(os.path.join(os.path.expanduser(sdir), "GOD_MODE_STATE.json"))
    for t in (reg.get("trees") or {}).values():
        if isinstance(t, dict) and t.get("state_dir"):
            _add(os.path.join(str(t["state_dir"]), "GOD_MODE_STATE.json"))
    proj_rt = os.path.join(cfg.RUNTIME_DIR, "projects")
    if os.path.isdir(proj_rt):
        for entry in os.listdir(proj_rt):
            _add(os.path.join(proj_rt, entry, "GOD_MODE_STATE.json"))
    if cfg.BRAIN_DIR and os.path.isdir(cfg.BRAIN_DIR):
        rt_norm = os.path.abspath(cfg.RUNTIME_DIR)
        br_norm = os.path.abspath(cfg.BRAIN_DIR)
        home_gemini = os.path.abspath(os.path.expanduser("~/.gemini"))
        # In isolated unit tests (RUNTIME_DIR under /tmp), avoid scanning real ~/.gemini/antigravity/brain
        same_scope = rt_norm.startswith(home_gemini) == br_norm.startswith(home_gemini)
        if same_scope:
            try:
                for chat_dir in os.listdir(cfg.BRAIN_DIR):
                    cpath = os.path.join(cfg.BRAIN_DIR, chat_dir)
                    if not os.path.isdir(cpath):
                        continue
                    for sub in os.listdir(cpath):
                        if sub.startswith("gm_"):
                            _add(os.path.join(cpath, sub, "GOD_MODE_STATE.json"))
            except OSError:
                pass
    return sorted(found)


def _resolve_live_successor(nodes: dict, start_id: str, root_id: str) -> str | None:
    """Follows superseded_by chain or finds the highest-generation active regia node in the same tree."""
    cur = start_id
    visited: set[str] = set()
    while cur and cur not in visited:
        visited.add(cur)
        n = nodes.get(cur)
        if not isinstance(n, dict):
            break
        if not n.get("superseded_by") and n.get("status") not in ("ARCHIVED", "DONE"):
            return cur
        cur = str(n.get("superseded_by") or "").strip()

    candidates = [
        n for n in nodes.values()
        if isinstance(n, dict)
        and n.get("root_chat_id") == root_id
        and str(n.get("role") or "").strip().lower() in naming.ORCHESTRATOR_ROLES
        and not n.get("superseded_by")
        and n.get("status") not in ("ARCHIVED", "DONE")
    ]
    if candidates:
        candidates.sort(key=lambda x: (int(x.get("generation") or 1), str(x.get("updated_at") or "")), reverse=True)
        return str(candidates[0].get("chat_id") or "").strip() or None
    return None


def _match_entity_for_tree(reg: dict, root_id: str, tree: dict) -> str | None:
    """Finds an entity matching root_id ONLY by regia_roots or canonical repo_key (Zero-Leak: never project_id)."""
    entities = reg.get("entities") or {}
    trees = reg.get("trees") or {}
    for eid, ent in entities.items():
        if isinstance(ent, dict) and root_id in (ent.get("regia_roots") or []):
            return eid
    t_ws = storage.normalize_path(str(tree.get("workspace_path") or ""))
    t_rk = resolve_canonical_repo_key(t_ws) if t_ws else ""
    if not t_rk:
        return None
    for eid, ent in entities.items():
        if not isinstance(ent, dict):
            continue
        for rr in ent.get("regia_roots") or []:
            rt = trees.get(rr) or {}
            r_ws = storage.normalize_path(str(rt.get("workspace_path") or ""))
            r_rk = resolve_canonical_repo_key(r_ws) if r_ws else ""
            if r_rk and t_rk == r_rk:
                return eid
    return None


_MANUAL_ROLLOVER_PROMPT_RX = re.compile(
    r"\[GOD\s+MODE\s+ROLLOVER(?:\s+(?P<role_kw>ORCHESTRATOR|DIRECTOR))?(?:\s+R(?P<gen>\d+))?\]",
    re.IGNORECASE,
)
_HANDOVER_FILE_RX = re.compile(r"HANDOVER_(?P<idx>\d+)_(?P<slug>[A-Za-z0-9_-]+)\.md")


def _scan_manual_rollover_transcripts(reg: dict, seen_orch_states: list[tuple[str, dict]]) -> list[dict[str, Any]]:
    """Read-only scan of initial transcript records in BRAIN_DIR (when same_scope) for unregistered [GOD MODE ROLLOVER ...] chats."""
    if not (cfg.BRAIN_DIR and os.path.isdir(cfg.BRAIN_DIR)):
        return []
    rt_norm = os.path.abspath(cfg.RUNTIME_DIR)
    br_norm = os.path.abspath(cfg.BRAIN_DIR)
    home_gemini = os.path.abspath(os.path.expanduser("~/.gemini"))
    same_scope = rt_norm.startswith(home_gemini) == br_norm.startswith(home_gemini)
    if not same_scope:
        return []

    nodes = reg.get("nodes") or {}
    trees = reg.get("trees") or {}
    active_state_map: dict[str, str] = {}
    for rid, t in trees.items():
        if isinstance(t, dict) and t.get("status") != "CLOSED" and t.get("state_dir"):
            s_abs = os.path.normpath(os.path.abspath(os.path.expanduser(str(t["state_dir"]))))
            active_state_map[s_abs] = rid
            try:
                active_state_map[os.path.normpath(os.path.realpath(s_abs))] = rid
            except OSError:
                pass
    for sf, st in seen_orch_states:
        if isinstance(st, dict) and st.get("status") != "CLOSED":
            rid = str(st.get("root_orchestrator_id") or st.get("orchestrator_id") or "").strip()
            if rid:
                s_abs = os.path.normpath(os.path.dirname(os.path.abspath(sf)))
                active_state_map.setdefault(s_abs, rid)
                try:
                    active_state_map.setdefault(os.path.normpath(os.path.realpath(s_abs)), rid)
                except OSError:
                    pass
    if not active_state_map:
        return []

    state_keys_sorted = sorted(active_state_map.keys(), key=len, reverse=True)
    detected: list[dict[str, Any]] = []
    try:
        chat_dirs = sorted(os.listdir(cfg.BRAIN_DIR))
    except OSError:
        return []

    for chat_dir in chat_dirs:
        if not chat_dir or chat_dir.startswith(".") or chat_dir in nodes:
            continue
        tpath = os.path.join(cfg.BRAIN_DIR, chat_dir, ".system_generated", "logs", "transcript.jsonl")
        if not os.path.isfile(tpath):
            continue
        head_lines: list[str] = []
        try:
            with open(tpath, "r", encoding="utf-8", errors="ignore") as fp:
                for _ in range(5):
                    ln = fp.readline(16384)
                    if not ln:
                        break
                    head_lines.append(ln)
        except OSError:
            continue
        if not head_lines:
            continue
        joined = "\n".join(head_lines)
        if "GOD MODE ROLLOVER" not in joined.upper():
            continue

        first_user_txt = ""
        for raw_ln in head_lines:
            try:
                rec = json.loads(raw_ln)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("type") == "USER_INPUT":
                first_user_txt = str(rec.get("content") or "")
                break
        probe_txt = first_user_txt or joined
        m_ro = _MANUAL_ROLLOVER_PROMPT_RX.search(probe_txt)
        if not m_ro:
            continue

        matched_sdir = ""
        matched_root = ""
        for s_cand in state_keys_sorted:
            if s_cand and s_cand in probe_txt:
                matched_sdir = s_cand
                matched_root = active_state_map[s_cand]
                break
        if not matched_root:
            continue

        role_kw = (m_ro.group("role_kw") or "").strip().upper()
        gen_num = int(m_ro.group("gen") or 2)
        m_hf = _HANDOVER_FILE_RX.search(probe_txt)
        h_idx = int(m_hf.group("idx")) if m_hf else 0
        h_slug = str(m_hf.group("slug") or "") if m_hf else ""
        is_orch = role_kw == "ORCHESTRATOR" or (m_hf is not None and h_idx == 0 and h_slug.lower() == "orchestrator")
        detected.append({
            "kind": "orphan_rollover_twin",
            "reason": "manual_transcript_rollover_not_in_registry",
            "chat_id": chat_dir,
            "root_chat_id": matched_root,
            "state_dir": matched_sdir,
            "rollover_role": "orchestrator" if is_orch else "child",
            "generation": gen_num,
            "slug": "regia" if is_orch else h_slug,
        })
    return detected


def run_hierarchy_audit(
    *,
    apply: bool = False,
    include_live_api: bool = False,
    extra_state_dirs: list[str] | None = None,
) -> dict[str, Any]:
    """Audits and optionally repairs broken regia, child, release_regia, orphan twin, and ghost-director links."""
    reg = storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    storage.normalize_registry_schema(reg)
    nodes = reg.get("nodes") or {}
    trees = reg.get("trees") or {}
    entities = reg.get("entities") or {}
    release_regias = reg.get("release_regias") or {}

    issues: list[dict[str, Any]] = []
    repairs: list[dict[str, Any]] = []

    # 1. Active trees whose active_regia_id points to ARCHIVED / DONE / superseded / missing node
    for root_id, tree in trees.items():
        if not isinstance(tree, dict) or tree.get("status") == "CLOSED":
            continue
        aid = str(tree.get("active_regia_id") or root_id).strip()
        anode = nodes.get(aid)
        if anode is None or anode.get("status") in ("ARCHIVED", "DONE") or anode.get("superseded_by"):
            issues.append({
                "kind": "dead_active_regia",
                "root_chat_id": root_id,
                "active_regia_id": aid,
                "node_status": anode.get("status") if isinstance(anode, dict) else "MISSING",
                "superseded_by": anode.get("superseded_by") if isinstance(anode, dict) else None,
            })

    # 2. Active children whose parent_chat_id points to ARCHIVED / DONE / superseded / missing node
    for cid, node in nodes.items():
        if not isinstance(node, dict):
            continue
        if node.get("status") in ("ARCHIVED", "DONE") or node.get("superseded_by"):
            continue
        role_low = str(node.get("role") or "").strip().lower()
        if role_low in (*naming.ORCHESTRATOR_ROLES, *naming.DIRECTOR_ROLES):
            continue
        pid = str(node.get("parent_chat_id") or "").strip()
        pnode = nodes.get(pid) if pid else None
        if not pid or pnode is None or pnode.get("status") in ("ARCHIVED", "DONE") or pnode.get("superseded_by"):
            issues.append({
                "kind": "orphaned_active_child",
                "chat_id": cid,
                "root_chat_id": node.get("root_chat_id"),
                "parent_chat_id": pid or None,
                "parent_status": pnode.get("status") if isinstance(pnode, dict) else "MISSING",
            })

    # 3. release_regias pointing to ARCHIVED/missing nodes OR active trees/release_regias with entity_id: null
    for pkey, rec in release_regias.items():
        if not isinstance(rec, dict) or rec.get("status") == "CLOSED":
            continue
        aid = str(rec.get("active_regia_id") or "").strip()
        anode = nodes.get(aid)
        if anode is None or anode.get("status") in ("ARCHIVED", "DONE") or anode.get("superseded_by"):
            issues.append({
                "kind": "stale_release_regia",
                "platform_key": pkey,
                "root_chat_id": rec.get("root_chat_id"),
                "active_regia_id": aid,
                "node_status": anode.get("status") if isinstance(anode, dict) else "MISSING",
            })
        if not rec.get("entity_id"):
            issues.append({
                "kind": "unlinked_release_regia_entity",
                "platform_key": pkey,
                "root_chat_id": rec.get("root_chat_id"),
                "matched_entity_id": _match_entity_for_tree(reg, str(rec.get("root_chat_id") or ""), trees.get(str(rec.get("root_chat_id") or "")) or {}),
            })

    rr_roots = {str(rec.get("root_chat_id") or "").strip() for rec in release_regias.values() if isinstance(rec, dict) and rec.get("status") != "CLOSED"}
    for root_id, tree in trees.items():
        if not isinstance(tree, dict) or tree.get("status") == "CLOSED":
            continue
        if not tree.get("entity_id") and entities:
            matched_eid = _match_entity_for_tree(reg, root_id, tree)
            if matched_eid or root_id in rr_roots:
                issues.append({
                    "kind": "unlinked_tree_entity",
                    "root_chat_id": root_id,
                    "matched_entity_id": matched_eid,
                })

    # 4. Orphaned twin R2 windows (GOD_MODE_STATE.json NOT_IN_REGISTRY, pending_self_rollover, duplicate active regia nodes, live LS orphans)
    state_files = _discover_state_files(reg, extra_state_dirs=extra_state_dirs)
    seen_orch_states: list[tuple[str, dict]] = []
    for sf in state_files:
        st = storage.read_json_safe(sf, {})
        if not st or not isinstance(st, dict):
            continue
        seen_orch_states.append((sf, st))
        orch_id = str(st.get("orchestrator_id") or "").strip()
        if orch_id and orch_id not in nodes:
            issues.append({
                "kind": "orphan_rollover_twin",
                "reason": "state_orchestrator_not_in_registry",
                "state_file": sf,
                "orchestrator_id": orch_id,
                "root_orchestrator_id": st.get("root_orchestrator_id"),
            })
        if isinstance(st.get("pending_self_rollover"), dict) and st["pending_self_rollover"].get("to_id"):
            issues.append({
                "kind": "orphan_rollover_twin",
                "reason": "dangling_pending_self_rollover",
                "state_file": sf,
                "pending": st["pending_self_rollover"],
            })

    regia_by_root: dict[str, list[str]] = {}
    for cid, node in nodes.items():
        if not isinstance(node, dict):
            continue
        if str(node.get("role") or "").strip().lower() in naming.ORCHESTRATOR_ROLES:
            if not node.get("superseded_by") and node.get("status") not in ("ARCHIVED", "DONE"):
                regia_by_root.setdefault(str(node.get("root_chat_id") or cid), []).append(cid)
    for rid, cids in regia_by_root.items():
        if len(cids) > 1:
            issues.append({
                "kind": "orphan_rollover_twin",
                "reason": "multiple_active_regia_nodes",
                "root_chat_id": rid,
                "chat_ids": sorted(cids),
            })

    manual_ro_issues = _scan_manual_rollover_transcripts(reg, seen_orch_states)
    issues.extend(manual_ro_issues)

    if include_live_api:
        try:
            resp = adapters._conv_rpc("ListConversations", {})
            convs = resp.get("conversations") or []
            active_gids = {
                str(t.get("group_id") or "").strip(): rid
                for rid, t in trees.items()
                if isinstance(t, dict) and t.get("status") != "CLOSED" and t.get("group_id")
            }
            for cv in convs:
                cid_cv = str(cv.get("id") or "").strip()
                anns = cv.get("annotations") or {}
                if not cid_cv or anns.get("archived"):
                    continue
                gid_cv = str(anns.get("conversationGroupId") or "").strip()
                parsed_cv = naming.parse_chat_title(str(anns.get("title") or cv.get("title") or ""))
                if gid_cv in active_gids and parsed_cv.get("role") in ("orchestrator", "release_orchestrator") and cid_cv not in nodes:
                    issues.append({
                        "kind": "orphan_rollover_twin",
                        "reason": "live_conversation_not_in_registry",
                        "chat_id": cid_cv,
                        "group_id": gid_cv,
                        "root_chat_id": active_gids[gid_cv],
                    })
        except Exception:
            pass

    # 5. Ghost Directors (old director nodes not marked superseded_by / ARCHIVED)
    for cid, node in nodes.items():
        if not isinstance(node, dict):
            continue
        if str(node.get("role") or "").strip().lower() not in naming.DIRECTOR_ROLES:
            continue
        eid = str(node.get("entity_id") or "").strip()
        ent = entities.get(eid) if eid else None
        if not isinstance(ent, dict):
            continue
        cur_dir = str(ent.get("director_chat_id") or "").strip()
        if cur_dir and cur_dir != cid and (not node.get("superseded_by") or node.get("status") not in ("ARCHIVED", "CLOSED", "DONE")):
            issues.append({
                "kind": "ghost_director",
                "chat_id": cid,
                "entity_id": eid,
                "active_director_chat_id": cur_dir,
            })

    # 6. Unprefixed archived/superseded chat titles (still matching active DIRETTORE / REGIA / RILASCI / Reparto search)
    for cid, node in nodes.items():
        if not isinstance(node, dict):
            continue
        if node.get("status") == "ARCHIVED" or node.get("superseded_by"):
            if not naming.is_archived_chat_title(node.get("title")):
                issues.append({
                    "kind": "unprefixed_archived_title",
                    "chat_id": cid,
                    "current_title": node.get("title") or "",
                })

    if not apply:
        return {
            "status": "OK" if not issues else "ISSUES_FOUND",
            "mode": "dry_run",
            "issues_count": len(issues),
            "issues": issues,
            "repairs_count": 0,
            "repairs": [],
        }

    # Apply repairs atomically
    state_entity_syncs: list[tuple[str, str]] = []
    manual_orch_state_syncs: list[tuple[str, str, str, str]] = []
    archived_title_syncs: list[tuple[str, str]] = []
    child_notifications: list[tuple[str, str, str, str, str]] = []

    for sf, st in seen_orch_states:
        dirty_st = False
        if isinstance(st.get("pending_self_rollover"), dict):
            st.pop("pending_self_rollover", None)
            dirty_st = True
        if st.get("orchestrator_id") and st["orchestrator_id"] not in nodes:
            from gm_core import orchestrator_planning as _op
            _op._sync_tree_into_global_registry(st)
            repairs.append({"kind": "synced_orphan_state_tree", "state_file": sf, "orchestrator_id": st["orchestrator_id"]})
        if dirty_st:
            storage.save_json_atomic(sf, st)
            repairs.append({"kind": "cleared_pending_self_rollover", "state_file": sf})

    def _repair_reg(cur: dict) -> dict:
        storage.normalize_registry_schema(cur)
        c_nodes = cur.setdefault("nodes", {})
        c_trees = cur.setdefault("trees", {})
        c_entities = cur.setdefault("entities", {})
        ts = storage.now_iso()

        # Register manual transcript rollover windows discovered in BRAIN_DIR
        for m_iss in manual_ro_issues:
            m_cid = str(m_iss.get("chat_id") or "").strip()
            m_root = str(m_iss.get("root_chat_id") or "").strip()
            if not m_cid or m_cid in c_nodes or m_root not in c_trees:
                continue
            m_tree = c_trees[m_root]
            m_gen = int(m_iss.get("generation") or 2)
            m_is_orch = m_iss.get("rollover_role") == "orchestrator"
            is_rel_tree = is_root_active_release_regia(cur, m_root)
            if m_is_orch:
                cur_aid = str(m_tree.get("active_regia_id") or m_root).strip()
                cur_anode = c_nodes.get(cur_aid) if isinstance(c_nodes.get(cur_aid), dict) else None
                cur_gen = int((cur_anode or {}).get("generation") or 1)
                cur_dead = (
                    cur_anode is None
                    or cur_anode.get("status") in ("ARCHIVED", "DONE")
                    or bool(cur_anode.get("superseded_by"))
                )
                base_node = cur_anode or c_nodes.get(m_root) or {}
                orch_role_fmt = "release_regia" if is_rel_tree else "regia"
                proj_t = str(m_tree.get("project_title") or base_node.get("project_name") or "Project")
                proj_tag = str(m_tree.get("project_tag") or base_node.get("project_tag") or "")
                fmt_t = naming.format_chat_title(
                    proj_t,
                    orch_role_fmt,
                    "custom",
                    proj_t,
                    generation=m_gen,
                    project_tag=proj_tag or None,
                    seq_label="*0",
                )
                if cur_dead or m_gen > cur_gen:
                    prev_cids = list(base_node.get("previous_chat_ids") or [])
                    if cur_aid and cur_aid != m_cid and cur_aid not in prev_cids:
                        prev_cids.append(cur_aid)
                    c_nodes[m_cid] = {
                        **base_node,
                        "chat_id": m_cid,
                        "root_chat_id": m_root,
                        "parent_chat_id": None,
                        "role": "regia",
                        "slug": "regia",
                        "seq_label": "*0",
                        "title": fmt_t,
                        "generation": m_gen,
                        "previous_chat_ids": prev_cids,
                        "superseded_by": None,
                        "status": "ACTIVE",
                        "updated_at": ts,
                    }
                    if isinstance(cur_anode, dict) and cur_aid != m_cid:
                        cur_anode["superseded_by"] = m_cid
                        cur_anode["status"] = "ARCHIVED"
                        cur_anode["updated_at"] = ts
                    m_tree["active_regia_id"] = m_cid
                    m_tree["updated_at"] = ts
                    if m_iss.get("state_dir"):
                        manual_orch_state_syncs.append((str(m_iss["state_dir"]), cur_aid, m_cid, fmt_t))
                    repairs.append({"kind": "promoted_manual_transcript_rollover", "chat_id": m_cid, "root_chat_id": m_root, "old_regia_id": cur_aid})
                else:
                    arch_twin_t = naming.format_archived_chat_title(
                        fmt_t,
                        project_title=proj_t,
                        project_tag=proj_tag or None,
                        role=orch_role_fmt,
                        seq_label="*0",
                        generation=m_gen,
                    )
                    c_nodes[m_cid] = {
                        **base_node,
                        "chat_id": m_cid,
                        "root_chat_id": m_root,
                        "parent_chat_id": None,
                        "role": "regia",
                        "slug": "regia",
                        "seq_label": "*0",
                        "original_title": fmt_t,
                        "title": arch_twin_t,
                        "generation": m_gen,
                        "superseded_by": cur_aid,
                        "status": "ARCHIVED",
                        "updated_at": ts,
                    }
                    archived_title_syncs.append((m_cid, arch_twin_t))
                    repairs.append({"kind": "archived_manual_transcript_twin", "chat_id": m_cid, "superseded_by": cur_aid})
            else:
                m_slug = str(m_iss.get("slug") or "child").strip()
                sib_candidates = [
                    n for n in c_nodes.values()
                    if isinstance(n, dict)
                    and n.get("root_chat_id") == m_root
                    and str(n.get("slug") or "") == m_slug
                    and not n.get("superseded_by")
                    and n.get("status") not in ("ARCHIVED", "DONE")
                ]
                active_sib = sib_candidates[0] if sib_candidates else None
                base_c = active_sib or {}
                proj_t = str(m_tree.get("project_title") or base_c.get("project_name") or "Project")
                proj_tag = str(m_tree.get("project_tag") or base_c.get("project_tag") or "")
                seq_lbl = str(base_c.get("seq_label") or "*1")
                parent_aid = str(m_tree.get("active_regia_id") or m_root)
                if active_sib is not None and int(active_sib.get("generation") or 1) >= m_gen:
                    arch_c_t = naming.format_archived_chat_title(
                        base_c.get("title") or m_slug,
                        project_title=proj_t,
                        project_tag=proj_tag or None,
                        role="figlio",
                        seq_label=seq_lbl,
                        generation=m_gen,
                    )
                    c_nodes[m_cid] = {
                        **base_c,
                        "chat_id": m_cid,
                        "root_chat_id": m_root,
                        "parent_chat_id": parent_aid,
                        "role": str(base_c.get("role") or "cantiere"),
                        "slug": m_slug,
                        "seq_label": seq_lbl,
                        "title": arch_c_t,
                        "generation": m_gen,
                        "superseded_by": str(active_sib.get("chat_id")),
                        "status": "ARCHIVED",
                        "updated_at": ts,
                    }
                    archived_title_syncs.append((m_cid, arch_c_t))
                    repairs.append({"kind": "archived_manual_transcript_child_twin", "chat_id": m_cid, "superseded_by": active_sib.get("chat_id")})
                else:
                    fmt_c_t = naming.format_chat_title(
                        proj_t, "figlio", str(base_c.get("domain") or "custom"), m_slug,
                        generation=m_gen, project_tag=proj_tag or None, seq_label=seq_lbl,
                    )
                    c_nodes[m_cid] = {
                        **base_c,
                        "chat_id": m_cid,
                        "root_chat_id": m_root,
                        "parent_chat_id": parent_aid,
                        "role": str(base_c.get("role") or "cantiere"),
                        "slug": m_slug,
                        "seq_label": seq_lbl,
                        "title": fmt_c_t,
                        "generation": m_gen,
                        "superseded_by": None,
                        "status": "ACTIVE",
                        "updated_at": ts,
                    }
                    if active_sib is not None and active_sib.get("chat_id") != m_cid:
                        active_sib["superseded_by"] = m_cid
                        active_sib["status"] = "ARCHIVED"
                        active_sib["updated_at"] = ts
                    repairs.append({"kind": "promoted_manual_transcript_child_rollover", "chat_id": m_cid, "root_chat_id": m_root})

        # Repair Ghost Directors first
        for cid, node in list(c_nodes.items()):
            if not isinstance(node, dict) or str(node.get("role") or "").strip().lower() not in naming.DIRECTOR_ROLES:
                continue
            eid = str(node.get("entity_id") or "").strip()
            ent = c_entities.get(eid) if eid else None
            if isinstance(ent, dict):
                cur_dir = str(ent.get("director_chat_id") or "").strip()
                if cur_dir and cur_dir != cid and (not node.get("superseded_by") or node.get("status") not in ("ARCHIVED", "CLOSED", "DONE")):
                    node["superseded_by"] = cur_dir
                    node["status"] = "ARCHIVED"
                    node["updated_at"] = ts
                    repairs.append({"kind": "archived_ghost_director", "chat_id": cid, "entity_id": eid, "superseded_by": cur_dir})

        # Repair duplicate active regia nodes on the same tree
        active_regs: dict[str, list[dict]] = {}
        for cid, node in c_nodes.items():
            if isinstance(node, dict) and str(node.get("role") or "").strip().lower() in naming.ORCHESTRATOR_ROLES:
                if not node.get("superseded_by") and node.get("status") not in ("ARCHIVED", "DONE"):
                    active_regs.setdefault(str(node.get("root_chat_id") or cid), []).append(node)
        for rid, reg_list in active_regs.items():
            if len(reg_list) > 1:
                reg_list.sort(key=lambda x: (int(x.get("generation") or 1), str(x.get("updated_at") or "")), reverse=True)
                winner = str(reg_list[0]["chat_id"])
                for loser in reg_list[1:]:
                    lid = str(loser["chat_id"])
                    loser["superseded_by"] = winner
                    loser["status"] = "ARCHIVED"
                    loser["updated_at"] = ts
                    repairs.append({"kind": "superseded_duplicate_regia", "chat_id": lid, "superseded_by": winner, "root_chat_id": rid})
                if rid in c_trees:
                    c_trees[rid]["active_regia_id"] = winner

        # Repair dead active_regia_id on active trees
        for root_id, tree in c_trees.items():
            if not isinstance(tree, dict) or tree.get("status") == "CLOSED":
                continue
            aid = str(tree.get("active_regia_id") or root_id).strip()
            anode = c_nodes.get(aid)
            if anode is None or anode.get("status") in ("ARCHIVED", "DONE") or anode.get("superseded_by"):
                succ = _resolve_live_successor(c_nodes, aid, root_id)
                if succ and succ != aid:
                    tree["active_regia_id"] = succ
                    tree["updated_at"] = ts
                    repairs.append({"kind": "relinked_active_regia", "root_chat_id": root_id, "old_regia_id": aid, "new_regia_id": succ})
                elif isinstance(anode, dict) and not anode.get("superseded_by"):
                    has_live_kids = any(
                        isinstance(cn, dict) and cn.get("root_chat_id") == root_id and cn.get("status") not in ("ARCHIVED", "DONE") and not cn.get("superseded_by")
                        and str(cn.get("role") or "").strip().lower() not in (*naming.ORCHESTRATOR_ROLES, *naming.DIRECTOR_ROLES)
                        for cn in c_nodes.values()
                    )
                    if has_live_kids:
                        anode["status"] = "ACTIVE"
                        anode["updated_at"] = ts
                        repairs.append({"kind": "reactivated_prematurely_archived_regia", "root_chat_id": root_id, "chat_id": aid})
                    else:
                        tree["status"] = "CLOSED"
                        tree["updated_at"] = ts
                        repairs.append({"kind": "closed_empty_dead_tree", "root_chat_id": root_id})

        # Repair orphaned active children pointing to archived/superseded/missing parents
        for cid, node in c_nodes.items():
            if not isinstance(node, dict) or node.get("status") in ("ARCHIVED", "DONE") or node.get("superseded_by"):
                continue
            role_low = str(node.get("role") or "").strip().lower()
            if role_low in (*naming.ORCHESTRATOR_ROLES, *naming.DIRECTOR_ROLES):
                continue
            root_id = str(node.get("root_chat_id") or "").strip()
            tree = c_trees.get(root_id) or {}
            pid = str(node.get("parent_chat_id") or "").strip()
            pnode = c_nodes.get(pid) if pid else None
            if not pid or pnode is None or pnode.get("status") in ("ARCHIVED", "DONE") or pnode.get("superseded_by"):
                target_parent = _resolve_live_successor(c_nodes, pid, root_id) if pid else None
                if not target_parent:
                    target_parent = str(tree.get("active_regia_id") or root_id).strip()
                if target_parent and target_parent in c_nodes and target_parent != cid:
                    node["parent_chat_id"] = target_parent
                    node["updated_at"] = ts
                    tp_node = c_nodes[target_parent]
                    kids = tp_node.setdefault("children_ids", [])
                    if cid not in kids:
                        kids.append(cid)
                    if isinstance(pnode, dict) and cid in (pnode.get("children_ids") or []):
                        pnode["children_ids"] = [x for x in pnode["children_ids"] if x != cid]
                    repairs.append({"kind": "relinked_orphaned_child", "chat_id": cid, "old_parent": pid, "new_parent": target_parent})
                    child_notifications.append((
                        target_parent,
                        str(tp_node.get("project_id") or "").strip(),
                        cid,
                        str(node.get("project_id") or "").strip(),
                        str(tree.get("group_id") or "").strip(),
                    ))

        # Repair unlinked entity_id on active trees & release_regias
        for root_id, tree in c_trees.items():
            if not isinstance(tree, dict) or tree.get("status") == "CLOSED":
                continue
            if not tree.get("entity_id"):
                matched_eid = _match_entity_for_tree(cur, root_id, tree)
                if matched_eid and isinstance(c_entities.get(matched_eid), dict):
                    tree["entity_id"] = matched_eid
                    tree["updated_at"] = ts
                    ent_obj = c_entities[matched_eid]
                    if root_id not in (ent_obj.get("regia_roots") or []):
                        ent_obj.setdefault("regia_roots", []).append(root_id)
                        ent_obj["updated_at"] = ts
                    if tree.get("state_dir"):
                        state_entity_syncs.append((str(tree["state_dir"]), matched_eid))
                    repairs.append({"kind": "linked_tree_to_entity", "root_chat_id": root_id, "entity_id": matched_eid})

        # Backfill X ARCHIVIO / X ARCHIVED titles, clear group_id, and prune archived children_ids & hijacked regia_roots
        for cid, node in c_nodes.items():
            if not isinstance(node, dict):
                continue
            if node.get("status") == "ARCHIVED" or node.get("superseded_by"):
                cur_t = str(node.get("title") or "")
                if node.get("group_id"):
                    node["group_id"] = ""
                    node["updated_at"] = ts
                if not naming.is_archived_chat_title(cur_t):
                    r_id = str(node.get("root_chat_id") or "")
                    is_rel_n = (
                        str(node.get("role") or "").strip().lower() in naming.ORCHESTRATOR_ROLES
                        and is_root_active_release_regia(cur, r_id)
                    )
                    arch_t = naming.format_archived_node_title(node, c_trees.get(r_id), is_release_regia=is_rel_n)
                    node.setdefault("original_title", cur_t)
                    node["title"] = arch_t
                    node["updated_at"] = ts
                    archived_title_syncs.append((cid, arch_t))
                    repairs.append({"kind": "renamed_archived_chat_title", "chat_id": cid, "title": arch_t})
            elif isinstance(node.get("children_ids"), list) and node["children_ids"]:
                live_kids = [
                    kid for kid in node["children_ids"]
                    if isinstance(c_nodes.get(kid), dict)
                    and not c_nodes[kid].get("superseded_by")
                    and c_nodes[kid].get("status") not in ("ARCHIVED", "DONE")
                ]
                if len(live_kids) != len(node["children_ids"]):
                    node["children_ids"] = live_kids
                    node["updated_at"] = ts
                    repairs.append({"kind": "pruned_archived_children_ids", "chat_id": cid})

        for eid, ent_obj in c_entities.items():
            if not isinstance(ent_obj, dict):
                continue
            cur_roots = list(ent_obj.get("regia_roots") or [])
            clean_roots: list[str] = []
            for rr in cur_roots:
                rt = c_trees.get(rr)
                if not isinstance(rt, dict) or rt.get("status") == "CLOSED":
                    continue
                aid = str(rt.get("active_regia_id") or rr).strip()
                an = c_nodes.get(aid) or {}
                if str(an.get("role") or "").strip().lower() in naming.DIRECTOR_ROLES:
                    rt["status"] = "CLOSED"
                    rt["updated_at"] = ts
                    repairs.append({"kind": "closed_director_hijacked_legacy_tree", "root_chat_id": rr, "entity_id": eid})
                    continue
                if rr not in clean_roots:
                    clean_roots.append(rr)
            if clean_roots != cur_roots:
                ent_obj["regia_roots"] = clean_roots
                ent_obj["updated_at"] = ts
                repairs.append({"kind": "pruned_stale_entity_regia_roots", "entity_id": eid})

        rebuild_protected_repos(cur)
        repairs.append({"kind": "rebuilt_release_regias_and_protected_repos"})
        return cur

    updated = storage.update_json_locked(cfg.REGISTRY_PATH, storage.empty_registry(), _repair_reg)
    write_protected_repos_snapshot(updated)
    for sdir, old_oid, new_oid, new_otitle in manual_orch_state_syncs:
        sf_p = os.path.join(sdir, "GOD_MODE_STATE.json")
        st_obj = storage.read_json_safe(sf_p, {})
        if isinstance(st_obj, dict) and st_obj:
            prev_oids = list(st_obj.get("previous_orchestrator_ids") or [])
            if old_oid and old_oid != new_oid and old_oid not in prev_oids:
                prev_oids.append(old_oid)
            st_obj["previous_orchestrator_ids"] = prev_oids
            st_obj["orchestrator_id"] = new_oid
            st_obj["regia_formatted_title"] = new_otitle
            st_obj.pop("pending_self_rollover", None)
            st_obj["updated_at"] = storage.now_iso()
            storage.save_json_atomic(sf_p, st_obj)
            try:
                hdoc.write_master_map(st_obj)
            except Exception:
                pass
    for sdir, eid in state_entity_syncs:
        _sync_state_file_entity_id(sdir, eid)
    if include_live_api:
        seen_live_arch: set[str] = set()
        for arch_cid, arch_title in archived_title_syncs:
            if arch_cid in seen_live_arch:
                continue
            seen_live_arch.add(arch_cid)
            try:
                adapters._conv_rpc("UpdateConversation", {
                    "conversationId": arch_cid,
                    "annotations": {"title": arch_title, "archived": True, "pinned": False, "conversationGroupId": ""},
                })
            except Exception:
                pass
        try:
            page_tok = ""
            seen_page_toks: set[str] = set()
            upd_nodes = (updated.get("nodes") or {}) if isinstance(updated, dict) else {}
            for _ in range(25):
                req_body: dict[str, Any] = {"pageSize": 100, "includeArchived": True}
                if page_tok:
                    req_body["pageToken"] = page_tok
                resp_all = adapters._conv_rpc("ListConversations", req_body)
                convs_all = resp_all.get("conversations") or []
                for cv in convs_all:
                    cid_cv = str(cv.get("id") or "").strip()
                    if not cid_cv or cid_cv in seen_live_arch:
                        continue
                    anns = cv.get("annotations") or {}
                    live_t = str(anns.get("title") or "").strip()
                    live_gid = str(anns.get("conversationGroupId") or "").strip()
                    reg_n = upd_nodes.get(cid_cv)
                    is_reg_arch = isinstance(reg_n, dict) and (
                        reg_n.get("status") == "ARCHIVED" or bool(reg_n.get("superseded_by"))
                    )
                    is_ui_arch = bool(anns.get("archived"))
                    desired_t = ""
                    if is_reg_arch:
                        cand_t = str(reg_n.get("title") or "")
                        if not naming.is_archived_chat_title(cand_t):
                            cand_t = naming.format_archived_node_title(reg_n)
                        if live_t != cand_t or not is_ui_arch or bool(live_gid):
                            desired_t = cand_t
                    elif is_ui_arch and live_t:
                        is_gm_t = naming.is_archived_chat_title(live_t) or bool(naming.parse_chat_title(live_t).get("is_god_mode"))
                        if is_gm_t and (not naming.is_archived_chat_title(live_t) or bool(live_gid)):
                            desired_t = naming.format_archived_chat_title(live_t)
                    if desired_t:
                        seen_live_arch.add(cid_cv)
                        try:
                            adapters._conv_rpc("UpdateConversation", {
                                "conversationId": cid_cv,
                                "annotations": {"title": desired_t, "archived": True, "pinned": False, "conversationGroupId": ""},
                            })
                            repairs.append({"kind": "synced_live_archived_chat_title", "chat_id": cid_cv, "title": desired_t})
                        except Exception:
                            pass
                next_tok = str(resp_all.get("nextPageToken") or "").strip()
                if not next_tok or not convs_all or next_tok in seen_page_toks:
                    break
                seen_page_toks.add(next_tok)
                page_tok = next_tok
        except Exception:
            pass
    for from_cid, from_pid, to_cid, to_pid, gid in child_notifications:
        bridge_locks.write_bridge_message(
            from_chat_id=from_cid,
            from_project_id=from_pid,
            to_chat_id=to_cid,
            to_project_id=to_pid,
            kind="STATUS_UPDATE",
            summary=f"Hierarchy repaired: active parent is now {from_cid[:8]} ([Parent](conversation://{from_cid})).",
            group_id=gid,
            hop_count=0,
        )

    post_check = run_hierarchy_audit(apply=False, include_live_api=False, extra_state_dirs=extra_state_dirs)
    return {
        "status": "REPAIRED" if post_check["issues_count"] == 0 else "PARTIAL_REPAIR",
        "mode": "apply",
        "issues_found_before": len(issues),
        "issues_before": issues,
        "repairs_count": len(repairs),
        "repairs": repairs,
        "remaining_issues_count": post_check["issues_count"],
        "remaining_issues": post_check["issues"],
    }


def cmd_hierarchy_audit(args: argparse.Namespace) -> int:
    rep = run_hierarchy_audit(
        apply=bool(getattr(args, "apply", False)),
        include_live_api=bool(getattr(args, "live_api", False)),
    )
    if getattr(args, "json", False):
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(f"Hierarchy Audit [{rep['status']}] (mode={rep['mode']}, repairs={rep['repairs_count']})")
        items = rep.get("issues_before") if rep["mode"] == "apply" else rep.get("issues")
        for iss in items or []:
            print(f"  - {iss['kind']}: {json.dumps(iss, ensure_ascii=False)}")
        if rep["mode"] == "apply" and rep.get("remaining_issues_count"):
            print(f"  Remaining issues: {rep['remaining_issues_count']}")
    return 0 if (rep["status"] in ("OK", "REPAIRED")) else 1


def run_stalled_radar(
    *,
    entity_id: str | None = None,
    stale_minutes: float = 15.0,
    include_live_api: bool = True,
) -> dict[str, Any]:
    """
    Read-only <1s stalled projects radar (strictly Zero-Leak scoped when entity_id is provided):
    (a) Active Regie/Directors/Reparti IDLE or dormant with unread bridge messages (unread_count > 0)
    (b) Active entities without an active director_chat_id assigned
    (c) Orphan active trees with entity_id missing/null
    (d) Active workstreams already archived in Antigravity IDE or with unrotated HANDOVER.md ready
    (e) Open pending_callbacks older than stale_minutes without reply
    """
    t0 = time.perf_counter()
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    storage.normalize_registry_schema(reg)
    nodes = reg.get("nodes") or {}
    trees = reg.get("trees") or {}
    entities = reg.get("entities") or {}

    raw_eid = str(entity_id or "").strip()
    scoped_eid = ""
    if raw_eid:
        scoped_eid = raw_eid if raw_eid in entities else normalize_entity_id(raw_eid)
        if scoped_eid not in entities:
            raise ValueError(f"Entity '{raw_eid}' not found in registry.json.")

    # Fast <200ms live IDE check: 1 unarchived page (pageSize=100) + targeted GetConversation ONLY for scoped active nodes missing from it
    unarchived_live_by_cid: dict[str, dict[str, Any]] = {}
    live_rpc_enabled = bool(include_live_api and os.environ.get("ANTIGRAVITY_LS_ADDRESS") and os.environ.get("ANTIGRAVITY_CSRF_TOKEN"))
    if live_rpc_enabled:
        try:
            resp = adapters._conv_rpc("ListConversations", {"pageSize": 100, "includeArchived": False})
            for cv in (resp.get("conversations") or []):
                cid_cv = str(cv.get("id") or "").strip()
                if not cid_cv:
                    continue
                ann = cv.get("annotations") or {}
                st_cv = cv.get("state") or {}
                unarchived_live_by_cid[cid_cv] = {
                    "archived": bool(ann.get("archived")),
                    "run_state": str(st_cv.get("runState") or ""),
                    "title": str(ann.get("title") or st_cv.get("summary") or ""),
                }
        except Exception:
            live_rpc_enabled = False

    def _node_belongs_to_scope(cid: str, node: dict) -> bool:
        if not scoped_eid:
            return True
        if str(node.get("entity_id") or "").strip() == scoped_eid:
            return True
        ent_s = entities.get(scoped_eid) or {}
        if cid == str(ent_s.get("director_chat_id") or "").strip():
            return True
        r_id = str(node.get("root_chat_id") or cid).strip()
        tr = trees.get(r_id) or {}
        if str(tr.get("entity_id") or "").strip() == scoped_eid:
            return True
        if r_id in (ent_s.get("regia_roots") or []):
            return True
        return False

    # (b) Entities missing an active director_chat_id
    entities_missing_director: list[dict[str, Any]] = []
    ent_iter = [(scoped_eid, entities[scoped_eid])] if scoped_eid else sorted(entities.items())
    for eid, ent in ent_iter:
        if not isinstance(ent, dict):
            continue
        dcid = str(ent.get("director_chat_id") or "").strip()
        dnode = nodes.get(dcid) if dcid else None
        d_dead = (
            not dcid
            or not isinstance(dnode, dict)
            or bool(dnode.get("superseded_by"))
            or str(dnode.get("status") or "").upper() in ("ARCHIVED", "DONE", "CLOSED")
        )
        if d_dead:
            entities_missing_director.append({
                "entity_id": eid,
                "entity_name": ent.get("entity_name") or eid,
                "isolation_tier": ent.get("isolation_tier") or "",
                "director_chat_id": dcid or None,
                "reason": "missing_director_chat_id" if not dcid else "director_archived_or_missing_node",
            })

    # (c) Orphan active trees with entity_id missing/null (Zero-Leak filtered if scoped_eid set)
    orphan_active_trees: list[dict[str, Any]] = []
    for rid, tr in sorted(trees.items()):
        if not isinstance(tr, dict) or tr.get("status") == "CLOSED":
            continue
        if not tr.get("entity_id"):
            matched_eid = _match_entity_for_tree(reg, rid, tr)
            if scoped_eid and matched_eid != scoped_eid:
                continue
            orphan_active_trees.append({
                "root_chat_id": rid,
                "active_regia_id": tr.get("active_regia_id") or rid,
                "project_title": tr.get("project_title") or rid[:8],
                "matched_entity_id": matched_eid,
            })

    idle_with_unread: list[dict[str, Any]] = []
    stale_workstreams: list[dict[str, Any]] = []
    overdue_callbacks: list[dict[str, Any]] = []
    now_ts = time.time()
    stale_sec = max(0.0, float(stale_minutes) * 60.0)

    for cid, node in sorted(nodes.items()):
        if not isinstance(node, dict):
            continue
        st_up = str(node.get("status") or "ACTIVE").upper()
        if st_up in ("ARCHIVED", "DONE", "CLOSED") or node.get("superseded_by"):
            continue
        r_id = str(node.get("root_chat_id") or cid).strip()
        tr = trees.get(r_id) if isinstance(trees.get(r_id), dict) else {}
        if tr.get("status") == "CLOSED":
            continue
        if not _node_belongs_to_scope(cid, node):
            continue

        title = str(node.get("title") or cid[:8]).strip()
        role = str(node.get("role") or "cantiere").strip()
        live_info = unarchived_live_by_cid.get(cid)
        if live_info is None and live_rpc_enabled:
            live_info = adapters._resolve_live_conversation_info(cid)

        # (a) Active chats IDLE/dormant with unread bridge messages
        unread_msgs = bridge_locks.peek_unread_bridge_messages(cid)
        if unread_msgs:
            act = bridge_locks.evaluate_chat_activity(node, live_info=live_info)
            if act.get("execution_state") != "running":
                idle_with_unread.append({
                    "chat_id": cid,
                    "title": title,
                    "markdown_link": _safe_markdown_link(title, cid),
                    "role": role,
                    "unread_count": len(unread_msgs),
                    "execution_state": act.get("execution_state"),
                    "oldest_unread_kind": unread_msgs[0].get("kind"),
                    "oldest_unread_from": unread_msgs[0].get("from_chat_id"),
                    "oldest_unread_summary": str(unread_msgs[0].get("summary") or "")[:140],
                })

        # (d) Active workstream already archived in IDE or with unrotated HANDOVER ready
        if isinstance(live_info, dict) and live_info.get("archived"):
            stale_workstreams.append({
                "chat_id": cid,
                "title": title,
                "markdown_link": _safe_markdown_link(title, cid),
                "role": role,
                "reason": "archived_in_ide_but_active_in_registry",
            })
        else:
            ho_path = str(node.get("handover_path") or "").strip()
            if not ho_path and role.lower() in naming.ORCHESTRATOR_ROLES:
                sdir = str(node.get("state_dir") or tr.get("state_dir") or "").strip()
                if sdir:
                    cand_ho = os.path.join(sdir, "HANDOVER_0_orchestrator.md")
                    if os.path.isfile(cand_ho):
                        ho_path = cand_ho
            if ho_path and os.path.isfile(ho_path):
                try:
                    ho_size = os.path.getsize(ho_path)
                    ho_mtime = os.path.getmtime(ho_path)
                except OSError:
                    ho_size = 0
                    ho_mtime = 0.0
                created_ts = storage._parse_iso_ts(node.get("created_at")) or 0.0
                # Determine when THIS specific chat window opened (ignoring inherited tree root created_at on P2+ rooms)
                own_start_ts = created_ts
                tr_p = adapters.get_transcript_path(cid)
                if tr_p and os.path.isfile(tr_p):
                    try:
                        with open(tr_p, "r", encoding="utf-8", errors="ignore") as tfp:
                            first_ln = tfp.readline(8192)
                        if first_ln:
                            first_ts = storage._parse_iso_ts(json.loads(first_ln).get("created_at"))
                            if first_ts and first_ts > own_start_ts:
                                own_start_ts = first_ts
                    except Exception:
                        pass
                comp_n = int(node.get("compactions") or 0)
                pct_n = node.get("memory_pct")
                health = naming.evaluate_chat_health(
                    comp_n,
                    pct_n,
                    int(tr.get("soft_compacts") or 2),
                    int(tr.get("max_compacts") or 3),
                    domain=str(node.get("domain") or "custom"),
                )
                if ho_size > 40 and ((own_start_ts > 0.0 and ho_mtime > own_start_ts + 2.0) or health == "ROLLOVER_NOW"):
                    stale_workstreams.append({
                        "chat_id": cid,
                        "title": title,
                        "markdown_link": _safe_markdown_link(title, cid),
                        "role": role,
                        "reason": "handover_ready_unrotated",
                        "handover_path": ho_path,
                    })

        # (e) Overdue pending_callbacks
        cbs = node.get("pending_callbacks")
        if not isinstance(cbs, dict) and isinstance(node.get("pending_callback"), dict):
            single_cb = node["pending_callback"]
            if single_cb.get("reply_to_chat_id"):
                cbs = {str(single_cb["reply_to_chat_id"]): single_cb}
        if isinstance(cbs, dict):
            for caller_k, cb in cbs.items():
                if not isinstance(cb, dict):
                    continue
                cb_ts = float(cb.get("created_ts") or 0.0) or (storage._parse_iso_ts(cb.get("created_at")) or 0.0)
                age_sec = max(0.0, now_ts - cb_ts) if cb_ts > 0.0 else 0.0
                if age_sec >= stale_sec:
                    overdue_callbacks.append({
                        "chat_id": cid,
                        "title": title,
                        "markdown_link": _safe_markdown_link(title, cid),
                        "reply_to_chat_id": cb.get("reply_to_chat_id") or caller_k,
                        "reply_to_title": cb.get("reply_to_title") or caller_k[:8],
                        "kind": cb.get("kind") or "DIRECTIVE",
                        "age_minutes": round(age_sec / 60.0, 1),
                        "summary": str(cb.get("summary") or "")[:140],
                    })

    total_findings = (
        len(idle_with_unread)
        + len(entities_missing_director)
        + len(orphan_active_trees)
        + len(stale_workstreams)
        + len(overdue_callbacks)
    )
    return {
        "status": "OK" if total_findings == 0 else "STALLS_DETECTED",
        "entity_filter": scoped_eid or None,
        "stale_minutes_threshold": stale_minutes,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "total_findings": total_findings,
        "idle_with_unread_inbox": idle_with_unread,
        "entities_missing_director": entities_missing_director,
        "orphan_active_trees_missing_entity": orphan_active_trees,
        "stale_active_workstreams": stale_workstreams,
        "overdue_pending_callbacks": overdue_callbacks,
    }


def cmd_stalled_radar(args: argparse.Namespace) -> int:
    rep = run_stalled_radar(
        entity_id=getattr(args, "entity_id", None),
        stale_minutes=float(getattr(args, "stale_minutes", 15.0)),
        include_live_api=not bool(getattr(args, "no_live_api", False)),
    )
    if getattr(args, "json", False):
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0
    scope_lbl = f"entity={rep['entity_filter']}" if rep["entity_filter"] else "all"
    print(f"God Mode Stalled Radar [{rep['status']}] ({scope_lbl}, {rep['elapsed_ms']} ms, findings={rep['total_findings']})")
    for item in rep["idle_with_unread_inbox"]:
        print(f"  - [UNREAD_IDLE] {item['markdown_link']} ({item['unread_count']} unread, state={item['execution_state']}): {item['oldest_unread_summary']}")
    for item in rep["entities_missing_director"]:
        print(f"  - [NO_DIRECTOR] {item['entity_name']} ({item['entity_id']}): {item['reason']}")
    for item in rep["orphan_active_trees_missing_entity"]:
        print(f"  - [ORPHAN_TREE] {item['project_title']} (root={item['root_chat_id'][:8]}, matched_entity={item['matched_entity_id']})")
    for item in rep["stale_active_workstreams"]:
        print(f"  - [STALE_ACTIVE] {item['markdown_link']}: {item['reason']}")
    for item in rep["overdue_pending_callbacks"]:
        print(f"  - [OVERDUE_CALLBACK] {item['markdown_link']} -> {item['reply_to_title']} ({item['age_minutes']}m): {item['summary']}")
    return 0

