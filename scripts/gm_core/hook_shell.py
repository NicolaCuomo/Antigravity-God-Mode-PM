#!/usr/bin/env python3
"""Shell parsing, prod_paths perimeter, secret read/write detection, and safe command classifiers."""

import ast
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


_GIT_GLOBAL_OPTS_RX = (
    r"(?:(?:"
    r"-[Cc](?:\s+\S+|\S+)"
    r"|--(?:git-dir|work-tree|namespace|super-prefix|config-env|attr-source)(?:=\S+|\s+\S+)"
    r"|--exec-path(?:=\S+)?"
    r"|-[pP]\b"
    r"|--(?:no-pager|paginate|bare|no-replace-objects|literal-pathspecs|glob-pathspecs|noglob-pathspecs|icase-pathspecs|no-optional-locks|no-lazy-fetch|no-advice|html-path|man-path|info-path)\b"
    r")\s+)*"
)

FORBIDDEN_CHILD_GIT_SUBCMDS = frozenset({
    "commit", "push", "merge", "rebase", "checkout", "restore", "reset", "clean", "stash", "switch",
})
REGIA_GATED_GIT_SUBCMDS = frozenset({"commit", "push"})

FORBIDDEN_CHILD_GIT_DEPLOY_RX = re.compile(
    r"(?:^|[;&|({\s])(?:"
    r"git\s+" + _GIT_GLOBAL_OPTS_RX + r"(?:commit|push|merge|rebase|checkout|restore|reset|clean|stash|switch)"
    r"|firebase\s+deploy"
    r"|gcloud\s+run\s+deploy"
    r"|wrangler\s+deploy"
    r"|vercel\s+(?:deploy|--prod)"
    r")\b",
    re.IGNORECASE,
)

REGIA_COMMIT_DEPLOY_RX = re.compile(
    r"(?:^|[;&|({\s])(?:"
    r"git\s+" + _GIT_GLOBAL_OPTS_RX + r"(?:commit|push)"
    r"|firebase\s+deploy"
    r"|gcloud\s+run\s+deploy"
    r"|wrangler\s+deploy"
    r"|vercel\s+(?:deploy|--prod)"
    r")\b",
    re.IGNORECASE,
)

SAFE_READONLY_CMD_RX = re.compile(
    r"^\s*(?:"
    r"git\s+" + _GIT_GLOBAL_OPTS_RX + r"(?:status|diff|log|show|branch|rev-parse|ls-files)"
    r"|ls|cat|head|tail|wc|pwd|which|echo|grep|rg|find|stat"
    r"|pytest|(?:python3?(?:\.exe)?|py(?:\.exe)?(?:\s+-3(?:\.\d+)?)?)\s+(?:-B\s+)?(?:-m\s+(?:pytest|py_compile|unittest)|(?:[^\s]+[/\\])?security_audit\.py)"
    r"|npm\s+(?:run\s+(?:build|lint|typecheck|test)|test)|npx\s+tsc"
    r")\b",
    re.IGNORECASE,
)

MUTATIVE_GIT_SUBCMD_RX = re.compile(
    r"(?:^|[;&|({\s])git\s+" + _GIT_GLOBAL_OPTS_RX
    + r"(?:commit|push|merge|rebase|checkout|restore|reset|clean|stash|switch|pull|cherry-pick|apply|am|rm|mv|add|tag)\b"
    r"|(?:^|[;&|({\s])git\s+" + _GIT_GLOBAL_OPTS_RX + r"branch\s+-[dDmM]\b",
    re.IGNORECASE,
)
EXTENDED_PROD_MUTATE_CMD_RX = re.compile(
    r"(?:^|[;&|({])\s*(?:touch|mkdir|rmdir|ln|chmod|chown|install|truncate|rsync)\s+(.+?)(?:[;&|)}]|$)",
    re.IGNORECASE,
)
INLINE_SCRIPT_EXEC_RX = re.compile(
    r"(?:^|[;&|({\s])(?:(?:python3?(?:\.\d+)?(?:\.exe)?|py(?:\.exe)?)\s+(?:[^\s;&|()]*\s+)*-c\b|(?:ba|z)?sh\s+(?:-[a-zA-Z]+\s+)*-c\b|node(?:\.exe)?\s+(?:--eval|-e|-p|--print)\b|perl\s+-[ep]\b|ruby\s+-e\b|sed\s+-i\b|find\b.+-(?:delete|exec|execdir|ok|okdir)\b)",
    re.IGNORECASE,
)
DEPLOY_CMD_RX = re.compile(
    r"(?:^|[;&|({\s])(?:firebase\s+deploy|gcloud\s+run\s+deploy|wrangler\s+deploy|vercel\s+(?:deploy|--prod))\b",
    re.IGNORECASE,
)
ENTITY_LIVE_DEPLOY_RX = re.compile(
    r"(?:^|[;&|({\s])(?:"
    r"firebase\s+deploy\b"
    r"|gcloud\s+(?:run|functions)\s+deploy\b"
    r"|npm\s+publish\b"
    r"|vercel\b[^;&|)]*\s--prod(?=\s|$|[;&|)}])"
    r"|netlify\s+deploy\b[^;&|)]*\s--prod(?=\s|$|[;&|)}])"
    r")",
    re.IGNORECASE,
)

QUOTED_STRINGS_RX = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
HARMLESS_FD_REDIRECT_RX = re.compile(
    r"(?:^|\s)(?:[0-2]?>&[0-2]|(?:[0-2]|&)?>{1,2}\s*/dev/null)(?=\s|$|[;&|)}])"
)
SHELL_CHAINING_RX = re.compile(r"[;&|`<>()]|\$\(")
SHELL_REDIRECT_TARGET_RX = re.compile(r"(?:^|\s)(?:[0-2]|&)?>{1,2}\s*([^\s;&|)}]+)")
SHELL_TEE_TARGET_RX = re.compile(r"\btee\s+(?:-a\s+)?([^\s;&|)}]+)")
SHELL_MUTATE_CMD_RX = re.compile(r"(?:^|[;&|({])\s*(?:rm|mv|cp)\s+(.+?)(?:[;&|)}]|$)")
SHELL_CD_RX = re.compile(r"(?:^|[;&|({])\s*cd\s+([^\s;&|)}]+)")

