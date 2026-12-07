#!/usr/bin/env python3
"""Configuration, runtime paths, local overrides, and domain definitions for God Mode."""

import json
import os
from pathlib import Path
import re
import sys
import tempfile

_ALL_EXPORTED_CFG = ['LOCAL_CONFIG_PATH', 'LOCAL_CONFIG', 'BRAND_TITLE', 'DEFAULT_LANGUAGE', 'STATUS_BAR_LANG', 'STATUS_BAR_CFG', 'COMPACTION_THRESHOLD', 'SYSTEM_PROMPT_ESTIMATE', 'DORMANT_IDLE_SECONDS', 'BRIDGE_ACK_TIMEOUT_SECONDS', 'RUNTIME_DIR', 'BRAIN_DIR', 'REGISTRY_PATH', 'PROJECTS_MAP_PATH', 'PROTECTED_REPOS_PATH', 'BRIDGE_INBOX_DIR', 'BRIDGE_FALLBACK_INBOX_DIR', 'ALERT_FALLBACK_SPOOL_DIR', 'SNAPSHOTS_DIR', 'PROMOTIONS_LOG_PATH', 'ARCHIVE_DIR', 'DISABLED_SENTINEL_PATH', 'LAST_NOTIFY_PATH', 'HOOK_ERRORS_LOG', 'LOCK_EVENTS_LOG', 'SERVER_SESSION_PATH', 'VALIDATED_ACCESS_PATH', 'VALID_DOMAINS', 'HEAVY_CODING_DOMAINS', 'FLASH_DEFAULT_DOMAINS', 'RISKY_DOMAINS', 'PROTECTED_ROOT_MANIFESTS', 'DOMAIN_LABELS', 'DOMAIN_KEYWORDS', 'DOMAIN_FORBIDDEN_TERMS', 'ISOLATION_PAIRS', 'RISKY_WORDS', 'EXTRA_SAFE_READONLY_PREFIXES', 'EXTRA_AUDIT_TERMS', 'SCRIPT_DIR', 'PLUGIN_ROOT', 'DEFAULT_LOCAL_CONFIG_PATH', 'DEFAULT_RUNTIME_DIR', 'DEFAULT_BRAIN_DIR', 'DEFAULT_LOCK_TTL_SECONDS', 'GLOBAL_NOTIFY_DEBOUNCE_SECONDS', 'ARCHIVE_GRACE_SECONDS', 'MAX_DEPTH', 'MAX_ACTIVE_CHILDREN', 'MAX_ROUTING_HOPS', 'CURRENT_SCHEMA_VERSION', 'LEGACY_SCHEMA_VERSION', 'ANTIGRAVITY_BUNDLE_ID', 'TERMINAL_NOTIFIER_CANDIDATES', 'BASE_VALID_DOMAINS', 'ACTIVE_NODE_STATUSES', 'STATUS_EMOJIS', 'BASE_HEAVY_CODING_DOMAINS', 'BASE_FLASH_DEFAULT_DOMAINS', 'BASE_PROTECTED_ROOT_MANIFESTS', 'BASE_DOMAIN_LABELS', 'BASE_DOMAIN_KEYWORDS', 'BASE_RISKY_WORDS', 'STOPWORDS', 'HUMAN_BLOCKER_PATTERNS', 'SAFE_ENV_TEMPLATE_NAMES']


def sanitize_slug(raw: str) -> str:
    import uuid
    slug = re.sub(r"[^a-z0-9_]+", "_", str(raw or "").lower()).strip("_")
    return slug or f"chat_{uuid.uuid4().hex[:6]}"


SCRIPT_DIR = Path(__file__).resolve().parent.parent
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
CURRENT_SCHEMA_VERSION = "1.2.0"
LEGACY_SCHEMA_VERSION = "1.1.0"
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
    "marketing",
    "sales",
    "operations",
    "logistics",
    "custom",
})

