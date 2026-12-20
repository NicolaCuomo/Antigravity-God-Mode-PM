#!/usr/bin/env python3
"""SHA256-verified snapshots, promotion manifest collection, promotion logs, and atomic rollback."""

import hashlib
import json
import os
import re
import shutil
import time
import uuid

from gm_core import config as cfg
from gm_core import naming
from gm_core import storage


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()



def copy_file_atomic(src: str, dst: str) -> None:
    """Copies a file atomically into dst via temporary file + fsync + os.replace (Windows & POSIX safe)."""
    dst_abs = os.path.abspath(dst)
    os.makedirs(os.path.dirname(dst_abs), exist_ok=True)
    tmp = f"{dst_abs}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    try:
        with open(src, "rb") as fsrc, open(tmp, "wb") as fdst:
            shutil.copyfileobj(fsrc, fdst, length=65536)
            fdst.flush()
            os.fsync(fdst.fileno())
        try:
            shutil.copystat(src, tmp)
        except OSError:
            pass
        os.replace(tmp, dst_abs)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass



def _is_excluded_deploy_relpath(rel_p: str) -> bool:
    """Checks whether rel_p falls under excluded runtime/git/cache/handover/secret paths."""
    parts = [p for p in rel_p.replace("\\", "/").split("/") if p]
    if not parts:
        return True
    skip_dirs = {"runtime", ".git", "__pycache__", ".pytest_cache", "node_modules", ".venv", "venv"}
    if any(part in skip_dirs for part in parts[:-1]):
        return True
    if parts[0] in skip_dirs:
        return True
    low = parts[-1].lower()
    if low == ".ds_store" or low.startswith(".env") or low.endswith((".pyc", ".pyo", ".log", ".tmp", ".pem", ".key", ".p8")):
        return True
    if low == "god_mode_state.json" or low == "0_mappa_god_mode.md" or low == "god-mode-local.json":
        return True
    if low.startswith("handover") and low.endswith(".md"):
        return True
    if low.startswith("contract_") and low.endswith(".md"):
        return True
    return False



def _collect_skill_snapshot_files(source_dir: str, include_all_files: bool = False) -> list[tuple[str, str]]:
    """Collects plugin/skill code and documentation files, excluding runtime/, .git/, caches, handovers, and secrets."""
    src_root = os.path.abspath(source_dir)
    if not os.path.isdir(src_root):
        return []
    skip_dirs = {"runtime", ".git", "__pycache__", ".pytest_cache", "node_modules", ".venv", "venv"}
    allowed_exts = {".py", ".md", ".json"}
    collected: list[tuple[str, str]] = []
    for root, dirs, filenames in os.walk(src_root):
        dirs[:] = sorted(d for d in dirs if d not in skip_dirs)
        for fname in sorted(filenames):
            abs_p = os.path.join(root, fname)
            rel_p = os.path.relpath(abs_p, src_root).replace("\\", "/")
            if _is_excluded_deploy_relpath(rel_p):
                continue
            low = fname.lower()
            if not include_all_files:
                _, ext = os.path.splitext(low)
                if ext not in allowed_exts and fname not in (".gitignore", "LICENSE"):
                    continue
            collected.append((rel_p, abs_p))
    return collected



def collect_promotable_files(source_dir: str, files_manifest: str | None = None) -> list[tuple[str, str]]:
    """Collects promotable files from source_dir or a validated --files-manifest, excluding runtime/state/secrets."""
    src_root = os.path.abspath(source_dir)
    if not os.path.isdir(src_root):
        raise FileNotFoundError(f"Source directory not found: {src_root}")

    if not files_manifest:
        return _collect_skill_snapshot_files(src_root, include_all_files=True)

    mpath = os.path.abspath(files_manifest)
    if not os.path.isfile(mpath):
        raise FileNotFoundError(f"Files manifest not found: {mpath}")
    with open(mpath, "r", encoding="utf-8") as fp:
        raw = fp.read().strip()

    raw_items: list[str] = []
    if raw.startswith("[") or raw.startswith("{"):
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            parsed = parsed.get("files") or []
        if not isinstance(parsed, list):
            raise ValueError("Invalid JSON --files-manifest: expected list or {'files': [...]}.")
        raw_items = [str(x).strip() for x in parsed if str(x).strip()]
    else:
        for ln in raw.splitlines():
            clean = ln.strip()
            if clean and not clean.startswith("#"):
                raw_items.append(clean)

    seen: set[str] = set()
    collected: list[tuple[str, str]] = []
    for item in raw_items:
        norm_rel = os.path.normpath(item).replace("\\", "/")
        if os.path.isabs(item) or norm_rel.startswith("..") or norm_rel in (".", ""):
            raise ValueError(f"Unsafe path in --files-manifest: '{item}'")
        if _is_excluded_deploy_relpath(norm_rel):
            raise ValueError(f"Excluded/protected path cannot be promoted via --files-manifest: '{norm_rel}'")
        abs_p = os.path.realpath(os.path.join(src_root, norm_rel))
        if os.path.commonpath([abs_p, os.path.realpath(src_root)]) != os.path.realpath(src_root):
            raise ValueError(f"Symlink escape detected in --files-manifest: '{item}'")
        if not os.path.isfile(abs_p):
            raise FileNotFoundError(f"Manifest file missing in source directory: '{norm_rel}'")
        if norm_rel not in seen:
            seen.add(norm_rel)
            collected.append((norm_rel, abs_p))
    return sorted(collected, key=lambda pair: pair[0])



