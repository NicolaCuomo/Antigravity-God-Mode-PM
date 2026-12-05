#!/usr/bin/env python3
"""
Zero-Leak Security Audit for Antigravity God Mode PM.
Scans all Git-tracked files (or workspace files before git init) to verify
zero machine paths, personal emails/phones, secrets, conversation UUIDs,
tracked runtime/state artifacts, or user-supplied private terms.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_LOCAL_CONFIG = os.path.expanduser("~/.gemini/config/god-mode-local.json")

# Constructed dynamically so this audit script never embeds literal machine paths
_U_PREFIX = "/" + "U" + "sers/"
_H_PREFIX = "/" + "h" + "ome/"
_W_PREFIX = "C:" + "\\" + "U" + "sers\\"

MACHINE_PATH_RX = re.compile(
    r"(?:" + re.escape(_U_PREFIX) + r"|" + re.escape(_H_PREFIX) + r"|" + re.escape(_W_PREFIX) + r")[A-Za-z0-9._-]+",
    re.IGNORECASE,
)
_FULL_MACHINE_PATH_RX = re.compile(
    r"(?:" + re.escape(_U_PREFIX) + r"|" + re.escape(_H_PREFIX) + r"|" + re.escape(_W_PREFIX) + r")[^\s\"'`,;)\]}]+",
    re.IGNORECASE,
)
EMAIL_RX = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RX = re.compile(r"(?<!\w)\+(?:[1-9]\d{0,2})[\s.-]?\(?\d{2,4}\)?[\s.-]?\d{3,4}[\s.-]?\d{3,4}(?!\w)")
UUID_RX = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
SECRET_PATTERNS = [
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP |DSA )?PRIVATE KEY-----")),
    ("openai_or_sk_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{25,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
]

FORBIDDEN_TRACKED_PATH_RX = re.compile(
    r"(?:^|/)(?:runtime/|GOD_MODE_STATE\.json$|HANDOVER_.*\.md$|CONTRACT_.*\.md$|\.env(?:\..*)?$|.*\.log$|.*\.(?:pem|key|p8)$)",
    re.IGNORECASE,
)


def list_target_files(repo_root: Path) -> tuple[list[Path], str]:
    git_dir = repo_root / ".git"
    if git_dir.exists():
        res = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "-z"],
            capture_output=True,
            timeout=10,
        )
        if res.returncode == 0:
            rels = [p for p in res.stdout.decode("utf-8", errors="ignore").split("\x00") if p]
            return [repo_root / rel for rel in rels], "git_ls_files"

    files: list[Path] = []
    skip_dirs = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules"}
    for root, dirs, filenames in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for fname in sorted(filenames):
            files.append(Path(root) / fname)
    return files, "filesystem_walk"


def load_extra_terms(cli_terms: list[str], terms_file: str | None) -> list[str]:
    terms: list[str] = [t.strip() for t in (cli_terms or []) if t.strip()]

    env_raw = os.environ.get("GOD_MODE_AUDIT_TERMS", "").strip()
    if env_raw:
        if env_raw.startswith("["):
            try:
                parsed = json.loads(env_raw)
                if isinstance(parsed, list):
                    terms.extend(str(x).strip() for x in parsed if str(x).strip())
            except Exception:
                pass
        else:
            terms.extend(part.strip() for part in env_raw.split(",") if part.strip())

    if terms_file and os.path.exists(terms_file):
        with open(terms_file, "r", encoding="utf-8", errors="ignore") as fp:
            raw = fp.read().strip()
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    terms.extend(str(x).strip() for x in parsed if str(x).strip())
            except Exception:
                pass
        else:
            for ln in raw.splitlines():
                clean = ln.strip()
                if clean and not clean.startswith("#"):
                    terms.append(clean)

    local_cfg_path = os.environ.get("GOD_MODE_LOCAL_CONFIG", "").strip() or DEFAULT_LOCAL_CONFIG
    if local_cfg_path and os.path.exists(local_cfg_path):
        try:
            with open(local_cfg_path, "r", encoding="utf-8") as fp:
                cfg = json.load(fp)
            if isinstance(cfg, dict):
                for t in cfg.get("extra_audit_terms") or []:
                    if str(t).strip():
                        terms.append(str(t).strip())
        except Exception:
            pass

    dedup: list[str] = []
    seen: set[str] = set()
    for t in terms:
        low = t.lower()
        if low not in seen:
            seen.add(low)
            dedup.append(t)
    return dedup


def _compile_extra_terms(extra_terms: list[str] | None) -> list[tuple[str, re.Pattern]]:
    return [
        (term, re.compile(re.escape(term), re.IGNORECASE))
        for term in (extra_terms or [])
        if term
    ]


def _scan_text_lines(source_label: str, content: str, extra_rxs: list[tuple[str, re.Pattern]]) -> list[dict]:
    findings: list[dict] = []
    for lineno, line in enumerate(content.splitlines(), start=1):
        for m in MACHINE_PATH_RX.finditer(line):
            findings.append({"file": source_label, "line": lineno, "rule": "machine_path", "match": m.group(0)})
        for m in EMAIL_RX.finditer(line):
            findings.append({"file": source_label, "line": lineno, "rule": "email_address", "match": m.group(0)})
        for m in PHONE_RX.finditer(line):
            findings.append({"file": source_label, "line": lineno, "rule": "phone_number", "match": m.group(0)})
        for m in UUID_RX.finditer(line):
            findings.append({"file": source_label, "line": lineno, "rule": "uuid_literal", "match": m.group(0)})
        for rule_name, rx in SECRET_PATTERNS:
            for m in rx.finditer(line):
                findings.append({"file": source_label, "line": lineno, "rule": rule_name, "match": m.group(0)[:16] + "..."})
        for term, rx in extra_rxs:
            if rx.search(line):
                findings.append({"file": source_label, "line": lineno, "rule": "extra_forbidden_term", "match": term})
    return findings


def audit_text(text: str, extra_terms: list[str] | None = None, source_label: str = "payload") -> dict:
    """Audits an in-memory string against all Zero-Leak rules and extra forbidden terms."""
    extra_rxs = _compile_extra_terms(extra_terms)
    findings = _scan_text_lines(source_label, text or "", extra_rxs)
    return {
        "status": "PASS" if not findings else "FAIL",
        "source": source_label,
        "findings_count": len(findings),
        "findings": findings,
    }


def sanitize_text(text: str, extra_terms: list[str] | None = None) -> tuple[str, list[str]]:
    """Scrubs machine paths, emails, phones, literal UUIDs, secrets, and extra terms from text."""
    if not text:
        return text, []

    cleaned = str(text)
    redactions: set[str] = set()

    home_dir = os.path.expanduser("~")
    if home_dir and len(home_dir) > 1 and home_dir in cleaned:
        cleaned = cleaned.replace(home_dir, "<REDACTED_PATH>")
        redactions.add("machine_path")

    for rx in (_FULL_MACHINE_PATH_RX, MACHINE_PATH_RX):
        if rx.search(cleaned):
            cleaned = rx.sub("<REDACTED_PATH>", cleaned)
            redactions.add("machine_path")

    if EMAIL_RX.search(cleaned):
        cleaned = EMAIL_RX.sub("<REDACTED_EMAIL>", cleaned)
        redactions.add("email_address")

    if PHONE_RX.search(cleaned):
        cleaned = PHONE_RX.sub("<REDACTED_PHONE>", cleaned)
        redactions.add("phone_number")

    def _replace_uuid(match: re.Match) -> str:
        digest = hashlib.sha256(match.group(0).lower().encode("utf-8")).hexdigest()[:8]
        redactions.add("uuid_literal")
        return f"<UUID_{digest}>"

    cleaned = UUID_RX.sub(_replace_uuid, cleaned)

    for rule_name, rx in SECRET_PATTERNS:
        if rx.search(cleaned):
            cleaned = rx.sub("<REDACTED_SECRET>", cleaned)
            redactions.add(rule_name)

    for _term, rx in _compile_extra_terms(extra_terms):
        if rx.search(cleaned):
            cleaned = rx.sub("<REDACTED_TERM>", cleaned)
            redactions.add("extra_forbidden_term")

    return cleaned, sorted(redactions)


def sanitize_structure(obj, extra_terms: list[str] | None = None):
    """Recursively applies sanitize_text to every string inside nested dicts, lists, and tuples."""
    if isinstance(obj, str):
        return sanitize_text(obj, extra_terms=extra_terms)
    if isinstance(obj, list):
        all_redactions: set[str] = set()
        out_list = []
        for item in obj:
            cleaned_item, r = sanitize_structure(item, extra_terms=extra_terms)
            out_list.append(cleaned_item)
            all_redactions.update(r)
        return out_list, sorted(all_redactions)
    if isinstance(obj, tuple):
        cleaned_list, r = sanitize_structure(list(obj), extra_terms=extra_terms)
        return cleaned_list, r
    if isinstance(obj, dict):
        all_redactions = set()
        out_dict = {}
        for k, v in obj.items():
            cleaned_k, rk = sanitize_text(str(k), extra_terms=extra_terms) if isinstance(k, str) else (k, [])
            cleaned_v, rv = sanitize_structure(v, extra_terms=extra_terms)
            out_dict[cleaned_k] = cleaned_v
            all_redactions.update(rk)
            all_redactions.update(rv)
        return out_dict, sorted(all_redactions)
    return obj, []


def run_audit(repo_root: Path, extra_terms: list[str] | None = None) -> dict:
    files, source_mode = list_target_files(repo_root)
    findings: list[dict] = []
    extra_rxs = _compile_extra_terms(extra_terms)

    for fpath in files:
        try:
            rel = str(fpath.relative_to(repo_root)).replace("\\", "/")
        except ValueError:
            rel = str(fpath)

        if FORBIDDEN_TRACKED_PATH_RX.search(rel):
            findings.append({"file": rel, "line": 0, "rule": "forbidden_tracked_artifact", "match": rel})

        if not fpath.is_file():
            continue

        try:
            content = fpath.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        findings.extend(_scan_text_lines(rel, content, extra_rxs))

    return {
        "status": "PASS" if not findings else "FAIL",
        "repo_root": str(repo_root),
        "scan_mode": source_mode,
        "checked_files": len(files),
        "extra_terms_count": len(extra_rxs),
        "findings_count": len(findings),
        "findings": findings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Zero-Leak Security Audit for Antigravity God Mode PM.")
    parser.add_argument("--repo", default=str(REPO_ROOT), help="Repository root to scan")
    parser.add_argument("--extra-term", action="append", default=[], help="Additional private term to forbid (repeatable)")
    parser.add_argument("--extra-terms-file", default=None, help="File outside repo listing extra forbidden terms")
    parser.add_argument("--json", action="store_true", help="Output audit report as JSON")
    args = parser.parse_args()

    extra_terms = load_extra_terms(args.extra_term, args.extra_terms_file)
    report = run_audit(Path(args.repo).resolve(), extra_terms=extra_terms)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"Zero-Leak Audit [{report['status']}]: scanned {report['checked_files']} files "
            f"({report['scan_mode']}), extra_terms={report['extra_terms_count']}, "
            f"findings={report['findings_count']}"
        )
        for item in report["findings"]:
            print(f"  - {item['file']}:{item['line']} [{item['rule']}] {item['match']}")

    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
