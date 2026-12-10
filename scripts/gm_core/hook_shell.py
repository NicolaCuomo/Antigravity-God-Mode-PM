#!/usr/bin/env python3
"""Shell parsing, prod_paths perimeter, secret read/write detection, and safe command classifiers."""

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
    r"|curl|wget|docker|kubectl|sudo|xargs|eval|chmod|chown|ln|rsync"
    r")\b",
    re.IGNORECASE,
)
SAFE_SEGMENT_READONLY_VERBS = frozenset({
    "ls", "cat", "head", "tail", "wc", "pwd", "which", "echo", "printf", "grep", "rg", "find", "stat", "pytest",
})

_REG_LIB = None
_COMPUTE_METRICS = None




def _strip_quoted_args(cmd: str) -> str:
    """Replaces quoted literal arguments with a safe token before command-verb regex matching."""
    return QUOTED_STRINGS_RX.sub("__Q__", str(cmd or ""))



def _matches_commit_or_deploy(rx: re.Pattern, cmd: str) -> bool:
    """Matches git commit/push or deploy commands ignoring text inside quoted CLI arguments."""
    return bool(rx.search(_strip_quoted_args(cmd)))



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
    if not _matches_commit_or_deploy(REGIA_COMMIT_DEPLOY_RX, cmd):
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
    for m_cd in re.finditer(r"(?:^|[;&|])\s*cd\s+(\"[^\"]+\"|'[^']+'|[^\s;&|]+)", cmd):
        raw_cd = m_cd.group(1).strip().strip("'\"")
        if not raw_cd or raw_cd.startswith("$"):
            continue
        cd_exp = os.path.expanduser(raw_cd)
        if os.path.isabs(cd_exp):
            eff = os.path.normpath(os.path.realpath(cd_exp))
        elif eff:
            eff = os.path.normpath(os.path.realpath(os.path.join(eff, cd_exp)))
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
    """Splits a shell command into per-invocation token lists across ; && || |."""
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|")
        lex.whitespace_split = True
        raw_tokens = list(lex)
    except ValueError:
        raw_tokens = cmd.split()

    segments: list[list[str]] = []
    cur: list[str] = []
    for tok in raw_tokens:
        if tok in (";", "&&", "||", "|", "&"):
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

    if DEPLOY_CMD_RX.search(QUOTED_STRINGS_RX.sub(" ", cmd)):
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


def _is_verified_safe_child_shell(cmd: str, cwd: str, ws_path: str, owned: list[str], artifact_dir: str, own_brain: str, handover_path: str) -> bool:
    """Returns False (escalating to native 'force_ask') only on genuinely indirect/grey child shell commands."""
    no_single_quotes = re.sub(r"'[^']*'", " ", cmd)
    if "`" in no_single_quotes or "$(" in no_single_quotes:
        return False
    if INLINE_SCRIPT_EXEC_RX.search(cmd) or GREY_CHILD_CMD_RX.search(_strip_quoted_args(cmd)):
        return False
    if _is_strictly_readonly_for_prod(cmd):
        return True

    # If owned_paths is set, verify direct script invocations (python/node/sh <script>) stay in allowed scopes
    if owned:
        cur_cwd = cwd or ws_path
        home_gemini_cfg = os.path.realpath(os.path.expanduser("~/.gemini/config"))
        script_runners = {"python", "python3", "node", "bash", "sh", "zsh"}
        for seg in _split_shell_segments(HARMLESS_FD_REDIRECT_RX.sub(" ", cmd)):
            if not seg:
                continue
            verb = os.path.basename(seg[0]).lower()
            if verb == "cd" and len(seg) >= 2:
                nxt = _resolve_target_token(seg[1], cur_cwd)
                if nxt:
                    cur_cwd = nxt
                continue
            if verb in script_runners or verb.startswith("python3."):
                idx = 1
                while idx < len(seg) and seg[idx].startswith("-"):
                    if seg[idx] == "-m":
                        idx = len(seg)
                        break
                    idx += 1
                if idx < len(seg):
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