def create_skill_snapshot(
    version: str,
    note: str = "",
    source_dir: str | None = None,
    snapshots_dir: str | None = None,
    target_dir: str | None = None,
    include_all_files: bool = False,
) -> dict:
    """Creates a SHA256-verified snapshot of the plugin/skill code without touching runtime/ or active chats."""
    src_root = os.path.abspath(source_dir or str(cfg.PLUGIN_ROOT))
    install_root = os.path.abspath(target_dir or src_root or str(cfg.PLUGIN_ROOT))
    snaps_root = os.path.abspath(snapshots_dir or cfg.SNAPSHOTS_DIR)
    ver_clean = re.sub(r"[^A-Za-z0-9._-]+", "_", str(version or "manual").strip()).strip("_") or "manual"
    ts_tag = time.strftime("%Y%m%d_%H%M%S")
    snap_id = f"{ver_clean}_{ts_tag}"
    snap_dir = os.path.join(snaps_root, snap_id)
    if os.path.exists(snap_dir):
        snap_id = f"{snap_id}_{uuid.uuid4().hex[:4]}"
        snap_dir = os.path.join(snaps_root, snap_id)
    files_dir = os.path.join(snap_dir, "files")
    os.makedirs(files_dir, exist_ok=True)

    manifest_files: list[dict] = []
    for rel_p, abs_src in _collect_skill_snapshot_files(src_root, include_all_files=include_all_files):
        abs_dst = os.path.join(files_dir, rel_p)
        os.makedirs(os.path.dirname(abs_dst), exist_ok=True)
        shutil.copy2(abs_src, abs_dst)
        manifest_files.append({
            "rel_path": rel_p,
            "src": abs_src,
            "dst": abs_dst,
            "sha256": sha256_file(abs_dst),
            "size": os.path.getsize(abs_dst),
        })

    manifest = {
        "snapshot_id": snap_id,
        "version": ver_clean,
        "created_at": storage.now_iso(),
        "note": str(note or "").strip(),
        "source_dir": src_root,
        "target_dir": install_root,
        "files_count": len(manifest_files),
        "files": manifest_files,
    }
    manifest_path = os.path.join(snap_dir, "MANIFEST.json")
    storage.write_json_atomic(manifest_path, manifest)
    return {
        "status": "SNAPSHOT_CREATED",
        "snapshot_id": snap_id,
        "version": ver_clean,
        "created_at": manifest["created_at"],
        "note": manifest["note"],
        "source_dir": src_root,
        "target_dir": install_root,
        "files_count": len(manifest_files),
        "manifest_path": manifest_path,
    }



def list_skill_snapshots(snapshots_dir: str | None = None) -> list[dict]:
    """Lists saved snapshots newest-first."""
    snaps_root = os.path.abspath(snapshots_dir or cfg.SNAPSHOTS_DIR)
    if not os.path.isdir(snaps_root):
        return []
    entries: list[dict] = []
    for name in sorted(os.listdir(snaps_root), reverse=True):
        mpath = os.path.join(snaps_root, name, "MANIFEST.json")
        if not os.path.isfile(mpath):
            continue
        data = storage.read_json_safe(mpath, {})
        if not data:
            continue
        entries.append({
            "snapshot_id": data.get("snapshot_id") or name,
            "version": data.get("version") or name,
            "created_at": data.get("created_at") or "",
            "note": data.get("note") or "",
            "files_count": int(data.get("files_count") or len(data.get("files") or [])),
            "source_dir": data.get("source_dir") or "",
            "target_dir": data.get("target_dir") or "",
            "manifest_path": mpath,
        })
    entries.sort(key=lambda x: str(x.get("created_at") or x.get("snapshot_id") or ""), reverse=True)
    return entries