ACTIVE_NODE_STATUSES = frozenset({
    "ACTIVE",
    "WAITING_HUMAN",
    "BLOCKED",
})

STATUS_EMOJIS = {
    "ACTIVE": "🟢",
    "WAITING_HUMAN": "🟡",
    "BLOCKED": "❌",
    "DONE": "✅",
    "ARCHIVED": "✅",
}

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
    "marketing",
    "sales",
    "operations",
    "logistics",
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
    "marketing": "Marketing",
    "sales": "Sales",
    "operations": "Operations",
    "logistics": "Logistics",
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
    "marketing": {
        "marketing", "campaign", "launch", "social", "content", "editorial",
        "newsletter", "seo", "storytelling", "piano editoriale", "lancio",
    },
    "sales": {
        "sales", "proposal", "quote", "pricing", "crm", "pipeline", "deal",
        "commerciale", "preventivo", "offerta",
    },
    "operations": {
        "operations", "onboarding", "golive", "support", "training", "checklist",
        "operativo", "avvio", "formazione",
    },
    "logistics": {
        "logistics", "hardware", "shipping", "inventory", "warehouse", "delivery",
        "logistica", "spedizione", "magazzino",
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
STATUS_BAR_CFG: dict = {}
COMPACTION_THRESHOLD = 400_000
SYSTEM_PROMPT_ESTIMATE = 46_000
DORMANT_IDLE_SECONDS = 300
BRIDGE_ACK_TIMEOUT_SECONDS = 300
RUNTIME_DIR = DEFAULT_RUNTIME_DIR
BRAIN_DIR = DEFAULT_BRAIN_DIR
REGISTRY_PATH = ""
PROJECTS_MAP_PATH = ""
PROTECTED_REPOS_PATH = ""
BRIDGE_INBOX_DIR = ""
BRIDGE_FALLBACK_INBOX_DIR = ""
ALERT_FALLBACK_SPOOL_DIR = ""
SNAPSHOTS_DIR = ""
PROMOTIONS_LOG_PATH = ""
ARCHIVE_DIR = ""
DISABLED_SENTINEL_PATH = ""
LAST_NOTIFY_PATH = ""
HOOK_ERRORS_LOG = ""
LOCK_EVENTS_LOG = ""
SERVER_SESSION_PATH = ""
VALIDATED_ACCESS_PATH = ""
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




SAFE_ENV_TEMPLATE_NAMES = frozenset({".env.example", ".env.sample", ".env.template", ".env.dist"})

LOCAL_SETUP_PRESETS = {
    "software": {
        "project_type": "programmazione",
        "extra_domains": {
            "qa_automation": {
                "label": "QA Automation",
                "keywords": ["e2e", "regression", "playwright", "coverage"],
                "heavy_coding": False,
                "default_model": "flash",
            },
        },
    },
    "creative": {
        "project_type": "grafica",
        "extra_domains": {
            "video_stage": {
                "label": "Video & Stage",
                "keywords": ["video", "webgl", "ffmpeg", "render", "motion"],
                "heavy_coding": False,
                "default_model": "pro",
            },
        },
    },
    "marketing": {
        "project_type": "documentazione",
        "extra_domains": {
            "campaign_ops": {
                "label": "Campaign Ops",
                "keywords": ["campaign", "newsletter", "launch", "funnel"],
                "heavy_coding": False,
                "default_model": "flash",
            },
        },
    },
    "research": {
        "project_type": "ricerca",
        "extra_domains": {
            "intelligence": {
                "label": "Research & Intel",
                "keywords": ["benchmark", "sources", "transcript", "citations"],
                "heavy_coding": False,
                "default_model": "pro",
            },
        },
    },
}


def resolve_local_config_path(config_path: str | None = None) -> str:
    """Resolves local override JSON, falling back to PLUGIN_ROOT/god-mode-local.json in sandboxes."""
    reg_mod = sys.modules.get("god_mode_registry")
    eff_default_local = getattr(reg_mod, "DEFAULT_LOCAL_CONFIG_PATH", DEFAULT_LOCAL_CONFIG_PATH) if reg_mod else DEFAULT_LOCAL_CONFIG_PATH
    eff_plugin_root = getattr(reg_mod, "PLUGIN_ROOT", PLUGIN_ROOT) if reg_mod else PLUGIN_ROOT
    explicit = config_path or os.environ.get("GOD_MODE_LOCAL_CONFIG", "").strip()
    if explicit:
        return os.path.expanduser(explicit)
    candidates = [
        eff_default_local,
        os.path.join(str(eff_plugin_root), "god-mode-local.json"),
    ]
    for cand in candidates:
        try:
            if cand and os.path.isfile(cand) and os.access(cand, os.R_OK):
                with open(cand, "r", encoding="utf-8"):
                    return cand
        except OSError:
            continue
    return eff_default_local



def load_local_config(config_path: str | None = None) -> dict:
    """Loads optional user-local overrides from outside the repository or sandbox-readable PLUGIN_ROOT."""
    target = resolve_local_config_path(config_path)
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
    global LOCAL_CONFIG_PATH, LOCAL_CONFIG, BRAND_TITLE, DEFAULT_LANGUAGE, STATUS_BAR_LANG, STATUS_BAR_CFG
    global COMPACTION_THRESHOLD, SYSTEM_PROMPT_ESTIMATE
    global RUNTIME_DIR, BRAIN_DIR, REGISTRY_PATH, PROJECTS_MAP_PATH, PROTECTED_REPOS_PATH, BRIDGE_INBOX_DIR
    global BRIDGE_FALLBACK_INBOX_DIR, ALERT_FALLBACK_SPOOL_DIR, SNAPSHOTS_DIR, PROMOTIONS_LOG_PATH
    global ARCHIVE_DIR, DISABLED_SENTINEL_PATH, LAST_NOTIFY_PATH, HOOK_ERRORS_LOG, LOCK_EVENTS_LOG
    global SERVER_SESSION_PATH, VALIDATED_ACCESS_PATH
    global VALID_DOMAINS, HEAVY_CODING_DOMAINS, FLASH_DEFAULT_DOMAINS, RISKY_DOMAINS
    global PROTECTED_ROOT_MANIFESTS, DOMAIN_LABELS, DOMAIN_KEYWORDS, DOMAIN_FORBIDDEN_TERMS
    global ISOLATION_PAIRS, RISKY_WORDS, EXTRA_SAFE_READONLY_PREFIXES, EXTRA_AUDIT_TERMS

    LOCAL_CONFIG_PATH = resolve_local_config_path(config_path)
    cfg = load_local_config(LOCAL_CONFIG_PATH)
    LOCAL_CONFIG = cfg

    BRAND_TITLE = str(cfg.get("brand_title") or "Antigravity God Mode").strip() or "Antigravity God Mode"
    lang_raw = str(cfg.get("language") or "en").strip().lower()
    DEFAULT_LANGUAGE = "it" if lang_raw == "it" else "en"

    sb_cfg = cfg.get("status_bar") if isinstance(cfg.get("status_bar"), dict) else {}
    STATUS_BAR_CFG = dict(sb_cfg)
    sb_lang_raw = str(sb_cfg.get("lang") or DEFAULT_LANGUAGE).strip().lower()
    STATUS_BAR_LANG = "it" if sb_lang_raw == "it" else "en"
    COMPACTION_THRESHOLD = int(sb_cfg.get("compaction_threshold") or 400_000)
    SYSTEM_PROMPT_ESTIMATE = int(sb_cfg.get("system_prompt_estimate") or 46_000)

    env_runtime = os.environ.get("GOD_MODE_RUNTIME_DIR", "").strip()
    cfg_runtime = str(cfg.get("runtime_dir") or "").strip()
    fallback_runtime = DEFAULT_RUNTIME_DIR
    if not env_runtime and not cfg_runtime:
        reg_mod = sys.modules.get("god_mode_registry")
        eff_plugin_root = getattr(reg_mod, "PLUGIN_ROOT", PLUGIN_ROOT) if reg_mod else PLUGIN_ROOT
        plugin_rt = os.path.join(str(eff_plugin_root), "runtime")
        if os.path.isfile(os.path.join(plugin_rt, "registry.json")) and not os.path.isfile(
            os.path.join(DEFAULT_RUNTIME_DIR, "registry.json")
        ):
            fallback_runtime = plugin_rt
    RUNTIME_DIR = os.path.abspath(os.path.expanduser(env_runtime or cfg_runtime or fallback_runtime))

    env_brain = (os.environ.get("GOD_MODE_BRAIN_DIR") or os.environ.get("ANTIGRAVITY_BRAIN_DIR") or "").strip()
    cfg_brain = str(cfg.get("brain_dir") or "").strip()
    BRAIN_DIR = os.path.abspath(os.path.expanduser(env_brain or cfg_brain or DEFAULT_BRAIN_DIR))

    REGISTRY_PATH = os.path.join(RUNTIME_DIR, "registry.json")
    PROJECTS_MAP_PATH = os.path.join(RUNTIME_DIR, "projects_map.json")
    PROTECTED_REPOS_PATH = os.path.join(RUNTIME_DIR, "protected_repos.json")
    BRIDGE_INBOX_DIR = os.path.join(RUNTIME_DIR, "bridge", "inbox")
    env_fb = os.environ.get("GOD_MODE_BRIDGE_FALLBACK_DIR", "").strip()
    BRIDGE_FALLBACK_INBOX_DIR = os.path.abspath(os.path.expanduser(env_fb)) if env_fb else os.path.join(
        tempfile.gettempdir(),
        f"antigravity_god_mode_bridge_{os.getuid() if hasattr(os, 'getuid') else 'user'}",
        "inbox",
    )
    env_af = os.environ.get("GOD_MODE_ALERT_FALLBACK_DIR", "").strip()
    ALERT_FALLBACK_SPOOL_DIR = os.path.abspath(os.path.expanduser(env_af)) if env_af else os.path.join(
        tempfile.gettempdir(),
        f"antigravity_god_mode_alerts_{os.getuid() if hasattr(os, 'getuid') else 'user'}",
    )
    SNAPSHOTS_DIR = os.path.join(RUNTIME_DIR, "snapshots")
    PROMOTIONS_LOG_PATH = os.path.join(RUNTIME_DIR, "promotions_log.jsonl")
    ARCHIVE_DIR = os.path.join(RUNTIME_DIR, "archive")
    DISABLED_SENTINEL_PATH = os.path.join(RUNTIME_DIR, "DISABLED")
    LAST_NOTIFY_PATH = os.path.join(RUNTIME_DIR, "last_notify.json")
    HOOK_ERRORS_LOG = os.path.join(RUNTIME_DIR, "hook_errors.log")
    LOCK_EVENTS_LOG = os.path.join(RUNTIME_DIR, "lock_events.log")
    SERVER_SESSION_PATH = os.path.join(RUNTIME_DIR, "server_session.json")
    VALIDATED_ACCESS_PATH = os.path.join(RUNTIME_DIR, "validated_access.json")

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
    reg_mod = sys.modules.get("god_mode_registry")
    if reg_mod is not None:
        g = globals()
        _skip_overwrite = {"SCRIPT_DIR", "PLUGIN_ROOT", "DEFAULT_LOCAL_CONFIG_PATH"}
        for _k in _ALL_EXPORTED_CFG:
            if _k in g and _k not in _skip_overwrite:
                setattr(reg_mod, _k, g[_k])
    return cfg



reload_config()