CHILD_SECRET_PATTERNS = [
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP |DSA )?PRIVATE KEY-----")),
    ("openai_or_sk_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{25,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
]
GREY_CHILD_CMD_RX = re.compile(
    r"(?:^|[;&|({\s])(?:"
    r"npm\s+(?:install|i|ci|add|uninstall|update)"
    r"|pnpm\s+(?:install|i|add|remove|dlx)"
    r"|yarn\s+(?:add|install|remove|dlx)"
    r"|pip3?\s+install|uv\s+(?:pip|run|tool)"
    r"|brew\s+(?:install|upgrade|uninstall)|cargo\s+install"
    r"|curl|wget|kubectl|sudo|eval|chmod|chown|ln|rsync"
    r")\b",
    re.IGNORECASE,
)
READONLY_XARGS_VERBS = frozenset({
    "grep", "rg", "egrep", "fgrep", "cat", "head", "tail", "wc", "ls", "stat", "file",
})
_XARGS_ARG_FLAGS = frozenset({
    "-I", "-J", "-L", "-n", "-P", "-s", "-E", "-d", "-a", "-R", "-S",
    "--arg-file", "--delimiter", "--eof", "--max-args", "--max-lines",
    "--max-procs", "--max-chars", "--replace",
})
_XARGS_NOARG_FLAGS = frozenset({
    "-0", "-r", "-t", "-x", "-o",
    "--null", "--no-run-if-empty", "--verbose", "--exit", "--open-tty",
})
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
    Recursively extracts all $(...), `...`, and unquoted <(...) / >(...) command/process
    substitutions that bash/zsh expands (both unquoted and inside double quotes "...",
    NEVER inside single quotes '...').
    """
    s = str(cmd or "")
    if not s or max_depth <= 0 or ("$(" not in s and "`" not in s and "<(" not in s and ">(" not in s):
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
        if not in_double and ch in ("<", ">") and i + 1 < n and s[i + 1] == "(" and not (i > 0 and s[i - 1] == ch):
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


def _strip_single_quoted_literals(cmd: str) -> tuple[str, bool]:
    """
    Replaces single-quoted literals ('...') with spaces while tracking double quotes ("...")
    and backslash escapes accurately so "'" inside double quotes NEVER swallows text.
    Returns (sanitized_string, quotes_balanced).
    """
    s = str(cmd or "")
    out: list[str] = []
    n = len(s)
    i = 0
    in_double = False
    while i < n:
        ch = s[i]
        if ch == "\\":
            if i + 1 < n:
                out.append(ch)
                out.append(s[i + 1])
                i += 2
                continue
            return "".join(out), False
        if ch == "'" and not in_double:
            i += 1
            closed = False
            while i < n:
                if s[i] == "'":
                    closed = True
                    i += 1
                    break
                i += 1
            if not closed:
                return "".join(out), False
            out.append(" ")
            continue
        if ch == '"':
            in_double = not in_double
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out), (not in_double)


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
    if rx is FORBIDDEN_CHILD_GIT_DEPLOY_RX and _has_git_subcommand(cmd, FORBIDDEN_CHILD_GIT_SUBCMDS):
        return True
    if rx is REGIA_COMMIT_DEPLOY_RX and _has_git_subcommand(cmd, REGIA_GATED_GIT_SUBCMDS):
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
        tokens = _split_cmd_tokens(cmd)
    except ValueError:
        return False
    if len(tokens) < 2:
        return False
    if not _is_python_exe(tokens[0]):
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
    for install_dir in (
        "~/.gemini/config/plugins/antigravity-god-mode-pm/scripts",
        "~/.gemini/config/skills/god-mode/scripts",
    ):
        exp_dir = os.path.expanduser(install_dir)
        for sname in ("update_status_bar.py", "god_mode.py", "reality_census_local.py"):
            allowed_scripts.add(os.path.realpath(os.path.join(exp_dir, sname)))
    if script_real not in allowed_scripts:
        return False
    # Child chats should not disable global hooks directly via CLI
    if os.path.basename(script_real).lower() == "god_mode.py" and idx + 1 < len(tokens):
        if tokens[idx + 1] == "disable":
            return False
    return True



def _extract_shell_write_targets(cmd: str, cwd: str, ws_path: str = "", _depth: int = 0) -> list[str]:
    """Extracts explicit unquoted redirect/tee/rm/mv/cp targets while respecting POSIX quotes and subshell cd scope."""
    if not cmd or _depth > 4:
        return []
    base_cwd = (cwd or ws_path or "").strip()
    raw_pairs: list[tuple[str, str]] = []

    for raw_seg, seg_cwd, seg_subs, _redir_in, redir_out in _iter_shell_segments_scoped(cmd, base_cwd):
        for sub_cmd in seg_subs:
            for sub_t in _extract_shell_write_targets(sub_cmd, seg_cwd, ws_path=ws_path, _depth=_depth + 1):
                raw_pairs.append((sub_t, seg_cwd))
        for rt in redir_out:
            if rt and not rt.startswith("&"):
                raw_pairs.append((rt, seg_cwd))
        if not raw_seg:
            continue
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        verb = _normalize_cli_binary_name(seg[0])
        if verb in ("bash", "sh", "zsh") and not _is_shell_syntax_check(verb, seg[1:]):
            for i, tok in enumerate(seg[1:]):
                if tok == "-c" and i + 1 < len(seg[1:]):
                    for sub_t in _extract_shell_write_targets(seg[1:][i + 1], seg_cwd, ws_path=ws_path, _depth=_depth + 1):
                        raw_pairs.append((sub_t, seg_cwd))
                    break
        elif verb == "tee":
            for tok in seg[1:]:
                if tok and not tok.startswith("-"):
                    raw_pairs.append((tok, seg_cwd))
        elif verb in ("rm", "mv", "cp"):
            non_flags = [tok for tok in seg[1:] if not tok.startswith("-")]
            if non_flags:
                if verb == "rm":
                    for tok in non_flags:
                        raw_pairs.append((tok, seg_cwd))
                elif len(non_flags) >= 2:
                    raw_pairs.append((non_flags[-1], seg_cwd))

    resolved: list[str] = []
    for raw_t, eff_cwd in raw_pairs:
        clean_t = raw_t.strip().strip("'\"")
        if not clean_t or clean_t == "/dev/null" or clean_t.startswith("$"):
            continue
        if os.path.isabs(clean_t) or clean_t.startswith("~"):
            abs_t = os.path.normpath(os.path.realpath(os.path.expanduser(clean_t)))
        elif eff_cwd:
            abs_t = os.path.normpath(os.path.realpath(os.path.join(eff_cwd, clean_t)))
        else:
            continue
        if ws_path and _is_under_dir(abs_t, ws_path):
            resolved.append(abs_t)
            continue
        if _is_safe_temp_target(clean_t) or _is_safe_temp_target(abs_t):
            continue
        resolved.append(abs_t)
    return resolved



def _check_regia_commit_gate(
    reg: dict,
    node: dict,
    cmd: str,
    *,
    cwd: str = "",
    prod_paths: list[str] | None = None,
    staging_path: str = "",
) -> dict | None:
    """Blocks git commit/push, cloud deploy, and prod promote in Orchestrator while coding child chats remain open or unverified."""
    root_id = node.get("root_chat_id") or node["chat_id"]
    tree = (reg.get("trees") or {}).get(root_id) or {}
    env_cfg = tree.get("environments") if isinstance(tree.get("environments"), dict) else {}
    eff_prod_paths = prod_paths if prod_paths is not None else list(tree.get("prod_paths") or env_cfg.get("prod_paths") or [])
    eff_staging = staging_path or str(env_cfg.get("staging_path") or "").strip()
    eff_cwd = cwd or str(node.get("workspace_path") or tree.get("workspace_path") or "").strip()

    deploy_hits = detect_all_deploy_commands(
        cmd,
        cwd=eff_cwd,
        prod_paths=eff_prod_paths,
        staging_path=eff_staging,
    )
    is_deploy_or_prod_promote = any(
        bool(d.get("is_cloud_deploy") or d.get("kind") == "god_mode_promote")
        for d in deploy_hits
    )
    if not _matches_commit_or_deploy(REGIA_COMMIT_DEPLOY_RX, cmd) and not is_deploy_or_prod_promote:
        return None
    reg_lib = _get_reg_lib()
    coding_children = [
        n for n in (reg.get("nodes") or {}).values()
        if n.get("root_chat_id") == root_id
        and str(n.get("role") or "").strip().lower() not in (
            "regia", "orchestrator", "orch", "release_regia", "rilasci", "release", "director", "direttore"
        )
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
    for ext in (".exe", ".cmd", ".bat"):
        if base.endswith(ext) and len(base) > len(ext):
            base = base[: -len(ext)]
            break
    if "@" in base and not base.startswith("@"):
        base = base.split("@", 1)[0]
    if base == "firebase-tools":
        return "firebase"
    if base == "netlify-cli":
        return "netlify"
    return base


def _is_python_exe(raw_tok: str) -> bool:
    base = _normalize_cli_binary_name(raw_tok)
    return base in ("python", "python3", "py") or base.startswith("python3.")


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
        if tok in ("{", "}", "then", "do", "else", "elif", "!"):
            idx += 1
            continue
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


_GIT_GLOBAL_VALUE_FLAGS = frozenset({
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source",
})


def _extract_git_subcommand_and_args(seg: list[str], cur_cwd: str = "") -> tuple[str, list[str], str]:
    """Parses a 'git' token list into (subcommand, subcmd_args, effective_git_dir) across any global Git flags."""
    eff_dir = cur_cwd
    i = 1
    while i < len(seg):
        tok = seg[i]
        if tok == "--":
            i += 1
            break
        if tok == "-C" and i + 1 < len(seg):
            eff_dir = _resolve_dir_token(seg[i + 1], eff_dir)
            i += 2
            continue
        if tok.startswith("-C") and len(tok) > 2:
            eff_dir = _resolve_dir_token(tok[2:], eff_dir)
            i += 1
            continue
        if tok in _GIT_GLOBAL_VALUE_FLAGS and i + 1 < len(seg):
            if tok == "--work-tree":
                eff_dir = _resolve_dir_token(seg[i + 1], eff_dir)
            elif tok == "--git-dir":
                gd = _resolve_dir_token(seg[i + 1], eff_dir)
                if gd and os.path.basename(gd) == ".git":
                    eff_dir = os.path.dirname(gd)
            i += 2
            continue
        if tok.startswith("--work-tree="):
            eff_dir = _resolve_dir_token(tok.split("=", 1)[1], eff_dir)
            i += 1
            continue
        if tok.startswith("--git-dir="):
            gd = _resolve_dir_token(tok.split("=", 1)[1], eff_dir)
            if gd and os.path.basename(gd) == ".git":
                eff_dir = os.path.dirname(gd)
            i += 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok.lower(), seg[i + 1:], eff_dir
    if i < len(seg) and not seg[i].startswith("-"):
        return seg[i].lower(), seg[i + 1:], eff_dir
    return "", [], eff_dir


def _has_git_subcommand(cmd: str, target_subcmds: frozenset[str], _depth: int = 0) -> bool:
    """Detects target Git subcommands across arbitrary global Git flags, wrappers, subshells, and bash -c."""
    if not cmd or _depth > 4:
        return False
    for raw_seg, _seg_cwd, seg_subs, _rin, _rout in _iter_shell_segments_scoped(cmd, ""):
        for sub_cmd in seg_subs:
            if _has_git_subcommand(sub_cmd, target_subcmds, _depth=_depth + 1):
                return True
        if not raw_seg:
            continue
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        verb = _normalize_cli_binary_name(seg[0])
        if verb in ("bash", "sh", "zsh") and not _is_shell_syntax_check(verb, seg[1:]):
            for i, tok in enumerate(seg[1:]):
                if tok == "-c" and i + 1 < len(seg[1:]):
                    if _has_git_subcommand(seg[1:][i + 1], target_subcmds, _depth=_depth + 1):
                        return True
                    break
        if verb != "git":
            continue
        subcmd, sub_args, _ = _extract_git_subcommand_and_args(seg)
        if not subcmd or any(t in ("--dry-run", "-n", "-h", "--help") for t in sub_args):
            continue
        if subcmd in target_subcmds:
            return True
    return False


def _strip_descriptive_flag_values(seg: list[str]) -> list[str]:
    """Removes descriptive text flag values (-m, --notes, --summary, --brief, etc.) after $() was already extracted."""
    if not seg:
        return []
    verb = _normalize_cli_binary_name(seg[0])
    is_git = verb == "git"
    git_sub = ""
    if is_git:
        git_sub, _, _ = _extract_git_subcommand_and_args(seg)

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
    if _is_python_exe(verb) and "-c" in rest:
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

    if _is_python_exe(verb):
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


def detect_all_deploy_commands(
    cmd: str,
    _depth: int = 0,
    *,
    cwd: str = "",
    prod_paths: list[str] | None = None,
    staging_path: str = "",
) -> list[dict]:
    """
    Collects ALL deploy invocations across command chains, (...) subshells, { ...; } brace groups,
    and $(...) / `...` substitutions while tracking cur_cwd strictly in real execution order
    (a $() in segment i inherits cur_cwd BEFORE segment i, never a cd from segment i+1;
    a cd inside (...) subshell never leaks to outer segments).
    """
    if not cmd or _depth > 4:
        return []

    hits: list[dict] = []
    for raw_seg, seg_base_cwd, seg_subs, _redir_in, _redir_out in _iter_shell_segments_scoped(cmd, cwd):
        # 1. Word expansions $(...) / `...` / <(...) evaluate BEFORE the segment command itself
        for sub_cmd in seg_subs:
            hits.extend(
                detect_all_deploy_commands(
                    sub_cmd,
                    _depth=_depth + 1,
                    cwd=seg_base_cwd,
                    prod_paths=prod_paths,
                    staging_path=staging_path,
                )
            )

        if not raw_seg:
            continue
        raw_verb = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
        if raw_verb in ("cd", "pushd"):
            continue

        seg_cwd = _extract_segment_dir_override(raw_seg, seg_base_cwd)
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
                hits.append(_hit(kind, is_cloud=True, allow_short_p=True))
            continue

        if verb == "gcloud":
            g_kind = _match_gcloud_mutating(rest)
            if g_kind:
                hits.append(_hit(g_kind, is_cloud=True))
            continue

        if verb == "docker":
            d_pos = [t.lower() for t in rest if not t.startswith("-")]
            if d_pos[:1] == ["push"] or d_pos[:2] == ["image", "push"]:
                hits.append(_hit("docker_push", is_cloud=True))
            continue

        if verb == "terraform":
            tf_pos = [t.lower() for t in rest if not t.startswith("-")]
            if tf_pos and tf_pos[0] in ("apply", "destroy"):
                hits.append(_hit(f"terraform_{tf_pos[0]}", is_cloud=True))
            continue

        if verb == "wrangler":
            w_pos = [t.lower() for t in rest if not t.startswith("-")]
            if w_pos and w_pos[0] in ("deploy", "publish"):
                hits.append(_hit("wrangler_deploy", is_cloud=True))
            continue

        if verb == "vercel":
            v_pos = [t.lower() for t in _extract_positional_args(rest, frozenset({"--cwd", "--project-dir", "--scope", "-S", "-t", "--token", "-A", "--local-config"}))]
            first_v = v_pos[0] if v_pos else ""
            if first_v == "deploy" or "--prod" in rest or (not first_v and not any(t in ("-v", "--version") for t in rest)) or (first_v and first_v not in _VERCEL_NON_DEPLOY_SUBCMDS):
                hits.append(_hit("vercel_deploy", is_cloud=True))
            continue

        if verb == "netlify":
            n_pos = [t.lower() for t in rest if not t.startswith("-")]
            if n_pos and n_pos[0] == "deploy":
                hits.append(_hit("netlify_deploy", is_cloud=True))
            continue

        if verb == "npm":
            npm_pos = [t.lower() for t in _extract_positional_args(rest, _PKG_MGR_VALUE_FLAGS)]
            s1 = npm_pos[0] if npm_pos else ""
            s2 = npm_pos[1] if len(npm_pos) > 1 else ""
            if s1 == "publish" or s1.startswith("deploy") or (s1 == "run" and s2.startswith("deploy")):
                hits.append(_hit("npm_run_deploy", is_cloud=True))
            continue

        if verb in ("pnpm", "yarn"):
            pm_pos = [t.lower() for t in _extract_positional_args(rest, _PKG_MGR_VALUE_FLAGS)]
            s1 = pm_pos[0] if pm_pos else ""
            s2 = pm_pos[1] if len(pm_pos) > 1 else ""
            if s1 == "publish" or s1.startswith("deploy") or (s1 == "run" and s2.startswith("deploy")):
                hits.append(_hit(f"{verb}_deploy", is_cloud=True))
            continue

        if verb == "make":
            m_pos = [t.lower() for t in _extract_positional_args(rest, frozenset({"-C", "--directory", "-f", "--file"}))]
            if any(t.startswith("deploy") for t in m_pos):
                hits.append(_hit("make_deploy", is_cloud=True))
            continue

        if verb == "launchctl":
            low_rest = [t.lower() for t in rest]
            if any(t.startswith("system/") or "/launchdaemons" in t for t in low_rest):
                hits.append(_hit("launchctl_system", is_cloud=True))
            continue

        if verb in ("source", ".") and rest:
            s_tok = rest[0]
            s_base = os.path.basename(s_tok.replace("\\", "/")).lower()
            if _DEPLOY_SHELL_SCRIPT_RX.match(s_base):
                hits.append(_hit("deploy_script", is_cloud=True, allow_short_p=True, eff_d=_refine_script_effective_dir(s_tok, seg_cwd)))
            continue

        if _DEPLOY_SCRIPT_NAME_RX.match(verb):
            hits.append(_hit("deploy_script", is_cloud=True, allow_short_p=True, eff_d=_refine_script_effective_dir(raw_cmd, seg_cwd)))
            continue

        if verb in ("bash", "sh", "zsh"):
            for i, tok in enumerate(rest):
                if tok == "-c" and i + 1 < len(rest):
                    hits.extend(
                        detect_all_deploy_commands(
                            rest[i + 1],
                            _depth=_depth + 1,
                            cwd=seg_cwd,
                            prod_paths=prod_paths,
                            staging_path=staging_path,
                        )
                    )
                    break
                if not tok.startswith("-"):
                    s_base = os.path.basename(tok.replace("\\", "/")).lower()
                    if _DEPLOY_SHELL_SCRIPT_RX.match(s_base):
                        eff_s = _refine_script_effective_dir(tok, seg_cwd)
                        hits.append({
                            "kind": "deploy_script",
                            "is_cloud_deploy": True,
                            "project_args": _extract_project_flags_from_tokens(rest[i + 1:], allow_short_p=True),
                            "effective_dir": eff_s,
                        })
                    break
            continue

        if verb in ("node", "nodejs", "bun"):
            for i, tok in enumerate(rest):
                if tok in ("-e", "--eval", "-p", "--print") and i + 1 < len(rest):
                    inl = _detect_inline_code_deploy(rest[i + 1])
                    if inl:
                        inl["effective_dir"] = seg_cwd
                        hits.append(inl)
                    break
            continue

        if _is_python_exe(verb):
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
                hits.append(inline_hit)
                continue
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
                        hits.append({
                            "kind": "god_mode_promote",
                            "is_cloud_deploy": False,
                            "project_args": [],
                            "effective_dir": tgt_abs or seg_cwd,
                            "target_dir": tgt_abs,
                        })
                elif _DEPLOY_PY_SCRIPT_RX.match(s_base):
                    eff_py = _refine_script_effective_dir(s_tok, seg_cwd)
                    hits.append({
                        "kind": "deploy_script",
                        "is_cloud_deploy": True,
                        "project_args": _extract_project_flags_from_tokens(rest[idx + 1:]),
                        "effective_dir": eff_py,
                    })
    return hits


def detect_deploy_command(
    cmd: str,
    _depth: int = 0,
    *,
    cwd: str = "",
    prod_paths: list[str] | None = None,
    staging_path: str = "",
) -> dict | None:
    """Detects the first cloud deploy, mutating cloud CLI, inline deploy one-liner, deploy script, or prod promote."""
    hits = detect_all_deploy_commands(
        cmd,
        _depth=_depth,
        cwd=cwd,
        prod_paths=prod_paths,
        staging_path=staging_path,
    )
    return hits[0] if hits else None


def resolve_command_effective_dir(cmd: str, base_cwd: str = "") -> str:
    """Resolves the effective target directory of a deploy/git command tracking cd (with subshell isolation), git -C, npm --prefix, --project-dir."""
    if not cmd:
        return str(base_cwd or "").strip()
    d_info = detect_deploy_command(cmd, cwd=base_cwd)
    if d_info and str(d_info.get("effective_dir") or "").strip():
        return str(d_info["effective_dir"]).strip()
    last_override = str(base_cwd or "").strip()
    for raw_seg, seg_cwd, _subs, _rin, _rout in _iter_shell_segments_scoped(cmd, base_cwd):
        if not raw_seg:
            continue
        v = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
        if v in ("cd", "pushd") and len(raw_seg) >= 2:
            continue
        seg = _strip_wrapper_tokens(raw_seg)
        if seg and _normalize_cli_binary_name(seg[0]) == "git":
            _, _, last_override = _extract_git_subcommand_and_args(seg, seg_cwd)
        else:
            last_override = _extract_segment_dir_override(raw_seg, seg_cwd)
    return last_override or _resolve_effective_cwd(cmd, base_cwd)


def extract_explicit_project_targets(cmd: str) -> set[str]:
    """Extracts ONLY explicit --project / -P flags passed on the command line (or inside command substitutions)."""
    targets: set[str] = set()
    if not cmd:
        return targets
    for d_info in detect_all_deploy_commands(cmd):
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


def extract_blanket_git_add_dirs(cmd: str, cwd: str = "", _depth: int = 0) -> list[str]:
    """Returns effective git directories for all blanket git add / git commit -a invocations in cmd."""
    if not cmd or _depth > 3:
        return []
    hits: list[str] = []
    for raw_seg, seg_cwd, seg_subs, _rin, _rout in _iter_shell_segments_scoped(cmd, cwd):
        for sub_cmd in seg_subs:
            hits.extend(extract_blanket_git_add_dirs(sub_cmd, cwd=seg_cwd, _depth=_depth + 1))
        if not raw_seg:
            continue
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        verb = _normalize_cli_binary_name(seg[0])
        if verb in ("bash", "sh", "zsh") and not _is_shell_syntax_check(verb, seg[1:]):
            for i, tok in enumerate(seg[1:]):
                if tok == "-c" and i + 1 < len(seg[1:]):
                    hits.extend(extract_blanket_git_add_dirs(seg[1:][i + 1], cwd=seg_cwd, _depth=_depth + 1))
                    break
        if verb != "git":
            continue
        subcmd, sub_args, git_dir = _extract_git_subcommand_and_args(seg, seg_cwd)
        eff_gd = git_dir or seg_cwd or ""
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
                        hits.append(eff_gd)
                        break
                    if tok in ("--chmod", "--pathspec-from-file") and j + 1 < len(sub_args):
                        j += 2
                        continue
                    if tok.startswith("-") and not tok.startswith("--"):
                        flags_str = tok[1:]
                        if "A" in flags_str or "u" in flags_str:
                            hits.append(eff_gd)
                            break
                        j += 1
                        continue
                    if tok.startswith("--"):
                        j += 1
                        continue
                if tok in (".", "./", "*", ":/", ":/*"):
                    hits.append(eff_gd)
                    break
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
                        hits.append(eff_gd)
                        break
                    if tok in value_flags:
                        j += 2 if (j + 1 < len(sub_args)) else 1
                        continue
                    if tok.startswith("--"):
                        j += 1
                        continue
                    if tok.startswith("-"):
                        chars = tok[1:]
                        consume_next = False
                        matched_all = False
                        for pos_idx, ch in enumerate(chars):
                            if ch == "a":
                                hits.append(eff_gd)
                                matched_all = True
                                break
                            if ch in ("m", "F", "c", "C", "t", "u", "S"):
                                if pos_idx == len(chars) - 1 and ch in ("m", "F", "c", "C", "t"):
                                    consume_next = True
                                break
                        if matched_all:
                            break
                        j += 2 if (consume_next and j + 1 < len(sub_args)) else 1
                        continue
                if tok in (".", "./", "*", ":/", ":/*"):
                    hits.append(eff_gd)
                    break
                j += 1
    return hits


def detect_blanket_git_add(cmd: str, _depth: int = 0) -> bool:
    """
    Token-exact detector for blanket staging/commit in Release Regia repos:
    - git add . / -A / --all / * / -u / --update
    - git commit -a / -am / -sam / --all / -o . / .
    Never blocks explicit paths like 'git add ./config.py' or 'git add tests/test_*.py' or 'git commit -m "... -a"'.
    """
    return bool(extract_blanket_git_add_dirs(cmd, _depth=_depth))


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


def detect_all_destructive_or_prod_git(cmd: str, cwd: str = "", _depth: int = 0) -> list[dict]:
    """
    Collects ALL destructive Git commands (git reset --hard, git push --force/-f/--force-with-lease)
    and git push targeting production branches (main, master, prod, production) in real execution order.
    """
    if not cmd or _depth > 3:
        return []
    hits: list[dict] = []
    for raw_seg, seg_cwd, seg_subs, _rin, _rout in _iter_shell_segments_scoped(cmd, cwd):
        for sub_cmd in seg_subs:
            hits.extend(detect_all_destructive_or_prod_git(sub_cmd, cwd=seg_cwd, _depth=_depth + 1))
        if not raw_seg:
            continue
        rv = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
        if rv in ("cd", "pushd"):
            continue
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        verb = _normalize_cli_binary_name(seg[0])
        if verb in ("bash", "sh", "zsh") and not _is_shell_syntax_check(verb, seg[1:]):
            for i, tok in enumerate(seg[1:]):
                if tok == "-c" and i + 1 < len(seg[1:]):
                    hits.extend(detect_all_destructive_or_prod_git(seg[1:][i + 1], cwd=seg_cwd, _depth=_depth + 1))
                    break
        if verb != "git":
            continue
        subcmd, sub_args, git_dir = _extract_git_subcommand_and_args(seg, seg_cwd)
        if any(t in ("--dry-run", "-n", "-h", "--help") for t in sub_args):
            continue
        if subcmd == "reset" and "--hard" in sub_args:
            hits.append({"kind": "git_reset_hard", "is_destructive": True, "effective_dir": git_dir})
            continue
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
                head_br = _read_git_head_branch_fast(git_dir).lower()
                if head_br:
                    target_branches.append(head_br)
            elif len(pos) == 1 and pos[0].lower() in PROD_GIT_BRANCHES:
                target_branches.append(pos[0].lower())

            prod_hits = sorted(set(target_branches) & PROD_GIT_BRANCHES)
            if is_force:
                hits.append({
                    "kind": "git_push_force",
                    "is_destructive": True,
                    "prod_branches": prod_hits,
                    "effective_dir": git_dir,
                })
            elif prod_hits:
                hits.append({
                    "kind": "git_push_prod_branch",
                    "is_destructive": False,
                    "prod_branches": prod_hits,
                    "effective_dir": git_dir,
                })
    return hits


def detect_destructive_or_prod_git(cmd: str, cwd: str = "", _depth: int = 0) -> dict | None:
    """
    Detects destructive Git commands (git reset --hard, git push --force/-f/--force-with-lease)
    and git push targeting production branches (main, master, prod, production).
    """
    hits = detect_all_destructive_or_prod_git(cmd, cwd=cwd, _depth=_depth)
    return hits[0] if hits else None


def extract_git_commit_context(cmd: str, base_cwd: str = "") -> dict | None:
    """
    If cmd contains a 'git commit' invocation, returns effective_dir, explicit git-add paths
    earlier in the same command chain, and explicit file pathspecs passed to git commit.
    """
    if not cmd:
        return None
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

    for raw_seg, seg_cwd, _subs, _rin, _rout in _iter_shell_segments_scoped(cmd, base_cwd):
        if not raw_seg:
            continue
        rv = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
        if rv in ("cd", "pushd"):
            continue
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg or _normalize_cli_binary_name(seg[0]) != "git":
            continue
        subcmd, sub_args, git_dir = _extract_git_subcommand_and_args(seg, seg_cwd)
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
            commit_dir = git_dir or seg_cwd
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
    """Resolves final outer-shell effective cwd, isolating any cd inside (...) POSIX subshells."""
    cwd_by_scope: dict[tuple[int, ...], str] = {(0,): str(base_cwd or "").strip()}
    for raw_seg, scope_path, _subs, _rin, _rout in _parse_shell_segments_scoped(cmd):
        if scope_path not in cwd_by_scope:
            p_cwd = cwd_by_scope[(0,)]
            for k in range(len(scope_path) - 1, 0, -1):
                pfx = scope_path[:k]
                if pfx in cwd_by_scope:
                    p_cwd = cwd_by_scope[pfx]
                    break
            cwd_by_scope[scope_path] = p_cwd
        if raw_seg:
            v = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
            if v in ("cd", "pushd") and len(raw_seg) >= 2:
                cwd_by_scope[scope_path] = _resolve_dir_token(raw_seg[1], cwd_by_scope[scope_path])
    return cwd_by_scope[(0,)]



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
        tokens = _split_cmd_tokens(cmd)
    except ValueError:
        return False, None
    if len(tokens) < 3:
        return False, None
    if not _is_python_exe(tokens[0]):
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



def _scan_braced_param(s: str, start_idx: int, seg_subs: list[str]) -> tuple[str, int]:
    """Scans inside ${ ... } starting right after '${', capturing any nested $() / `...` into seg_subs."""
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
                    inner, i = _scan_dollar_paren(s, i + 2)
                    if inner.strip():
                        seg_subs.append(inner.strip())
                    continue
                if c2 == "`":
                    inner, i = _scan_backticks(s, i + 1)
                    if inner.strip():
                        seg_subs.append(inner.strip())
                    continue
                i += 1
            continue
        if ch == "$" and i + 1 < n and s[i + 1] == "(":
            inner, i = _scan_dollar_paren(s, i + 2)
            if inner.strip():
                seg_subs.append(inner.strip())
            continue
        if ch == "`":
            inner, i = _scan_backticks(s, i + 1)
            if inner.strip():
                seg_subs.append(inner.strip())
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return s[start_idx:i], i + 1
        i += 1
    return s[start_idx:], n


def _read_shell_word(
    s: str,
    start_idx: int,
    seg_subs: list[str],
    *,
    allow_leading_proc_sub: bool = False,
) -> tuple[str, bool, bool, int]:
    """
    Reads one POSIX shell word starting at start_idx.
    Returns (word_value, has_word, pure_unquoted_digits, next_idx).
    """
    n = len(s)
    i = start_idx
    buf: list[str] = []
    has_word = False
    pure_digits = True
    in_win_path = False

    while i < n:
        ch = s[i]
        if ch in (" ", "\t", "\r", "\n", ";", "|", "(", ")", "&"):
            break
        if ch in ("<", ">"):
            if (allow_leading_proc_sub or has_word) and i + 1 < n and s[i + 1] == "(":
                pure_digits = False
                has_word = True
                inner, i = _scan_dollar_paren(s, i + 2)
                buf.append(f"{ch}({inner})")
                if inner.strip():
                    seg_subs.append(inner.strip())
                continue
            break
        if ch == "#" and not has_word:
            while i < n and s[i] != "\n":
                i += 1
            break
        if ch == "\\":
            pure_digits = False
            has_word = True
            is_drive_start = (
                len(buf) >= 2
                and buf[-2].isalpha()
                and buf[-1] == ":"
                and (len(buf) == 2 or buf[-3] in ("=", ":"))
            )
            is_dot_rel = buf in (["."], [".", "."])
            next_ch = s[i + 1] if (i + 1 < n) else ""
            is_win_sep = (
                in_win_path
                or is_drive_start
                or (is_dot_rel and (os.name == "nt" or next_ch.isalnum() or next_ch in ("_", ".")))
                or (
                    os.name == "nt"
                    and bool(next_ch)
                    and next_ch not in (" ", "\t", "\r", "\n", '"', "'", ";", "&", "|", "<", ">", "(", ")", "$", "`")
                )
            )
            if is_win_sep and next_ch not in (" ", "\t", "\r", "\n"):
                in_win_path = True
                buf.append("\\")
                i += 1
                continue
            if i + 1 < n:
                buf.append(s[i + 1])
                i += 2
            else:
                i += 1
            continue
        if ch == "'":
            pure_digits = False
            has_word = True
            i += 1
            while i < n and s[i] != "'":
                buf.append(s[i])
                i += 1
            if i < n:
                i += 1
            continue
        if ch == '"':
            pure_digits = False
            has_word = True
            i += 1
            while i < n:
                c2 = s[i]
                if c2 == "\\":
                    if i + 1 < n:
                        if s[i + 1] in ('"', "\\", "$", "`"):
                            buf.append(s[i + 1])
                        else:
                            buf.append("\\")
                            buf.append(s[i + 1])
                        i += 2
                    else:
                        buf.append("\\")
                        i += 1
                    continue
                if c2 == '"':
                    i += 1
                    break
                if c2 == "$" and i + 1 < n and s[i + 1] == "(":
                    inner, i = _scan_dollar_paren(s, i + 2)
                    buf.append(f"$({inner})")
                    if inner.strip():
                        seg_subs.append(inner.strip())
                    continue
                if c2 == "$" and i + 1 < n and s[i + 1] == "{":
                    inner, i = _scan_braced_param(s, i + 2, seg_subs)
                    buf.append("${" + inner + "}")
                    continue
                if c2 == "`":
                    inner, i = _scan_backticks(s, i + 1)
                    buf.append(f"`{inner}`")
                    if inner.strip():
                        seg_subs.append(inner.strip())
                    continue
                buf.append(c2)
                i += 1
            continue
        if ch == "$" and i + 1 < n and s[i + 1] == "(":
            pure_digits = False
            has_word = True
            inner, i = _scan_dollar_paren(s, i + 2)
            buf.append(f"$({inner})")
            if inner.strip():
                seg_subs.append(inner.strip())
            continue
        if ch == "$" and i + 1 < n and s[i + 1] == "{":
            pure_digits = False
            has_word = True
            inner, i = _scan_braced_param(s, i + 2, seg_subs)
            buf.append("${" + inner + "}")
            continue
        if ch == "`":
            pure_digits = False
            has_word = True
            inner, i = _scan_backticks(s, i + 1)
            buf.append(f"`{inner}`")
            if inner.strip():
                seg_subs.append(inner.strip())
            continue
        if not ch.isdigit():
            pure_digits = False
        has_word = True
        buf.append(ch)
        i += 1

    return "".join(buf), has_word, (has_word and pure_digits), i


def _strip_brace_group_tokens(tokens: list[str]) -> list[str]:
    """Strips standalone leading '{' and trailing '}' POSIX shell brace-group tokens."""
    if not tokens:
        return []
    start = 0
    end = len(tokens)
    while start < end and tokens[start] == "{":
        start += 1
    while end > start and tokens[end - 1] == "}":
        end -= 1
    return tokens[start:end]


def _parse_shell_segments_scoped(
    cmd: str,
) -> list[tuple[list[str], tuple[int, ...], list[str], list[str], list[str]]]:
    """
    Splits a POSIX shell command across ; && || | & ( ) and unquoted newlines while:
    - Isolating (...) subshells via unique scope_path tuples so subshell cd never leaks outward
    - Stripping leading '{' and trailing '}' brace-group tokens
    - Collecting per-segment $(...) / `...` / <(...) substitutions in exact temporal order
    - Collecting ONLY real unquoted redirection targets (never '>' inside quoted strings!)
    Returns [(tokens, scope_path, seg_subs, redir_in, redir_out), ...].
    """
    s = _collapse_line_continuations(cmd)
    if not s:
        return []
    n = len(s)
    i = 0
    scope_stack: list[int] = [0]
    next_scope_id = 1

    out: list[tuple[list[str], tuple[int, ...], list[str], list[str], list[str]]] = []
    cur_tokens: list[str] = []
    cur_subs: list[str] = []
    cur_rin: list[str] = []
    cur_rout: list[str] = []

    def _flush() -> None:
        nonlocal cur_tokens, cur_subs, cur_rin, cur_rout
        cleaned_toks = _strip_brace_group_tokens(cur_tokens)
        if cleaned_toks or cur_subs or cur_rin or cur_rout:
            out.append((cleaned_toks, tuple(scope_stack), cur_subs, cur_rin, cur_rout))
        cur_tokens = []
        cur_subs = []
        cur_rin = []
        cur_rout = []

    def _read_redir_target(pos: int) -> tuple[str, int]:
        while pos < n and s[pos] in (" ", "\t", "\r"):
            pos += 1
        word, _hw, _pd, nxt = _read_shell_word(s, pos, cur_subs, allow_leading_proc_sub=True)
        return word, nxt

    while i < n:
        ch = s[i]
        if ch in (" ", "\t", "\r"):
            i += 1
            continue
        if ch == "\n" or ch == ";":
            _flush()
            i += 1
            continue
        if ch == "|":
            _flush()
            i += 2 if (i + 1 < n and s[i + 1] == "|") else 1
            continue
        if ch == "&":
            if i + 1 < n and s[i + 1] == "&":
                _flush()
                i += 2
                continue
            if i + 1 < n and s[i + 1] == ">":
                # &> or &>> combined stdout+stderr output redirect
                op_len = 3 if (i + 2 < n and s[i + 2] == ">") else 2
                tgt, i = _read_redir_target(i + op_len)
                if tgt and tgt != "/dev/null":
                    cur_rout.append(tgt)
                continue
            _flush()
            i += 1
            continue
        if ch == "(":
            _flush()
            scope_stack.append(next_scope_id)
            next_scope_id += 1
            i += 1
            continue
        if ch == ")":
            _flush()
            if len(scope_stack) > 1:
                scope_stack.pop()
            i += 1
            continue
        if ch == ">":
            if i + 1 < n and s[i + 1] == "(":
                inner, i = _scan_dollar_paren(s, i + 2)
                cur_tokens.append(f">({inner})")
                if inner.strip():
                    cur_subs.append(inner.strip())
                continue
            if i + 1 < n and s[i + 1] == "&":
                tgt, i = _read_redir_target(i + 2)
                if tgt and tgt != "-" and not tgt.isdigit() and tgt != "/dev/null":
                    cur_rout.append(tgt)
                continue
            op_len = 2 if (i + 1 < n and s[i + 1] in (">", "|")) else 1
            tgt, i = _read_redir_target(i + op_len)
            if tgt and tgt != "/dev/null":
                cur_rout.append(tgt)
            continue
        if ch == "<":
            if i + 1 < n and s[i + 1] == "(":
                inner, i = _scan_dollar_paren(s, i + 2)
                cur_tokens.append(f"<({inner})")
                if inner.strip():
                    cur_subs.append(inner.strip())
                continue
            if i + 2 < n and s[i + 1] == "<" and s[i + 2] == "<":
                _, i = _read_redir_target(i + 3)
                continue
            if i + 1 < n and s[i + 1] == "<":
                op_len = 3 if (i + 2 < n and s[i + 2] == "-") else 2
                _, i = _read_redir_target(i + op_len)
                continue
            if i + 1 < n and s[i + 1] == "&":
                _, i = _read_redir_target(i + 2)
                continue
            if i + 1 < n and s[i + 1] == ">":
                tgt, i = _read_redir_target(i + 2)
                if tgt and tgt != "/dev/null":
                    cur_rin.append(tgt)
                    cur_rout.append(tgt)
                continue
            tgt, i = _read_redir_target(i + 1)
            if tgt and tgt != "/dev/null":
                cur_rin.append(tgt)
            continue

        word, has_w, pure_digits, next_i = _read_shell_word(s, i, cur_subs)
        if next_i == i:
            i += 1
            continue
        if pure_digits and next_i < n and s[next_i] in ("<", ">") and not (next_i + 1 < n and s[next_i + 1] == "("):
            # Unquoted IO_NUMBER file-descriptor prefix (e.g. 2>&1, 2>/dev/null, 1>out.log)
            i = next_i
            continue
        if has_w:
            cur_tokens.append(word)
        i = next_i

    _flush()
    return out


def _iter_shell_segments_scoped(
    cmd: str,
    base_cwd: str = "",
) -> list[tuple[list[str], str, list[str], list[str], list[str]]]:
    """
    Evaluates _parse_shell_segments_scoped(cmd) with subshell-isolated cwd tracking.
    Returns [(tokens, seg_cwd_before_segment, seg_subs, redir_in, redir_out), ...].
    """
    cwd_by_scope: dict[tuple[int, ...], str] = {(0,): str(base_cwd or "").strip()}
    evaluated: list[tuple[list[str], str, list[str], list[str], list[str]]] = []

    for raw_seg, scope_path, seg_subs, redir_in, redir_out in _parse_shell_segments_scoped(cmd):
        if scope_path not in cwd_by_scope:
            p_cwd = cwd_by_scope[(0,)]
            for k in range(len(scope_path) - 1, 0, -1):
                pfx = scope_path[:k]
                if pfx in cwd_by_scope:
                    p_cwd = cwd_by_scope[pfx]
                    break
            cwd_by_scope[scope_path] = p_cwd

        seg_cwd = cwd_by_scope[scope_path]
        evaluated.append((raw_seg, seg_cwd, seg_subs, redir_in, redir_out))

        if raw_seg:
            rv = os.path.basename(raw_seg[0].replace("\\", "/")).lower()
            if rv in ("cd", "pushd") and len(raw_seg) >= 2:
                cwd_by_scope[scope_path] = _resolve_dir_token(raw_seg[1], seg_cwd)

    return evaluated


def _split_shell_segments(cmd: str) -> list[list[str]]:
    """
    Splits a shell command into per-invocation token lists across ; && || | & ( )
    and unquoted newlines, stripping leading/trailing '{' and '}' brace-group tokens.
    """
    return [toks for toks, _scope, _subs, _rin, _rout in _parse_shell_segments_scoped(cmd) if toks]


def _split_cmd_tokens(cmd: str) -> list[str]:
    """Cross-platform single-command token splitter preserving Windows drive/relative backslashes."""
    segs = _parse_shell_segments_scoped(cmd)
    if len(segs) == 1 and not segs[0][2] and not segs[0][3] and not segs[0][4]:
        return list(segs[0][0])
    if os.name == "nt":
        raw = shlex.split(cmd, posix=False)
        out: list[str] = []
        for tok in raw:
            if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
                out.append(tok[1:-1])
            else:
                out.append(tok)
        return out
    return shlex.split(cmd)



def _resolve_target_token(raw_t: str, eff_cwd: str) -> str | None:
    clean = raw_t.strip().strip("'\"")
    if not clean or clean == "/dev/null" or clean.startswith("$"):
        return None
    if os.path.isabs(clean) or clean.startswith("~"):
        return os.path.normpath(os.path.realpath(os.path.expanduser(clean)))
    if eff_cwd:
        return os.path.normpath(os.path.realpath(os.path.join(eff_cwd, clean)))
    return None



def _extract_extended_prod_targets(cmd: str, cmd_cwd: str, ws_path: str = "", _depth: int = 0) -> list[str]:
    """
    Extracts all file write/mutation targets from unquoted shell redirects and mutator verbs,
    recursively inspecting $(...) / `...` / bash -c with subshell-isolated cur_cwd.
    NEVER matches '>' inside quoted string arguments (e.g. git commit -m "rate > 95%").
    """
    if not cmd or _depth > 4:
        return []
    targets = _extract_shell_write_targets(cmd, cmd_cwd, ws_path=ws_path) if _depth == 0 else []

    all_arg_mutators = {"rm", "rmdir", "tee", "touch", "mkdir", "chmod", "chown", "truncate"}
    dest_only_mutators = {"mv", "cp", "ln", "install", "rsync"}
    start_cwd = cmd_cwd or ws_path

    for raw_seg, cur_cwd, seg_subs, _redir_in, redir_out in _iter_shell_segments_scoped(cmd, start_cwd):
        for sub_cmd in seg_subs:
            targets.extend(_extract_extended_prod_targets(sub_cmd, cur_cwd, ws_path=ws_path, _depth=_depth + 1))

        for rt in redir_out:
            if rt and not rt.startswith("&"):
                res = _resolve_target_token(rt, cur_cwd)
                if res:
                    targets.append(res)

        if not raw_seg:
            continue
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        verb = os.path.basename(seg[0]).lower()
        if verb in ("cd", "pushd"):
            continue
        if verb in ("bash", "sh", "zsh") and not _is_shell_syntax_check(verb, seg[1:]):
            for i, tok in enumerate(seg[1:]):
                if tok == "-c" and i + 1 < len(seg[1:]):
                    targets.extend(_extract_extended_prod_targets(seg[1:][i + 1], cur_cwd, ws_path=ws_path, _depth=_depth + 1))
                    break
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
            tokens = _split_cmd_tokens(cmd)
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

    start_cwd = cmd_cwd or ws_path
    eff_cwd = _resolve_effective_cwd(cmd, start_cwd)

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
    all_seg_cwds: list[str] = [eff_cwd] if eff_cwd else []
    cmd_tokens: list[str] = []
    for raw_seg, seg_cwd, _subs, _rin, _rout in _iter_shell_segments_scoped(cmd, start_cwd):
        if seg_cwd:
            all_seg_cwds.append(seg_cwd)
        cmd_tokens.extend(raw_seg)
        seg = _strip_wrapper_tokens(raw_seg)
        if seg and _normalize_cli_binary_name(seg[0]) == "git":
            subcmd, sub_args, git_dir = _extract_git_subcommand_and_args(seg, seg_cwd)
            branch_mut = subcmd == "branch" and any(gt in ("-d", "-D", "-m", "-M") for gt in sub_args)
            if subcmd in mutative_git_ops or branch_mut:
                repo_target = git_dir or seg_cwd or eff_cwd
                if repo_target:
                    pm = reg_lib.is_path_under_prod(repo_target, prod_paths, workspace_root=cmd_cwd)
                    if pm:
                        return {"decision": "deny", "reason": _prod_deny_reason("git", pm, dev_path, reg_lib)}

    deploy_hits = detect_all_deploy_commands(cmd, cwd=start_cwd, prod_paths=prod_paths)
    if DEPLOY_CMD_RX.search(QUOTED_STRINGS_RX.sub(" ", cmd)) or any(d.get("is_cloud_deploy") for d in deploy_hits):
        deploy_dirs = (
            [str(d.get("effective_dir") or "") for d in deploy_hits]
            if deploy_hits
            else ([eff_cwd] if eff_cwd else [])
        )
        for cand_d in deploy_dirs:
            if cand_d:
                pm = reg_lib.is_path_under_prod(cand_d, prod_paths, workspace_root=cmd_cwd)
                if pm:
                    return {"decision": "deny", "reason": _prod_deny_reason("deploy", pm, dev_path, reg_lib)}

    has_inline = bool(INLINE_SCRIPT_EXEC_RX.search(cmd)) or any(
        INLINE_SCRIPT_EXEC_RX.search(sub) for sub in extract_command_substitutions(cmd)
    )
    if has_inline and _has_unverified_inline_exec(cmd, cmd_cwd, ws_path, reg_lib=reg_lib):
        for cand_d in all_seg_cwds:
            if cand_d:
                pm = reg_lib.is_path_under_prod(cand_d, prod_paths, workspace_root=cmd_cwd)
                if pm:
                    return {"decision": "deny", "reason": _prod_deny_reason("inline script", pm, dev_path, reg_lib)}
        cmd_slash = cmd.replace("\\", "/")
        clean_prods = [str(p).strip() for p in prod_paths if str(p or "").strip()]
        norm_prods = [reg_lib.normalize_path(p, base_dir=cmd_cwd) for p in clean_prods]
        for raw_p, np in zip(clean_prods, norm_prods):
            bname = os.path.basename(np.rstrip("/\\"))
            raw_slash = raw_p.replace("\\", "/").rstrip("/")
            np_slash = np.replace("\\", "/").rstrip("/")
            if np and (
                np in cmd
                or (np_slash and np_slash in cmd_slash)
                or (raw_slash and raw_slash in cmd_slash)
                or (bname and f"/{bname}" in cmd_slash)
            ):
                return {"decision": "deny", "reason": _prod_deny_reason(np, np, dev_path, reg_lib)}
        for tok in cmd_tokens:
            if "/" in tok or "\\" in tok or tok.startswith("~"):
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



def _extract_shell_secret_read_targets(cmd: str, cwd: str, ws_path: str, reg_lib, _depth: int = 0) -> list[str]:
    """
    Detects shell read commands, redirects, or command substitutions ($(...), `...`, <(...), bash -c)
    pointing at .env*, private keys, or credentials JSON.
    """
    if not cmd or _depth > 4:
        return []
    if _depth == 0 and _is_safe_internal_script_cmd(cmd, cwd=cwd):
        return []
    hits: list[str] = []
    start_cwd = cwd or ws_path

    def _check_candidate(raw_cand: str, base_d: str) -> None:
        cand = raw_cand.strip().strip("'\"")
        if not cand or cand.startswith("$"):
            return
        blocked, _ = reg_lib.is_secret_file_path(cand, base_d or ws_path or None)
        if blocked:
            hits.append(cand)

    for raw_seg, eff_cwd, seg_subs, redir_in, redir_out in _iter_shell_segments_scoped(cmd, start_cwd):
        for sub_cmd in seg_subs:
            hits.extend(_extract_shell_secret_read_targets(sub_cmd, eff_cwd, ws_path, reg_lib, _depth=_depth + 1))
        for rt in (*redir_in, *redir_out):
            _check_candidate(rt, eff_cwd)
        if not raw_seg:
            continue
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        verb = _normalize_cli_binary_name(seg[0])
        if verb in ("cd", "pushd"):
            continue
        if verb in ("bash", "sh", "zsh") and not _is_shell_syntax_check(verb, seg[1:]):
            for i, tok in enumerate(seg[1:]):
                if tok == "-c" and i + 1 < len(seg[1:]):
                    hits.extend(_extract_shell_secret_read_targets(seg[1:][i + 1], eff_cwd, ws_path, reg_lib, _depth=_depth + 1))
                    break
        py_inline = _extract_inline_python_code_from_seg(seg)
        if py_inline is not None:
            for s_hit in _extract_inline_python_secret_targets(py_inline, eff_cwd or ws_path, reg_lib):
                if s_hit not in hits:
                    hits.append(s_hit)
        for tok in seg[1:]:
            if tok.startswith("$"):
                continue
            if "=" in tok and (tok.startswith("--") or not tok.startswith("-")):
                _check_candidate(tok.split("=", 1)[1], eff_cwd)
                continue
            if tok.startswith("-"):
                continue
            _check_candidate(tok, eff_cwd)

    if _depth == 0:
        for sub_cmd in extract_command_substitutions(cmd):
            for extra_hit in _extract_shell_secret_read_targets(sub_cmd, start_cwd, ws_path, reg_lib, _depth=1):
                if extra_hit not in hits:
                    hits.append(extra_hit)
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
            or (not (cwd and _is_under_dir(wt, cwd)) and _is_safe_temp_target(wt))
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


_FORBIDDEN_INLINE_PY_IMPORTS = frozenset({
    "subprocess", "shutil", "socket", "requests", "httpx", "aiohttp", "ftplib",
    "smtplib", "poplib", "imaplib", "telnetlib", "paramiko", "pty", "ctypes",
    "cffi", "importlib", "sqlite3", "tempfile", "webbrowser", "multiprocessing",
    "concurrent", "fileinput", "pickle", "marshal", "shelve", "dbm", "logging",
    "dotenv", "http", "urllib",
})
_FORBIDDEN_INLINE_PY_NAMES = frozenset({
    "exec", "eval", "compile", "__import__", "breakpoint", "input",
    "globals", "locals", "vars", "getattr", "setattr", "delattr",
})
_FORBIDDEN_INLINE_PY_ATTRS = frozenset({
    "write", "writelines", "write_text", "write_bytes", "unlink", "rmdir",
    "mkdir", "makedirs", "removedirs", "touch", "rename", "renames",
    "chmod", "chown", "lchown", "lchmod", "symlink", "symlink_to",
    "hardlink_to", "link", "truncate", "ftruncate", "utime", "system",
    "popen", "popen2", "popen3", "popen4", "spawn", "spawnl", "spawnle",
    "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe",
    "execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp",
    "execvpe", "fork", "forkpty", "kill", "killpg", "putenv", "unsetenv",
    "environ", "environb", "getenv", "getenvb", "dump", "to_csv", "to_json",
    "to_excel", "to_parquet", "to_pickle", "to_sql", "to_feather", "to_hdf",
    "to_stata", "save", "savefig", "imsave", "imwrite", "rmtree", "copyfile",
    "copytree", "copymode", "copystat", "copy2", "move", "make_archive",
    "unpack_archive", "extract", "extractall", "execute", "executemany",
    "executescript", "commit", "rollback", "urlopen", "urlretrieve",
    "sendall", "sendto", "connect", "bind", "listen", "inplace", "add_file",
    "writestr",
})
_FORBIDDEN_INLINE_PY_OS_ATTRS = frozenset({"remove", "replace"})
_READONLY_OPEN_MODES = frozenset({"r", "rb", "rt", "rU", "br", "tr", "Ur"})


def _extract_inline_python_code_from_seg(seg: list[str]) -> str | None:
    """Returns inline Python code from `python[3]/py -c <code>` segments, else None."""
    if not seg:
        return None
    if not _is_python_exe(seg[0]):
        return None
    i = 1
    while i < len(seg):
        tok = seg[i]
        if tok == "-m":
            return None
        if tok in ("-W", "-X"):
            i += 2
            continue
        if tok == "-c":
            return seg[i + 1] if i + 1 < len(seg) else ""
        if tok.startswith("-c") and len(tok) > 2:
            return tok[2:]
        if not tok.startswith("-"):
            return None
        i += 1
    return None


def _is_pathlike_python_str(val: str) -> bool:
    s = val.strip()
    if not s or "\n" in s or "\r" in s or len(s) > 512:
        return False
    low = s.lower()
    return (
        "/" in s
        or "\\" in s
        or low == ".env"
        or low.startswith(".env.")
        or low.endswith((".pem", ".key", ".p8", ".p12", ".pfx", ".jks", ".json", ".yaml", ".yml"))
        or low in ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc")
    )


def _extract_inline_python_secret_targets(code: str, base_dir: str, reg_lib) -> list[str]:
    """Extracts secret file paths referenced by string literals inside inline Python."""
    if not code or not code.strip():
        return []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _is_pathlike_python_str(node.value):
            blocked, _ = reg_lib.is_secret_file_path(node.value, base_dir or None)
            if blocked and node.value not in hits:
                hits.append(node.value)
    return hits


def _is_readonly_open_call(node: ast.Call) -> bool:
    """Returns True only when open()/Path.open() is statically proven read-only."""
    for kw in node.keywords:
        if kw.arg == "opener":
            return False
        if kw.arg == "mode":
            if not (isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str)):
                return False
            if kw.value.value not in _READONLY_OPEN_MODES:
                return False
    if isinstance(node.func, ast.Name) and node.func.id == "open":
        if len(node.args) >= 7:
            return False
        if len(node.args) >= 2:
            m = node.args[1]
            if not (isinstance(m, ast.Constant) and isinstance(m.value, str) and m.value in _READONLY_OPEN_MODES):
                return False
        return True
    if isinstance(node.func, ast.Attribute) and node.func.attr == "open":
        is_io_like = isinstance(node.func.value, ast.Name) and node.func.value.id in ("io", "codecs")
        mode_idx = 1 if is_io_like else 0
        if len(node.args) > mode_idx:
            m = node.args[mode_idx]
            if not (isinstance(m, ast.Constant) and isinstance(m.value, str) and m.value in _READONLY_OPEN_MODES):
                return False
        return True
    return True


def _is_readonly_inline_python_code(code: str, cwd: str = "", ws_path: str = "", reg_lib=None) -> bool:
    """Statically proves via Python AST that an inline -c snippet is strictly read-only."""
    if not code or not code.strip():
        return False
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False

    has_os_or_pathlib = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".", 1)[0]
                if alias.name == "urllib.parse":
                    continue
                if root_mod in _FORBIDDEN_INLINE_PY_IMPORTS or alias.name in _FORBIDDEN_INLINE_PY_IMPORTS:
                    return False
                if root_mod in ("os", "pathlib"):
                    if alias.asname and alias.asname != root_mod:
                        return False
                    has_os_or_pathlib = True
        elif isinstance(node, ast.ImportFrom):
            mod = str(node.module or "")
            root_mod = mod.split(".", 1)[0]
            if mod != "urllib.parse" and (root_mod in _FORBIDDEN_INLINE_PY_IMPORTS or mod in _FORBIDDEN_INLINE_PY_IMPORTS):
                return False
            if root_mod in ("os", "pathlib"):
                has_os_or_pathlib = True
                for alias in node.names:
                    if alias.name == "*" or alias.name in _FORBIDDEN_INLINE_PY_ATTRS or alias.name in _FORBIDDEN_INLINE_PY_OS_ATTRS:
                        return False
        elif isinstance(node, ast.Name) and node.id in _FORBIDDEN_INLINE_PY_NAMES:
            return False
        elif isinstance(node, ast.Attribute):
            if node.attr in _FORBIDDEN_INLINE_PY_ATTRS:
                return False
            if has_os_or_pathlib and node.attr in _FORBIDDEN_INLINE_PY_OS_ATTRS:
                if node.attr == "remove" and isinstance(node.value, ast.Name) and node.value.id == "os":
                    return False
                if node.attr == "replace" and isinstance(node.value, ast.Name) and node.value.id == "os":
                    return False
        elif isinstance(node, ast.Call):
            if (
                (isinstance(node.func, ast.Name) and node.func.id == "open")
                or (isinstance(node.func, ast.Attribute) and node.func.attr == "open")
            ) and not _is_readonly_open_call(node):
                return False
            if isinstance(node.func, ast.Attribute) and node.func.attr == "replace" and has_os_or_pathlib:
                # Allow str.replace(old, new[, count]) (2-3 positional args), block 1-arg Path.replace(target)
                if len(node.args) == 1 and not node.keywords:
                    return False
            if isinstance(node.func, ast.Name) and node.func.id == "print":
                for kw in node.keywords:
                    if kw.arg == "file":
                        is_std_stream = (
                            isinstance(kw.value, ast.Attribute)
                            and isinstance(kw.value.value, ast.Name)
                            and kw.value.value.id == "sys"
                            and kw.value.attr in ("stdout", "stderr")
                        ) or (isinstance(kw.value, ast.Constant) and kw.value.value is None)
                        if not is_std_stream:
                            return False
        elif reg_lib is not None and isinstance(node, ast.Constant) and isinstance(node.value, str) and _is_pathlike_python_str(node.value):
            blocked, _ = reg_lib.is_secret_file_path(node.value, cwd or ws_path or None)
            if blocked:
                return False

    return True


def _has_unverified_inline_exec(cmd: str, cwd: str = "", ws_path: str = "", reg_lib=None) -> bool:
    """Returns True if cmd contains any inline script invocation that is NOT strictly read-only Python."""
    for sub in extract_command_substitutions(cmd):
        if INLINE_SCRIPT_EXEC_RX.search(sub):
            return True
    scoped = _iter_shell_segments_scoped(cmd, cwd or ws_path)
    saw_inline_seg = False
    for raw_seg, seg_cwd, _subs, _rin, _rout in scoped:
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        py_code = _extract_inline_python_code_from_seg(seg)
        if py_code is not None:
            saw_inline_seg = True
            if not _is_readonly_inline_python_code(py_code, seg_cwd or cwd, ws_path, reg_lib=reg_lib):
                return True
            continue
        seg_txt = " ".join(seg)
        if INLINE_SCRIPT_EXEC_RX.search(seg_txt):
            return True
    if not saw_inline_seg and INLINE_SCRIPT_EXEC_RX.search(cmd):
        return True
    return False


def _is_readonly_xargs_segment(seg: list[str]) -> bool:
    """Returns True ONLY when xargs invokes an explicit read-only inspection verb without mutative flags."""
    if not seg or _normalize_cli_binary_name(seg[0]) != "xargs":
        return False
    idx = 1
    n = len(seg)
    while idx < n:
        tok = seg[idx]
        if tok == "--":
            idx += 1
            break
        if not tok.startswith("-") or tok == "-":
            break
        if tok in ("-p", "--interactive"):
            return False
        if tok in _XARGS_NOARG_FLAGS:
            idx += 1
            continue
        if tok in _XARGS_ARG_FLAGS:
            if idx + 1 >= n:
                return False
            idx += 2
            continue
        if tok.startswith("--") and "=" in tok:
            opt_name = tok.split("=", 1)[0]
            if opt_name in _XARGS_ARG_FLAGS:
                idx += 1
                continue
            return False
        # Glued short flags like -0r, -n20, -P4, -I{}
        if len(tok) > 2 and not tok.startswith("--"):
            short_two = tok[:2]
            if short_two in ("-I", "-J", "-L", "-n", "-P", "-s", "-E", "-d", "-a", "-R", "-S"):
                idx += 1
                continue
            if all(f"-{ch}" in _XARGS_NOARG_FLAGS for ch in tok[1:]):
                idx += 1
                continue
        return False

    sub_seg = _strip_wrapper_tokens(seg[idx:])
    if not sub_seg:
        return False
    target_verb = _normalize_cli_binary_name(sub_seg[0])
    if target_verb not in READONLY_XARGS_VERBS:
        return False
    for arg in sub_seg[1:]:
        if target_verb == "rg" and (arg in ("--pre", "--pre-glob") or arg.startswith(("--pre=", "--pre-glob="))):
            return False
    return True


def _is_verified_safe_child_shell(cmd: str, cwd: str, ws_path: str, owned: list[str], artifact_dir: str, own_brain: str, handover_path: str) -> bool:
    """Returns False (escalating to native 'force_ask') only on genuinely indirect/grey or mutating child shell commands."""
    no_single_quotes, quotes_balanced = _strip_single_quoted_literals(cmd)
    if not quotes_balanced:
        return False
    if "`" in no_single_quotes or "<(" in no_single_quotes or ">(" in no_single_quotes:
        return False

    subs = extract_command_substitutions(cmd)
    if subs:
        if any(not re.fullmatch(r"id\s+-u", s.strip()) for s in subs):
            return False
    # Allow harmless $(id -u) ONLY inside gui/$(id -u)/<service> for local macOS LaunchAgent kickstart
    sanitized_for_subshell = re.sub(r"gui/\$\(id\s+-u\)/([A-Za-z0-9_.-]+)", r"gui/UID/\1", no_single_quotes)
    if "$(" in sanitized_for_subshell:
        return False
    if GREY_CHILD_CMD_RX.search(_strip_quoted_args(cmd)):
        return False
    if INLINE_SCRIPT_EXEC_RX.search(cmd) and _has_unverified_inline_exec(cmd, cwd, ws_path, reg_lib=_get_reg_lib()):
        return False

    scoped_segments = _iter_shell_segments_scoped(HARMLESS_FD_REDIRECT_RX.sub(" ", sanitized_for_subshell), cwd or ws_path)
    saw_xargs_seg = False
    for raw_seg, _seg_cwd, _seg_subs, _rin, _rout in scoped_segments:
        seg = _strip_wrapper_tokens(raw_seg)
        if not seg:
            continue
        v = _normalize_cli_binary_name(seg[0])
        if any("gui/UID/" in t for t in seg) and v != "launchctl":
            return False
        if v == "docker" and not _is_safe_local_docker_segment(seg):
            return False
        if v == "launchctl" and not _is_safe_local_launchctl_segment(seg):
            return False
        if v == "xargs" or any(_normalize_cli_binary_name(t) == "xargs" for t in seg):
            saw_xargs_seg = True
            if v != "xargs" or _rout or not _is_readonly_xargs_segment(seg):
                return False
    if not saw_xargs_seg and re.search(r"(?:^|[;&|({\s])xargs\b", _strip_quoted_args(cmd), re.IGNORECASE):
        return False

    if _is_strictly_readonly_for_prod(cmd):
        return True

    # If owned_paths is set, verify direct script invocations (python/node/sh <script>) stay in allowed scopes
    if owned:
        home_gemini_cfg = os.path.realpath(os.path.expanduser("~/.gemini/config"))
        script_runners = {"python", "python3", "py", "node", "bash", "sh", "zsh"}
        safe_check_scripts = {"update_status_bar.py", "pre_deploy_check.py", "reality_census_local.py", "security_audit.py", "god_mode.py"}
        for raw_seg, cur_cwd, _seg_subs, _rin, _rout in scoped_segments:
            if not raw_seg:
                continue
            seg = _strip_wrapper_tokens(raw_seg)
            if not seg:
                continue
            verb = _normalize_cli_binary_name(seg[0])
            if verb in ("cd", "pushd"):
                continue
            if _is_shell_syntax_check(verb, seg[1:]):
                continue
            if verb in script_runners or _is_python_exe(verb):
                if _extract_inline_python_code_from_seg(seg) is not None:
                    continue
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

