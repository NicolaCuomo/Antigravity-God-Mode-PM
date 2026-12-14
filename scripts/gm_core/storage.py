#!/usr/bin/env python3
"""Atomic JSON persistence, cross-platform locking, corrupt recovery, and path/secret guards."""

from contextlib import contextmanager
from datetime import datetime
import json
import os
import shutil
import time
import uuid

try:
    import fcntl
except ImportError:
    fcntl = None

try:
    import msvcrt
except ImportError:
    msvcrt = None

from gm_core import config as cfg


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")



def _parse_iso_ts(raw: str | float | int | None) -> float | None:
    """Parses ISO-8601 strings or numeric epochs into UTC epoch seconds."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val / 1000.0 if val > 1e12 else val
    txt = str(raw).strip()
    if not txt:
        return None
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(txt).timestamp()
    except ValueError:
        return None



def is_kill_switch_active() -> bool:
    if os.environ.get("GOD_MODE_DISABLED", "").strip().lower() in ("1", "true", "yes"):
        return True
    return os.path.exists(cfg.DISABLED_SENTINEL_PATH)



def append_runtime_log(log_path: str, line: str) -> None:
    try:
        os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fp:
            fp.write(f"[{now_iso()}] {line.rstrip()}\n")
    except Exception:
        pass



def _is_registry_default(default_value: dict | None) -> bool:
    return isinstance(default_value, dict) and "trees" in default_value and "nodes" in default_value


def normalize_registry_schema(data: dict) -> dict:
    """Non-destructively normalizes v1.x/v2.0/v2.1 registries with entities, convoys, protected_repos, release_regias, and tree.entity_id."""
    if not isinstance(data, dict):
        return empty_registry()
    if not isinstance(data.get("trees"), dict):
        data["trees"] = {}
    if not isinstance(data.get("nodes"), dict):
        data["nodes"] = {}
    if not isinstance(data.get("entities"), dict):
        data["entities"] = {}
    if not isinstance(data.get("convoys"), dict):
        data["convoys"] = {}
    if not isinstance(data.get("protected_repos"), dict):
        data["protected_repos"] = {}
    if not isinstance(data.get("release_regias"), dict):
        data["release_regias"] = {}
    data.setdefault("updated_at", "")
    for t_obj in data["trees"].values():
        if isinstance(t_obj, dict) and "entity_id" not in t_obj:
            t_obj["entity_id"] = None
    return data


def read_json_safe(path: str, default_value: dict) -> dict:
    """Reads JSON safely without write locking (sandbox-compatible)."""
    is_reg = _is_registry_default(default_value)
    if not path or not os.path.exists(path):
        cloned = json.loads(json.dumps(default_value))
        return normalize_registry_schema(cloned) if is_reg else cloned
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
            if isinstance(data, dict):
                return normalize_registry_schema(data) if is_reg else data
            cloned = json.loads(json.dumps(default_value))
            return normalize_registry_schema(cloned) if is_reg else cloned
    except Exception:
        cloned = json.loads(json.dumps(default_value))
        return normalize_registry_schema(cloned) if is_reg else cloned



def write_json_atomic(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(data, fp, indent=2, ensure_ascii=False)
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(tmp, path)



@contextmanager
def file_lock(target_path: str):
    """Cross-platform advisory file lock (fcntl on POSIX, msvcrt on Windows, safe fallback otherwise)."""
    lock_path = f"{target_path}.lock"
    os.makedirs(os.path.dirname(os.path.abspath(lock_path)), exist_ok=True)
    with open(lock_path, "a+b") as lock_fp:
        if fcntl is not None:
            fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)
        elif msvcrt is not None:
            locked = False
            try:
                lock_fp.seek(0, os.SEEK_END)
                if lock_fp.tell() == 0:
                    lock_fp.write(b"0")
                    lock_fp.flush()
                lock_fp.seek(0)
                msvcrt.locking(lock_fp.fileno(), msvcrt.LK_LOCK, 1)
                locked = True
            except OSError:
                locked = False
            try:
                yield
            finally:
                if locked:
                    try:
                        lock_fp.seek(0)
                        msvcrt.locking(lock_fp.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
        else:
            yield



def _backup_corrupt_json_file(path: str) -> str | None:
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fp:
            parsed = json.load(fp)
        if isinstance(parsed, dict):
            return None
    except Exception:
        pass
    bak = f"{path}.corrupt.{int(time.time())}.{uuid.uuid4().hex[:4]}.bak"
    try:
        shutil.copy2(path, bak)
        return bak
    except OSError:
        return None



def repair_corrupt_registry(registry_path: str | None = None) -> dict:
    """Backs up a corrupted registry.json and restores a clean empty registry structure."""
    target = registry_path or cfg.REGISTRY_PATH
    if not target or not os.path.isfile(target):
        return {"status": "EMPTY", "backup_path": None}
    try:
        with open(target, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        if isinstance(data, dict) and isinstance(data.get("trees"), dict) and isinstance(data.get("nodes"), dict):
            return {"status": "OK", "backup_path": None}
    except Exception:
        pass
    bak = _backup_corrupt_json_file(target)
    write_json_atomic(target, empty_registry())
    return {"status": "REPAIRED", "backup_path": bak}



def update_json_locked(path: str, default_value: dict, mutator) -> dict:
    """Performs an atomic read-modify-write under file lock, backing up corrupt JSON before repair."""
    is_reg = _is_registry_default(default_value)
    with file_lock(path):
        if os.path.isfile(path):
            _backup_corrupt_json_file(path)
        data = read_json_safe(path, default_value)
        result = mutator(data)
        updated = result if isinstance(result, dict) else data
        if is_reg:
            normalize_registry_schema(updated)
        updated["updated_at"] = now_iso()
        write_json_atomic(path, updated)
        return updated



def empty_registry() -> dict:
    return {
        "version": "2.2",
        "trees": {},
        "nodes": {},
        "entities": {},
        "convoys": {},
        "protected_repos": {},
        "release_regias": {},
        "updated_at": "",
    }



def empty_projects_map() -> dict:
    return {"version": "1.0", "workspaces": {}, "projects": {}, "updated_at": ""}



def normalize_path(raw: str, base_dir: str | None = None) -> str:
    expanded = os.path.expanduser(str(raw or "").strip())
    if base_dir and expanded and not os.path.isabs(expanded):
        expanded = os.path.join(os.path.expanduser(str(base_dir).strip()), expanded)
    return os.path.normpath(os.path.realpath(expanded))



def get_schema_version(obj: dict | None) -> str:
    """Returns pinned schema_version or defaults legacy trees without schema_version to 1.1.0."""
    if not isinstance(obj, dict):
        return cfg.LEGACY_SCHEMA_VERSION
    raw = str(obj.get("schema_version") or "").strip()
    return raw if raw else cfg.LEGACY_SCHEMA_VERSION



def is_legacy_schema(obj: dict | None) -> bool:
    """Returns True when a state/tree belongs to a pre-1.2.0 schema (pinned at 1.1.0 compatibility)."""
    return get_schema_version(obj) == cfg.LEGACY_SCHEMA_VERSION



def detect_code_workspace(workspace_path: str | None) -> tuple[bool, list[str]]:
    """Detects whether a workspace contains a Git repo, plugin/skill markers, or source files."""
    if not workspace_path:
        return False, []
    ws_norm = normalize_path(workspace_path)
    if not os.path.isdir(ws_norm):
        return False, []

    reasons: list[str] = []
    if os.path.exists(os.path.join(ws_norm, ".git")):
        reasons.append("git_repo")

    marker_files = (
        "package.json", "pyproject.toml", "requirements.txt", "tsconfig.json",
        "Cargo.toml", "go.mod", "plugin.json", "hooks.json", "SKILL.md", "Makefile",
    )
    for m in marker_files:
        if os.path.isfile(os.path.join(ws_norm, m)):
            reasons.append(f"marker:{m}")
            break

    code_exts = (".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".sh")
    try:
        with os.scandir(ws_norm) as top_it:
            for entry in top_it:
                if entry.is_file() and entry.name.lower().endswith(code_exts):
                    reasons.append("code_files")
                    break
                if entry.is_dir() and entry.name in ("src", "scripts", "app", "lib", "tests"):
                    try:
                        with os.scandir(entry.path) as sub_it:
                            if any(
                                sub.is_file() and sub.name.lower().endswith(code_exts)
                                for sub in sub_it
                            ):
                                reasons.append(f"code_dir:{entry.name}")
                                break
                    except OSError:
                        continue
    except OSError:
        pass
    return bool(reasons), reasons



def is_code_project(
    project_type: str | None = None,
    domains: set[str] | list[str] | tuple[str, ...] | None = None,
    workspace_path: str | None = None,
) -> tuple[bool, str, list[str]]:
    """Determines whether Step 0 environment isolation should be prompted and recommends 3-tier or 2-tier."""
    reasons: list[str] = []
    ptype = str(project_type or "").strip().lower()
    if ptype in ("software_product", "programmazione", "programming"):
        reasons.append(f"project_type:{ptype}")

    code_domain_set = set(cfg.HEAVY_CODING_DOMAINS) | {
        "frontend", "backend", "ai_ml", "devops_infra", "data_db", "llm_ai", "erp_odoo",
    }
    dom_hits = sorted(d for d in (domains or []) if d in code_domain_set)
    if dom_hits:
        reasons.append("coding_domains:" + ",".join(dom_hits))

    ws_code, ws_reasons = detect_code_workspace(workspace_path)
    if ws_code:
        reasons.extend(ws_reasons)

    if not reasons:
        return False, "2-tier", []

    is_three_tier = (
        "git_repo" in ws_reasons
        or ptype in ("software_product", "programmazione", "programming")
        or len(dom_hits) >= 2
        or any(r.startswith("marker:") for r in ws_reasons)
    )
    return True, ("3-tier" if is_three_tier else "2-tier"), reasons



def _paths_overlap(norm_a: str, norm_b: str) -> bool:
    try:
        common = os.path.commonpath([norm_a, norm_b])
        return common in (norm_a, norm_b)
    except ValueError:
        return False



def is_path_under_prod(
    raw_path: str,
    prod_paths: list[str] | tuple[str, ...] | None,
    workspace_root: str | None = None,
) -> str | None:
    """Returns matching normalized prod_path if raw_path points inside any protected production path."""
    if not raw_path or not prod_paths:
        return None
    cand_norm = normalize_path(raw_path, base_dir=workspace_root)
    for raw_prod in prod_paths:
        if not str(raw_prod or "").strip():
            continue
        prod_norm = normalize_path(str(raw_prod), base_dir=workspace_root)
        try:
            if os.path.commonpath([cand_norm, prod_norm]) == prod_norm:
                return prod_norm
        except ValueError:
            continue
    return None



def find_prod_path_overlap(
    candidate_paths: list[str] | tuple[str, ...],
    prod_paths: list[str] | tuple[str, ...] | None,
    workspace_path: str | None = None,
) -> tuple[str, str] | None:
    """Returns (candidate_path, prod_path) if any candidate owned_path points to or overlaps prod_paths."""
    if not candidate_paths or not prod_paths:
        return None
    norm_prods = [
        (str(p), normalize_path(str(p), base_dir=workspace_path))
        for p in prod_paths
        if str(p or "").strip()
    ]
    for raw_cand in candidate_paths:
        if not str(raw_cand or "").strip():
            continue
        norm_cand = normalize_path(str(raw_cand), base_dir=workspace_path)
        for raw_prod, norm_prod in norm_prods:
            if _paths_overlap(norm_cand, norm_prod):
                return str(raw_cand), raw_prod
    return None



def is_secret_file_path(raw_path: str, workspace_path: str | None = None) -> tuple[bool, str]:
    """Identifies .env*, private key, and credential files (allowing safe .env.example/.sample/.template)."""
    if not raw_path:
        return False, ""
    norm = normalize_path(raw_path, base_dir=workspace_path)
    base = os.path.basename(norm)
    base_low = base.lower()
    if base_low in cfg.SAFE_ENV_TEMPLATE_NAMES or base_low.endswith((".example", ".sample", ".template")):
        return False, ""
    if base_low == ".env" or base_low.startswith(".env."):
        return True, f"Reading secret environment file ({base}) is restricted in child chats."
    if base_low.endswith((".pem", ".key", ".p8", ".p12", ".pfx", ".jks")):
        return True, f"Reading private key/certificate file ({base}) is restricted in child chats."
    if base_low in ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc", "secrets.json", "secrets.yaml", "secrets.yml"):
        return True, f"Reading credential file ({base}) is restricted in child chats."
    if ("credentials" in base_low or "service_account" in base_low or "service-account" in base_low) and base_low.endswith(".json"):
        return True, f"Reading credentials JSON ({base}) is restricted in child chats."
    return False, ""



def is_protected_shared_path(raw_path: str, workspace_path: str | None = None) -> tuple[bool, str]:
    """Protects .env* files at any depth and shared root manifests at workspace root/tier-1 dirs."""
    if not raw_path:
        return False, ""
    norm = normalize_path(raw_path, base_dir=workspace_path)
    base = os.path.basename(norm)
    base_low = base.lower()

    if base_low == ".env" or base_low.startswith(".env."):
        return True, f"Protected sensitive environment file ({base}): only the orchestrator or user may edit it."

    if base_low in cfg.PROTECTED_ROOT_MANIFESTS:
        if not workspace_path:
            return True, f"Protected shared manifest ({base}): request dependency changes via the orchestrator."
        ws_norm = normalize_path(workspace_path)
        parent_norm = os.path.dirname(norm)
        if parent_norm == ws_norm or os.path.dirname(parent_norm) == ws_norm:
            return True, f"Protected high-conflict shared manifest ({base}): request updates from the orchestrator via bridge-send."
    return False, ""



def save_json_atomic(path: str, data: dict) -> None:
    write_json_atomic(path, data)


def load_state(state_dir: str) -> tuple[str, dict]:
    state_path = os.path.join(os.path.abspath(state_dir), "GOD_MODE_STATE.json")
    if not os.path.exists(state_path):
        raise FileNotFoundError(f"GOD_MODE_STATE.json not found in {state_dir}. Run 'init' first.")
    with open(state_path, "r", encoding="utf-8") as fp:
        return state_path, json.load(fp)

