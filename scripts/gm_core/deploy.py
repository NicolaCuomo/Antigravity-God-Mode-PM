#!/usr/bin/env python3
"""Environment isolation (env-init / env-status), controlled promotion, and snapshot/rollback commands."""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid

from gm_core import alerts_spool
from gm_core import config as cfg
from gm_core import handover_docs as hdoc
from gm_core import orchestrator_planning as planning
from gm_core import snapshots
from gm_core import storage


def _subproc_run(*args, **kwargs):
    gm_mod = sys.modules.get("god_mode")
    sp = getattr(gm_mod, "subprocess", subprocess) if gm_mod else subprocess
    return sp.run(*args, **kwargs)


def cmd_snapshot(args: argparse.Namespace) -> int:
    res = snapshots.create_skill_snapshot(
        version=args.version,
        note=args.note,
        source_dir=args.source_dir,
        snapshots_dir=args.snapshots_dir,
        target_dir=getattr(args, "target_dir", None),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0



def cmd_list_snapshots(args: argparse.Namespace) -> int:
    snaps = snapshots.list_skill_snapshots(snapshots_dir=args.snapshots_dir)
    if args.json:
        print(json.dumps({"count": len(snaps), "snapshots": snaps}, ensure_ascii=False, indent=2))
    elif not snaps:
        print("No saved snapshots found.")
    else:
        for s in snaps:
            print(f"- {s['snapshot_id']} (v={s['version']}, files={s['files_count']}, {s['created_at']}): {s['note']}")
    return 0



def cmd_rollback(args: argparse.Namespace) -> int:
    res = snapshots.rollback_skill_snapshot(
        version_or_id=args.version,
        apply=bool(args.apply),
        snapshots_dir=args.snapshots_dir,
        target_dir=args.target_dir,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0



def _flatten_multi_args(raw_vals: list | None) -> list[str]:
    out: list[str] = []
    for item in raw_vals or []:
        if isinstance(item, (list, tuple)):
            for sub in item:
                if str(sub or "").strip():
                    out.append(str(sub).strip())
        elif str(item or "").strip():
            out.append(str(item).strip())
    return out



def _is_git_repo(path: str) -> bool:
    if not path or not os.path.isdir(path):
        return False
    try:
        res = _subproc_run(
            ["git", "-C", path, "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return res.returncode == 0 and res.stdout.strip().lower() == "true"
    except Exception:
        return False



def _ensure_git_worktree(repo_root: str, wt_path: str, branch_name: str) -> dict:
    if os.path.exists(wt_path):
        return {"path": wt_path, "branch": branch_name, "action": "already_exists"}
    os.makedirs(os.path.dirname(os.path.abspath(wt_path)), exist_ok=True)
    ref_check = _subproc_run(
        ["git", "-C", repo_root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch_name}"],
        capture_output=True,
        text=True,
        timeout=5,
    )
    if ref_check.returncode == 0:
        cmd = ["git", "-C", repo_root, "worktree", "add", wt_path, branch_name]
    else:
        cmd = ["git", "-C", repo_root, "worktree", "add", "-b", branch_name, wt_path]
    res = _subproc_run(cmd, capture_output=True, text=True, timeout=20)
    if res.returncode != 0:
        raise RuntimeError(f"Failed creating git worktree '{wt_path}' ({branch_name}): {res.stderr.strip() or res.stdout.strip()}")
    return {"path": wt_path, "branch": branch_name, "action": "created"}



def _inspect_env_dir(path: str, expected_branch: str | None = None) -> dict:
    norm = storage.normalize_path(path) if path else ""
    info: dict = {
        "path": norm,
        "exists": bool(norm and os.path.exists(norm)),
        "is_git": False,
        "branch": None,
        "expected_branch": expected_branch,
        "branch_matches": None,
        "dirty_count": 0,
        "dirty_files": [],
        "head_commit": None,
    }
    if not info["exists"] or not os.path.isdir(norm):
        return info
    if not _is_git_repo(norm):
        return info
    info["is_git"] = True
    try:
        br = _subproc_run(["git", "-C", norm, "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, timeout=5)
        if br.returncode == 0:
            info["branch"] = br.stdout.strip()
            if expected_branch:
                info["branch_matches"] = info["branch"] == expected_branch
        hd = _subproc_run(["git", "-C", norm, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5)
        if hd.returncode == 0:
            info["head_commit"] = hd.stdout.strip()
        st = _subproc_run(["git", "-C", norm, "status", "--short"], capture_output=True, text=True, timeout=5)
        if st.returncode == 0:
            dirty = [ln for ln in st.stdout.splitlines() if ln.strip()]
            info["dirty_count"] = len(dirty)
            info["dirty_files"] = dirty[:20]
    except Exception:
        pass
    return info



def cmd_env_init(args: argparse.Namespace) -> int:
    state_path, state = storage.load_state(args.state_dir)
    apply = bool(getattr(args, "apply", False))
    if apply and getattr(args, "dry_run", False):
        raise ValueError("Cannot combine --apply and --dry-run.")

    mode = args.mode
    base_ws = storage.normalize_path(state.get("workspace_path") or os.getcwd())
    raw_prods = _flatten_multi_args(getattr(args, "prod_paths", None))
    prod_paths: list[str] = []
    seen_p: set[str] = set()
    for p in (raw_prods or [base_ws]):
        np = storage.normalize_path(p, base_dir=base_ws)
        if np not in seen_p:
            seen_p.add(np)
            prod_paths.append(np)

    dev_path = storage.normalize_path(args.dev_path, base_dir=base_ws) if args.dev_path else f"{base_ws}-dev"
    staging_path = ""
    if mode == "3-tier":
        staging_path = storage.normalize_path(args.staging_path, base_dir=base_ws) if args.staging_path else f"{base_ws}-staging"

    dev_overlap = storage.find_prod_path_overlap([dev_path], prod_paths)
    if dev_overlap:
        raise ValueError(f"Invalid dev_path '{dev_path}': overlaps protected Production path '{dev_overlap[1]}'.")
    if staging_path:
        stg_overlap = storage.find_prod_path_overlap([staging_path], [dev_path, *prod_paths])
        if stg_overlap:
            raise ValueError(f"Invalid staging_path '{staging_path}': overlaps '{stg_overlap[1]}'.")

    dev_branch = (args.dev_branch or "dev").strip()
    staging_branch = (args.staging_branch or "staging").strip() if mode == "3-tier" else ""

    git_repo_root = ""
    for cand in (base_ws, *prod_paths):
        if _is_git_repo(cand):
            git_repo_root = cand
            break

    prev_envs = state.get("environments") if isinstance(state.get("environments"), dict) else {}
    env_cfg = {
        "mode": mode,
        "dev_path": dev_path,
        "staging_path": staging_path,
        "prod_paths": prod_paths,
        "dev_branch": dev_branch,
        "staging_branch": staging_branch,
        "prod_locked": True,
        "configured_at": storage.now_iso(),
        "last_staging_verdict": prev_envs.get("last_staging_verdict"),
        "last_promotion": prev_envs.get("last_promotion"),
    }

    planned_worktrees: list[dict] = []
    if args.create_worktrees:
        planned_worktrees.append({"path": dev_path, "branch": dev_branch})
        if staging_path:
            planned_worktrees.append({"path": staging_path, "branch": staging_branch})

    if not apply:
        print(json.dumps({
            "status": "DRY_RUN_OK",
            "dry_run": True,
            "state_dir": state["state_dir"],
            "environments": env_cfg,
            "prod_paths": prod_paths,
            "create_worktrees": bool(args.create_worktrees),
            "git_repo_root": git_repo_root or None,
            "planned_worktrees": planned_worktrees,
            "map_path": os.path.join(state["state_dir"], "0_MAPPA_GOD_MODE.md"),
        }, ensure_ascii=False, indent=2))
        return 0

    worktrees_result: list[dict] = []
    if args.create_worktrees:
        if not git_repo_root:
            raise RuntimeError("Cannot pass --create-worktrees: no Git repository found at workspace or prod_paths.")
        for wt in planned_worktrees:
            worktrees_result.append(_ensure_git_worktree(git_repo_root, wt["path"], wt["branch"]))

    if getattr(args, "migrate_schema", False) or not storage.is_legacy_schema(state):
        state["schema_version"] = cfg.CURRENT_SCHEMA_VERSION
    state["environments"] = env_cfg
    state["prod_paths"] = prod_paths
    state["updated_at"] = storage.now_iso()
    storage.save_json_atomic(state_path, state)

    reg_sync = "ok"
    try:
        planning._sync_tree_into_global_registry(state)
    except PermissionError:
        reg_sync = "deferred"
    map_path = hdoc.write_master_map(state)

    print(json.dumps({
        "status": "ENVIRONMENTS_CONFIGURED",
        "dry_run": False,
        "schema_version": storage.get_schema_version(state),
        "environments": env_cfg,
        "prod_paths": prod_paths,
        "worktrees": worktrees_result,
        "map_path": map_path,
        "registry_sync": reg_sync,
    }, ensure_ascii=False, indent=2))
    return 0



def cmd_env_status(args: argparse.Namespace) -> int:
    _, state = storage.load_state(args.state_dir)
    reg = alerts_spool.overlay_spooled_alerts(
        storage.read_json_safe(cfg.REGISTRY_PATH, storage.empty_registry())
    )
    root_id = state.get("root_orchestrator_id") or state.get("orchestrator_id")
    tree = (reg.get("trees") or {}).get(root_id) or {}

    env_cfg = state.get("environments") or tree.get("environments") or {}
    configured = bool(env_cfg)
    prod_paths = list(state.get("prod_paths") or env_cfg.get("prod_paths") or [])
    tree_prod_paths = list(tree.get("prod_paths") or ((tree.get("environments") or {}).get("prod_paths") or []))

    norm_state_prods = [storage.normalize_path(p) for p in prod_paths if str(p).strip()]
    norm_tree_prods = [storage.normalize_path(p) for p in tree_prod_paths if str(p).strip()]
    lock_armed = bool(norm_state_prods) and env_cfg.get("prod_locked", True) is not False and (norm_state_prods == norm_tree_prods)

    dev_info = _inspect_env_dir(env_cfg.get("dev_path") or "", env_cfg.get("dev_branch")) if env_cfg.get("dev_path") else None
    staging_info = (
        _inspect_env_dir(env_cfg.get("staging_path") or "", env_cfg.get("staging_branch"))
        if env_cfg.get("mode") == "3-tier" and env_cfg.get("staging_path")
        else None
    )
    prod_infos = [_inspect_env_dir(pp) for pp in norm_state_prods]

    snap_list: list[dict] = []
    seen_snaps: set[str] = set()
    for snaps_dir in [cfg.SNAPSHOTS_DIR, *(os.path.join(pp, "runtime", "snapshots") for pp in norm_state_prods)]:
        for sn in snapshots.list_skill_snapshots(snaps_dir):
            sid = str(sn.get("snapshot_id") or "")
            if sid and sid not in seen_snaps:
                seen_snaps.add(sid)
                snap_list.append(sn)

    promotions: list[dict] = []
    seen_promos: set[str] = set()
    for pp in [None, *norm_state_prods]:
        for pr in snapshots.read_promotions_log(target_dir=pp, limit=10):
            pid = str(pr.get("promotion_id") or pr.get("promoted_at") or "")
            if pid and pid not in seen_promos:
                seen_promos.add(pid)
                promotions.append(pr)

    out = {
        "project_title": state.get("project_title"),
        "schema_version": storage.get_schema_version(state),
        "configured": configured,
        "mode": env_cfg.get("mode") if configured else None,
        "dev": dev_info,
        "staging": staging_info,
        "prod": prod_infos,
        "prod_lock_integrity": {
            "prod_locked": bool(env_cfg.get("prod_locked", True)) if configured else False,
            "lock_armed_in_registry": lock_armed,
            "prod_paths_count": len(norm_state_prods),
            "registry_prod_paths": norm_tree_prods,
        },
        "last_staging_verdict": env_cfg.get("last_staging_verdict") or tree.get("last_staging_verdict"),
        "last_promotion": env_cfg.get("last_promotion") or (promotions[0] if promotions else None),
        "pre_release_snapshots_count": len(snap_list),
        "pre_release_snapshots": snap_list[:5],
        "recent_promotions": promotions[:5],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0



def _run_promote_gate(name: str, cmd_str: str | None, cwd: str) -> dict | None:
    if not cmd_str:
        return None
    res = _subproc_run(cmd_str, shell=True, cwd=cwd, capture_output=True, text=True, timeout=300)
    return {
        "name": name,
        "command": cmd_str,
        "passed": res.returncode == 0,
        "returncode": res.returncode,
        "stdout_tail": res.stdout[-500:],
        "stderr_tail": res.stderr[-500:],
    }


_PLACEHOLDER_GATE_VALUES = frozenset({
    "todo", "tbd", "pending", "skip", "skipped", "none", "null", "n/a", "na", "false", "0", "-", "mock",
})


def validate_hard_release_gatekeeper(
    *,
    fe_signoff: str | None = None,
    be_signoff: str | None = None,
    single_owner_ack: str | None = None,
    e2e_prod_matrix: str | None = None,
) -> dict:
    """Enforces Hard Release Gatekeeper requirements on DEPLOY_REQUEST and gated promotions:
    (a) Dual separate Frontend + Backend *1 sign-offs (--fe-signoff + --be-signoff) OR explicit --single-owner-ack;
    (b) Real production-mode E2E verification matrix (--e2e-prod-matrix: APP_ENV=production, zero localhost bypass,
        interactive buttons, links/redirects, full CRUD upload+reload+delete, and all target domains).
    """
    fe = str(fe_signoff or "").strip()
    be = str(be_signoff or "").strip()
    single = str(single_owner_ack or "").strip()
    e2e = str(e2e_prod_matrix or "").strip()

    has_fe = bool(fe) and fe.lower() not in _PLACEHOLDER_GATE_VALUES
    has_be = bool(be) and be.lower() not in _PLACEHOLDER_GATE_VALUES
    has_single = bool(single) and single.lower() not in _PLACEHOLDER_GATE_VALUES and len(single) >= 8

    if has_fe and has_be:
        fe_id_key = fe.split(":", 1)[0].strip().lower()
        be_id_key = be.split(":", 1)[0].strip().lower()
        if fe.lower() == be.lower() or (fe_id_key and fe_id_key == be_id_key):
            raise ValueError(
                "Hard Release Gatekeeper (DEPLOY_REQUEST): --fe-signoff and --be-signoff cannot point to the same "
                "chat/confirmation. Pass distinct Frontend (*1) and Backend (*1) sign-offs, or declare explicit "
                "single-stack ownership via --single-owner-ack."
            )
        signoff_mode = "dual_fe_be"
    elif has_single:
        signoff_mode = "single_owner_ack"
    else:
        missing_parts: list[str] = []
        if not has_fe:
            missing_parts.append("--fe-signoff '<frontend_child_id_and_verdict>'")
        if not has_be:
            missing_parts.append("--be-signoff '<backend_child_id_and_verdict>'")
        raise ValueError(
            "Hard Release Gatekeeper (DEPLOY_REQUEST) blocked: missing dual Frontend + Backend confirmation "
            f"({', '.join(missing_parts)}), or explicit single-owner responsibility declaration (--single-owner-ack '<reason>')."
        )

    if not e2e or e2e.lower() in _PLACEHOLDER_GATE_VALUES or len(e2e) < 12:
        raise ValueError(
            "Hard Release Gatekeeper (DEPLOY_REQUEST) blocked: missing valid --e2e-prod-matrix. "
            "Provide verified production-mode E2E matrix proof (APP_ENV=production with zero localhost route-guard bypass, "
            "all interactive buttons, links/redirects, full CRUD upload+reload+delete cycle, and all target domains)."
        )

    out: dict = {
        "verified": True,
        "mode": signoff_mode,
        "e2e_prod_matrix": e2e,
    }
    if has_fe:
        out["fe_signoff"] = fe
    if has_be:
        out["be_signoff"] = be
    if has_single:
        out["single_owner_ack"] = single
    return out



def cmd_promote(args: argparse.Namespace) -> int:
    src_root = storage.normalize_path(args.source)
    tgt_root = storage.normalize_path(args.target)
    if src_root == tgt_root:
        raise ValueError("--source and --target must resolve to different directories.")
    apply = bool(getattr(args, "apply", False))
    if apply and getattr(args, "dry_run", False):
        raise ValueError("Cannot combine --apply and --dry-run.")

    ver_clean = re.sub(r"[^A-Za-z0-9._-]+", "_", str(args.version or "").strip()).strip("_")
    if not ver_clean:
        raise ValueError("Specify a valid non-empty --version.")

    rg_requested = bool(
        getattr(args, "require_release_gate", False)
        or getattr(args, "fe_signoff", None)
        or getattr(args, "be_signoff", None)
        or getattr(args, "single_owner_ack", None)
        or getattr(args, "e2e_prod_matrix", None)
    )
    rg_meta = (
        validate_hard_release_gatekeeper(
            fe_signoff=getattr(args, "fe_signoff", None),
            be_signoff=getattr(args, "be_signoff", None),
            single_owner_ack=getattr(args, "single_owner_ack", None),
            e2e_prod_matrix=getattr(args, "e2e_prod_matrix", None),
        )
        if rg_requested
        else None
    )

    promotable = snapshots.collect_promotable_files(src_root, files_manifest=args.files_manifest)
    plan_files: list[dict] = []
    counts = {"ADD": 0, "UPDATE": 0, "UNCHANGED": 0}
    for rel_p, abs_src in promotable:
        src_sha = snapshots.sha256_file(abs_src)
        abs_dst = os.path.join(tgt_root, rel_p)
        dst_sha = snapshots.sha256_file(abs_dst) if os.path.isfile(abs_dst) else None
        if dst_sha is None:
            action = "ADD"
        elif dst_sha != src_sha:
            action = "UPDATE"
        else:
            action = "UNCHANGED"
        counts[action] += 1
        plan_files.append({
            "rel_path": rel_p,
            "action": action,
            "src": abs_src,
            "dst": abs_dst,
            "src_sha256": src_sha,
            "dst_sha256": dst_sha,
        })

    gates: dict[str, dict] = {}
    for gname, gcmd in (("test_cmd", args.test_cmd), ("audit_cmd", args.audit_cmd)):
        g_res = _run_promote_gate(gname, gcmd, src_root)
        if g_res is not None:
            gates[gname] = g_res
    gates_passed = all(g["passed"] for g in gates.values()) if gates else True

    if not apply:
        print(json.dumps({
            "status": "DRY_RUN_OK" if gates_passed else "DRY_RUN_GATE_FAILED",
            "dry_run": True,
            "version": ver_clean,
            "note": str(args.note or "").strip(),
            "source_dir": src_root,
            "target_dir": tgt_root,
            "gates_passed": gates_passed,
            "gates": gates,
            "summary": {"total": len(plan_files), **counts},
            "files": plan_files,
        }, ensure_ascii=False, indent=2))
        return 0

    if not gates_passed:
        failed = [f"{k} (exit {v['returncode']})" for k, v in gates.items() if not v["passed"]]
        raise RuntimeError(f"Promote aborted: mandatory gate(s) failed: {', '.join(failed)}")

    snaps_dir = os.path.join(tgt_root, "runtime", "snapshots")
    safety_snap = None
    if os.path.isdir(tgt_root):
        safety_snap = snapshots.create_skill_snapshot(
            version=f"pre_promote_{ver_clean}",
            note=str(args.note or "").strip() or f"Automatic safety snapshot before promoting {ver_clean}",
            source_dir=tgt_root,
            snapshots_dir=snaps_dir,
            target_dir=tgt_root,
            include_all_files=True,
        )

    os.makedirs(tgt_root, exist_ok=True)
    copied_count = 0
    for item in plan_files:
        if item["action"] in ("ADD", "UPDATE"):
            snapshots.copy_file_atomic(item["src"], item["dst"])
            copied_count += 1
        actual_sha = snapshots.sha256_file(item["dst"])
        if actual_sha != item["src_sha256"]:
            raise RuntimeError(f"Post-copy SHA256 verification failed for '{item['rel_path']}'.")
        item["post_copy_sha256"] = actual_sha
        item["sha256_verified"] = True

    rollback_cmd = None
    if safety_snap:
        god_cli = str(cfg.SCRIPT_DIR / "god_mode.py")
        rollback_cmd = (
            f'python3 "{god_cli}" rollback '
            f'--version "{safety_snap["snapshot_id"]}" '
            f'--snapshots-dir "{snaps_dir}" '
            f'--target-dir "{tgt_root}" --apply'
        )

    promo_id = f"promo_{ver_clean}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    log_entry = {
        "promotion_id": promo_id,
        "version": ver_clean,
        "promoted_at": storage.now_iso(),
        "note": str(args.note or "").strip(),
        "source_dir": src_root,
        "target_dir": tgt_root,
        "files_total": len(plan_files),
        "files_copied": copied_count,
        "summary": counts,
        "gates": {k: {"passed": v["passed"], "returncode": v["returncode"]} for k, v in gates.items()},
        "snapshot_id": safety_snap["snapshot_id"] if safety_snap else None,
        "rollback_command": rollback_cmd,
    }
    if rg_meta is not None:
        log_entry["release_gatekeeper"] = rg_meta
    log_paths = snapshots.append_promotion_log(log_entry, tgt_root)

    if getattr(args, "state_dir", None):
        st_path = os.path.join(os.path.abspath(args.state_dir), "GOD_MODE_STATE.json")
        if os.path.isfile(st_path):
            _, st = storage.load_state(args.state_dir)
            envs = st.setdefault("environments", {})
            envs["last_promotion"] = log_entry
            storage.save_json_atomic(st_path, st)
            try:
                planning._sync_tree_into_global_registry(st)
            except PermissionError:
                pass

    print(json.dumps({
        "status": "PROMOTED",
        "dry_run": False,
        "promotion_id": promo_id,
        "version": ver_clean,
        "source_dir": src_root,
        "target_dir": tgt_root,
        "gates_passed": True,
        "gates": gates,
        "snapshot": safety_snap,
        "rollback_command": rollback_cmd,
        "promotions_log_paths": log_paths,
        "post_copy_verified": True,
        "summary": {"total": len(plan_files), "copied": copied_count, **counts},
        "files": plan_files,
    }, ensure_ascii=False, indent=2))
    return 0

