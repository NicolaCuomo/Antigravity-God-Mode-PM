#!/usr/bin/env python3
"""Shell parsing, prod_paths perimeter, secret read/write detection, and safe command classifiers."""

import json
import os
from pathlib import Path
import re
import shlex
import tempfile

import sys
SCRIPT_DIR = Path(__file__).resolve().parent.parent
def _get_reg_lib():
    import god_mode_registry as reg_lib
    return reg_lib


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
    r"git\s+(?:-C\s+\S+\s+)?(?:status|diff|log|show|branch|rev-parse|ls-files)"
    r"|ls|cat|head|tail|wc|pwd|which|echo|grep|rg|find|stat"
    r"|pytest|python3?\s+(?:-B\s+)?(?:-m\s+(?:pytest|py_compile|unittest)|(?:[^\s]+/)?security_audit\.py)"
    r"|npm\s+(?:run\s+(?:build|lint|typecheck|test)|test)|npx\s+tsc"
    r")\b",
    re.IGNORECASE,
)

MUTATIVE_GIT_SUBCMD_RX = re.compile(
    r"(?:^|[;&|\s])git\s+(?:-C\s+([^\s;&|]+)\s+)?"
    r"(?:commit|push|merge|rebase|checkout|restore|reset|clean|stash|switch|pull|cherry-pick|apply|am|rm|mv|add|tag)\b"
    r"|(?:^|[;&|\s])git\s+(?:-C\s+([^\s;&|]+)\s+)?branch\s+-[dDmM]\b",
    re.IGNORECASE,
)
EXTENDED_PROD_MUTATE_CMD_RX = re.compile(
    r"(?:^|[;&|])\s*(?:touch|mkdir|rmdir|ln|chmod|chown|install|truncate|rsync)\s+(.+?)(?:[;&|]|$)",
    re.IGNORECASE,
)
INLINE_SCRIPT_EXEC_RX = re.compile(
    r"(?:^|[;&|\s])(?:python3?(?:\.\d+)?\s+(?:[^\s;&|]*\s+)?-c\b|(?:ba|z)?sh\s+-c\b|node\s+-e\b|perl\s+-[ep]\b|ruby\s+-e\b|sed\s+-i\b|find\b.+-(?:delete|exec|execdir|ok|okdir)\b)",
    re.IGNORECASE,
)
DEPLOY_CMD_RX = re.compile(
    r"(?:^|[;&|\s])(?:firebase\s+deploy|gcloud\s+run\s+deploy|wrangler\s+deploy|vercel\s+(?:deploy|--prod))\b",
    re.IGNORECASE,
)
ENTITY_LIVE_DEPLOY_RX = re.compile(
    r"(?:^|[;&|\s])(?:"
    r"firebase\s+deploy\b"
    r"|gcloud\s+(?:run|functions)\s+deploy\b"
    r"|npm\s+publish\b"
    r"|vercel\b[^;&|]*\s--prod(?=\s|$|[;&|])"
    r"|netlify\s+deploy\b[^;&|]*\s--prod(?=\s|$|[;&|])"
    r")",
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
SHELL_CD_RX = re.compile(r"(?:^|[;&|])\s*cd\s+([^\s;&|]+)")

CHILD_SECRET_PATTERNS = [
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP |DSA )?PRIVATE KEY-----")),
    ("openai_or_sk_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{25,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
]
GREY_CHILD_CMD_RX = re.compile(
    r"(?:^|[;&|\s])(?:"
    r"npm\s+(?:install|i|ci|add|uninstall|update)"
    r"|pnpm\s+(?:install|i|add|remove|dlx)"
    r"|yarn\s+(?:add|install|remove|dlx)"
    r"|pip3?\s+install|uv\s+(?:pip|run|tool)"
    r"|brew\s+(?:install|upgrade|uninstall)|cargo\s+install"
    r"|curl|wget|kubectl|sudo|xargs|eval|chmod|chown|ln|rsync"
    r")\b",
    re.IGNORECASE,
)
SAFE_SEGMENT_READONLY_VERBS = frozenset({
    "ls", "cat", "head", "tail", "wc", "pwd", "which", "echo", "printf",
    "grep", "rg", "egrep", "fgrep", "find", "stat", "pytest",
})
PURE_INSPECTION_TEXT_VERBS = frozenset({
    "grep", "rg", "egrep", "fgrep", "cat", "head", "tail", "echo", "printf",
    "wc", "ls", "stat", "pwd", "which", "true", "false",
})
DESCRIPTIVE_TEXT_FLAGS = frozenset({
    "-m", "--message", "--notes", "--brief", "--summary",
    "--task", "--nota", "--reason", "--step-note", "--note",
})
PROD_GIT_BRANCHES = frozenset({"main", "master", "prod", "production"})
HIGH_CONFLICT_SHARED_ENTRYPOINTS = frozenset({
    "main.py",
    "app.tsx",
    "layout.tsx",
    "rbac_modules.json",
    "firebase.json",
    "firestore.rules",
    "apphosting.yaml",
})

_REG_LIB = None
_COMPUTE_METRICS = None


def _scan_dollar_paren(s: str, start_idx: int) -> tuple[str, int]:
    """Scans inside $( ... ) starting right after '$(', respecting nested quotes and subshells."""
    n = len(s)
    i = start_idx
    depth = 1
    while i < n:
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "'":
            i += 1
            while i < n and s[i] != "'":
                i += 1
            i += 1
            continue
        if ch == '"':
            i += 1
            while i < n:
                c2 = s[i]
                if c2 == "\\":
                    i += 2
                    continue
                if c2 == '"':
                    i += 1
                    break
                if c2 == "$" and i + 1 < n and s[i + 1] == "(":
                    _, i = _scan_dollar_paren(s, i + 2)
                    continue
                i += 1
            continue
        if ch == "$" and i + 1 < n and s[i + 1] == "(":
            _, i = _scan_dollar_paren(s, i + 2)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return s[start_idx:i], i + 1
        i += 1
    return s[start_idx:], n


def _scan_backticks(s: str, start_idx: int) -> tuple[str, int]:
    """Scans inside `...` starting right after opening backtick."""
    n = len(s)
    i = start_idx
    buf: list[str] = []
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n and s[i + 1] in ("`", "\\", "$", '"'):
            buf.append(s[i + 1])
            i += 2
            continue
        if ch == "`":
            return "".join(buf), i + 1
        buf.append(ch)
        i += 1
    return "".join(buf), n


def extract_command_substitutions(cmd: str, max_depth: int = 4) -> list[str]:
    """
    Recursively extracts all $(...) and `...` command substitutions that bash/zsh
    expands (both unquoted and inside double quotes "...", NEVER inside single quotes '...').
    """
    s = str(cmd or "")
    if not s or max_depth <= 0 or ("$(" not in s and "`" not in s):
        return []
    found: list[str] = []
    n = len(s)
    i = 0
    in_double = False
    while i < n:
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "'" and not in_double:
            i += 1
            while i < n and s[i] != "'":
                i += 1
            i += 1
            continue
        if ch == '"':
            in_double = not in_double
            i += 1
            continue
        if ch == "$" and i + 1 < n and s[i + 1] == "(":
            inner, next_i = _scan_dollar_paren(s, i + 2)
            clean_inner = inner.strip()
            if clean_inner:
                found.append(clean_inner)
                found.extend(extract_command_substitutions(clean_inner, max_depth=max_depth - 1))
            i = next_i
            continue
        if ch == "`":
            inner, next_i = _scan_backticks(s, i + 1)
            clean_inner = inner.strip()
            if clean_inner:
                found.append(clean_inner)
                found.extend(extract_command_substitutions(clean_inner, max_depth=max_depth - 1))
            i = next_i
            continue
        i += 1
    return found


def _collapse_line_continuations(cmd: str) -> str:
    """Collapses backslash-newline continuations outside single quotes into spaces."""
    s = str(cmd or "")
    if "\\\n" not in s and "\\\r\n" not in s:
        return s
    out: list[str] = []
    n = len(s)
    i = 0
    in_single = False
    while i < n:
        ch = s[i]
        if ch == "'" and not in_single:
            in_single = True
            out.append(ch)
            i += 1
            continue
        if ch == "'" and in_single:
            in_single = False
            out.append(ch)
            i += 1
            continue
        if not in_single and ch == "\\":
            if i + 1 < n and s[i + 1] == "\n":
                out.append(" ")
                i += 2
                continue
            if i + 2 < n and s[i + 1] == "\r" and s[i + 2] == "\n":
                out.append(" ")
                i += 3
                continue
            if i + 1 < n:
                out.append(ch)
                out.append(s[i + 1])
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_quoted_args(cmd: str) -> str:
    """Replaces quoted literal arguments with a safe token before command-verb regex matching."""
    return QUOTED_STRINGS_RX.sub("__Q__", str(cmd or ""))


def _matches_commit_or_deploy(rx: re.Pattern, cmd: str) -> bool:
    """Matches git commit/push or deploy commands ignoring literal quotes while inspecting $() / backticks."""
    if rx.search(_strip_quoted_args(cmd)):
        return True
    for sub in extract_command_substitutions(cmd):
        if rx.search(_strip_quoted_args(sub)):
            return True
    return False



def _is_under_dir(path: str, base_dir: str, workspace_root: str = "") -> bool:
    if not path or not base_dir:
        return False
    try:
        p_raw = os.path.expanduser(path.strip())
        b_raw = os.path.expanduser(base_dir.strip())
        ws = os.path.expanduser(workspace_root.strip()) if workspace_root else ""
        if ws:
            if not os.path.isabs(p_raw):
                p_raw = os.path.join(ws, p_raw)
            if not os.path.isabs(b_raw):
                b_raw = os.path.join(ws, b_raw)
        np = os.path.normpath(os.path.realpath(p_raw))
        nb = os.path.normpath(os.path.realpath(b_raw))
        return os.path.commonpath([np, nb]) == nb
    except ValueError:
        return False



def _same_resolved_path(path_a: str, path_b: str, workspace_root: str = "") -> bool:
    if not path_a or not path_b:
        return False
    try:
        pa = os.path.expanduser(path_a.strip())
        pb = os.path.expanduser(path_b.strip())
        ws = os.path.expanduser(workspace_root.strip()) if workspace_root else ""
        if ws:
            if not os.path.isabs(pa):
                pa = os.path.join(ws, pa)
            if not os.path.isabs(pb):
                pb = os.path.join(ws, pb)
        return os.path.normpath(os.path.realpath(pa)) == os.path.normpath(os.path.realpath(pb))
    except OSError:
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
    unquoted = HARMLESS_FD_REDIRECT_RX.sub(" ", QUOTED_STRINGS_RX.sub(" ", cmd))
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
        os.path.realpath(str(SCRIPT_DIR / "reality_census_local.py")),
        os.path.realpath(os.path.expanduser("~/.gemini/config/skills/vibe-coding-guardian/scripts/update_status_bar.py")),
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
    base_cwd = (cwd or ws_path or "").strip()
    effective_cwd = base_cwd
    for m_cd in SHELL_CD_RX.finditer(cleaned):
        raw_cd = m_cd.group(1).strip().strip("'\"")
        if not raw_cd or raw_cd.startswith("$"):
            continue
        cd_exp = os.path.expanduser(raw_cd)
        if os.path.isabs(cd_exp):
            effective_cwd = os.path.normpath(os.path.realpath(cd_exp))
        elif effective_cwd:
            effective_cwd = os.path.normpath(os.path.realpath(os.path.join(effective_cwd, cd_exp)))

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
        elif effective_cwd:
            abs_t = os.path.normpath(os.path.realpath(os.path.join(effective_cwd, raw_t)))
        else:
            continue
        if ws_path and _is_under_dir(abs_t, ws_path):
            resolved.append(abs_t)
            continue
        if _is_safe_temp_target(raw_t) or _is_safe_temp_target(abs_t):
            continue
        resolved.append(abs_t)
    return resolved



def _check_regia_commit_gate(reg: dict, node: dict, cmd: str) -> dict | None:
    """Blocks git commit/deploy in Orchestrator while coding child chats remain open or unverified."""
    deploy_info = detect_deploy_command(cmd)
    is_cloud_deploy = bool(deploy_info and deploy_info.get("is_cloud_deploy"))
    if not _matches_commit_or_deploy(REGIA_COMMIT_DEPLOY_RX, cmd) and not is_cloud_deploy:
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


_DEPLOY_SHELL_SCRIPT_RX = re.compile(r"^.*(?:deploy|release|publish).*\.(?:sh|bash|zsh)$", re.IGNORECASE)
_DEPLOY_PY_SCRIPT_RX = re.compile(r"^deploy(?:[._-].*)?\.py$", re.IGNORECASE)
_DEPLOY_SCRIPT_NAME_RX = re.compile(
    r"^(?:.*(?:deploy|release|publish).*\.(?:sh|bash|zsh)|deploy(?:[._-].*)?\.py)$",
    re.IGNORECASE,
)
_INLINE_EXEC_PRIMITIVE_RX = re.compile(
    r"\b(?:subprocess|os\.system|os\.popen|os\.exec\w*|Popen|check_call|check_output|execSync|execFileSync|execFile|spawnSync|spawn|child_process)\b"
)
_INLINE_DEPLOY_TOOL_RX = re.compile(
    r"(?:\b(?:firebase(?:-tools)?|gcloud|terraform|wrangler|vercel|netlify(?:-cli)?)\b"
    r"|\bdocker\b[^;\n]*\bpush\b"
    r"|[A-Za-z0-9_./-]*(?:deploy|release|publish)[A-Za-z0-9_.-]*\.(?:sh|bash|zsh)"
    r"|\bdeploy(?:[._-][A-Za-z0-9_.-]+)?\.py\b)",
    re.IGNORECASE,
)


def _find_git_root_strict(path: str | None) -> str:
    """Lockless Git common repo root resolver; returns '' if path is NOT inside any Git repository."""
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
        if os.path.isdir(git_entry):
            return os.path.normpath(os.path.realpath(walk))
        if os.path.isfile(git_entry):
            try:
                with open(git_entry, "r", encoding="utf-8", errors="ignore") as fp:
                    first_line = fp.readline().strip()
                if first_line.lower().startswith("gitdir:"):
                    gd_raw = first_line.split(":", 1)[1].strip()
                    gd_abs = gd_raw if os.path.isabs(gd_raw) else os.path.join(walk, gd_raw)
                    gd_real = os.path.normpath(os.path.realpath(gd_abs))
                    cdir_file = os.path.join(gd_real, "commondir")
                    if os.path.isfile(cdir_file):
                        with open(cdir_file, "r", encoding="utf-8", errors="ignore") as cfp:
                            rel_common = cfp.readline().strip()
                        if rel_common:
                            common_abs = rel_common if os.path.isabs(rel_common) else os.path.join(gd_real, rel_common)
                            common_norm = os.path.normpath(os.path.realpath(common_abs))
                            if os.path.basename(common_norm) == ".git":
                                return os.path.dirname(common_norm)
                            return common_norm
                    if os.path.basename(gd_real) == ".git":
                        return os.path.dirname(gd_real)
            except OSError:
                pass
            return os.path.normpath(os.path.realpath(walk))
        parent = os.path.dirname(walk)
        if parent == walk:
            break
        walk = parent
    return ""


def _fast_git_common_root(path: str | None) -> str:
    """Lockless, subprocess-free Git common repo root resolver (<0.2 ms), falling back to resolved dir."""
    strict = _find_git_root_strict(path)
    if strict:
        return strict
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
    return cur


def _extract_cloud_targets_single_dir(dir_path: str) -> list[str]:
    """Reads non-secret Firebase project/site IDs from .firebaserc and firebase.json in one directory."""
    if not dir_path or not os.path.isdir(dir_path):
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _add(val: object) -> None:
        if not isinstance(val, str):
            return
        clean = val.strip().lower()
        if clean and clean not in seen and not clean.startswith("$"):
            seen.add(clean)
            found.append(clean)

    fb_rc = os.path.join(dir_path, ".firebaserc")
    if os.path.isfile(fb_rc):
        try:
            with open(fb_rc, "r", encoding="utf-8", errors="ignore") as fp:
                data = json.load(fp)
            if isinstance(data, dict):
                projects = data.get("projects")
                if isinstance(projects, dict):
                    for val in projects.values():
                        _add(val)
                targets = data.get("targets")
                if isinstance(targets, dict):
                    for proj_k in targets.keys():
                        _add(proj_k)
        except Exception:
            pass

    fb_json = os.path.join(dir_path, "firebase.json")
    if os.path.isfile(fb_json):
        try:
            with open(fb_json, "r", encoding="utf-8", errors="ignore") as fp:
                data = json.load(fp)
            if isinstance(data, dict):
                _add(data.get("project"))
                hosting = data.get("hosting")
                hosting_items = hosting if isinstance(hosting, list) else ([hosting] if isinstance(hosting, dict) else [])
                for item in hosting_items:
                    if isinstance(item, dict):
                        _add(item.get("site"))
        except Exception:
            pass

    return found


def extract_cloud_targets_from_dir(dir_path: str | None, *, stop_at: str | None = None) -> list[str]:
    """Collects non-secret cloud project/target names from dir_path (walking up safely within repo root)."""
    raw = str(dir_path or "").strip()
    if not raw:
        return []
    try:
        cur = os.path.normpath(os.path.realpath(os.path.expanduser(raw)))
    except OSError:
        return []
    if not os.path.isdir(cur):
        cur = os.path.dirname(cur)
    if not cur or not os.path.isdir(cur):
        return []

    git_root = _find_git_root_strict(cur)
    stop_norm = ""
    if stop_at:
        try:
            stop_norm = os.path.normpath(os.path.realpath(os.path.expanduser(stop_at)))
        except OSError:
            stop_norm = ""

    found: list[str] = []
    seen: set[str] = set()
    walk = cur
    for depth in range(16):
        for t in _extract_cloud_targets_single_dir(walk):
            if t not in seen:
                seen.add(t)
                found.append(t)
        if stop_norm and walk == stop_norm:
            break
        if git_root and walk == git_root:
            break
        if not git_root and not stop_norm and depth >= 1:
            break
        parent = os.path.dirname(walk)
        if parent == walk:
            break
        walk = parent
    return found


_GCLOUD_VALUE_FLAGS = frozenset({
    "--project", "--account", "--billing-project", "--configuration",
    "--flags-file", "--flatten", "--format", "--filter",
    "--impersonate-service-account", "--log-http", "--trace-token",
    "--universe-domain", "--verbosity", "--region", "--zone", "--location",
})
_FIREBASE_VALUE_FLAGS = frozenset({
    "-P", "--project", "--project-dir", "--config", "-c", "--token", "--only", "--except", "-m", "--message",
})
_PKG_MGR_VALUE_FLAGS = frozenset({
    "--prefix", "-C", "--dir", "--cwd", "--workspace", "-w", "--filter",
})
_FIREBASE_MUTATING_SUBCMDS = frozenset({
    "deploy",
    "hosting:channel:deploy",
    "hosting:clone",
    "hosting:disable",
    "apphosting:backends:create",
    "apphosting:backends:delete",
    "apphosting:rollouts:create",
    "apphosting:secrets:set",
    "apphosting:secrets:destroy",
    "functions:delete",
    "functions:secrets:set",
    "functions:secrets:destroy",
    "functions:config:set",
    "functions:config:unset",
    "firestore:delete",
})
_VERCEL_NON_DEPLOY_SUBCMDS = frozenset({
    "dev", "build", "pull", "env", "ls", "list", "inspect", "logs",
    "whoami", "teams", "switch", "login", "logout", "link", "init",
    "certs", "dns", "domains", "secrets", "alias", "rm", "remove", "bisect", "help",
})


def _normalize_cli_binary_name(raw_tok: str) -> str:
    base = os.path.basename(str(raw_tok or "").replace("\\", "/")).lower()
    if "@" in base and not base.startswith("@"):
        base = base.split("@", 1)[0]
    if base == "firebase-tools":
        return "firebase"
    if base == "netlify-cli":
        return "netlify"
    return base


def _resolve_dir_token(raw_dir: str, base_cwd: str) -> str:
    clean = str(raw_dir or "").strip().strip("'\"")
    if not clean or clean.startswith("$") or clean == "-":
        return base_cwd
    exp = os.path.expanduser(clean)
    try:
        if os.path.isabs(exp):
            return os.path.normpath(os.path.realpath(exp))
        if base_cwd:
            return os.path.normpath(os.path.realpath(os.path.join(base_cwd, exp)))
        return os.path.normpath(os.path.realpath(exp))
    except OSError:
        return base_cwd


def _extract_segment_dir_override(raw_seg: list[str], cur_cwd: str) -> str:
    """Extracts per-command directory overrides (git -C, npm --prefix, --project-dir, terraform -chdir, etc.)."""
    eff = cur_cwd
    i = 0
    while i < len(raw_seg):
        tok = raw_seg[i]
        low = tok.lower()
        if low in ("--prefix", "--project-dir", "--cwd", "--dir", "--work-tree", "--directory") and i + 1 < len(raw_seg):
            eff = _resolve_dir_token(raw_seg[i + 1], eff)
            i += 2
            continue
        for pfx in ("--prefix=", "--project-dir=", "--cwd=", "--dir=", "--work-tree=", "--directory=", "-chdir=", "--chdir="):
            if low.startswith(pfx):
                eff = _resolve_dir_token(tok.split("=", 1)[1], eff)
                break
        else:
            if tok == "-C" and i + 1 < len(raw_seg):
                # Applies to git -C, pnpm -C, make -C, tar -C
                eff = _resolve_dir_token(raw_seg[i + 1], eff)
                i += 2
                continue
            if low == "--config" and i + 1 < len(raw_seg):
                cfg_p = _resolve_dir_token(raw_seg[i + 1], eff)
                if cfg_p and os.path.splitext(cfg_p)[1].lower() == ".json":
                    eff = os.path.dirname(cfg_p)
                i += 2
                continue
            if low.startswith("--config="):
                cfg_p = _resolve_dir_token(tok.split("=", 1)[1], eff)
                if cfg_p and os.path.splitext(cfg_p)[1].lower() == ".json":
                    eff = os.path.dirname(cfg_p)
        i += 1
    return eff


def _strip_wrapper_tokens(seg: list[str]) -> list[str]:
    """Strips leading env assignments and transparent command wrappers (env, sudo, nohup, time, npx, pnpx, yarn/pnpm dlx)."""
    idx = 0
    while idx < len(seg):
        tok = seg[idx]
        if "=" in tok and not tok.startswith("-") and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tok):
            idx += 1
            continue
        base = _normalize_cli_binary_name(tok)
        if base in ("env", "command", "nohup", "time", "nice"):
            idx += 1
            while idx < len(seg) and (
                seg[idx].startswith("-")
                or ("=" in seg[idx] and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", seg[idx]))
            ):
                if base == "nice" and seg[idx] == "-n" and idx + 1 < len(seg):
                    idx += 2
                    continue
                idx += 1
            continue
        if base == "sudo":
            idx += 1
            while idx < len(seg) and seg[idx].startswith("-"):
                if seg[idx] in ("-u", "-g", "-C", "-D", "-R", "-h", "-p") and idx + 1 < len(seg):
                    idx += 2
                    continue
                idx += 1
            continue
        if base in ("npx", "pnpx", "bunx"):
            idx += 1
            while idx < len(seg) and seg[idx].startswith("-"):
                if seg[idx] in ("-p", "--package", "--prefix", "-c") and idx + 1 < len(seg):
                    idx += 2
                    continue
                idx += 1
            continue
        if base == "npm":
            j = idx + 1
            while j < len(seg) and seg[j].startswith("-"):
                if seg[j] in _PKG_MGR_VALUE_FLAGS and j + 1 < len(seg):
                    j += 2
                    continue
                j += 1
            if j < len(seg) and seg[j].lower() == "exec":
                j += 1
                while j < len(seg) and seg[j].startswith("-"):
                    if seg[j] == "--":
                        j += 1
                        break
                    if seg[j] in ("-p", "--package") and j + 1 < len(seg):
                        j += 2
                        continue
                    j += 1
                idx = j
                continue
        if base in ("yarn", "pnpm"):
            j = idx + 1
            while j < len(seg) and seg[j].startswith("-"):
                if seg[j] in _PKG_MGR_VALUE_FLAGS and j + 1 < len(seg):
                    j += 2
                    continue
                j += 1
            if j < len(seg):
                sub_low = seg[j].lower()
                if sub_low in ("dlx", "exec"):
                    j += 1
                    while j < len(seg) and seg[j].startswith("-"):
                        if seg[j] == "--":
                            j += 1
                            break
                        if seg[j] in ("-p", "--package") and j + 1 < len(seg):
                            j += 2
                            continue
                        j += 1
                    idx = j
                    continue
                sub_norm = _normalize_cli_binary_name(seg[j])
                if sub_norm in ("firebase", "gcloud", "wrangler", "vercel", "netlify", "terraform", "docker") or _DEPLOY_SCRIPT_NAME_RX.match(sub_norm):
                    idx = j
                    continue
        break
    return seg[idx:]


def _strip_descriptive_flag_values(seg: list[str]) -> list[str]:
    """Removes descriptive text flag values (-m, --notes, --summary, --brief, etc.) after $() was already extracted."""
    if not seg:
        return []
    verb = _normalize_cli_binary_name(seg[0])
    is_git = verb == "git"
    git_sub = ""
    if is_git:
        k = 1
        while k < len(seg):
            if seg[k] in ("-C", "-c", "--git-dir", "--work-tree") and k + 1 < len(seg):
                k += 2
                continue
            if seg[k].startswith("-"):
                k += 1
                continue
            git_sub = seg[k].lower()
            break

    out: list[str] = [seg[0]]
    i = 1
    while i < len(seg):
        tok = seg[i]
        low = tok.lower()
        if low in DESCRIPTIVE_TEXT_FLAGS:
            i += 2 if (i + 1 < len(seg)) else 1
            continue
        if any(low.startswith(f + "=") for f in DESCRIPTIVE_TEXT_FLAGS if f.startswith("--")):
            i += 1
            continue
        if is_git and git_sub in ("commit", "tag", "merge") and tok.startswith("-") and not tok.startswith("--"):
            # Handle -am "msg", -sam "msg", or -m"msg"
            chars = tok[1:]
            if "m" in chars:
                m_pos = chars.index("m")
                prefix_flags = chars[:m_pos]
                inline_msg = chars[m_pos + 1:]
                if prefix_flags:
                    out.append("-" + prefix_flags)
                if inline_msg:
                    i += 1
                else:
                    i += 2 if (i + 1 < len(seg)) else 1
                continue
        out.append(tok)
        i += 1
    return out


def _extract_git_subcommand_and_args(seg: list[str], cur_cwd: str = "") -> tuple[str, list[str], str]:
    """Parses a 'git' token list into (subcommand, subcmd_args, effective_git_dir)."""
    eff_dir = cur_cwd
    i = 1
    while i < len(seg):
        tok = seg[i]
        if tok == "-C" and i + 1 < len(seg):
            eff_dir = _resolve_dir_token(seg[i + 1], eff_dir)
            i += 2
            continue
        if tok in ("-c", "--git-dir", "--work-tree", "--namespace") and i + 1 < len(seg):
            if tok == "--work-tree":
                eff_dir = _resolve_dir_token(seg[i + 1], eff_dir)
            i += 2
            continue
        if tok.startswith("--work-tree="):
            eff_dir = _resolve_dir_token(tok.split("=", 1)[1], eff_dir)
            i += 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok.lower(), seg[i + 1:], eff_dir
    return "", [], eff_dir


def _is_shell_syntax_check(verb: str, rest: list[str]) -> bool:
    """Returns True for syntax-only checks like 'bash -n script.sh', 'sh -n', 'zsh -n'."""
    if verb not in ("bash", "sh", "zsh"):
        return False
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok == "--":
            break
        if tok in ("-n", "--noexec"):
            return True
        if tok == "-o" and i + 1 < len(rest):
            if rest[i + 1].lower() == "noexec":
                return True
            i += 2
            continue
        if tok.startswith("-") and not tok.startswith("--"):
            # Combined short flags such as -vn or -xn
            flags_only = tok[1:]
            if "c" in flags_only:
                return "n" in flags_only
            if "n" in flags_only:
                return True
            i += 1
            continue
        if tok.startswith("--"):
            i += 1
            continue
        break
    return False


def _is_non_mutating_inspection_segment(seg: list[str]) -> bool:
    """Returns True when a segment is pure text inspection, git read-only, syntax-check, or --dry-run/--help."""
    if not seg:
        return True
    verb = _normalize_cli_binary_name(seg[0])
    rest = seg[1:]

    if _is_shell_syntax_check(verb, rest):
        return True

    # Never exempt inline code execution (-c / -e) via trailing --dry-run/--help argv tricks
    if verb in ("bash", "sh", "zsh") and "-c" in rest:
        return False
    if (verb in ("python", "python3") or verb.startswith("python3.")) and "-c" in rest:
        return False
    if verb in ("node", "nodejs", "bun") and any(f in rest for f in ("-e", "--eval", "-p", "--print")):
        return False

    clean = _strip_descriptive_flag_values(seg)
    clean_rest = clean[1:]
    if any(t in ("--dry-run", "--help", "-h", "-help") for t in clean_rest):
        return True

    if verb in PURE_INSPECTION_TEXT_VERBS:
        return True

    if verb in ("update_status_bar.py", "pre_deploy_check.py", "reality_census_local.py", "security_audit.py"):
        return True

    if verb == "git":
        git_sub, _, _ = _extract_git_subcommand_and_args(clean)
        if git_sub in ("diff", "log", "show", "status", "blame", "grep", "ls-files", "rev-parse", "describe", "shortlog"):
            return True

    if verb in ("python", "python3") or verb.startswith("python3."):
        idx = 0
        while idx < len(clean_rest) and clean_rest[idx].startswith("-"):
            if clean_rest[idx] == "-m" and idx + 1 < len(clean_rest):
                mod = clean_rest[idx + 1].lower()
                if mod in ("unittest", "pytest", "py_compile"):
                    return True
                return False
            idx += 1
        if idx < len(clean_rest):
            s_base = os.path.basename(clean_rest[idx].replace("\\", "/")).lower()
            if s_base in ("update_status_bar.py", "pre_deploy_check.py", "reality_census_local.py", "security_audit.py"):
                return True
            if s_base == "god_mode.py":
                rem = clean_rest[idx + 1:]
                sub = next((t.lower() for t in rem if not t.startswith("-")), "")
                if sub != "promote":
                    return True
                if "--apply" not in rem:
                    return True

    return False


def _extract_project_flags_from_tokens(tokens: list[str], allow_short_p: bool = False) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        low = tok.lower()
        if low.startswith("--project="):
            val = tok.split("=", 1)[1].strip().strip("'\"").lower()
            if val and not val.startswith("$"):
                out.append(val)
        elif low == "--project" and i + 1 < len(tokens):
            val = tokens[i + 1].strip().strip("'\"").lower()
            if val and not val.startswith("$"):
                out.append(val)
            i += 2
            continue
        elif allow_short_p and tok == "-P" and i + 1 < len(tokens):
            val = tokens[i + 1].strip().strip("'\"").lower()
            if val and not val.startswith("$"):
                out.append(val)
            i += 2
            continue
        i += 1
    return out


def _extract_positional_args(tokens: list[str], value_flags: frozenset[str]) -> list[str]:
    pos: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            pos.extend(tokens[i + 1:])
            break
        if tok in value_flags and i + 1 < len(tokens):
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        pos.append(tok)
        i += 1
    return pos


def _match_gcloud_mutating(rest: list[str]) -> str | None:
    """Returns deploy/mutating kind for gcloud commands, or None for read-only list/describe/logging."""
    pos = [t.lower() for t in _extract_positional_args(rest, _GCLOUD_VALUE_FLAGS)]
    if pos and pos[0] in ("alpha", "beta"):
        pos = pos[1:]
    if not pos:
        return None
    g = tuple(pos)
    if g[:2] == ("logging", "read"):
        return None
    if any(w in ("add-iam-policy-binding", "remove-iam-policy-binding", "set-iam-policy") for w in g[:4]):
        return "gcloud_iam_mutate"
    if g[:2] == ("builds", "submit"):
        return "gcloud_builds_submit"
    if g[:2] == ("run", "deploy"):
        return "gcloud_run_deploy"
    if g[:3] in (
        ("run", "services", "update"),
        ("run", "services", "update-traffic"),
        ("run", "services", "replace"),
        ("run", "services", "delete"),
    ):
        return "gcloud_run_services_mutate"
    if g[:3] in (
        ("run", "jobs", "create"),
        ("run", "jobs", "update"),
        ("run", "jobs", "delete"),
        ("run", "jobs", "execute"),
    ):
        return f"gcloud_run_jobs_{g[2]}"
    if g[:2] in (("functions", "deploy"), ("functions", "delete")):
        return f"gcloud_functions_{g[1]}"
    if g[:3] in (
        ("scheduler", "jobs", "create"),
        ("scheduler", "jobs", "update"),
        ("scheduler", "jobs", "delete"),
        ("scheduler", "jobs", "pause"),
        ("scheduler", "jobs", "resume"),
        ("scheduler", "jobs", "run"),
    ):
        return f"gcloud_scheduler_jobs_{g[2]}"
    if g[:2] in (("secrets", "create"), ("secrets", "delete")):
        return f"gcloud_secrets_{g[1]}"
    if g[:3] in (
        ("secrets", "versions", "add"),
        ("secrets", "versions", "destroy"),
        ("secrets", "versions", "disable"),
        ("secrets", "versions", "enable"),
    ):
        return f"gcloud_secrets_versions_{g[2]}"
    if g[:2] == ("app", "deploy"):
        return "gcloud_app_deploy"
    return None


def _detect_inline_code_deploy(code: str) -> dict | None:
    """Detects python -c / node -e one-liners invoking subprocess/os.system/execSync/spawn on deploy tools."""
    txt = str(code or "").strip()
    if not txt:
        return None
    if not _INLINE_EXEC_PRIMITIVE_RX.search(txt):
        return None
    if not _INLINE_DEPLOY_TOOL_RX.search(txt):
        return None
    proj_args: list[str] = []
    for m in re.finditer(r"(?:--project(?:\s+|=)|-P\s+)['\"]?([A-Za-z0-9_:-]+)['\"]?", txt):
        val = m.group(1).strip().lower()
        if val and val not in proj_args:
            proj_args.append(val)
    return {
        "kind": "inline_code_deploy",
        "is_cloud_deploy": True,
        "project_args": proj_args,
    }


def _refine_script_effective_dir(script_tok: str, seg_cwd: str) -> str:
    resolved_script = _resolve_target_token(script_tok, seg_cwd)
    if not resolved_script:
        return seg_cwd
    script_dir = os.path.dirname(resolved_script)
    script_git = _find_git_root_strict(script_dir)
    cwd_git = _find_git_root_strict(seg_cwd)
    if script_git and script_git != cwd_git:
        return script_dir
    return seg_cwd or script_dir


def _is_local_staging_promote_target(
    target_dir: str,
    raw_target: str,
    prod_paths: list[str] | None = None,
    staging_path: str = "",
) -> bool:
    cand = target_dir or raw_target
    if not cand:
        return False
    for pp in (prod_paths or []):
        if str(pp or "").strip():
            if _is_under_dir(cand, str(pp)) or _is_under_dir(str(pp), cand):
                return False
    if staging_path and _same_resolved_path(cand, staging_path):
        return True
    check_str = f"{raw_target} {cand}".lower().replace("\\", "/")
    return bool(re.search(r"(?:^|[/._-])staging(?:$|[/._-])", check_str))


def detect_deploy_command(
    cmd: str,
    _depth: int = 0,
    *,
    cwd: str = "",
    prod_paths: list[str] | None = None,
    staging_path: str = "",
) -> dict | None:
    """Detects cloud deploys, mutating cloud CLIs, inline deploy one-liners, deploy scripts, and prod promote."""
    if not cmd or _depth > 4:
        return None

    # 1. Inspect command substitutions $(...) and `...` first (even inside double-quoted descriptive flags!)
    eff_for_subs = _resolve_effective_cwd(cmd, cwd) if cwd else _resolve_effective_cwd(cmd, "")
    for sub_cmd in extract_command_substitutions(cmd, max_depth=1):
        sub_hit = detect_deploy_command(
            sub_cmd,
            _depth=_depth + 1,
            cwd=eff_for_subs,
            prod_paths=prod_paths,
            staging_path=staging_path,
        )
        if sub_hit:
            return sub_hit

    cur_cwd = str(cwd or "").strip()
    for raw_seg in _split_shell_segments(cmd):
        if not raw_seg:
            continue
        raw_verb = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
        if raw_verb in ("cd", "pushd") and len(raw_seg) >= 2:
            cur_cwd = _resolve_dir_token(raw_seg[1], cur_cwd)
            continue

        seg_cwd = _extract_segment_dir_override(raw_seg, cur_cwd)
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        seg_cwd = _extract_segment_dir_override(seg, seg_cwd)

        if _is_non_mutating_inspection_segment(seg):
            continue

        clean_seg = _strip_descriptive_flag_values(seg)
        raw_cmd = clean_seg[0]
        verb = _normalize_cli_binary_name(raw_cmd)
        rest = clean_seg[1:]

        def _hit(kind: str, is_cloud: bool = True, allow_short_p: bool = False, eff_d: str = "", extra: dict | None = None) -> dict:
            res = {
                "kind": kind,
                "is_cloud_deploy": is_cloud,
                "project_args": _extract_project_flags_from_tokens(rest, allow_short_p=allow_short_p),
                "effective_dir": eff_d or seg_cwd,
            }
            if extra:
                res.update(extra)
            return res

        if verb == "firebase":
            fb_pos = _extract_positional_args(rest, _FIREBASE_VALUE_FLAGS)
            fb_sub = fb_pos[0].lower() if fb_pos else ""
            if fb_sub in _FIREBASE_MUTATING_SUBCMDS:
                kind = "firebase_deploy" if fb_sub == "deploy" else f"firebase_{fb_sub.replace(':', '_')}"
                return _hit(kind, is_cloud=True, allow_short_p=True)
            continue

        if verb == "gcloud":
            g_kind = _match_gcloud_mutating(rest)
            if g_kind:
                return _hit(g_kind, is_cloud=True)
            continue

        if verb == "docker":
            d_pos = [t.lower() for t in rest if not t.startswith("-")]
            if d_pos[:1] == ["push"] or d_pos[:2] == ["image", "push"]:
                return _hit("docker_push", is_cloud=True)
            continue

        if verb == "terraform":
            tf_pos = [t.lower() for t in rest if not t.startswith("-")]
            if tf_pos and tf_pos[0] in ("apply", "destroy"):
                return _hit(f"terraform_{tf_pos[0]}", is_cloud=True)
            continue

        if verb == "wrangler":
            w_pos = [t.lower() for t in rest if not t.startswith("-")]
            if w_pos and w_pos[0] in ("deploy", "publish"):
                return _hit("wrangler_deploy", is_cloud=True)
            continue

        if verb == "vercel":
            v_pos = [t.lower() for t in _extract_positional_args(rest, frozenset({"--cwd", "--project-dir", "--scope", "-S", "-t", "--token", "-A", "--local-config"}))]
            first_v = v_pos[0] if v_pos else ""
            if first_v == "deploy" or "--prod" in rest or (not first_v and not any(t in ("-v", "--version") for t in rest)) or (first_v and first_v not in _VERCEL_NON_DEPLOY_SUBCMDS):
                return _hit("vercel_deploy", is_cloud=True)
            continue

        if verb == "netlify":
            n_pos = [t.lower() for t in rest if not t.startswith("-")]
            if n_pos and n_pos[0] == "deploy":
                return _hit("netlify_deploy", is_cloud=True)
            continue

        if verb == "npm":
            npm_pos = [t.lower() for t in _extract_positional_args(rest, _PKG_MGR_VALUE_FLAGS)]
            s1 = npm_pos[0] if npm_pos else ""
            s2 = npm_pos[1] if len(npm_pos) > 1 else ""
            if s1 == "publish" or s1.startswith("deploy") or (s1 == "run" and s2.startswith("deploy")):
                return _hit("npm_run_deploy", is_cloud=True)
            continue

        if verb in ("pnpm", "yarn"):
            pm_pos = [t.lower() for t in _extract_positional_args(rest, _PKG_MGR_VALUE_FLAGS)]
            s1 = pm_pos[0] if pm_pos else ""
            s2 = pm_pos[1] if len(pm_pos) > 1 else ""
            if s1 == "publish" or s1.startswith("deploy") or (s1 == "run" and s2.startswith("deploy")):
                return _hit(f"{verb}_deploy", is_cloud=True)
            continue

        if verb == "make":
            m_pos = [t.lower() for t in _extract_positional_args(rest, frozenset({"-C", "--directory", "-f", "--file"}))]
            if any(t.startswith("deploy") for t in m_pos):
                return _hit("make_deploy", is_cloud=True)
            continue

        if verb == "launchctl":
            low_rest = [t.lower() for t in rest]
            if any(t.startswith("system/") or "/launchdaemons" in t for t in low_rest):
                return _hit("launchctl_system", is_cloud=True)
            continue

        if verb in ("source", ".") and rest:
            s_tok = rest[0]
            s_base = os.path.basename(s_tok.replace("\\", "/")).lower()
            if _DEPLOY_SHELL_SCRIPT_RX.match(s_base):
                return _hit("deploy_script", is_cloud=True, allow_short_p=True, eff_d=_refine_script_effective_dir(s_tok, seg_cwd))
            continue

        if _DEPLOY_SCRIPT_NAME_RX.match(verb):
            return _hit("deploy_script", is_cloud=True, allow_short_p=True, eff_d=_refine_script_effective_dir(raw_cmd, seg_cwd))

        if verb in ("bash", "sh", "zsh"):
            for i, tok in enumerate(rest):
                if tok == "-c" and i + 1 < len(rest):
                    inner = detect_deploy_command(
                        rest[i + 1],
                        _depth=_depth + 1,
                        cwd=seg_cwd,
                        prod_paths=prod_paths,
                        staging_path=staging_path,
                    )
                    if inner:
                        return inner
                    break
                if not tok.startswith("-"):
                    s_base = os.path.basename(tok.replace("\\", "/")).lower()
                    if _DEPLOY_SHELL_SCRIPT_RX.match(s_base):
                        eff_s = _refine_script_effective_dir(tok, seg_cwd)
                        return {
                            "kind": "deploy_script",
                            "is_cloud_deploy": True,
                            "project_args": _extract_project_flags_from_tokens(rest[i + 1:], allow_short_p=True),
                            "effective_dir": eff_s,
                        }
                    break
            continue

        if verb in ("node", "nodejs", "bun"):
            for i, tok in enumerate(rest):
                if tok in ("-e", "--eval", "-p", "--print") and i + 1 < len(rest):
                    inl = _detect_inline_code_deploy(rest[i + 1])
                    if inl:
                        inl["effective_dir"] = seg_cwd
                        return inl
                    break
            continue

        if verb in ("python", "python3") or verb.startswith("python3."):
            idx = 0
            inline_hit = None
            while idx < len(rest) and rest[idx].startswith("-"):
                if rest[idx] == "-c" and idx + 1 < len(rest):
                    inline_hit = _detect_inline_code_deploy(rest[idx + 1])
                    idx = len(rest)
                    break
                if rest[idx] == "-m":
                    idx = len(rest)
                    break
                idx += 1
            if inline_hit:
                inline_hit["effective_dir"] = seg_cwd
                return inline_hit
            if idx < len(rest):
                s_tok = rest[idx]
                s_base = os.path.basename(s_tok.replace("\\", "/")).lower()
                if s_base == "god_mode.py":
                    rem = rest[idx + 1:]
                    sub = next((t.lower() for t in rem if not t.startswith("-")), "")
                    if sub == "promote" and "--apply" in rem and "--dry-run" not in rem:
                        raw_tgt = ""
                        for k, rt in enumerate(rem):
                            if rt == "--target" and k + 1 < len(rem):
                                raw_tgt = rem[k + 1]
                                break
                            if rt.startswith("--target="):
                                raw_tgt = rt.split("=", 1)[1]
                                break
                        tgt_abs = _resolve_dir_token(raw_tgt, seg_cwd) if raw_tgt else ""
                        if _is_local_staging_promote_target(tgt_abs, raw_tgt, prod_paths=prod_paths, staging_path=staging_path):
                            continue
                        return {
                            "kind": "god_mode_promote",
                            "is_cloud_deploy": False,
                            "project_args": [],
                            "effective_dir": tgt_abs or seg_cwd,
                            "target_dir": tgt_abs,
                        }
                elif _DEPLOY_PY_SCRIPT_RX.match(s_base):
                    eff_py = _refine_script_effective_dir(s_tok, seg_cwd)
                    return {
                        "kind": "deploy_script",
                        "is_cloud_deploy": True,
                        "project_args": _extract_project_flags_from_tokens(rest[idx + 1:]),
                        "effective_dir": eff_py,
                    }
    return None


def resolve_command_effective_dir(cmd: str, base_cwd: str = "") -> str:
    """Resolves the effective target directory of a deploy/git command tracking cd, git -C, npm --prefix, --project-dir."""
    if not cmd:
        return str(base_cwd or "").strip()
    d_info = detect_deploy_command(cmd, cwd=base_cwd)
    if d_info and str(d_info.get("effective_dir") or "").strip():
        return str(d_info["effective_dir"]).strip()
    cur_cwd = str(base_cwd or "").strip()
    last_override = cur_cwd
    for raw_seg in _split_shell_segments(cmd):
        if not raw_seg:
            continue
        v = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
        if v in ("cd", "pushd") and len(raw_seg) >= 2:
            cur_cwd = _resolve_dir_token(raw_seg[1], cur_cwd)
            last_override = cur_cwd
            continue
        last_override = _extract_segment_dir_override(raw_seg, cur_cwd)
    return last_override or cur_cwd


def extract_explicit_project_targets(cmd: str) -> set[str]:
    """Extracts ONLY explicit --project / -P flags passed on the command line (or inside command substitutions)."""
    targets: set[str] = set()
    if not cmd:
        return targets
    d_info = detect_deploy_command(cmd)
    if d_info:
        for p in d_info.get("project_args") or []:
            if str(p or "").strip():
                targets.add(str(p).strip().lower())
    for seg in _split_shell_segments(cmd):
        clean_seg = _strip_descriptive_flag_values(seg)
        v = _normalize_cli_binary_name(clean_seg[0]) if clean_seg else ""
        for p in _extract_project_flags_from_tokens(clean_seg, allow_short_p=(v == "firebase")):
            if p:
                targets.add(p)
    for sub in extract_command_substitutions(cmd):
        targets.update(extract_explicit_project_targets(sub))
    return targets


def extract_deploy_cloud_targets(cmd: str, *candidate_dirs: str) -> set[str]:
    """Extracts normalized cloud target IDs from command flags and .firebaserc/firebase.json in effective dirs."""
    targets = extract_explicit_project_targets(cmd)
    for d in candidate_dirs:
        if d:
            targets.update(extract_cloud_targets_from_dir(d))
    return targets


def detect_blanket_git_add(cmd: str, _depth: int = 0) -> bool:
    """
    Token-exact detector for blanket staging/commit in Release Regia repos:
    - git add . / -A / --all / * / -u / --update
    - git commit -a / -am / -sam / --all / -o . / .
    Never blocks explicit paths like 'git add ./config.py' or 'git add tests/test_*.py' or 'git commit -m "... -a"'.
    """
    if not cmd or _depth > 3:
        return False
    for sub_cmd in extract_command_substitutions(cmd, max_depth=1):
        if detect_blanket_git_add(sub_cmd, _depth=_depth + 1):
            return True

    for raw_seg in _split_shell_segments(cmd):
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        verb = _normalize_cli_binary_name(seg[0])
        if verb in ("bash", "sh", "zsh") and not _is_shell_syntax_check(verb, seg[1:]):
            for i, tok in enumerate(seg[1:]):
                if tok == "-c" and i + 2 < len(seg) + 1:
                    if i + 1 < len(seg[1:]) and detect_blanket_git_add(seg[1:][i + 1], _depth=_depth + 1):
                        return True
                    break
        if verb != "git":
            continue
        subcmd, sub_args, _ = _extract_git_subcommand_and_args(seg)
        if subcmd == "add":
            if any(t in ("--dry-run", "-n", "-h", "--help") for t in sub_args):
                continue
            j = 0
            after_dd = False
            while j < len(sub_args):
                tok = sub_args[j]
                if tok == "--" and not after_dd:
                    after_dd = True
                    j += 1
                    continue
                if not after_dd:
                    if tok in ("-A", "--all", "-u", "--update", "--no-ignore-removal"):
                        return True
                    if tok in ("--chmod", "--pathspec-from-file") and j + 1 < len(sub_args):
                        j += 2
                        continue
                    if tok.startswith("-") and not tok.startswith("--"):
                        flags_str = tok[1:]
                        if "A" in flags_str or "u" in flags_str:
                            return True
                        j += 1
                        continue
                    if tok.startswith("--"):
                        j += 1
                        continue
                if tok in (".", "./", "*", ":/", ":/*"):
                    return True
                j += 1
        elif subcmd == "commit":
            if any(t in ("--dry-run", "-h", "--help") for t in sub_args):
                continue
            value_flags = {
                "-m", "--message", "-F", "--file", "-c", "--reedit-message",
                "-C", "--reuse-message", "--fixup", "--squash", "--author",
                "--date", "-t", "--template", "--cleanup", "--trailer",
                "--pathspec-from-file",
            }
            j = 0
            after_dd = False
            while j < len(sub_args):
                tok = sub_args[j]
                if tok == "--" and not after_dd:
                    after_dd = True
                    j += 1
                    continue
                if not after_dd:
                    if tok == "--all":
                        return True
                    if tok in value_flags:
                        j += 2 if (j + 1 < len(sub_args)) else 1
                        continue
                    if tok.startswith("--"):
                        j += 1
                        continue
                    if tok.startswith("-"):
                        chars = tok[1:]
                        consume_next = False
                        for pos_idx, ch in enumerate(chars):
                            if ch == "a":
                                return True
                            if ch in ("m", "F", "c", "C", "t", "u", "S"):
                                # Any remaining chars in this cluster are attached arg (e.g. -m"msg -a")
                                if pos_idx == len(chars) - 1 and ch in ("m", "F", "c", "C", "t"):
                                    consume_next = True
                                break
                        j += 2 if (consume_next and j + 1 < len(sub_args)) else 1
                        continue
                if tok in (".", "./", "*", ":/", ":/*"):
                    return True
                j += 1
    return False


def _read_git_head_branch_fast(repo_dir: str) -> str:
    """Lockless <0.1ms read of current checked-out Git branch name from .git/HEAD."""
    if not repo_dir:
        return ""
    try:
        cur = os.path.normpath(os.path.realpath(os.path.expanduser(repo_dir)))
    except OSError:
        return ""
    if not os.path.isdir(cur):
        cur = os.path.dirname(cur)
    walk = cur
    git_dir = ""
    for _ in range(16):
        ge = os.path.join(walk, ".git")
        if os.path.isdir(ge):
            git_dir = ge
            break
        if os.path.isfile(ge):
            try:
                with open(ge, "r", encoding="utf-8", errors="ignore") as fp:
                    fl = fp.readline().strip()
                if fl.lower().startswith("gitdir:"):
                    raw_gd = fl.split(":", 1)[1].strip()
                    git_dir = raw_gd if os.path.isabs(raw_gd) else os.path.normpath(os.path.join(walk, raw_gd))
            except OSError:
                pass
            break
        parent = os.path.dirname(walk)
        if parent == walk:
            break
        walk = parent
    if not git_dir:
        return ""
    head_file = os.path.join(git_dir, "HEAD")
    if not os.path.isfile(head_file):
        return ""
    try:
        with open(head_file, "r", encoding="utf-8", errors="ignore") as fp:
            line = fp.readline().strip()
        if line.startswith("ref: refs/heads/"):
            return line[len("ref: refs/heads/"):].strip()
    except OSError:
        pass
    return ""


def detect_destructive_or_prod_git(cmd: str, cwd: str = "", _depth: int = 0) -> dict | None:
    """
    Detects destructive Git commands (git reset --hard, git push --force/-f/--force-with-lease)
    and git push targeting production branches (main, master, prod, production).
    """
    if not cmd or _depth > 3:
        return None
    eff_sub_cwd = _resolve_effective_cwd(cmd, cwd)
    for sub_cmd in extract_command_substitutions(cmd, max_depth=1):
        hit = detect_destructive_or_prod_git(sub_cmd, cwd=eff_sub_cwd, _depth=_depth + 1)
        if hit:
            return hit

    cur_cwd = str(cwd or "").strip()
    for raw_seg in _split_shell_segments(cmd):
        if not raw_seg:
            continue
        rv = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
        if rv in ("cd", "pushd") and len(raw_seg) >= 2:
            cur_cwd = _resolve_dir_token(raw_seg[1], cur_cwd)
            continue
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        verb = _normalize_cli_binary_name(seg[0])
        if verb in ("bash", "sh", "zsh") and not _is_shell_syntax_check(verb, seg[1:]):
            for i, tok in enumerate(seg[1:]):
                if tok == "-c" and i + 1 < len(seg[1:]):
                    hit = detect_destructive_or_prod_git(seg[1:][i + 1], cwd=cur_cwd, _depth=_depth + 1)
                    if hit:
                        return hit
                    break
        if verb != "git":
            continue
        subcmd, sub_args, git_dir = _extract_git_subcommand_and_args(seg, cur_cwd)
        if any(t in ("--dry-run", "-n", "-h", "--help") for t in sub_args):
            continue
        if subcmd == "reset" and "--hard" in sub_args:
            return {"kind": "git_reset_hard", "is_destructive": True, "effective_dir": git_dir}
        if subcmd == "push":
            is_force = False
            pos: list[str] = []
            j = 0
            while j < len(sub_args):
                tok = sub_args[j]
                low = tok.lower()
                if low in ("--force", "-f", "--force-with-lease", "--force-if-includes") or low.startswith("--force-with-lease="):
                    is_force = True
                    j += 1
                    continue
                if tok in ("--repo", "-o", "--push-option", "--receive-pack", "--exec") and j + 1 < len(sub_args):
                    j += 2
                    continue
                if tok.startswith("-") and not tok.startswith("--") and "f" in tok[1:]:
                    is_force = True
                    j += 1
                    continue
                if tok.startswith("-"):
                    j += 1
                    continue
                pos.append(tok)
                j += 1

            refspecs = pos[1:] if len(pos) >= 2 else []
            target_branches: list[str] = []
            for rs in refspecs:
                clean_rs = rs
                if clean_rs.startswith("+"):
                    is_force = True
                    clean_rs = clean_rs[1:]
                dst = clean_rs.split(":", 1)[1] if ":" in clean_rs else clean_rs
                if dst.startswith("refs/heads/"):
                    dst = dst[len("refs/heads/"):]
                if dst:
                    target_branches.append(dst.lower())
            if not target_branches and len(pos) <= 1:
                # Bare 'git push' or 'git push origin' -> inspect HEAD branch if on main/master/prod/production
                head_br = _read_git_head_branch_fast(git_dir).lower()
                if head_br:
                    target_branches.append(head_br)
            elif len(pos) == 1 and pos[0].lower() in PROD_GIT_BRANCHES:
                target_branches.append(pos[0].lower())

            prod_hits = sorted(set(target_branches) & PROD_GIT_BRANCHES)
            if is_force:
                return {
                    "kind": "git_push_force",
                    "is_destructive": True,
                    "prod_branches": prod_hits,
                    "effective_dir": git_dir,
                }
            if prod_hits:
                return {
                    "kind": "git_push_prod_branch",
                    "is_destructive": False,
                    "prod_branches": prod_hits,
                    "effective_dir": git_dir,
                }
    return None


def extract_git_commit_context(cmd: str, base_cwd: str = "") -> dict | None:
    """
    If cmd contains a 'git commit' invocation, returns effective_dir, explicit git-add paths
    earlier in the same command chain, and explicit file pathspecs passed to git commit.
    """
    if not cmd:
        return None
    cur_cwd = str(base_cwd or "").strip()
    staged_in_chain: list[str] = []
    commit_paths: list[str] = []
    commit_dir = ""
    has_commit = False

    commit_val_flags = {
        "-m", "--message", "-F", "--file", "-c", "--reedit-message",
        "-C", "--reuse-message", "--fixup", "--squash", "--author",
        "--date", "-t", "--template", "--cleanup", "--trailer",
        "--pathspec-from-file",
    }

    for raw_seg in _split_shell_segments(cmd):
        if not raw_seg:
            continue
        rv = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
        if rv in ("cd", "pushd") and len(raw_seg) >= 2:
            cur_cwd = _resolve_dir_token(raw_seg[1], cur_cwd)
            continue
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg or _normalize_cli_binary_name(seg[0]) != "git":
            continue
        subcmd, sub_args, git_dir = _extract_git_subcommand_and_args(seg, cur_cwd)
        if subcmd == "add":
            after_dd = False
            j = 0
            while j < len(sub_args):
                tok = sub_args[j]
                if tok == "--" and not after_dd:
                    after_dd = True
                    j += 1
                    continue
                if not after_dd and tok in ("--chmod", "--pathspec-from-file") and j + 1 < len(sub_args):
                    j += 2
                    continue
                if not after_dd and tok.startswith("-"):
                    j += 1
                    continue
                staged_in_chain.append(tok)
                j += 1
        elif subcmd == "commit":
            if any(t in ("--dry-run", "-h", "--help") for t in sub_args):
                continue
            has_commit = True
            commit_dir = git_dir or cur_cwd
            after_dd = False
            j = 0
            while j < len(sub_args):
                tok = sub_args[j]
                if tok == "--" and not after_dd:
                    after_dd = True
                    j += 1
                    continue
                if not after_dd:
                    if tok in commit_val_flags:
                        j += 2 if (j + 1 < len(sub_args)) else 1
                        continue
                    if tok.startswith("--"):
                        j += 1
                        continue
                    if tok.startswith("-"):
                        chars = tok[1:]
                        consume_next = False
                        for pos_idx, ch in enumerate(chars):
                            if ch in ("m", "F", "c", "C", "t"):
                                if pos_idx == len(chars) - 1:
                                    consume_next = True
                                break
                        j += 2 if (consume_next and j + 1 < len(sub_args)) else 1
                        continue
                commit_paths.append(tok)
                j += 1

    if not has_commit:
        return None
    return {
        "effective_dir": commit_dir,
        "staged_in_chain": staged_in_chain,
        "commit_paths": commit_paths,
    }


def is_generated_nonblocking_doc(rel_path: str) -> bool:
    """Returns True for generated/log files (Changelog*.md, *TOPOGRAPHY*.md, graphify-out/*) exempt from commit force_ask."""
    clean = str(rel_path or "").replace("\\", "/").strip("/")
    if not clean:
        return False
    low = clean.lower()
    if low.startswith("graphify-out/") or "/graphify-out/" in low:
        return True
    base = os.path.basename(low)
    if base.startswith("changelog") and base.endswith(".md"):
        return True
    if "topography" in base and base.endswith(".md"):
        return True
    return False



def _prod_deny_reason(target_label: str, prod_match: str, dev_path: str, reg_lib) -> str:
    dev_hint = dev_path or "<dev_path>"
    if getattr(reg_lib, "DEFAULT_LANGUAGE", "en") == "it":
        return (
            f"God Mode blocco Produzione protetta: '{target_label}' si trova dentro {prod_match}. "
            f"Le modifiche dirette e i comandi mutativi sono bloccati per tutta la chat (inclusa la Regia). "
            f"Lavora in Dev ({dev_hint}) e rilascia solo con 'god_mode.py promote --source <dir> --target \"{prod_match}\" --version <v> --apply'."
        )
    return (
        f"God Mode protected Production lock: '{target_label}' is inside protected Production ({prod_match}). "
        f"Direct writes and mutative commands are blocked for all chats (including the Orchestrator). "
        f"Work in Dev ({dev_hint}) and release via 'god_mode.py promote --source <dir> --target \"{prod_match}\" --version <v> --apply'."
    )



def _resolve_effective_cwd(cmd: str, base_cwd: str) -> str:
    eff = base_cwd
    for raw_seg in _split_shell_segments(cmd):
        if not raw_seg:
            continue
        v = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
        if v in ("cd", "pushd") and len(raw_seg) >= 2:
            eff = _resolve_dir_token(raw_seg[1], eff)
    return eff



def _is_sanctioned_promote_or_rollback(
    cmd: str,
    cwd: str,
    is_regia: bool,
    prod_paths: list[str],
    dev_path: str,
    env_cfg: dict,
    reg_lib,
) -> tuple[bool, dict | None]:
    """Allows unchained `god_mode.py promote` / `rollback` from Orchestrator; denies child `--apply` against prod."""
    unquoted = QUOTED_STRINGS_RX.sub(" ", cmd)
    if SHELL_CHAINING_RX.search(unquoted):
        return False, None
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return False, None
    if len(tokens) < 3:
        return False, None
    exe_base = os.path.basename(tokens[0]).lower()
    if exe_base not in ("python", "python3") and not exe_base.startswith("python3."):
        return False, None

    idx = 1
    while idx < len(tokens) and tokens[idx].startswith("-"):
        if tokens[idx] in ("-m", "-c"):
            return False, None
        idx += 1
    if idx + 1 >= len(tokens):
        return False, None

    script_tok = os.path.expanduser(tokens[idx])
    if not os.path.isabs(script_tok):
        script_tok = os.path.join(cwd or str(SCRIPT_DIR.parent), script_tok)
    script_real = os.path.realpath(script_tok)
    allowed = {os.path.realpath(str(SCRIPT_DIR / "god_mode.py"))}
    for base_d in (dev_path, env_cfg.get("staging_path") or "", *prod_paths):
        if str(base_d or "").strip():
            allowed.add(os.path.realpath(os.path.join(str(base_d), "scripts", "god_mode.py")))
    if script_real not in allowed:
        return False, None

    subcmd = tokens[idx + 1].strip().lower()
    if subcmd not in ("promote", "rollback"):
        return False, None
    if "--apply" in tokens and not is_regia:
        return False, {
            "decision": "deny",
            "reason": _prod_deny_reason(subcmd, prod_paths[0] if prod_paths else "production", dev_path, reg_lib),
        }
    return True, None



def _is_strictly_readonly_for_prod(cmd: str) -> bool:
    unquoted = QUOTED_STRINGS_RX.sub(" ", cmd)
    cleaned = HARMLESS_FD_REDIRECT_RX.sub(" ", unquoted)
    if SHELL_CHAINING_RX.search(cleaned):
        return False
    if not SAFE_READONLY_CMD_RX.search(cmd):
        return False
    if re.search(r"\bgit\b.*\bbranch\s+-[dDmM]\b", cleaned, re.IGNORECASE):
        return False
    if re.search(r"\bfind\b.*-(?:delete|exec|execdir|ok|okdir)\b", cleaned, re.IGNORECASE):
        return False
    return True



def _split_shell_segments(cmd: str) -> list[list[str]]:
    """Splits a shell command into per-invocation token lists across ; && || | and unquoted newlines."""
    collapsed = _collapse_line_continuations(cmd)
    try:
        lex = shlex.shlex(collapsed, posix=True, punctuation_chars=";&|\n")
        lex.whitespace = " \t\r"
        lex.whitespace_split = True
        raw_tokens = list(lex)
    except ValueError:
        segments_fb: list[list[str]] = []
        for chunk in re.split(r"(?:\r?\n|&&|\|\||[;|])", collapsed):
            toks = [t.strip("'\"") for t in chunk.split() if t.strip()]
            if toks:
                segments_fb.append(toks)
        return segments_fb

    segments: list[list[str]] = []
    cur: list[str] = []
    sep_chars = {";", "&", "|", "\n"}
    for tok in raw_tokens:
        if tok and set(tok) <= sep_chars:
            if cur:
                segments.append(cur)
                cur = []
        else:
            cur.append(tok)
    if cur:
        segments.append(cur)
    return segments



def _resolve_target_token(raw_t: str, eff_cwd: str) -> str | None:
    clean = raw_t.strip().strip("'\"")
    if not clean or clean == "/dev/null" or clean.startswith("$"):
        return None
    if os.path.isabs(clean) or clean.startswith("~"):
        return os.path.normpath(os.path.realpath(os.path.expanduser(clean)))
    if eff_cwd:
        return os.path.normpath(os.path.realpath(os.path.join(eff_cwd, clean)))
    return None



def _extract_extended_prod_targets(cmd: str, cmd_cwd: str, ws_path: str = "") -> list[str]:
    targets = _extract_shell_write_targets(cmd, cmd_cwd, ws_path=ws_path)
    eff_cwd = _resolve_effective_cwd(cmd, cmd_cwd or ws_path)
    for m in re.finditer(r"(?:^|\s)(?:[0-2]|&)?>{1,2}\s*(\"[^\"]+\"|'[^']+'|[^\s;&|]+)", cmd):
        res = _resolve_target_token(m.group(1), eff_cwd)
        if res:
            targets.append(res)

    all_arg_mutators = {"rm", "rmdir", "tee", "touch", "mkdir", "chmod", "chown", "truncate"}
    dest_only_mutators = {"mv", "cp", "ln", "install", "rsync"}
    cur_cwd = cmd_cwd or ws_path

    for seg in _split_shell_segments(cmd):
        if not seg:
            continue
        verb = os.path.basename(seg[0]).lower()
        if verb == "cd" and len(seg) >= 2:
            next_cwd = _resolve_target_token(seg[1], cur_cwd)
            if next_cwd:
                cur_cwd = next_cwd
            continue
        if verb in all_arg_mutators:
            for tok in seg[1:]:
                if tok.startswith("-") or (verb in ("chmod", "chown") and ":" in tok and "/" not in tok) or (verb == "chmod" and re.match(r"^[0-7ugoa+=,-]+$", tok)):
                    continue
                res = _resolve_target_token(tok, cur_cwd)
                if res:
                    targets.append(res)
        elif verb in dest_only_mutators:
            non_flags = []
            i = 1
            while i < len(seg):
                tok = seg[i]
                if tok in ("-t", "--target-directory") and i + 1 < len(seg):
                    res = _resolve_target_token(seg[i + 1], cur_cwd)
                    if res:
                        targets.append(res)
                    i += 2
                    continue
                if tok.startswith("-"):
                    i += 1
                    continue
                non_flags.append(tok)
                i += 1
            if len(non_flags) >= 2:
                res = _resolve_target_token(non_flags[-1], cur_cwd)
                if res:
                    targets.append(res)
        elif verb == "sed" and any(t == "-i" or t.startswith("-i") for t in seg[1:]):
            for tok in seg[1:]:
                if not tok.startswith("-"):
                    res = _resolve_target_token(tok, cur_cwd)
                    if res:
                        targets.append(res)
        elif verb in ("curl", "wget"):
            out_flags = {"-o", "--output", "-O", "--output-document"}
            for i, tok in enumerate(seg[1:], start=1):
                if tok in out_flags and i + 1 < len(seg):
                    res = _resolve_target_token(seg[i + 1], cur_cwd)
                    if res:
                        targets.append(res)
        elif verb in ("unzip", "tar"):
            dir_flags = {"-d", "-C"}
            for i, tok in enumerate(seg[1:], start=1):
                if tok in dir_flags and i + 1 < len(seg):
                    res = _resolve_target_token(seg[i + 1], cur_cwd)
                    if res:
                        targets.append(res)
    return targets



def _check_prod_paths_command(
    cmd: str,
    cmd_cwd: str,
    ws_path: str,
    prod_paths: list[str],
    dev_path: str,
    is_regia: bool,
    env_cfg: dict,
    artifact_dir: str,
    own_brain: str,
    handover_path: str,
    reg_lib,
) -> dict | None:
    if not prod_paths or not cmd:
        return None

    sanctioned, deny_res = _is_sanctioned_promote_or_rollback(
        cmd, cmd_cwd, is_regia, prod_paths, dev_path, env_cfg, reg_lib,
    )
    if deny_res:
        return deny_res
    if sanctioned:
        return None

    if _is_safe_internal_script_cmd(cmd, cwd=cmd_cwd):
        try:
            tokens = shlex.split(cmd)
        except ValueError:
            tokens = []
        for idx, tok in enumerate(tokens):
            if tok == "--out" and idx + 1 < len(tokens):
                pm = reg_lib.is_path_under_prod(tokens[idx + 1], prod_paths, workspace_root=cmd_cwd)
                if pm:
                    return {"decision": "deny", "reason": _prod_deny_reason(tokens[idx + 1], pm, dev_path, reg_lib)}
        return None

    if _is_strictly_readonly_for_prod(cmd):
        return None

    eff_cwd = _resolve_effective_cwd(cmd, cmd_cwd or ws_path)

    for target_p in _extract_extended_prod_targets(cmd, cmd_cwd, ws_path=ws_path):
        if _is_under_dir(target_p, artifact_dir) or _is_under_dir(target_p, own_brain):
            continue
        if handover_path and _same_resolved_path(target_p, handover_path, workspace_root=cmd_cwd):
            continue
        pm = reg_lib.is_path_under_prod(target_p, prod_paths, workspace_root=cmd_cwd)
        if pm:
            return {"decision": "deny", "reason": _prod_deny_reason(os.path.basename(target_p) or target_p, pm, dev_path, reg_lib)}

    mutative_git_ops = {
        "commit", "push", "merge", "rebase", "checkout", "restore", "reset",
        "clean", "stash", "switch", "pull", "cherry-pick", "apply", "am", "rm", "mv", "add", "tag",
    }
    try:
        cmd_tokens = shlex.split(cmd)
    except ValueError:
        cmd_tokens = cmd.split()
    for idx, tok in enumerate(cmd_tokens):
        if os.path.basename(tok).lower() == "git":
            git_c_dir = ""
            subcmd = ""
            branch_mut = False
            j = idx + 1
            while j < len(cmd_tokens):
                gt = cmd_tokens[j]
                if gt in (";", "&&", "||", "|"):
                    break
                if gt == "-C" and j + 1 < len(cmd_tokens):
                    git_c_dir = cmd_tokens[j + 1]
                    j += 2
                    continue
                if gt.startswith("-") and not subcmd:
                    j += 1
                    continue
                if not subcmd:
                    subcmd = gt.lower()
                elif subcmd == "branch" and gt in ("-d", "-D", "-m", "-M"):
                    branch_mut = True
                j += 1
            if subcmd in mutative_git_ops or branch_mut:
                repo_target = git_c_dir or eff_cwd
                if repo_target:
                    pm = reg_lib.is_path_under_prod(repo_target, prod_paths, workspace_root=cmd_cwd)
                    if pm:
                        return {"decision": "deny", "reason": _prod_deny_reason("git", pm, dev_path, reg_lib)}

    if DEPLOY_CMD_RX.search(QUOTED_STRINGS_RX.sub(" ", cmd)) or (detect_deploy_command(cmd) or {}).get("is_cloud_deploy"):
        if eff_cwd:
            pm = reg_lib.is_path_under_prod(eff_cwd, prod_paths, workspace_root=cmd_cwd)
            if pm:
                return {"decision": "deny", "reason": _prod_deny_reason("deploy", pm, dev_path, reg_lib)}

    if INLINE_SCRIPT_EXEC_RX.search(cmd):
        if eff_cwd:
            pm = reg_lib.is_path_under_prod(eff_cwd, prod_paths, workspace_root=cmd_cwd)
            if pm:
                return {"decision": "deny", "reason": _prod_deny_reason("inline script", pm, dev_path, reg_lib)}
        norm_prods = [reg_lib.normalize_path(p, base_dir=cmd_cwd) for p in prod_paths if str(p or "").strip()]
        for np in norm_prods:
            if np and (np in cmd or (os.path.basename(np) and f"/{os.path.basename(np)}" in cmd)):
                return {"decision": "deny", "reason": _prod_deny_reason(np, np, dev_path, reg_lib)}
        for tok in cmd_tokens:
            if "/" in tok or tok.startswith("~"):
                pm = reg_lib.is_path_under_prod(tok, prod_paths, workspace_root=cmd_cwd)
                if pm:
                    return {"decision": "deny", "reason": _prod_deny_reason(tok, pm, dev_path, reg_lib)}

    return None



def _scan_write_payload_for_secrets(args: dict) -> str | None:
    """Scans write_file/edit_file text payloads for literal secret keys or private key blocks."""
    chunks: list[str] = []
    for key in ("Content", "content", "Replacement", "replacement"):
        val = args.get(key)
        if isinstance(val, str) and val:
            chunks.append(val)
    edits = args.get("Edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict) and isinstance(item.get("Replacement"), str):
                chunks.append(item["Replacement"])
    if not chunks:
        return None
    joined = "\n".join(chunks)
    for rule_name, rx in CHILD_SECRET_PATTERNS:
        if rx.search(joined):
            return rule_name
    return None



def _extract_shell_secret_read_targets(cmd: str, cwd: str, ws_path: str, reg_lib) -> list[str]:
    """Detects shell read commands or file arguments pointing at .env*, keys, or credentials JSON."""
    if _is_safe_internal_script_cmd(cmd, cwd=cwd):
        return []
    hits: list[str] = []
    eff_cwd = cwd or ws_path
    for seg in _split_shell_segments(cmd):
        if not seg:
            continue
        verb = os.path.basename(seg[0]).lower()
        if verb == "cd" and len(seg) >= 2:
            nxt = _resolve_target_token(seg[1], eff_cwd)
            if nxt:
                eff_cwd = nxt
            continue
        for tok in seg[1:]:
            if tok.startswith("-") or tok.startswith("$"):
                continue
            cand = tok.strip().strip("'\"")
            if not cand:
                continue
            blocked, _ = reg_lib.is_secret_file_path(cand, eff_cwd or ws_path or None)
            if blocked:
                hits.append(cand)
    return hits



def _is_director_forbidden_spawn_cmd(cmd: str) -> bool:
    """Detects 'god_mode.py spawn' or 'god_mode.py spawn-child' across shell segments."""
    if not cmd:
        return False
    for seg in _split_shell_segments(cmd):
        for idx, tok in enumerate(seg):
            base = os.path.basename(tok.replace("\\", "/")).lower()
            if base == "god_mode.py":
                j = idx + 1
                while j < len(seg) and seg[j].startswith("-"):
                    j += 1
                if j < len(seg) and seg[j].strip().lower() in ("spawn", "spawn-child"):
                    return True
    return False


def _is_safe_local_launchctl_segment(seg: list[str]) -> bool:
    """Allows 'launchctl kickstart [-k] gui/<uid_or_var>/<service>' (local macOS LaunchAgent), blocking system/."""
    if not seg or _normalize_cli_binary_name(seg[0]) != "launchctl":
        return False
    rest = seg[1:]
    if any(t.lower().startswith("system/") or "/launchdaemons" in t.lower() for t in rest):
        return False
    non_flags = [t for t in rest if not t.startswith("-")]
    flags = [t for t in rest if t.startswith("-")]
    if len(non_flags) == 1 and non_flags[0].lower() == "list" and not flags:
        return True
    if len(non_flags) == 2 and non_flags[0].lower() == "kickstart":
        if any(f not in ("-k", "-p", "-kp", "-pk") for f in flags):
            return False
        target = non_flags[1]
        if target.startswith("gui/") and target.count("/") >= 2 and ".." not in target:
            return True
    return False


def _is_safe_local_docker_segment(seg: list[str]) -> bool:
    """Allows local 'docker build ...' and 'docker compose up/down/ps/logs/build ...'."""
    if not seg or _normalize_cli_binary_name(seg[0]) != "docker":
        return False
    pos = [t.lower() for t in seg[1:] if not t.startswith("-")]
    if not pos:
        return False
    if pos[0] == "build":
        return True
    if pos[0] == "compose" and len(pos) >= 2 and pos[1] in ("up", "down", "ps", "logs", "build", "config", "version"):
        return True
    return False


def should_preserve_integration_verified(
    cmd: str,
    cwd: str = "",
    artifact_dir: str = "",
    own_brain: str = "",
    runtime_dir: str = "",
    extra_safe_prefixes: tuple[str, ...] = (),
) -> bool:
    """
    Returns True when a run_command call executed by an Orchestrator after verify-integration
    does NOT modify working-tree source files (e.g. update_status_bar.py, git add <files>,
    git status/diff/log, git commit/push, deploy commands, tests/linters).
    """
    if not cmd:
        return True
    if any(cmd.startswith(pfx) for pfx in (extra_safe_prefixes or ())):
        return True
    if _is_safe_internal_script_cmd(cmd, cwd=cwd):
        return True
    for sub_cmd in extract_command_substitutions(cmd, max_depth=1):
        if not should_preserve_integration_verified(
            sub_cmd,
            cwd=cwd,
            artifact_dir=artifact_dir,
            own_brain=own_brain,
            runtime_dir=runtime_dir,
            extra_safe_prefixes=extra_safe_prefixes,
        ):
            return False

    # Any shell redirect/tee/rm/mv/cp writing to a non-temp repo path invalidates verification
    for wt in _extract_extended_prod_targets(cmd, cwd, ws_path=cwd):
        if (
            (artifact_dir and _is_under_dir(wt, artifact_dir))
            or (own_brain and _is_under_dir(wt, own_brain))
            or (runtime_dir and _is_under_dir(wt, runtime_dir))
            or _is_safe_temp_target(wt)
        ):
            continue
        return False

    if detect_deploy_command(cmd, cwd=cwd) is not None:
        return True

    safe_git_post_verify = {
        "status", "diff", "log", "show", "branch", "rev-parse", "ls-files",
        "blame", "grep", "describe", "remote", "tag", "add", "commit", "push",
    }
    for raw_seg in _split_shell_segments(cmd):
        if not raw_seg:
            continue
        rv = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
        if rv in ("cd", "pushd"):
            continue
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        if _is_non_mutating_inspection_segment(seg):
            continue
        verb = _normalize_cli_binary_name(seg[0])
        rest = seg[1:]
        if verb == "git":
            gsub, gargs, _ = _extract_git_subcommand_and_args(seg, cwd)
            if gsub == "branch" and any(a in ("-d", "-D", "-m", "-M") for a in gargs):
                return False
            if gsub in safe_git_post_verify:
                continue
            return False
        if verb in ("npm", "pnpm", "yarn"):
            p_pos = [t.lower() for t in _extract_positional_args(rest, _PKG_MGR_VALUE_FLAGS)]
            if p_pos[:1] == ["test"] or (len(p_pos) >= 2 and p_pos[0] == "run" and p_pos[1] in ("build", "preview", "lint", "typecheck", "test")):
                continue
            return False
        if verb in ("pytest", "tsc", "playwright"):
            continue
        if verb == "firebase":
            fb_pos = [t.lower() for t in _extract_positional_args(rest, _FIREBASE_VALUE_FLAGS)]
            if fb_pos and fb_pos[0] in ("projects:list", "hosting:channel:list", "apps:list", "login:list"):
                continue
            return False
        if verb == "gcloud" and _match_gcloud_mutating(rest) is None:
            continue
        return False
    return True


def _is_verified_safe_child_shell(cmd: str, cwd: str, ws_path: str, owned: list[str], artifact_dir: str, own_brain: str, handover_path: str) -> bool:
    """Returns False (escalating to native 'force_ask') only on genuinely indirect/grey child shell commands."""
    no_single_quotes = re.sub(r"'[^']*'", " ", cmd)
    # Allow harmless $(id -u) ONLY inside gui/$(id -u)/<service> for local macOS LaunchAgent kickstart
    sanitized_for_subshell = re.sub(r"gui/\$\(id\s+-u\)/[A-Za-z0-9_.-]+", "gui/UID/svc", no_single_quotes)
    if "`" in sanitized_for_subshell or "$(" in sanitized_for_subshell:
        return False
    if INLINE_SCRIPT_EXEC_RX.search(cmd) or GREY_CHILD_CMD_RX.search(_strip_quoted_args(cmd)):
        return False

    segments = _split_shell_segments(HARMLESS_FD_REDIRECT_RX.sub(" ", sanitized_for_subshell))
    for raw_seg in segments:
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        v = _normalize_cli_binary_name(seg[0])
        if v == "docker" and not _is_safe_local_docker_segment(seg):
            return False
        if v == "launchctl" and not _is_safe_local_launchctl_segment(seg):
            return False

    if _is_strictly_readonly_for_prod(cmd):
        return True

    # If owned_paths is set, verify direct script invocations (python/node/sh <script>) stay in allowed scopes
    if owned:
        cur_cwd = cwd or ws_path
        home_gemini_cfg = os.path.realpath(os.path.expanduser("~/.gemini/config"))
        script_runners = {"python", "python3", "node", "bash", "sh", "zsh"}
        safe_check_scripts = {"update_status_bar.py", "pre_deploy_check.py", "reality_census_local.py", "security_audit.py", "god_mode.py"}
        for seg in segments:
            if not seg:
                continue
            verb = os.path.basename(seg[0]).lower()
            if verb in ("cd", "pushd") and len(seg) >= 2:
                nxt = _resolve_target_token(seg[1], cur_cwd)
                if nxt:
                    cur_cwd = nxt
                continue
            if _is_shell_syntax_check(verb, seg[1:]):
                continue
            if verb in script_runners or verb.startswith("python3."):
                idx = 1
                while idx < len(seg) and seg[idx].startswith("-"):
                    if seg[idx] == "-m":
                        idx = len(seg)
                        break
                    idx += 1
                if idx < len(seg):
                    s_base = os.path.basename(seg[idx].replace("\\", "/")).lower()
                    if s_base in safe_check_scripts:
                        continue
                    starget = _resolve_target_token(seg[idx], cur_cwd)
                    if starget and ws_path and _is_under_dir(starget, ws_path):
                        in_allowed = (
                            _is_under_dir(starget, artifact_dir)
                            or _is_under_dir(starget, own_brain)
                            or _is_under_dir(starget, home_gemini_cfg)
                            or _is_safe_temp_target(starget)
                            or (handover_path and _same_resolved_path(starget, handover_path, workspace_root=ws_path))
                            or any(_is_under_dir(starget, op, workspace_root=ws_path) for op in owned)
                        )
                        if not in_allowed:
                            return False
    return True

