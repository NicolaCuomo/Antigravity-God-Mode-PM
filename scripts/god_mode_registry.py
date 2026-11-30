#!/usr/bin/env python3
"""
Shared registry and runtime engine for Antigravity God Mode PM.
Provides portable path resolution, out-of-repo local override loading
(~/.gemini/config/god-mode-local.json), cross-platform file locking,
cross-project disk bridge, resource lease locks with TTL, circuit breakers,
protected file enforcement, and native desktop notifications.
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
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

SCRIPT_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPT_DIR.parent
DEFAULT_LOCAL_CONFIG_PATH = os.path.expanduser("~/.gemini/config/god-mode-local.json")
DEFAULT_RUNTIME_DIR = os.path.expanduser("~/.gemini/god-mode/runtime")
DEFAULT_BRAIN_DIR = os.path.expanduser("~/.gemini/antigravity/brain")

DEFAULT_LOCK_TTL_SECONDS = 600
GLOBAL_NOTIFY_DEBOUNCE_SECONDS = 20
ARCHIVE_GRACE_SECONDS = 86400
MAX_DEPTH = 2
MAX_ACTIVE_CHILDREN = 4
MAX_ROUTING_HOPS = 2
ANTIGRAVITY_BUNDLE_ID = "com.google.antigravity"
TERMINAL_NOTIFIER_CANDIDATES = (
    "/opt/homebrew/bin/terminal-notifier",
    "/usr/local/bin/terminal-notifier",
)

BASE_VALID_DOMAINS = frozenset({
    "frontend",
    "backend",
    "ai_ml",
    "design_media",
    "docs_copy",
    "devops_infra",
    "data_db",
    "qa_testing",
    "custom",
})

ACTIVE_NODE_STATUSES = frozenset({
    "ACTIVE",
    "WAITING_HUMAN",
    "BLOCKED",
})

BASE_HEAVY_CODING_DOMAINS = frozenset({
    "frontend",
    "backend",
    "ai_ml",
    "devops_infra",
    "data_db",
})

BASE_FLASH_DEFAULT_DOMAINS = frozenset({
    "docs_copy",
    "qa_testing",
    "custom",
})

BASE_PROTECTED_ROOT_MANIFESTS = frozenset({
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lockb",
    "requirements.txt",
    "pyproject.toml",
    "poetry.lock",
    "uv.lock",
    "pipfile",
    "pipfile.lock",
    "tsconfig.json",
    "firebase.json",
    "firestore.rules",
    "vite.config.ts",
    "vite.config.js",
    "vite.config.mjs",
    "next.config.js",
    "next.config.mjs",
    "next.config.ts",
    "cargo.toml",
    "cargo.lock",
    "go.mod",
    "go.sum",
    "docker-compose.yml",
    "docker-compose.yaml",
    "dockerfile",
})

BASE_DOMAIN_LABELS = {
    "frontend": "Frontend",
    "backend": "Backend",
    "ai_ml": "AI/ML",
    "design_media": "Design",
    "docs_copy": "Docs/Copy",
    "devops_infra": "DevOps",
    "data_db": "Data/DB",
    "qa_testing": "QA/Test",
    "custom": "Task",
}

BASE_DOMAIN_KEYWORDS = {
    "frontend": {
        "frontend", "ui", "ux", "react", "vue", "svelte", "css", "tailwind",
        "html", "component", "page", "modal", "dashboard", "theme", "responsive",
        "browser", "pagina", "menu", "scroll", "bottone", "modale", "portale",
    },
    "backend": {
        "backend", "api", "fastapi", "python", "node", "express", "endpoint",
        "auth", "webhook", "server", "route", "service", "worker", "middleware",
    },
    "ai_ml": {
        "llm", "ai", "ml", "rag", "embedding", "vector", "prompt", "agent",
        "model", "inference", "eval", "finetune", "tts", "stt", "whisper", "ollama",
    },
    "design_media": {
        "design", "figma", "svg", "video", "audio", "image", "animation",
        "webgl", "brand", "logo", "shader", "media", "grafica", "animazione",
    },
    "docs_copy": {
        "docs", "readme", "copy", "guide", "changelog", "email", "draft",
        "blog", "documentation", "markdown", "spec", "testo", "testi", "bozza",
    },
    "devops_infra": {
        "docker", "kubernetes", "ci", "cd", "terraform", "deploy", "infra",
        "network", "dns", "nginx", "monitoring", "cloud", "rete", "vlan",
    },
    "data_db": {
        "sql", "postgres", "sqlite", "firestore", "redis", "schema", "migration",
        "etl", "analytics", "query", "database",
    },
    "qa_testing": {
        "test", "qa", "e2e", "playwright", "pytest", "unittest", "lint",
        "audit", "coverage", "benchmark", "verify", "verifica",
    },
}

BASE_RISKY_WORDS = frozenset({
    "production", "prod", "deploy", "live", "billing", "invoice", "payment",
    "delete", "drop", "destroy", "secrets", "credentials",
    "produzione", "online", "fattura", "pagamento", "elimina", "cancella", "crediti",
})

STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have",
    "in", "is", "it", "of", "on", "or", "that", "the", "this", "to", "was", "with",
    "ad", "al", "alla", "alle", "all", "anche", "che", "chi", "ci", "con", "cosa",
    "da", "dal", "dalla", "dei", "del", "della", "delle", "di", "ed", "fare", "fra",
    "gli", "ha", "ho", "il", "io", "la", "le", "li", "lo", "ma", "mi", "nel",
    "nella", "no", "non", "per", "piu", "poi", "questa", "questo", "qui", "se", "si",
    "su", "sul", "sulla", "tra", "un", "una", "uno", "va", "voglio", "vuoi",
})

HUMAN_BLOCKER_PATTERNS = [
    ("BROWSER_NOT_OPEN_IN_HUB_WINDOW", re.compile(r"BROWSER_NOT_OPEN_IN_HUB_WINDOW|hub window not open|finestra di lavoro non .{0,18}aperta", re.IGNORECASE)),
    ("CAPTCHA_REQUIRED", re.compile(r"\b(?:CAPTCHA_REQUIRED|CAPTCHA|reCAPTCHA|hCaptcha|Turnstile)\b", re.IGNORECASE)),
    ("PAYMENT_REQUIRED", re.compile(r"\bPAYMENT_REQUIRED\b", re.IGNORECASE)),
    ("LOGIN_OR_2FA", re.compile(r"\b(?:2FA|OTP_REQUIRED|LOGIN_REQUIRED|two[- ]factor|autenticazione a due fattori)\b", re.IGNORECASE)),
]

# Dynamic module configuration populated by reload_config()
LOCAL_CONFIG_PATH = DEFAULT_LOCAL_CONFIG_PATH
LOCAL_CONFIG: dict = {}
BRAND_TITLE = "Antigravity God Mode"
DEFAULT_LANGUAGE = "en"
STATUS_BAR_LANG = "en"
COMPACTION_THRESHOLD = 400_000
SYSTEM_PROMPT_ESTIMATE = 46_000
RUNTIME_DIR = DEFAULT_RUNTIME_DIR
BRAIN_DIR = DEFAULT_BRAIN_DIR
REGISTRY_PATH = ""
PROJECTS_MAP_PATH = ""
BRIDGE_INBOX_DIR = ""
ARCHIVE_DIR = ""
DISABLED_SENTINEL_PATH = ""
LAST_NOTIFY_PATH = ""
HOOK_ERRORS_LOG = ""
LOCK_EVENTS_LOG = ""
VALID_DOMAINS: frozenset[str] = BASE_VALID_DOMAINS
HEAVY_CODING_DOMAINS: frozenset[str] = BASE_HEAVY_CODING_DOMAINS
FLASH_DEFAULT_DOMAINS: frozenset[str] = BASE_FLASH_DEFAULT_DOMAINS
RISKY_DOMAINS: frozenset[str] = frozenset()
PROTECTED_ROOT_MANIFESTS: frozenset[str] = BASE_PROTECTED_ROOT_MANIFESTS
DOMAIN_LABELS: dict[str, str] = dict(BASE_DOMAIN_LABELS)
DOMAIN_KEYWORDS: dict[str, set[str]] = {k: set(v) for k, v in BASE_DOMAIN_KEYWORDS.items()}
DOMAIN_FORBIDDEN_TERMS: dict[str, list[str]] = {}
ISOLATION_PAIRS: list[dict] = []
RISKY_WORDS: frozenset[str] = BASE_RISKY_WORDS
EXTRA_SAFE_READONLY_PREFIXES: tuple[str, ...] = ()
EXTRA_AUDIT_TERMS: list[str] = []


def load_local_config(config_path: str | None = None) -> dict:
    """Loads optional user-local overrides from outside the plugin repository."""
    explicit = config_path or os.environ.get("GOD_MODE_LOCAL_CONFIG", "").strip()
    target = os.path.expanduser(explicit) if explicit else DEFAULT_LOCAL_CONFIG_PATH
    if not target or not os.path.exists(target):
        return {}
    try:
        with open(target, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def reload_config(config_path: str | None = None) -> dict:
    """Reloads runtime paths, domains, isolation rules, and UI settings from local override + env."""
    global LOCAL_CONFIG_PATH, LOCAL_CONFIG, BRAND_TITLE, DEFAULT_LANGUAGE, STATUS_BAR_LANG
    global COMPACTION_THRESHOLD, SYSTEM_PROMPT_ESTIMATE
    global RUNTIME_DIR, BRAIN_DIR, REGISTRY_PATH, PROJECTS_MAP_PATH, BRIDGE_INBOX_DIR
    global ARCHIVE_DIR, DISABLED_SENTINEL_PATH, LAST_NOTIFY_PATH, HOOK_ERRORS_LOG, LOCK_EVENTS_LOG
    global VALID_DOMAINS, HEAVY_CODING_DOMAINS, FLASH_DEFAULT_DOMAINS, RISKY_DOMAINS
    global PROTECTED_ROOT_MANIFESTS, DOMAIN_LABELS, DOMAIN_KEYWORDS, DOMAIN_FORBIDDEN_TERMS
    global ISOLATION_PAIRS, RISKY_WORDS, EXTRA_SAFE_READONLY_PREFIXES, EXTRA_AUDIT_TERMS

    explicit = config_path or os.environ.get("GOD_MODE_LOCAL_CONFIG", "").strip()
    LOCAL_CONFIG_PATH = os.path.expanduser(explicit) if explicit else DEFAULT_LOCAL_CONFIG_PATH
    cfg = load_local_config(LOCAL_CONFIG_PATH)
    LOCAL_CONFIG = cfg

    BRAND_TITLE = str(cfg.get("brand_title") or "Antigravity God Mode").strip() or "Antigravity God Mode"
    lang_raw = str(cfg.get("language") or "en").strip().lower()
    DEFAULT_LANGUAGE = "it" if lang_raw == "it" else "en"

    sb_cfg = cfg.get("status_bar") if isinstance(cfg.get("status_bar"), dict) else {}
    sb_lang_raw = str(sb_cfg.get("lang") or DEFAULT_LANGUAGE).strip().lower()
    STATUS_BAR_LANG = "it" if sb_lang_raw == "it" else "en"
    COMPACTION_THRESHOLD = int(sb_cfg.get("compaction_threshold") or 400_000)
    SYSTEM_PROMPT_ESTIMATE = int(sb_cfg.get("system_prompt_estimate") or 46_000)

    env_runtime = os.environ.get("GOD_MODE_RUNTIME_DIR", "").strip()
    cfg_runtime = str(cfg.get("runtime_dir") or "").strip()
    RUNTIME_DIR = os.path.abspath(os.path.expanduser(env_runtime or cfg_runtime or DEFAULT_RUNTIME_DIR))

    env_brain = (os.environ.get("GOD_MODE_BRAIN_DIR") or os.environ.get("ANTIGRAVITY_BRAIN_DIR") or "").strip()
    cfg_brain = str(cfg.get("brain_dir") or "").strip()
    BRAIN_DIR = os.path.abspath(os.path.expanduser(env_brain or cfg_brain or DEFAULT_BRAIN_DIR))

    REGISTRY_PATH = os.path.join(RUNTIME_DIR, "registry.json")
    PROJECTS_MAP_PATH = os.path.join(RUNTIME_DIR, "projects_map.json")
    BRIDGE_INBOX_DIR = os.path.join(RUNTIME_DIR, "bridge", "inbox")
    ARCHIVE_DIR = os.path.join(RUNTIME_DIR, "archive")
    DISABLED_SENTINEL_PATH = os.path.join(RUNTIME_DIR, "DISABLED")
    LAST_NOTIFY_PATH = os.path.join(RUNTIME_DIR, "last_notify.json")
    HOOK_ERRORS_LOG = os.path.join(RUNTIME_DIR, "hook_errors.log")
    LOCK_EVENTS_LOG = os.path.join(RUNTIME_DIR, "lock_events.log")

    valid = set(BASE_VALID_DOMAINS)
    heavy = set(BASE_HEAVY_CODING_DOMAINS)
    flash = set(BASE_FLASH_DEFAULT_DOMAINS)
    risky_domains: set[str] = set()
    labels = dict(BASE_DOMAIN_LABELS)
    keywords = {k: set(v) for k, v in BASE_DOMAIN_KEYWORDS.items()}
    forbidden_terms: dict[str, list[str]] = {}

    extra_domains = cfg.get("extra_domains")
    if isinstance(extra_domains, dict):
        for raw_dom, meta in extra_domains.items():
            dom = sanitize_slug(str(raw_dom))
            if not dom or not isinstance(meta, dict):
                continue
            valid.add(dom)
            if meta.get("label"):
                labels[dom] = str(meta["label"]).strip()
            else:
                labels.setdefault(dom, dom.replace("_", " ").title())
            kws = meta.get("keywords") or []
            if isinstance(kws, list):
                keywords.setdefault(dom, set()).update(str(k).strip().lower() for k in kws if str(k).strip())
            if meta.get("heavy_coding") is True:
                heavy.add(dom)
                flash.discard(dom)
            elif meta.get("heavy_coding") is False:
                heavy.discard(dom)
            if str(meta.get("default_model") or "").strip().lower() == "flash":
                flash.add(dom)
            elif str(meta.get("default_model") or "").strip().lower() == "pro":
                flash.discard(dom)
            if meta.get("risky") is True:
                risky_domains.add(dom)
            fterms = meta.get("forbidden_terms") or []
            if isinstance(fterms, list) and fterms:
                forbidden_terms[dom] = [str(t).strip().lower() for t in fterms if str(t).strip()]

    extra_manifests = {
        str(m).strip().lower()
        for m in (cfg.get("extra_protected_manifests") or [])
        if str(m).strip()
    }
    extra_risky = {
        str(w).strip().lower()
        for w in (cfg.get("extra_risky_words") or [])
        if str(w).strip()
    }

    VALID_DOMAINS = frozenset(valid)
    HEAVY_CODING_DOMAINS = frozenset(heavy)
    FLASH_DEFAULT_DOMAINS = frozenset(flash)
    RISKY_DOMAINS = frozenset(risky_domains)
    PROTECTED_ROOT_MANIFESTS = frozenset(set(BASE_PROTECTED_ROOT_MANIFESTS) | extra_manifests)
    DOMAIN_LABELS = labels
    DOMAIN_KEYWORDS = keywords
    DOMAIN_FORBIDDEN_TERMS = forbidden_terms
    ISOLATION_PAIRS = [
        p for p in (cfg.get("environment_isolation_pairs") or []) if isinstance(p, dict)
    ]
    RISKY_WORDS = frozenset(set(BASE_RISKY_WORDS) | extra_risky)
    EXTRA_SAFE_READONLY_PREFIXES = tuple(
        str(x).strip() for x in (cfg.get("extra_safe_readonly_prefixes") or []) if str(x).strip()
    )
    EXTRA_AUDIT_TERMS = [
        str(x).strip() for x in (cfg.get("extra_audit_terms") or []) if str(x).strip()
    ]
    return cfg


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def get_brain_chat_dir(chat_id: str) -> str:
    return os.path.join(BRAIN_DIR, chat_id)


def get_transcript_path(chat_id: str) -> str:
    return os.path.join(BRAIN_DIR, chat_id, ".system_generated", "logs", "transcript.jsonl")


def is_kill_switch_active() -> bool:
    if os.environ.get("GOD_MODE_DISABLED", "").strip().lower() in ("1", "true", "yes"):
        return True
    return os.path.exists(DISABLED_SENTINEL_PATH)


def append_runtime_log(log_path: str, line: str) -> None:
    try:
        os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fp:
            fp.write(f"[{now_iso()}] {line.rstrip()}\n")
    except Exception:
        pass


def read_json_safe(path: str, default_value: dict) -> dict:
    """Reads JSON safely without write locking (sandbox-compatible)."""
    if not path or not os.path.exists(path):
        return json.loads(json.dumps(default_value))
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
            return data if isinstance(data, dict) else json.loads(json.dumps(default_value))
    except Exception:
        return json.loads(json.dumps(default_value))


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
    """Cross-platform advisory file lock (fcntl on POSIX, msvcrt on Windows)."""
    lock_path = f"{target_path}.lock"
    os.makedirs(os.path.dirname(os.path.abspath(lock_path)), exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as lock_fp:
        if fcntl is not None:
            fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)
        elif msvcrt is not None:
            lock_fp.seek(0)
            msvcrt.locking(lock_fp.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_fp.seek(0)
                msvcrt.locking(lock_fp.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            yield


def update_json_locked(path: str, default_value: dict, mutator) -> dict:
    """Performs an atomic read-modify-write under file lock."""
    with file_lock(path):
        data = read_json_safe(path, default_value)
        result = mutator(data)
        updated = result if isinstance(result, dict) else data
        updated["updated_at"] = now_iso()
        write_json_atomic(path, updated)
        return updated


def empty_registry() -> dict:
    return {"version": "2.1", "trees": {}, "nodes": {}, "updated_at": ""}


def empty_projects_map() -> dict:
    return {"version": "1.0", "workspaces": {}, "projects": {}, "updated_at": ""}


def sanitize_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", raw.lower()).strip("_")
    return slug or f"chat_{uuid.uuid4().hex[:6]}"


def normalize_path(raw: str) -> str:
    return os.path.normpath(os.path.realpath(os.path.expanduser(raw.strip())))


def is_protected_shared_path(raw_path: str, workspace_path: str | None = None) -> tuple[bool, str]:
    """Protects .env* files at any depth and shared root manifests at workspace root/tier-1 dirs."""
    if not raw_path:
        return False, ""
    norm = normalize_path(raw_path)
    base = os.path.basename(norm)
    base_low = base.lower()

    if base_low == ".env" or base_low.startswith(".env."):
        return True, f"Protected sensitive environment file ({base}): only the orchestrator or user may edit it."

    if base_low in PROTECTED_ROOT_MANIFESTS:
        if not workspace_path:
            return True, f"Protected shared manifest ({base}): request dependency changes via the orchestrator."
        ws_norm = normalize_path(workspace_path)
        parent_norm = os.path.dirname(norm)
        if parent_norm == ws_norm or os.path.dirname(parent_norm) == ws_norm:
            return True, f"Protected high-conflict shared manifest ({base}): request updates from the orchestrator via bridge-send."
    return False, ""


def compact_label(raw: str, max_len: int = 24) -> str:
    cleaned = re.sub(r"[\[\]|>]+", " ", str(raw or "")).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "..."


def format_chat_title(
    project_title: str,
    role: str,
    domain: str,
    title: str,
    generation: int = 1,
    parent_label: str | None = None,
    cross_project_name: str | None = None,
) -> str:
    """Builds searchable hierarchical Antigravity chat titles."""
    proj = compact_label(project_title, 22) or "Project"
    clean_title = re.sub(r"^\[GM\s*\|[^\]]+\]\s*", "", str(title or "")).strip()
    clean_title = re.sub(r"^(?:Orchestrator\s*-\s*|Regia\s*-\s*|\[R\d+\]\s*)+", "", clean_title).strip() or "Task"
    gen_tag = f" R{generation}" if int(generation or 1) > 1 else ""

    if role in ("regia", "orchestrator"):
        prefix = "Regia" if DEFAULT_LANGUAGE == "it" else "Orchestrator"
        return f"[GM | {proj}{gen_tag}] {prefix} - {clean_title}"

    dom_label = DOMAIN_LABELS.get(domain, domain.replace("_", " ").title())
    if cross_project_name:
        target_proj = compact_label(cross_project_name, 16)
        scope = f"Cross > {target_proj}"
    elif parent_label and role in ("nipote", "grandchild"):
        scope = f"{compact_label(parent_label, 14)} > {dom_label}"
    else:
        scope = dom_label
    return f"[GM | {proj} > {scope}{gen_tag}] {clean_title}"


def format_chat_tags(
    matrioska_id: str,
    project_title: str,
    role: str,
    domain: str,
    slug: str,
    generation: int = 1,
) -> list[str]:
    return [
        "god-mode",
        f"gm:{sanitize_slug(matrioska_id)}",
        f"proj:{sanitize_slug(project_title)[:24]}",
        f"role:{role}",
        f"domain:{domain}",
        slug,
        f"r{int(generation or 1)}",
    ]


def detect_chat_model_from_transcript(chat_id: str | None) -> str | None:
    """Reads the active model from the latest PLANNER_RESPONSE entry in transcript.jsonl."""
    if not chat_id:
        return None
    transcript = get_transcript_path(chat_id)
    if not os.path.exists(transcript):
        return None
    last_model = None
    try:
        with open(transcript, "r", encoding="utf-8", errors="ignore") as fp:
            for line in fp:
                if "PLANNER_RESPONSE" not in line or '"model"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict) and obj.get("type") == "PLANNER_RESPONSE" and obj.get("model"):
                    last_model = str(obj["model"]).strip()
    except Exception:
        return None
    return last_model


def human_model_label(model_name: str | None) -> str:
    """Returns a concise human-readable model label for UI tables and notifications."""
    raw = (model_name or "").strip().lower()
    if not raw:
        return "Auto"
    if "flash_lite" in raw or "flash-lite" in raw or "lite" in raw:
        return "Lite"
    if "flash" in raw:
        return "Flash"
    if "hydrogen" in raw:
        return "Hydrogen"
    if "neon" in raw:
        return "Neon"
    if "pro" in raw or raw.startswith("gemini-"):
        return "Pro"
    return compact_label(model_name or "Auto", 12)


def choose_model_for_domain(
    domain: str,
    explicit_model: str | None = None,
    inherited_model: str | None = None,
) -> str:
    """Selects optimal model: explicit > flash-default domain > inherited non-flash > pro."""
    if explicit_model and explicit_model.strip().lower() != "auto":
        return explicit_model.strip()
    if domain in FLASH_DEFAULT_DOMAINS:
        return "flash"
    if inherited_model and "flash" not in inherited_model.lower():
        return inherited_model
    return "pro"


def resolve_rollover_model(chat_id: str | None, stored_model: str | None = None) -> str:
    """Inherits the exact model of the outgoing chat during rollover."""
    detected = detect_chat_model_from_transcript(chat_id)
    if detected:
        return detected
    if stored_model and stored_model.strip():
        return stored_model.strip()
    return "pro"


def evaluate_chat_health(
    compactions: int,
    pct: float | None,
    soft_compacts: int = 2,
    max_compacts: int = 3,
    domain: str = "custom",
) -> str:
    """Evaluates rollover threshold, enforcing earlier rollover on heavy coding domains."""
    if domain in HEAVY_CODING_DOMAINS:
        effective_hard = min(max_compacts, 2)
        if compactions >= effective_hard:
            return "ROLLOVER_NOW"
        if compactions >= 1 and pct is not None and pct >= 80.0:
            return "ROLLOVER_NOW"
        if compactions >= 1 or (pct is not None and pct >= 75.0):
            return "PREPARE_HANDOVER"
        return "OK"

    if compactions >= max_compacts:
        return "ROLLOVER_NOW"
    if compactions >= soft_compacts and pct is not None and pct >= 85.0:
        return "ROLLOVER_NOW"
    if compactions >= soft_compacts:
        return "PREPARE_HANDOVER"
    return "OK"


def _find_terminal_notifier() -> str | None:
    for cand in TERMINAL_NOTIFIER_CANDIDATES:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    found = shutil.which("terminal-notifier")
    return found if found else None


def _tn_safe_text(raw: str, max_len: int) -> str:
    txt = str(raw or "").strip()[:max_len]
    if txt.startswith("["):
        return "\\" + txt
    if txt.startswith("-"):
        return " " + txt
    return txt or " "


def send_notification(
    title: str,
    subtitle: str,
    message: str,
    sound: str = "Glass",
    priority: str = "normal",
    debounce_seconds: int = GLOBAL_NOTIFY_DEBOUNCE_SECONDS,
) -> tuple[bool, str]:
    """
    Sends a native desktop notification with global debounce:
    - macOS: terminal-notifier (-activate com.google.antigravity) with osascript fallback.
    - Linux: notify-send (best-effort).
    - Other / headless: clean no-op without raising.
    """
    backend_pref = os.environ.get("GOD_MODE_NOTIFY_BACKEND", "auto").strip().lower()
    if backend_pref in ("noop", "none", "off", "disabled"):
        return False, "disabled_by_env"

    now_ts = time.time()
    last_info = read_json_safe(LAST_NOTIFY_PATH, {"ts": 0.0, "priority": "normal"})
    within_debounce = (now_ts - float(last_info.get("ts") or 0.0)) < debounce_seconds
    is_critical = priority == "critical"

    if within_debounce and not is_critical:
        return False, "debounced_global"

    play_sound = bool(sound) and not within_debounce
    sent_ok = False
    last_err = ""

    if sys.platform == "darwin":
        tn_bin = None if backend_pref == "osascript" else _find_terminal_notifier()
        if tn_bin:
            tn_cmd = [
                tn_bin,
                "-title", _tn_safe_text(title, 80),
                "-subtitle", _tn_safe_text(subtitle, 100),
                "-message", _tn_safe_text(message, 220),
                "-activate", ANTIGRAVITY_BUNDLE_ID,
            ]
            if play_sound:
                tn_cmd.extend(["-sound", sound])
            try:
                res = subprocess.run(tn_cmd, capture_output=True, text=True, timeout=6.0)
                if res.returncode == 0:
                    sent_ok = True
                else:
                    last_err = (res.stderr or res.stdout or f"terminal-notifier exit {res.returncode}").strip()
            except Exception as exc:
                last_err = str(exc)

        if not sent_ok:
            if play_sound:
                script = (
                    "on run argv\n"
                    "display notification (item 1 of argv) with title (item 2 of argv) "
                    "subtitle (item 3 of argv) sound name (item 4 of argv)\n"
                    "end run"
                )
                cmd = ["/usr/bin/osascript", "-e", script, message[:220], title[:80], subtitle[:100], sound]
            else:
                script = (
                    "on run argv\n"
                    "display notification (item 1 of argv) with title (item 2 of argv) "
                    "subtitle (item 3 of argv)\n"
                    "end run"
                )
                cmd = ["/usr/bin/osascript", "-e", script, message[:220], title[:80], subtitle[:100]]
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=4.0)
                if res.returncode != 0:
                    return False, (res.stderr or res.stdout or f"exit {res.returncode}").strip()
                sent_ok = True
            except Exception as exc:
                return False, str(exc) or last_err

    elif sys.platform.startswith("linux"):
        notify_bin = shutil.which("notify-send")
        if not notify_bin:
            return False, "notify_send_unavailable"
        urgency = "critical" if is_critical else "normal"
        cmd = [notify_bin, "-u", urgency, "-a", title[:80], subtitle[:100], message[:220]]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=4.0)
            if res.returncode != 0:
                return False, (res.stderr or res.stdout or f"notify-send exit {res.returncode}").strip()
            sent_ok = True
        except Exception as exc:
            return False, str(exc)
    else:
        return False, "notifier_unavailable"

    if sent_ok:
        try:
            update_json_locked(
                LAST_NOTIFY_PATH,
                {"ts": 0.0},
                lambda _: {"ts": now_ts, "priority": priority, "title": subtitle[:80]},
            )
        except Exception:
            pass

        if sys.platform == "darwin" and play_sound and os.environ.get("GOD_MODE_AUDIO_FALLBACK", "").strip() == "1":
            sound_file = f"/System/Library/Sounds/{sound}.aiff"
            if os.path.exists(sound_file) and os.path.exists("/usr/bin/afplay"):
                try:
                    subprocess.Popen(
                        ["/usr/bin/afplay", sound_file],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except Exception:
                    pass
        return True, ""
    return False, last_err


# Alias kept for callers referencing the legacy macOS-specific helper name
send_macos_notification = send_notification


def register_project_workspace(
    workspace_paths: list[str] | None,
    project_id: str | None,
    project_name: str | None = None,
) -> dict:
    """Stores workspace_path <-> project_id mapping in the global projects map."""
    if not project_id and not workspace_paths:
        return read_json_safe(PROJECTS_MAP_PATH, empty_projects_map())

    def _mutate(data: dict) -> dict:
        workspaces = data.setdefault("workspaces", {})
        projects = data.setdefault("projects", {})
        for raw_ws in workspace_paths or []:
            if not raw_ws:
                continue
            ws = normalize_path(raw_ws)
            name = project_name or os.path.basename(ws) or ws
            if project_id:
                workspaces[ws] = {"project_id": project_id, "project_name": name, "last_seen": now_iso()}
                proj_entry = projects.setdefault(project_id, {"project_id": project_id, "project_name": name, "workspaces": []})
                proj_entry["project_name"] = name
                proj_entry["last_seen"] = now_iso()
                if ws not in proj_entry["workspaces"]:
                    proj_entry["workspaces"].append(ws)
        return data

    return update_json_locked(PROJECTS_MAP_PATH, empty_projects_map(), _mutate)


def resolve_project_target(target_workspace: str | None, target_project_id: str | None) -> tuple[str | None, str | None, str | None]:
    """Resolves (project_id, workspace_path, project_name) from the global projects map."""
    pmap = read_json_safe(PROJECTS_MAP_PATH, empty_projects_map())
    if target_project_id:
        proj = (pmap.get("projects") or {}).get(target_project_id) or {}
        ws_list = proj.get("workspaces") or []
        ws = target_workspace or (ws_list[0] if ws_list else None)
        return target_project_id, ws, proj.get("project_name") or (os.path.basename(ws) if ws else target_project_id[:8])

    if target_workspace:
        norm_ws = normalize_path(target_workspace)
        entry = (pmap.get("workspaces") or {}).get(norm_ws)
        if entry:
            return entry.get("project_id"), norm_ws, entry.get("project_name") or os.path.basename(norm_ws)
        base = os.path.basename(norm_ws).lower()
        matches = [
            (ws, info) for ws, info in (pmap.get("workspaces") or {}).items()
            if os.path.basename(ws).lower() == base
        ]
        if len(matches) == 1:
            ws, info = matches[0]
            return info.get("project_id"), ws, info.get("project_name") or os.path.basename(ws)
        return None, norm_ws, os.path.basename(norm_ws)
    return None, None, None


def _order_tree_nodes(tree: dict | None, nodes: dict) -> tuple[dict | None, list[dict]]:
    if not tree:
        return None, []
    root_id = tree.get("root_chat_id")
    ordered: list[dict] = []
    visited: set[str] = set()

    def _walk(cid: str, fallback_depth: int) -> None:
        if cid in visited:
            return
        cur = nodes.get(cid)
        if not cur:
            return
        visited.add(cid)
        item = dict(cur)
        item.setdefault("depth", fallback_depth)
        ordered.append(item)
        for child_id in cur.get("children_ids") or []:
            _walk(child_id, fallback_depth + 1)

    active_root = tree.get("active_regia_id") or root_id
    if active_root:
        _walk(active_root, 0)
    for cid, item in nodes.items():
        if cid not in visited and item.get("root_chat_id") == root_id:
            ordered.append(dict(item))
    return tree, ordered


def _lookup_tree_in_archive(chat_id: str) -> tuple[dict | None, list[dict]]:
    """Read-only lookup in archive/YYYY-MM/ for closed trees."""
    if not chat_id or not os.path.isdir(ARCHIVE_DIR):
        return None, []
    try:
        months = sorted(
            (d for d in os.listdir(ARCHIVE_DIR) if os.path.isdir(os.path.join(ARCHIVE_DIR, d))),
            reverse=True,
        )[:4]
        for m in months:
            mdir = os.path.join(ARCHIVE_DIR, m)
            for fname in sorted(os.listdir(mdir), reverse=True):
                if not fname.endswith(".json"):
                    continue
                arch = read_json_safe(os.path.join(mdir, fname), {})
                nodes = arch.get("nodes") or {}
                if chat_id in nodes:
                    return _order_tree_nodes(arch.get("tree"), nodes)
    except Exception:
        pass
    return None, []


def get_tree_for_chat(reg: dict, chat_id: str | None, include_archive: bool = True) -> tuple[dict | None, list[dict]]:
    """Returns (tree_meta, dfs_ordered_nodes) with optional archive fallback."""
    if not chat_id:
        return None, []
    nodes = reg.get("nodes") or {}
    node = nodes.get(chat_id)
    if node:
        root_id = node.get("root_chat_id") or chat_id
        tree = (reg.get("trees") or {}).get(root_id)
        return _order_tree_nodes(tree, nodes)
    if include_archive:
        return _lookup_tree_in_archive(chat_id)
    return None, []


def get_active_nodes_for_chat(
    reg: dict,
    chat_id: str | None,
    exclude_self: bool = False,
) -> tuple[dict | None, list[dict]]:
    """Returns ONLY active nodes (ACTIVE/WAITING_HUMAN/BLOCKED), excluding DONE, ARCHIVED, and CLOSED trees."""
    tree, ordered = get_tree_for_chat(reg, chat_id, include_archive=False)
    if not tree or tree.get("status") == "CLOSED":
        return tree, []
    active = [
        n for n in ordered
        if n.get("status") in ACTIVE_NODE_STATUSES
        and (not exclude_self or n.get("chat_id") != chat_id)
    ]
    return tree, active


def get_active_alerts(reg: dict, root_chat_id: str | None = None) -> list[dict]:
    """Returns unacknowledged WAITING_HUMAN alerts for non-closed trees."""
    alerts: list[dict] = []
    trees = reg.get("trees") or {}
    for cid, node in (reg.get("nodes") or {}).items():
        node_root = node.get("root_chat_id") or ""
        if root_chat_id and node_root != root_chat_id:
            continue
        if (trees.get(node_root) or {}).get("status") == "CLOSED":
            continue
        nh = node.get("needs_human") or {}
        if node.get("status") == "WAITING_HUMAN" and not nh.get("ack"):
            alerts.append({
                "chat_id": cid,
                "title": node.get("title") or cid[:8],
                "code": nh.get("code") or "ACTION_REQUIRED",
                "reason": nh.get("reason") or "Human confirmation required",
                "alerted_at": nh.get("alerted_at") or "",
                "project_name": node.get("project_name") or "",
            })
    return alerts


def count_active_children(reg: dict, root_chat_id: str) -> int:
    """Counts active non-orchestrator child chats in a Matrioska tree."""
    count = 0
    for node in (reg.get("nodes") or {}).values():
        if node.get("root_chat_id") != root_chat_id:
            continue
        if node.get("role") in ("regia", "orchestrator"):
            continue
        if node.get("status") in ACTIVE_NODE_STATUSES:
            count += 1
    return count


def check_owned_paths_conflict(
    reg: dict,
    root_chat_id: str | None,
    project_id: str | None,
    candidate_paths: list[str],
    exclude_chat_id: str | None = None,
) -> list[dict]:
    """Detects overlapping owned_paths against active nodes in open trees."""
    conflicts: list[dict] = []
    if not candidate_paths:
        return conflicts
    trees = reg.get("trees") or {}
    norm_candidates = [(p, normalize_path(p)) for p in candidate_paths if p]
    for cid, node in (reg.get("nodes") or {}).items():
        if cid == exclude_chat_id:
            continue
        if node.get("status") in ("DONE", "ARCHIVED"):
            continue
        t_meta = trees.get(node.get("root_chat_id") or "") or {}
        if t_meta.get("status") == "CLOSED":
            continue
        same_scope = (root_chat_id and node.get("root_chat_id") == root_chat_id) or (
            project_id and node.get("project_id") == project_id
        )
        if not same_scope:
            continue
        for raw_existing in node.get("owned_paths") or []:
            norm_existing = normalize_path(raw_existing)
            for raw_cand, norm_cand in norm_candidates:
                if norm_cand == norm_existing:
                    conflicts.append({"path": raw_cand, "owner_chat_id": cid, "owner_title": node.get("title")})
                    continue
                try:
                    common = os.path.commonpath([norm_cand, norm_existing])
                except ValueError:
                    common = ""
                if common in (norm_cand, norm_existing):
                    conflicts.append({"path": raw_cand, "owner_chat_id": cid, "owner_title": node.get("title")})
    return conflicts


def write_bridge_message(
    from_chat_id: str,
    from_project_id: str,
    to_chat_id: str,
    to_project_id: str,
    kind: str,
    summary: str,
    artifact_paths: list[str] | None = None,
    group_id: str | None = None,
    hop_count: int = 0,
) -> dict:
    """Writes a cross-project disk bridge message guarded by MAX_ROUTING_HOPS circuit breaker."""
    if int(hop_count) > MAX_ROUTING_HOPS:
        alert = record_alert_in_registry(
            from_chat_id,
            "ROUTING_LOOP",
            f"Exceeded {MAX_ROUTING_HOPS} cross-project routing hops toward {to_chat_id[:8]}: {summary[:120]}",
            notify_mac=True,
        )
        return {"blocked_by_circuit_breaker": True, "hop_count": hop_count, "alert": alert}

    msg_id = f"msg_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
    inbox_dir = os.path.join(BRIDGE_INBOX_DIR, to_chat_id)
    os.makedirs(inbox_dir, exist_ok=True)
    payload = {
        "id": msg_id,
        "from_chat_id": from_chat_id,
        "from_project_id": from_project_id,
        "to_chat_id": to_chat_id,
        "to_project_id": to_project_id,
        "group_id": group_id or "",
        "kind": kind.upper(),
        "hop_count": int(hop_count),
        "summary": summary.strip(),
        "artifact_paths": [p for p in (artifact_paths or []) if p],
        "created_at": now_iso(),
        "read_at": None,
    }
    json_path = os.path.join(inbox_dir, f"{msg_id}.json")
    write_json_atomic(json_path, payload)
    md_path = os.path.join(inbox_dir, f"{msg_id}.md")
    lines = [
        f"# Bridge {payload['kind']} ({msg_id})",
        f"- From chat: `{from_chat_id}` (`{from_project_id or 'N/A'}`)",
        f"- To chat: `{to_chat_id}` (`{to_project_id or 'N/A'}`)",
        f"- Hop: `{payload['hop_count']}/{MAX_ROUTING_HOPS}` | Created: {payload['created_at']}",
        "",
        payload["summary"],
    ]
    if payload["artifact_paths"]:
        lines.append("")
        lines.append("Artifacts:")
        lines.extend(f"- `{p}`" for p in payload["artifact_paths"])
    with open(md_path, "w", encoding="utf-8") as fp:
        fp.write("\n".join(lines) + "\n")
    payload["json_path"] = json_path
    payload["md_path"] = md_path
    return payload


def pop_unread_bridge_messages(chat_id: str) -> list[dict]:
    """Reads and moves unread bridge messages into processed/."""
    inbox_dir = os.path.join(BRIDGE_INBOX_DIR, chat_id)
    if not os.path.isdir(inbox_dir):
        return []
    processed_dir = os.path.join(inbox_dir, "processed")
    messages: list[dict] = []
    with file_lock(os.path.join(inbox_dir, "_inbox")):
        files = sorted(f for f in os.listdir(inbox_dir) if f.endswith(".json") and not f.endswith(".tmp"))
        for fname in files:
            fpath = os.path.join(inbox_dir, fname)
            data = read_json_safe(fpath, {})
            if not data:
                continue
            data["read_at"] = now_iso()
            os.makedirs(processed_dir, exist_ok=True)
            write_json_atomic(os.path.join(processed_dir, fname), data)
            try:
                os.remove(fpath)
            except OSError:
                pass
            messages.append(data)
    return messages


def tokenize_topic(text: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9_]{2,}", (text or "").lower()))
    return {t for t in tokens if t not in STOPWORDS}


def infer_domain_from_topic(topic: str) -> str:
    low = (topic or "").lower()
    tokens = tokenize_topic(low)
    best_domain = "custom"
    best_hits = 0
    for domain, kws in DOMAIN_KEYWORDS.items():
        hits = sum(1 for kw in kws if (" " in kw and kw in low) or (kw in tokens))
        if hits > best_hits:
            best_hits = hits
            best_domain = domain
    return best_domain


def route_topic(
    reg: dict,
    current_chat_id: str | None,
    current_project_id: str | None,
    topic: str,
    hop_count: int = 0,
) -> dict:
    """Routes off-topic requests respecting circuit breaker hop_count and skipping CLOSED trees."""
    if int(hop_count) >= MAX_ROUTING_HOPS:
        if current_chat_id:
            record_alert_in_registry(
                current_chat_id,
                "ROUTING_LOOP",
                f"Reached {hop_count}/{MAX_ROUTING_HOPS} consecutive routing hops on topic: {topic[:120]}",
                notify_mac=True,
            )
        return {
            "decision": "WAITING_HUMAN",
            "reason": f"Circuit breaker triggered: reached {hop_count} consecutive routing hops without resolution.",
            "hop_count": int(hop_count),
            "requires_user_confirmation": True,
        }

    topic_tokens = tokenize_topic(topic)
    suggested_domain = infer_domain_from_topic(topic)
    suggested_model = choose_model_for_domain(suggested_domain)
    nodes = reg.get("nodes") or {}
    trees = reg.get("trees") or {}
    current_node = nodes.get(current_chat_id or "") or {}
    root_id = current_node.get("root_chat_id")

    best_match = None
    best_score = 0.0

    for cid, node in nodes.items():
        if cid == current_chat_id:
            continue
        if node.get("status") in ("DONE", "ARCHIVED"):
            continue
        if node.get("role") in ("regia", "orchestrator"):
            continue
        t_meta = trees.get(node.get("root_chat_id") or "") or {}
        if t_meta.get("status") == "CLOSED":
            continue
        haystack = " ".join([
            str(node.get("title") or ""),
            str(node.get("slug") or ""),
            str(node.get("domain") or ""),
            str(node.get("topic_summary") or ""),
            str(node.get("project_name") or ""),
            " ".join(os.path.basename(p) for p in (node.get("owned_paths") or [])),
        ])
        node_tokens = tokenize_topic(haystack)
        overlap = topic_tokens & node_tokens
        score = float(len(overlap))
        if node.get("domain") == suggested_domain and suggested_domain != "custom":
            score += 2.0
        if root_id and node.get("root_chat_id") == root_id:
            score += 0.5
        if score > best_score:
            best_score = score
            best_match = (node, sorted(overlap))

    if best_match and best_score >= 2.5:
        target_node, matched = best_match
        same_project = bool(
            (current_project_id or current_node.get("project_id"))
            and target_node.get("project_id") == (current_project_id or current_node.get("project_id"))
        )
        return {
            "decision": "FORWARD_SAME_PROJECT" if same_project else "FORWARD_CROSS_PROJECT",
            "target_chat_id": target_node["chat_id"],
            "target_title": target_node.get("title"),
            "target_project_id": target_node.get("project_id"),
            "target_project_name": target_node.get("project_name"),
            "score": round(best_score, 2),
            "matched_terms": matched,
            "hop_count": int(hop_count) + 1,
            "suggested_domain": target_node.get("domain") or suggested_domain,
            "requires_user_confirmation": False,
        }

    needs_confirm = bool(topic_tokens & RISKY_WORDS) or suggested_domain in RISKY_DOMAINS
    return {
        "decision": "CREATE_CHILD",
        "parent_chat_id": current_chat_id,
        "hop_count": int(hop_count) + 1,
        "suggested_domain": suggested_domain,
        "suggested_model": suggested_model,
        "requires_user_confirmation": needs_confirm,
    }


def detect_human_blocker_text(text: str) -> tuple[str, str] | None:
    """Detects high-confidence human blocker markers (CAPTCHA, 2FA, payment, hub window)."""
    if not text:
        return None
    for code, rx in HUMAN_BLOCKER_PATTERNS:
        if rx.search(text):
            snippet = text.strip().replace("\n", " ")
            return code, snippet[:180]
    return None


def manage_resource_lock(
    root_chat_id: str,
    resource: str,
    action: str,
    chat_id: str,
    title: str = "",
    ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS,
) -> dict:
    """Manages exclusive resource lease locks with TTL, heartbeat, WAITING_HUMAN protection, and force_unlock."""
    res_key = sanitize_slug(resource)

    def _mutate(reg: dict) -> dict:
        tree = (reg.get("trees") or {}).get(root_chat_id)
        if not tree:
            raise ValueError(f"Matrioska tree not found for root_chat_id={root_chat_id}")
        locks = tree.setdefault("locks", {})
        cur = locks.get(res_key)
        now_ts = time.time()

        if action == "force_unlock":
            if cur:
                append_runtime_log(
                    LOCK_EVENTS_LOG,
                    f"FORCE_UNLOCK resource={resource} root={root_chat_id} prev_holder={cur.get('holder_chat_id')} by={chat_id}",
                )
                locks.pop(res_key, None)
            return reg

        if cur:
            holder_id = cur.get("holder_chat_id")
            holder_node = (reg.get("nodes") or {}).get(holder_id) or {}
            holder_waiting = holder_node.get("status") == "WAITING_HUMAN"
            holder_done = holder_node.get("status") in ("DONE", "ARCHIVED")
            last_hb = float(cur.get("heartbeat_ts") or cur.get("acquired_ts") or 0.0)
            expired = (now_ts > float(cur.get("expires_at") or 0.0)) or ((now_ts - last_hb) > ttl_seconds)

            if holder_done or (expired and not holder_waiting):
                append_runtime_log(
                    LOCK_EVENTS_LOG,
                    f"AUTO_EVICT resource={resource} root={root_chat_id} prev_holder={holder_id} done={holder_done} expired={expired}",
                )
                locks.pop(res_key, None)
                cur = None

        if action == "acquire":
            if cur and cur.get("holder_chat_id") != chat_id:
                raise RuntimeError(
                    f"Resource '{resource}' is currently locked by '{cur.get('holder_title') or cur['holder_chat_id']}'."
                )
            locks[res_key] = {
                "resource": resource,
                "holder_chat_id": chat_id,
                "holder_title": title or chat_id[:8],
                "acquired_at": (cur or {}).get("acquired_at") or now_iso(),
                "acquired_ts": (cur or {}).get("acquired_ts") or now_ts,
                "heartbeat_at": now_iso(),
                "heartbeat_ts": now_ts,
                "expires_at": now_ts + ttl_seconds,
            }
        elif action == "release":
            if cur and cur.get("holder_chat_id") == chat_id:
                locks.pop(res_key, None)
        return reg

    updated = update_json_locked(REGISTRY_PATH, empty_registry(), _mutate)
    return (updated.get("trees") or {}).get(root_chat_id, {}).get("locks", {})


def renew_locks_heartbeat(chat_id: str, ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS) -> int:
    """Refreshes heartbeat_at and expires_at for any resource locks held by chat_id."""
    if not chat_id:
        return 0
    reg = read_json_safe(REGISTRY_PATH, empty_registry())
    node = (reg.get("nodes") or {}).get(chat_id)
    if not node:
        return 0
    root_id = node.get("root_chat_id")
    locks = ((reg.get("trees") or {}).get(root_id) or {}).get("locks") or {}
    if not any(v.get("holder_chat_id") == chat_id for v in locks.values()):
        return 0

    renewed = {"count": 0}

    def _mutate(cur_reg: dict) -> dict:
        t_locks = ((cur_reg.get("trees") or {}).get(root_id) or {}).get("locks") or {}
        now_ts = time.time()
        for lv in t_locks.values():
            if lv.get("holder_chat_id") == chat_id:
                lv["heartbeat_at"] = now_iso()
                lv["heartbeat_ts"] = now_ts
                lv["expires_at"] = now_ts + ttl_seconds
                renewed["count"] += 1
        return cur_reg

    update_json_locked(REGISTRY_PATH, empty_registry(), _mutate)
    return renewed["count"]


def _archive_single_tree(reg: dict, root_chat_id: str, info_out: dict | None = None) -> str | None:
    trees = reg.get("trees") or {}
    nodes = reg.get("nodes") or {}
    tree = trees.pop(root_chat_id, None)
    if not tree:
        return None
    tree_nodes = {cid: n for cid, n in list(nodes.items()) if n.get("root_chat_id") == root_chat_id}
    for cid in tree_nodes:
        nodes.pop(cid, None)
    month_dir = os.path.join(ARCHIVE_DIR, time.strftime("%Y-%m"))
    os.makedirs(month_dir, exist_ok=True)
    mid = sanitize_slug(tree.get("matrioska_id") or root_chat_id[:8])
    arch_path = os.path.join(month_dir, f"{mid}_{root_chat_id[:8]}.json")
    write_json_atomic(arch_path, {"archived_at": now_iso(), "tree": tree, "nodes": tree_nodes})
    if info_out is not None:
        info_out["archive_path"] = arch_path
    return arch_path


def close_tree_in_registry(root_chat_id: str, archive_now: bool = False) -> dict:
    """Marks a Matrioska tree CLOSED and optionally moves it into archive/YYYY-MM/."""
    info = {"root_chat_id": root_chat_id, "closed": False, "archive_path": None}

    def _mutate(reg: dict) -> dict:
        trees = reg.setdefault("trees", {})
        nodes = reg.setdefault("nodes", {})
        tree = trees.get(root_chat_id)
        if not tree:
            return reg
        tree["status"] = "CLOSED"
        tree["closed_at"] = now_iso()
        tree["closed_ts"] = time.time()
        tree["locks"] = {}
        info["closed"] = True
        info["matrioska_id"] = tree.get("matrioska_id") or root_chat_id[:8]
        for n in nodes.values():
            if n.get("root_chat_id") == root_chat_id and n.get("status") not in ("DONE", "ARCHIVED"):
                n["status"] = "DONE"
                n["updated_at"] = now_iso()
        if archive_now:
            _archive_single_tree(reg, root_chat_id, info)
        return reg

    update_json_locked(REGISTRY_PATH, empty_registry(), _mutate)
    return info


def gc_closed_trees(max_age_seconds: int = ARCHIVE_GRACE_SECONDS) -> list[str]:
    """Archives CLOSED trees older than max_age_seconds into archive/YYYY-MM/."""
    reg = read_json_safe(REGISTRY_PATH, empty_registry())
    now_ts = time.time()
    eligible = [
        rid for rid, t in (reg.get("trees") or {}).items()
        if t.get("status") == "CLOSED" and (now_ts - float(t.get("closed_ts") or 0.0)) >= max_age_seconds
    ]
    if not eligible:
        return []
    archived_paths: list[str] = []

    def _mutate(cur: dict) -> dict:
        for rid in eligible:
            t = (cur.get("trees") or {}).get(rid)
            if t and t.get("status") == "CLOSED":
                ap = _archive_single_tree(cur, rid)
                if ap:
                    archived_paths.append(ap)
        return cur

    update_json_locked(REGISTRY_PATH, empty_registry(), _mutate)
    return archived_paths


def record_alert_in_registry(
    chat_id: str,
    code: str,
    reason: str,
    notify_mac: bool = True,
    cooldown_seconds: int = 120,
) -> dict:
    """Marks WAITING_HUMAN on node, dispatches critical notification, and forwards alert to orchestrator."""
    alert_info = {"chat_id": chat_id, "code": code, "reason": reason, "notified": False, "regia_id": None}

    def _stage(reg: dict) -> dict:
        nodes = reg.setdefault("nodes", {})
        node = nodes.get(chat_id)
        if not node:
            return reg
        prev = node.get("needs_human") or {}
        prev_ts = float(prev.get("alerted_ts") or 0.0)
        same_recent = (
            prev.get("code") == code
            and not prev.get("ack")
            and prev_ts > 0.0
            and (time.time() - prev_ts) < cooldown_seconds
        )
        node["status"] = "WAITING_HUMAN"
        node["needs_human"] = {
            "code": code,
            "reason": reason.strip()[:220],
            "alerted_at": prev.get("alerted_at") if same_recent else "",
            "alerted_ts": prev_ts if same_recent else 0.0,
            "ack": False,
        }
        node["updated_at"] = now_iso()
        alert_info["should_notify"] = not same_recent
        alert_info["title"] = node.get("title") or chat_id[:8]
        alert_info["root_chat_id"] = node.get("root_chat_id")
        alert_info["project_id"] = node.get("project_id") or ""
        tree = (reg.get("trees") or {}).get(node.get("root_chat_id") or "")
        if tree:
            alert_info["regia_id"] = tree.get("active_regia_id") or node.get("root_chat_id")
            regia_node = nodes.get(alert_info["regia_id"] or "") or {}
            alert_info["regia_project_id"] = regia_node.get("project_id") or ""
            alert_info["group_id"] = tree.get("group_id") or ""
        return reg

    update_json_locked(REGISTRY_PATH, empty_registry(), _stage)

    if notify_mac and alert_info.get("should_notify"):
        ok, err = send_notification(
            BRAND_TITLE,
            f"Action required: {alert_info.get('title', chat_id[:8])}",
            reason,
            priority="critical",
        )
        alert_info["notified"] = ok
        if err:
            alert_info["notify_error"] = err
        if ok:
            def _mark_emitted(reg: dict) -> dict:
                n = (reg.get("nodes") or {}).get(chat_id)
                if n and n.get("needs_human"):
                    n["needs_human"]["alerted_at"] = now_iso()
                    n["needs_human"]["alerted_ts"] = time.time()
                return reg
            update_json_locked(REGISTRY_PATH, empty_registry(), _mark_emitted)

    regia_id = alert_info.get("regia_id")
    if alert_info.get("should_notify") and regia_id and regia_id != chat_id:
        write_bridge_message(
            from_chat_id=chat_id,
            from_project_id=alert_info.get("project_id") or "",
            to_chat_id=regia_id,
            to_project_id=alert_info.get("regia_project_id") or "",
            kind="ALERT",
            summary=f"[{code}] {alert_info.get('title', chat_id[:8])}: {reason} (conversation://{chat_id})",
            group_id=alert_info.get("group_id"),
            hop_count=0,
        )
    return alert_info


reload_config()