def rollback_skill_snapshot(
    version_or_id: str,
    apply: bool = False,
    snapshots_dir: str | None = None,
    target_dir: str | None = None,
) -> dict:
    """Verifies SHA256 checksums of a snapshot and (with apply=True) restores code without touching runtime/."""
    snaps_root = os.path.abspath(snapshots_dir or cfg.SNAPSHOTS_DIR)
    snaps = list_skill_snapshots(snaps_root)
    wanted = str(version_or_id or "").strip()
    if not wanted:
        raise ValueError("Specify --version or snapshot_id to restore.")
    match = next((s for s in snaps if s["snapshot_id"] == wanted), None)
    if match is None:
        match = next((s for s in snaps if s["version"] == wanted), None)
    if match is None:
        raise FileNotFoundError(f"Snapshot '{wanted}' not found in {snaps_root}.")

    manifest = storage.read_json_safe(match["manifest_path"], {})
    files = manifest.get("files") or []
    dest_root = os.path.abspath(target_dir or manifest.get("target_dir") or manifest.get("source_dir") or str(cfg.PLUGIN_ROOT))

    verified: list[dict] = []
    for entry in files:
        backup_file = entry["dst"]
        rel_p = entry.get("rel_path") or os.path.relpath(entry["src"], dest_root)
        target_file = os.path.join(dest_root, rel_p)
        if not os.path.isfile(backup_file):
            raise FileNotFoundError(f"Missing snapshot file: {backup_file}")
        actual_sha = sha256_file(backup_file)
        if actual_sha != entry.get("sha256"):
            raise ValueError(f"SHA256 mismatch for {rel_p}: snapshot corrupted, rollback aborted.")
        verified.append({"rel_path": rel_p, "from": backup_file, "to": target_file, "sha256": actual_sha, "sha256_ok": True})

    safety_snap = None
    if apply:
        safety_snap = create_skill_snapshot(
            version=f"pre_rollback_to_{manifest.get('version', 'snap')}",
            note=f"Automatic safety backup before rollback to {match['snapshot_id']}",
            source_dir=dest_root,
            snapshots_dir=snaps_root,
            target_dir=dest_root,
            include_all_files=True,
        )
        for item in verified:
            copy_file_atomic(item["from"], item["to"])

    return {
        "status": "ROLLED_BACK" if apply else "DRY_RUN_OK",
        "dry_run": not apply,
        "snapshot_id": match["snapshot_id"],
        "version": match["version"],
        "target_dir": dest_root,
        "files_count": len(verified),
        "runtime_untouched": True,
        "safety_snapshot": safety_snap,
        "files": verified,
    }



def append_promotion_log(entry: dict, target_dir: str) -> list[str]:
    """Appends a promotion audit record to target runtime/promotions_log.jsonl and global runtime log."""
    written: list[str] = []
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    candidates = [os.path.join(os.path.abspath(target_dir), "runtime", "promotions_log.jsonl")]
    if cfg.PROMOTIONS_LOG_PATH and os.path.abspath(cfg.PROMOTIONS_LOG_PATH) != os.path.abspath(candidates[0]):
        candidates.append(cfg.PROMOTIONS_LOG_PATH)

    for idx, log_p in enumerate(candidates):
        try:
            os.makedirs(os.path.dirname(log_p), exist_ok=True)
            with storage.file_lock(log_p):
                with open(log_p, "a", encoding="utf-8") as fp:
                    fp.write(line)
                    fp.flush()
                    os.fsync(fp.fileno())
            written.append(log_p)
        except PermissionError:
            if idx == 0:
                raise
    return written



def read_promotions_log(target_dir: str | None = None, limit: int = 10) -> list[dict]:
    """Reads recent promotion entries from target runtime/promotions_log.jsonl or global log."""
    candidates: list[str] = []
    if target_dir:
        candidates.append(os.path.join(os.path.abspath(target_dir), "runtime", "promotions_log.jsonl"))
    if cfg.PROMOTIONS_LOG_PATH:
        candidates.append(cfg.PROMOTIONS_LOG_PATH)

    entries: list[dict] = []
    seen_ids: set[str] = set()
    for log_p in candidates:
        if not os.path.isfile(log_p):
            continue
        try:
            with open(log_p, "r", encoding="utf-8", errors="ignore") as fp:
                for raw in fp:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw)
                    except Exception:
                        continue
                    if isinstance(obj, dict):
                        eid = str(obj.get("promotion_id") or raw)
                        if eid not in seen_ids:
                            seen_ids.add(eid)
                            entries.append(obj)
        except OSError:
            continue
    entries.sort(key=lambda e: str(e.get("promoted_at") or ""), reverse=True)
    return entries[:limit]

