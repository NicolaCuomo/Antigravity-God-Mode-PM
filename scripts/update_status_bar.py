#!/usr/bin/env python3
"""
Generates a compact 5-box status bar HTML widget with real context memory
metrics, compaction counter (Compact X/N), and active human-intervention banners.
Supports English (default) and Italian labels via --lang or god-mode-local.json.
"""

import argparse
import html
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
REGISTRY_MOD_PATH = SCRIPT_DIR / "god_mode_registry.py"

COMPACTION_THRESHOLD = 400_000
SYSTEM_PROMPT_ESTIMATE = 46_000

STATUS_STYLE = {
    "OK": ("var(--success)", "color-mix(in srgb, var(--success) 16%, var(--card))", "var(--success)"),
    "ORA": ("var(--warning)", "color-mix(in srgb, var(--warning) 16%, var(--card))", "var(--warning)"),
    "ERRORE": ("var(--error)", "color-mix(in srgb, var(--error) 16%, var(--card))", "var(--error)"),
    "CAMBIATO": ("var(--error)", "color-mix(in srgb, var(--error) 16%, var(--card))", "var(--error)"),
    "ATTESA": ("var(--card-border)", "var(--card)", "var(--muted-foreground)"),
}

STATE_ALIASES = {
    "OK": "OK",
    "ORA": "ORA",
    "NOW": "ORA",
    "WARN": "ORA",
    "ERRORE": "ERRORE",
    "ERROR": "ERRORE",
    "FAIL": "ERRORE",
    "ATTESA": "ATTESA",
    "WAIT": "ATTESA",
    "PENDING": "ATTESA",
    "CAMBIATO": "CAMBIATO",
    "CHANGED": "CAMBIATO",
    "AUTO": "AUTO",
}

BOX_TITLES = {
    "en": {
        "locale": "1. Local",
        "git": "2. Git",
        "build": "3. Checks",
        "live": "4. Live",
        "argomento": "5. Chat",
    },
    "it": {
        "locale": "1. Sul Mac",
        "git": "2. Git",
        "build": "3. Controlli",
        "live": "4. Online",
        "argomento": "5. Chat",
    },
}

SPEAKING_LABELS = {
    "en": {
        "locale": {"OK": "LOCAL OK", "ORA": "CHECK NOW", "ERRORE": "BROKEN", "ATTESA": "PENDING"},
        "git": {"OK": "SAVED", "ORA": "UNSAVED", "ERRORE": "GIT ERROR", "ATTESA": "NO GIT"},
        "build": {"OK": "VERIFIED", "ORA": "TEST NOW", "ERRORE": "FAILED", "ATTESA": "PENDING"},
        "live": {"OK": "ONLINE", "ORA": "DEPLOY DUE", "ERRORE": "LIVE ERROR", "ATTESA": "LOCAL ONLY"},
        "argomento": {"OK": "SAME TOPIC", "CAMBIATO": "NEW CHAT"},
    },
    "it": {
        "locale": {"OK": "OK SUL MAC", "ORA": "DA CONTROLLARE", "ERRORE": "ROTTO", "ATTESA": "IN ATTESA"},
        "git": {"OK": "SALVATO", "ORA": "DA SALVARE", "ERRORE": "ERRORE GIT", "ATTESA": "SENZA GIT"},
        "build": {"OK": "VERIFICATO", "ORA": "DA TESTARE", "ERRORE": "FALLITO", "ATTESA": "DA FARE"},
        "live": {"OK": "ONLINE", "ORA": "DA PUBBLICARE", "ERRORE": "ERRORE LIVE", "ATTESA": "SOLO SUL MAC"},
        "argomento": {"OK": "STESSO TEMA", "CAMBIATO": "NUOVA CHAT"},
    },
}

PROJECT_TYPE_ALIASES = {
    "programmazione": "programmazione",
    "programming": "programmazione",
    "software_product": "programmazione",
    "software": "programmazione",
    "code": "programmazione",
    "auto": "programmazione",
    "grafica": "grafica",
    "design": "grafica",
    "design_media": "grafica",
    "video": "grafica",
    "media": "grafica",
    "documentazione": "documentazione",
    "docs": "documentazione",
    "docs_copy": "documentazione",
    "copy": "documentazione",
    "documentation": "documentazione",
    "ricerca": "ricerca",
    "research": "ricerca",
    "analysis": "ricerca",
    "ricerche": "ricerca",
}

PROJECT_TYPE_PRESETS = {
    "programmazione": {
        "badge": {"en": "Coding", "it": "Programmazione"},
        "titles": BOX_TITLES,
        "labels": SPEAKING_LABELS,
    },
    "grafica": {
        "badge": {"en": "Design & Video", "it": "Grafica & Video"},
        "titles": {
            "en": {"locale": "1. Local Files", "git": "2. Brand Kit", "build": "3. Preview", "live": "4. Exported", "argomento": "5. Chat"},
            "it": {"locale": "1. File Locali", "git": "2. Brand Kit", "build": "3. Anteprima", "live": "4. Esportato", "argomento": "5. Chat"},
        },
        "labels": {
            "en": {
                "locale": {"OK": "ASSETS READY", "ORA": "UPDATE NOW", "ERRORE": "MISSING", "ATTESA": "PENDING"},
                "git": {"OK": "BRAND ALIGNED", "ORA": "CHECK BRAND", "ERRORE": "OFF BRAND", "ATTESA": "NOT SET"},
                "build": {"OK": "PREVIEW OK", "ORA": "REVIEW NOW", "ERRORE": "DEFECT", "ATTESA": "PENDING"},
                "live": {"OK": "EXPORTED", "ORA": "EXPORT DUE", "ERRORE": "EXPORT FAIL", "ATTESA": "DRAFT ONLY"},
                "argomento": {"OK": "SAME TOPIC", "CAMBIATO": "NEW CHAT"},
            },
            "it": {
                "locale": {"OK": "FILE PRONTI", "ORA": "AGGIORNA ORA", "ERRORE": "MANCANTE", "ATTESA": "IN ATTESA"},
                "git": {"OK": "ALLINEATO", "ORA": "VERIFICA KIT", "ERRORE": "FUORI BRAND", "ATTESA": "NON IMPOSTATO"},
                "build": {"OK": "ANTEPRIMA OK", "ORA": "DA RIVEDERE", "ERRORE": "DIFETTO", "ATTESA": "DA FARE"},
                "live": {"OK": "ESPORTATO", "ORA": "DA ESPORTARE", "ERRORE": "ERRORE EXPORT", "ATTESA": "SOLO BOZZA"},
                "argomento": {"OK": "STESSO TEMA", "CAMBIATO": "NUOVA CHAT"},
            },
        },
    },
    "documentazione": {
        "badge": {"en": "Docs & Copy", "it": "Documentazione"},
        "titles": {
            "en": {"locale": "1. Draft", "git": "2. Sources", "build": "3. Review", "live": "4. Shared", "argomento": "5. Chat"},
            "it": {"locale": "1. Bozza", "git": "2. Fonti", "build": "3. Revisione", "live": "4. Condiviso", "argomento": "5. Chat"},
        },
        "labels": {
            "en": {
                "locale": {"OK": "DRAFT READY", "ORA": "EDIT NOW", "ERRORE": "INCOMPLETE", "ATTESA": "PENDING"},
                "git": {"OK": "SOURCES LINKED", "ORA": "VERIFY LINKS", "ERRORE": "MISSING REF", "ATTESA": "NO SOURCES"},
                "build": {"OK": "REVIEWED", "ORA": "REVIEW DUE", "ERRORE": "ISSUES", "ATTESA": "PENDING"},
                "live": {"OK": "SHARED", "ORA": "PUBLISH DUE", "ERRORE": "SYNC ERROR", "ATTESA": "LOCAL DRAFT"},
                "argomento": {"OK": "SAME TOPIC", "CAMBIATO": "NEW CHAT"},
            },
            "it": {
                "locale": {"OK": "BOZZA PRONTA", "ORA": "MODIFICA ORA", "ERRORE": "INCOMPLETA", "ATTESA": "IN ATTESA"},
                "git": {"OK": "FONTI OK", "ORA": "VERIFICA LINK", "ERRORE": "FONTI ASSENTI", "ATTESA": "SENZA FONTI"},
                "build": {"OK": "REVISIONATO", "ORA": "DA RIVEDERE", "ERRORE": "ERRORI", "ATTESA": "DA FARE"},
                "live": {"OK": "CONDIVISO", "ORA": "DA CONDIVIDERE", "ERRORE": "ERRORE SYNC", "ATTESA": "SOLO BOZZA"},
                "argomento": {"OK": "STESSO TEMA", "CAMBIATO": "NUOVA CHAT"},
            },
        },
    },
    "ricerca": {
        "badge": {"en": "Research", "it": "Ricerca"},
        "titles": {
            "en": {"locale": "1. Goal", "git": "2. Real Sources", "build": "3. Checks", "live": "4. Synthesis", "argomento": "5. Chat"},
            "it": {"locale": "1. Obiettivo", "git": "2. Fonti Reali", "build": "3. Verifiche", "live": "4. Sintesi", "argomento": "5. Chat"},
        },
        "labels": {
            "en": {
                "locale": {"OK": "SCOPED", "ORA": "CLARIFY NOW", "ERRORE": "UNCLEAR", "ATTESA": "PENDING"},
                "git": {"OK": "VERIFIED", "ORA": "CHECK SOURCES", "ERRORE": "UNVERIFIED", "ATTESA": "NO SOURCES"},
                "build": {"OK": "CROSS-CHECKED", "ORA": "VERIFY NOW", "ERRORE": "CONTRADICTED", "ATTESA": "PENDING"},
                "live": {"OK": "SYNTHESIS OK", "ORA": "WRAP UP NOW", "ERRORE": "INCOMPLETE", "ATTESA": "IN PROGRESS"},
                "argomento": {"OK": "SAME TOPIC", "CAMBIATO": "NEW CHAT"},
            },
            "it": {
                "locale": {"OK": "DEFINITO", "ORA": "CHIARIRE ORA", "ERRORE": "CONFUSO", "ATTESA": "IN ATTESA"},
                "git": {"OK": "VERIFICATE", "ORA": "CERCA FONTI", "ERRORE": "NON VERIFICATE", "ATTESA": "SENZA FONTI"},
                "build": {"OK": "CONFERMATO", "ORA": "DA VERIFICARE", "ERRORE": "DISCORDANTE", "ATTESA": "DA FARE"},
                "live": {"OK": "SINTESI PRONTA", "ORA": "CHIUDI SINTESI", "ERRORE": "INCOMPLETA", "ATTESA": "IN CORSO"},
                "argomento": {"OK": "STESSO TEMA", "CAMBIATO": "NUOVA CHAT"},
            },
        },
    },
}


def normalize_project_type(raw: str | None) -> str:
    cleaned = str(raw or "").strip().lower()
    return PROJECT_TYPE_ALIASES.get(cleaned, "programmazione")


def resolve_box_config(project_type: str, lang: str, sb_cfg: dict | None = None) -> tuple[dict, dict, str]:
    """Resolves preset titles, speaking labels, and inline badge applying local custom overrides."""
    preset = PROJECT_TYPE_PRESETS.get(project_type, PROJECT_TYPE_PRESETS["programmazione"])
    titles = dict(preset["titles"].get(lang, preset["titles"]["en"]))
    base_labels = preset["labels"].get(lang, preset["labels"]["en"])
    labels = {k: dict(v) for k, v in base_labels.items()}
    badge = preset["badge"].get(lang, preset["badge"]["en"])

    if isinstance(sb_cfg, dict):
        custom_titles = sb_cfg.get("custom_titles")
        if isinstance(custom_titles, dict):
            for k in ("locale", "git", "build", "live", "argomento"):
                if str(custom_titles.get(k) or "").strip():
                    titles[k] = str(custom_titles[k]).strip()
        custom_labels = sb_cfg.get("custom_labels")
        if isinstance(custom_labels, dict):
            for k, mapping in custom_labels.items():
                if k in labels and isinstance(mapping, dict):
                    for st_k, st_val in mapping.items():
                        if str(st_val or "").strip():
                            labels[k][st_k] = str(st_val).strip()
        if str(sb_cfg.get("project_badge") or "").strip():
            badge = str(sb_cfg["project_badge"]).strip()
    return titles, labels, badge


def _load_registry_module():
    if not REGISTRY_MOD_PATH.exists():
        return None
    try:
        spec = importlib.util.spec_from_file_location("god_mode_registry", str(REGISTRY_MOD_PATH))
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    except Exception:
        return None
    return None


def _normalize_state(value: str, arg_name: str) -> str:
    norm = STATE_ALIASES.get(str(value or "").strip().upper())
    if not norm:
        raise ValueError(f"Invalid value '{value}' for {arg_name}")
    if arg_name == "argomento" and norm not in ("OK", "CAMBIATO"):
        raise ValueError(f"Invalid topic state '{value}' (expected OK or CHANGED/CAMBIATO)")
    if arg_name in ("locale", "build") and norm == "AUTO":
        raise ValueError(f"AUTO is not valid for {arg_name}")
    if arg_name != "argomento" and norm == "CAMBIATO":
        raise ValueError(f"CAMBIATO/CHANGED is only valid for topic")
    return norm


def extract_chat_id(out_path: str, explicit_chat_id: str | None) -> str | None:
    """Resolves conversation ID from CLI arg, /brain/<chat_id>/ path, or env vars."""
    if explicit_chat_id:
        return explicit_chat_id
    norm = os.path.abspath(out_path).replace("\\", "/")
    match = re.search(r"/brain/([0-9a-fA-F-]{36}|[A-Za-z0-9._-]+)/", norm)
    if match:
        return match.group(1)
    env_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or os.environ.get("CHAT_ID")
    return env_id.strip() if env_id else None


def _extract_content_chars(obj: dict, raw_len: int) -> int:
    """Estimates payload characters excluding JSON wrapper metadata."""
    total = 0
    for key in ("content", "thinking", "tool_calls"):
        val = obj.get(key)
        if val:
            total += len(val) if isinstance(val, str) else len(json.dumps(val, ensure_ascii=False))
    return total if total > 0 else raw_len


def _is_compaction_checkpoint(obj: dict | None, line: str) -> bool:
    """Detects actual compaction checkpoints while ignoring quoted mentions."""
    if isinstance(obj, dict):
        entry_type = obj.get("type")
        if entry_type == "CHECKPOINT":
            return True
        if entry_type == "SYSTEM_MESSAGE" and "Resuming from a compaction" in str(obj.get("content", "")):
            return True
        return False
    return '"CHECKPOINT"' in line


def resolve_model_context_window(model_name: str | None) -> int | None:
    """Returns physical context window size for known models, or None when unknown/absent."""
    if not model_name or not isinstance(model_name, str):
        return None
    m = model_name.strip().lower()
    if not m:
        return None
    if m.startswith("gemini-"):
        return 1_000_000
    if m.startswith("claude-"):
        if "[1m]" in m or re.search(r"(?:^|[^a-z0-9])1m(?:$|[^a-z0-9])", m):
            return 1_000_000
        return 200_000
    if m.startswith("gpt-4.1"):
        return 1_000_000
    if m.startswith("gpt-4o"):
        return 128_000
    if m == "o3" or m.startswith("o3-") or m == "o4" or m.startswith("o4-"):
        return 200_000
    return None


def compute_memory_metrics(transcript_path: str, threshold: int = COMPACTION_THRESHOLD, system_estimate: int = SYSTEM_PROMPT_ESTIMATE) -> dict:
    """Computes post-compaction memory saturation from real API token usage."""
    if not transcript_path or not os.path.exists(transcript_path):
        return {
            "pct": None,
            "active_tokens": 0,
            "compactions": 0,
            "steps": 0,
            "source": "missing",
            "model": None,
            "model_window": None,
            "lucidity_threshold": threshold,
            "effective_threshold": threshold,
            "lucidity_exceeded": False,
        }

    with open(transcript_path, "r", encoding="utf-8", errors="ignore") as f:
        lines = f.readlines()

    total_steps = len(lines)
    last_checkpoint_idx = -1
    compactions = 0
    last_planner_model: str | None = None
    last_any_model: str | None = None

    for idx, line in enumerate(lines):
        has_cp = "CHECKPOINT" in line or "Resuming from a compaction" in line
        has_model = '"model"' in line
        if not has_cp and not has_model:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            obj = None
        if has_cp and _is_compaction_checkpoint(obj, line):
            last_checkpoint_idx = idx
            compactions += 1
        if has_model and isinstance(obj, dict):
            raw_model = obj.get("model")
            if isinstance(raw_model, str) and raw_model.strip():
                clean_model = raw_model.strip()
                last_any_model = clean_model
                if obj.get("type") == "PLANNER_RESPONSE":
                    last_planner_model = clean_model

    last_model = last_planner_model or last_any_model
    model_window = resolve_model_context_window(last_model)
    effective_threshold = (
        model_window
        if threshold == COMPACTION_THRESHOLD and model_window is not None and model_window > threshold
        else threshold
    )

    active_slice = lines[last_checkpoint_idx:] if last_checkpoint_idx >= 0 else lines
    post_checkpoint_chars = 0
    last_api_tokens = None
    post_api_chars = 0

    for rel_idx, line in enumerate(active_slice):
        raw_len = len(line)
        try:
            obj = json.loads(line)
        except Exception:
            obj = None

        content_len = _extract_content_chars(obj, raw_len) if isinstance(obj, dict) else raw_len
        post_checkpoint_chars += content_len

        if last_checkpoint_idx >= 0 and rel_idx == 0:
            continue

        if isinstance(obj, dict) and obj.get("type") == "PLANNER_RESPONSE":
            api_ctx = (obj.get("input_tokens") or 0) + (obj.get("cache_read_tokens") or 0)
            if api_ctx > 0:
                last_api_tokens = api_ctx + (obj.get("output_tokens") or 0)
                post_api_chars = 0
                continue

        if last_api_tokens is not None:
            post_api_chars += content_len

    if last_api_tokens is not None:
        active_tokens = last_api_tokens + (post_api_chars // 4)
        source = "api_tokens"
    else:
        active_tokens = system_estimate + (post_checkpoint_chars // 4)
        source = "char_estimate"

    pct = round((active_tokens / effective_threshold) * 100.0, 1)
    lucidity_exceeded = active_tokens >= threshold
    return {
        "pct": pct,
        "active_tokens": active_tokens,
        "compactions": compactions,
        "steps": total_steps,
        "source": source,
        "model": last_model,
        "model_window": model_window,
        "lucidity_threshold": threshold,
        "effective_threshold": effective_threshold,
        "lucidity_exceeded": lucidity_exceeded,
    }


def detect_repo_states(repo_path: str) -> dict:
    """Fast detection of Git dirty state and optional deploy drift."""
    info = {"git": "ATTESA", "live": "ATTESA", "dirty_count": 0, "last_commit": "", "last_deploy": ""}
    if not repo_path or not os.path.isdir(repo_path):
        return info

    try:
        res = subprocess.run(
            ["git", "-C", repo_path, "status", "--short"],
            capture_output=True,
            text=True,
            timeout=2.5,
        )
        if res.returncode != 0:
            return info
        dirty = [ln for ln in res.stdout.splitlines() if ln.strip()]
        info["dirty_count"] = len(dirty)
        info["git"] = "ORA" if dirty else "OK"

        log_res = subprocess.run(
            ["git", "-C", repo_path, "log", "-n", "1", "--format=%ad", "--date=short"],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        last_commit = log_res.stdout.strip() if log_res.returncode == 0 else ""
        info["last_commit"] = last_commit

        deploy_file = os.path.join(repo_path, "Changelog_Deploy.md")
        if os.path.exists(deploy_file) and last_commit:
            with open(deploy_file, "r", encoding="utf-8", errors="ignore") as df:
                head = df.read(2000)
            m = re.search(r"(\d{4}-\d{2}-\d{2})", head)
            if m:
                info["last_deploy"] = m.group(1)
                info["live"] = "ORA" if last_commit > m.group(1) else "OK"
    except Exception:
        pass
    return info


def memory_level(
    pct: float | None,
    compactions: int = 0,
    max_compacts: int = 3,
    lang: str = "en",
    lucidity_exceeded: bool = False,
) -> tuple[str, str, str]:
    """Maps memory percentage and compaction count to status levels."""
    if lang == "it":
        lbl_rollover, lbl_na, lbl_full, lbl_warn, lbl_clean = "CAMBIA CHAT", "N/D", "SATURA", "ATTENZIONE", "PULITA"
    else:
        lbl_rollover, lbl_na, lbl_full, lbl_warn, lbl_clean = "ROLLOVER", "N/A", "FULL", "WARNING", "CLEAN"

    if compactions >= max_compacts:
        val = pct if pct is not None else 100.0
        return lbl_rollover, "var(--error)", f"{max(15.0, min(100.0, val)):.1f}"
    if pct is None:
        return lbl_na, "var(--muted-foreground)", "0"
    if pct > 85.0:
        return lbl_full, "var(--error)", "100.0"
    if pct >= 60.0 or compactions == max_compacts - 1 or lucidity_exceeded:
        return lbl_warn, "var(--warning)", f"{min(100.0, pct):.1f}"
    return lbl_clean, "var(--success)", f"{min(100.0, pct):.1f}"


def _auto_copilot_note(
    locale: str,
    git: str,
    build: str,
    live: str,
    argomento: str,
    mem_label: str,
    repo_info: dict,
    compactions: int = 0,
    max_compacts: int = 3,
    lang: str = "en",
    lucidity_exceeded: bool = False,
    lucidity_k: int = 400,
) -> str:
    if lang == "it":
        if argomento == "CAMBIATO":
            return "Prossima mossa: apri una nuova chat dedicata per evitare errori."
        if compactions >= max_compacts:
            return f"Limite {compactions}/{max_compacts} compact raggiunto: passa subito a una chat nuova."
        if mem_label == "SATURA":
            return "Memoria piena: usa /compact oppure passa a una chat nuova."
        if "ERRORE" in (locale, git, build, live):
            return "Prossima mossa: risolvi il blocco segnalato in rosso prima di proseguire."
        if build == "ORA":
            return "Prossima mossa: esegui il controllo finale di compilazione e test."
        if git == "ORA":
            cnt = repo_info.get("dirty_count", 0)
            suffix = f" ({cnt} file modificati)" if cnt else ""
            return f"Prossima mossa: salva le modifiche in Git{suffix}."
        if live == "ORA":
            return "Prossima mossa: pubblica online per allineare locale e produzione."
        if compactions == max_compacts - 1:
            return f"Attenzione ({compactions}/{max_compacts} compact): al prossimo riempimento passa a una chat nuova."
        if mem_label == "ATTENZIONE":
            if lucidity_exceeded:
                return f"Soglia pratica di lucidità {lucidity_k}k superata: valuta breve pausa, /compact o subagent leggero."
            return "Memoria oltre il 60%: al termine usa /compact per alleggerire la chat."
        return "Copilot allineato: puoi continuare su questo passo."

    if argomento == "CAMBIATO":
        return "Next step: open a dedicated chat for this new topic."
    if compactions >= max_compacts:
        return f"Reached {compactions}/{max_compacts} compactions: roll over to a fresh chat now."
    if mem_label == "FULL":
        return "Context full: run /compact or roll over to a new chat."
    if "ERRORE" in (locale, git, build, live):
        return "Next step: resolve the red error before continuing."
    if build == "ORA":
        return "Next step: run final build and test checks."
    if git == "ORA":
        cnt = repo_info.get("dirty_count", 0)
        suffix = f" ({cnt} modified files)" if cnt else ""
        return f"Next step: commit pending changes in Git{suffix}."
    if live == "ORA":
        return "Next step: deploy to align local and production."
    if compactions == max_compacts - 1:
        return f"Warning ({compactions}/{max_compacts} compactions): roll over on next fill."
    if mem_label == "WARNING":
        if lucidity_exceeded:
            return f"Practical {lucidity_k}k lucidity threshold exceeded: consider a short break, /compact, or a lightweight subagent."
        return "Context above 60%: compact after this step to stay lean."
    return "All systems aligned: safe to continue."


def render_box(key: str, title: str, state: str, detail: str = "", lang: str = "en", labels_map: dict | None = None) -> str:
    """Renders one compact two-line status box."""
    border, bg, text_color = STATUS_STYLE[state]
    label_color = "var(--muted-foreground)" if state == "ATTESA" else "var(--foreground)"
    src_labels = labels_map or SPEAKING_LABELS.get(lang, SPEAKING_LABELS["en"])
    spoken = src_labels.get(key, {}).get(state, state)
    if detail:
        spoken = f"{spoken} ({detail})"
    return (
        f'<div class="px-2 py-1.5 rounded-md border flex flex-col justify-between gap-0.5" '
        f'style="background-color: {bg}; border-color: {border};">'
        f'<span class="text-[11px] font-medium leading-tight" style="color: {label_color};">{html.escape(title)}</span>'
        f'<span class="text-xs font-bold leading-tight tracking-tight" style="color: {text_color};">{html.escape(spoken)}</span>'
        f'</div>'
    )


def _read_recent_hook_errors(hook_errors_path: str, max_lines: int = 20) -> dict:
    """Inspects runtime/hook_errors.log so fail-open hook errors are never silent."""
    if not hook_errors_path or not os.path.isfile(hook_errors_path):
        return {"count": 0, "latest": ""}
    try:
        if os.path.getsize(hook_errors_path) <= 0:
            return {"count": 0, "latest": ""}
        with open(hook_errors_path, "r", encoding="utf-8", errors="ignore") as fp:
            lines = [ln.strip() for ln in fp.readlines() if ln.strip()]
        if not lines:
            return {"count": 0, "latest": ""}
        tail = lines[-max_lines:]
        return {"count": len(tail), "total_lines": len(lines), "latest": tail[-1][:180]}
    except OSError:
        return {"count": 0, "latest": ""}


def _render_hook_error_banner(hook_err_info: dict, lang: str = "en") -> list[str]:
    cnt = int(hook_err_info.get("count") or 0)
    if cnt <= 0:
        return []
    title = (
        f"Avviso hook ({cnt} errori recenti in hook_errors.log)"
        if lang == "it"
        else f"Hook warning ({cnt} recent error(s) in hook_errors.log)"
    )
    hint = (
        "Esegui god_mode.py doctor per ispezionare il dettaglio."
        if lang == "it"
        else "Run god_mode.py doctor to inspect details."
    )
    latest = html.escape(str(hook_err_info.get("latest") or hint))
    return [
        '<div class="px-2.5 py-1.5 rounded-md border flex items-center justify-between gap-2" style="background-color: color-mix(in srgb, var(--warning) 14%, var(--card)); border-color: var(--warning);">',
        '<div class="min-w-0">',
        f'<div class="font-semibold text-xs truncate" style="color: var(--warning);">{html.escape(title)}</div>',
        f'<div class="text-[11px] text-[var(--muted-foreground)] truncate">{latest}</div>',
        '</div>',
        '</div>',
    ]


def _render_alert_banners(alerts: list[dict], lang: str = "en") -> list[str]:
    if not alerts:
        return []
    out: list[str] = []
    heading = "Azione richiesta in" if lang == "it" else "Action required in"
    hint_text = "Link in chat qui sotto" if lang == "it" else "Link in chat below"
    fallback_reason = "Intervento umano richiesto" if lang == "it" else "Human confirmation required"
    for a in alerts[:3]:
        cid = html.escape(a["chat_id"])
        title = html.escape(a.get("title") or cid[:8])
        reason = html.escape(a.get("reason") or fallback_reason)
        st = str(a.get("status") or "WAITING_HUMAN").upper()
        emoji = html.escape(a.get("status_emoji") or ("❌" if st == "BLOCKED" else "🟡"))
        out.extend([
            '<div class="px-2.5 py-2 rounded-md border flex items-center justify-between gap-2" style="background-color: color-mix(in srgb, var(--error) 14%, var(--card)); border-color: var(--error);">',
            '<div class="min-w-0">',
            f'<div class="font-semibold text-xs truncate" style="color: var(--error);">{emoji} {heading} {title}</div>',
            f'<div class="text-xs text-[var(--foreground)] truncate">{reason}</div>',
            '</div>',
            f'<span class="shrink-0 px-2 py-0.5 rounded border text-[11px] font-medium" style="border-color: var(--error); color: var(--error); background-color: var(--card);">{hint_text}</span>',
            '</div>',
        ])
    return out


def build_html(args, metrics: dict, repo_info: dict, chat_id: str | None, reg_lib=None) -> tuple[str, dict]:
    """Builds compact HTML with zero blank lines for Antigravity agent-embed."""
    lang = args.lang
    pct = metrics["pct"]
    comp_count = int(metrics.get("compactions") or 0)
    lucidity_exceeded = bool(metrics.get("lucidity_exceeded"))
    effective_threshold = int(metrics.get("effective_threshold") or args.threshold or COMPACTION_THRESHOLD)
    lucidity_threshold = int(metrics.get("lucidity_threshold") or args.threshold or COMPACTION_THRESHOLD)
    mem_label, mem_color, bar_width = memory_level(
        pct,
        comp_count,
        args.max_compacts,
        lang=lang,
        lucidity_exceeded=lucidity_exceeded,
    )
    pct_text = f"{round(pct)}%" if pct is not None else ("N/D" if lang == "it" else "N/A")
    active_k = round(metrics["active_tokens"] / 1000) if metrics.get("active_tokens") else 0
    cap_k = effective_threshold // 1000
    lucidity_k = lucidity_threshold // 1000

    mem_word = "Memoria" if lang == "it" else "Memory"
    src_raw = str(metrics.get("source") or "missing")
    if lang == "it":
        src_map = {"api_tokens": "reale", "char_estimate": "stima", "missing": "dato assente"}
    else:
        src_map = {"api_tokens": "real", "char_estimate": "est.", "missing": "no data"}
    src_lbl = src_map.get(src_raw, src_raw)
    luc_note = ""
    if lucidity_exceeded:
        luc_word = "lucidita" if lang == "it" else "lucidity"
        luc_note = f" ({luc_word} {lucidity_k}k)"
    if pct is not None:
        mem_summary = f"{mem_word} {pct_text} ({active_k}k/{cap_k}k, {src_lbl}, Compact {comp_count}/{args.max_compacts}, {mem_label}){luc_note}"
    else:
        na_word = "N/D" if lang == "it" else "N/A"
        mem_summary = f"{mem_word} {na_word} ({src_lbl}, Compact {comp_count}/{args.max_compacts})"

    folder_moved = bool(getattr(args, "folder_moved", False))
    moved_hint = (
        "Cartella spostata nel Finder: usa File -> Apri cartella sulla nuova posizione"
        if lang == "it"
        else "Folder moved in Finder: use File -> Open Folder on the new location"
    )
    nota_raw = (args.nota or "").strip()
    if folder_moved and not nota_raw:
        nota_raw = moved_hint
    elif not nota_raw:
        nota_raw = _auto_copilot_note(
            args.locale,
            args.git,
            args.build,
            args.live,
            args.argomento,
            mem_label,
            repo_info,
            comp_count,
            args.max_compacts,
            lang=lang,
            lucidity_exceeded=lucidity_exceeded,
            lucidity_k=lucidity_k,
        )
    nota = html.escape(nota_raw)
    reg_lib = reg_lib or _load_registry_module()
    alert_lines: list[str] = []
    sb_cfg = getattr(reg_lib, "STATUS_BAR_CFG", {}) if reg_lib else {}
    raw_ptype = getattr(args, "project_type", None) or (sb_cfg.get("project_type") if isinstance(sb_cfg, dict) else None)
    dept_label = str(getattr(args, "department", "") or (sb_cfg.get("department") if isinstance(sb_cfg, dict) else "") or "").strip()

    reg = None
    tree = None
    active_nodes = []
    hook_errors_path = (
        getattr(reg_lib, "HOOK_ERRORS_LOG", "") if reg_lib else ""
    ) or os.path.join(
        os.path.abspath(os.path.expanduser(os.environ.get("GOD_MODE_RUNTIME_DIR") or "~/.gemini/god-mode/runtime")),
        "hook_errors.log",
    )
    hook_err_info = _read_recent_hook_errors(hook_errors_path)
    extra_meta = {
        "active_matrioska_nodes": 0,
        "matrioska_nodes": 0,
        "active_alerts": 0,
        "folder_moved": folder_moved,
        "hook_errors_count": hook_err_info["count"],
    }

    if reg_lib and chat_id:
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        if hasattr(reg_lib, "overlay_spooled_alerts"):
            reg = reg_lib.overlay_spooled_alerts(reg)
        if hasattr(reg_lib, "get_active_nodes_for_chat"):
            tree, active_nodes = reg_lib.get_active_nodes_for_chat(reg, chat_id, exclude_self=False)
        else:
            tree, all_nodes = reg_lib.get_tree_for_chat(reg, chat_id, include_archive=False)
            active_nodes = [n for n in all_nodes if n.get("status") in ("ACTIVE", "WAITING_HUMAN", "BLOCKED")]
        if tree and not getattr(args, "project_type", None):
            state_dir = str(tree.get("state_dir") or "").strip()
            st_file = os.path.join(state_dir, "GOD_MODE_STATE.json") if state_dir else ""
            if st_file and os.path.isfile(st_file):
                st_data = reg_lib.read_json_safe(st_file, {})
                if st_data.get("project_type") and str(st_data.get("project_type")).lower() != "auto":
                    raw_ptype = st_data.get("project_type")
            if not raw_ptype and tree.get("project_type") and str(tree.get("project_type")).lower() != "auto":
                raw_ptype = tree.get("project_type")
        node_self = (reg.get("nodes") or {}).get(chat_id) or {}
        if not dept_label and node_self.get("domain") and node_self.get("domain") != "custom":
            dept_label = str(getattr(reg_lib, "DOMAIN_LABELS", {}).get(node_self["domain"], node_self["domain"]))

        if tree and tree.get("status") != "CLOSED":
            extra_meta["active_matrioska_nodes"] = len(active_nodes)
            extra_meta["matrioska_nodes"] = len(active_nodes)
            alerts = reg_lib.get_active_alerts(reg, root_chat_id=tree.get("root_chat_id"))
            extra_meta["active_alerts"] = len(alerts)
            alert_lines = _render_alert_banners(alerts, lang=lang)

    resolved_ptype = normalize_project_type(raw_ptype)
    titles, labels_map, type_badge = resolve_box_config(resolved_ptype, lang, sb_cfg=sb_cfg)
    if folder_moved:
        args.locale = "ORA"
        labels_map.setdefault("locale", {})["ORA"] = "CARTELLA SPOSTATA" if lang == "it" else "FOLDER MOVED"
    extra_meta["project_type"] = resolved_ptype
    extra_meta["box_titles"] = titles
    extra_meta["department"] = dept_label

    hook_err_lines = _render_hook_error_banner(hook_err_info, lang=lang)
    moved_banner_lines = (
        [
            '<div class="px-2.5 py-1.5 rounded-md border flex items-center justify-between gap-2" style="background-color: color-mix(in srgb, var(--warning) 14%, var(--card)); border-color: var(--warning);">',
            f'<div class="text-xs font-medium truncate" style="color: var(--warning);">{html.escape(moved_hint)}</div>',
            '</div>',
        ]
        if folder_moved and (args.nota or "").strip() and moved_hint not in (args.nota or "")
        else []
    )

    git_detail = str(repo_info["dirty_count"]) if args.git == "ORA" and repo_info.get("dirty_count") else ""
    compact_detail = f"Compact {comp_count}/{args.max_compacts}"
    boxes = "\n".join([
        render_box("locale", titles["locale"], args.locale, lang=lang, labels_map=labels_map),
        render_box("git", titles["git"], args.git, git_detail, lang=lang, labels_map=labels_map),
        render_box("build", titles["build"], args.build, lang=lang, labels_map=labels_map),
        render_box("live", titles["live"], args.live, lang=lang, labels_map=labels_map),
        render_box("argomento", titles["argomento"], args.argomento, compact_detail, lang=lang, labels_map=labels_map),
    ])

    type_prefix = "Tipo" if lang == "it" else "Type"
    scope_text = f"{type_prefix}: {type_badge}" + (f" / {dept_label}" if dept_label else "")
    scope_tag = (
        f'<span class="px-1.5 py-0.5 rounded border border-[var(--card-border)] text-[10px] '
        f'font-semibold text-[var(--muted-foreground)] shrink-0">{html.escape(scope_text)}</span>'
        if (getattr(args, "project_type", None) or raw_ptype or dept_label)
        else ""
    )

    lines = [
        "<!DOCTYPE html>",
        f'<html lang="{html.escape(lang)}">',
        "<head>",
        '<meta charset="UTF-8" />',
        '<script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>',
        "</head>",
        '<body class="bg-transparent text-[var(--foreground)] antialiased p-0 m-0">',
        '<div class="py-1 space-y-1.5 text-xs">',
        '<div class="grid grid-cols-5 gap-1.5">',
        boxes,
        "</div>",
        '<div class="w-full h-1.5 rounded-full overflow-hidden bg-[var(--card)] border border-[var(--card-border)]">',
        f'<div class="h-full rounded-full" style="width: {bar_width}%; background-color: {mem_color};"></div>',
        "</div>",
        '<div class="flex items-center justify-between gap-2 text-xs text-[var(--muted-foreground)] px-0.5">',
        scope_tag,
        f'<span class="truncate flex-1 pr-2">{nota}</span>',
        f'<span class="font-bold shrink-0" style="color: {mem_color};">{html.escape(mem_summary)}</span>',
        "</div>",
        *moved_banner_lines,
        *hook_err_lines,
        *alert_lines,
        "</div>",
        "</body>",
        "</html>",
    ]
    return "\n".join(line for line in lines if line.strip() != ""), extra_meta


def main() -> int:
    reg_lib = _load_registry_module()
    default_lang = getattr(reg_lib, "STATUS_BAR_LANG", "en") if reg_lib else "en"
    default_threshold = getattr(reg_lib, "COMPACTION_THRESHOLD", COMPACTION_THRESHOLD) if reg_lib else COMPACTION_THRESHOLD
    default_sys_est = getattr(reg_lib, "SYSTEM_PROMPT_ESTIMATE", SYSTEM_PROMPT_ESTIMATE) if reg_lib else SYSTEM_PROMPT_ESTIMATE

    parser = argparse.ArgumentParser(description="Update the 5-box God Mode status bar HTML widget.")
    parser.add_argument("--out", required=True, help="Absolute output path for stato_5_voci.html")
    parser.add_argument("--chat_id", default=None, help="Conversation ID (inferred from env or --out if omitted)")
    parser.add_argument("--repo", default=os.getcwd(), help="Repository path for Git/Deploy auto-detection")
    parser.add_argument("--locale", "--local", dest="locale", default="ATTESA", help="OK|NOW|ERROR|WAIT (or ORA|ERRORE|ATTESA)")
    parser.add_argument("--git", default="ATTESA", help="OK|NOW|ERROR|WAIT|AUTO")
    parser.add_argument("--build", default="ATTESA", help="OK|NOW|ERROR|WAIT")
    parser.add_argument("--live", default="ATTESA", help="OK|NOW|ERROR|WAIT|AUTO")
    parser.add_argument("--argomento", "--topic", dest="argomento", default="OK", help="OK|CHANGED (or CAMBIATO)")
    parser.add_argument("--nota", "--note", dest="nota", default="", help="Single-line status note or next move")
    parser.add_argument("--lang", choices=["en", "it"], default=default_lang, help="UI label language (en or it)")
    parser.add_argument("--project-type", default=None, help="Preset profile: programmazione|grafica|documentazione|ricerca")
    parser.add_argument("--department", default=None, help="Optional current department badge text")
    parser.add_argument("--threshold", type=int, default=default_threshold)
    parser.add_argument("--max-compacts", type=int, default=3, help="Compaction threshold before chat rollover")
    parser.add_argument("--json", action="store_true", help="Print JSON summary")
    args = parser.parse_args()

    args.locale = _normalize_state(args.locale, "locale")
    args.git = _normalize_state(args.git, "git")
    args.build = _normalize_state(args.build, "build")
    args.live = _normalize_state(args.live, "live")
    args.argomento = _normalize_state(args.argomento, "argomento")

    repo_abs = os.path.abspath(os.path.expanduser(args.repo)) if args.repo else ""
    args.folder_moved = bool(repo_abs and not os.path.isdir(repo_abs))
    if args.folder_moved:
        args.locale = "ORA"

    repo_info = detect_repo_states(args.repo) if (args.git == "AUTO" or args.live == "AUTO") else {
        "git": args.git, "live": args.live, "dirty_count": 0, "last_commit": "", "last_deploy": ""
    }
    if args.git == "AUTO":
        args.git = repo_info["git"]
    if args.live == "AUTO":
        args.live = repo_info["live"]

    chat_id = extract_chat_id(args.out, args.chat_id)
    if chat_id and reg_lib:
        transcript_path = reg_lib.get_transcript_path(chat_id)
    elif chat_id:
        transcript_path = os.path.expanduser(f"~/.gemini/antigravity/brain/{chat_id}/.system_generated/logs/transcript.jsonl")
    else:
        transcript_path = ""

    metrics = compute_memory_metrics(transcript_path, args.threshold, system_estimate=default_sys_est)
    html_out, extra_meta = build_html(args, metrics, repo_info, chat_id, reg_lib=reg_lib)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(html_out)

    comp_count = int(metrics.get("compactions") or 0)
    mem_label, _, _ = memory_level(
        metrics["pct"],
        comp_count,
        args.max_compacts,
        lang=args.lang,
        lucidity_exceeded=bool(metrics.get("lucidity_exceeded")),
    )
    if args.json:
        print(json.dumps({
            "out": args.out,
            "chat_id": chat_id,
            "lang": args.lang,
            "memory_label": mem_label,
            "max_compacts": args.max_compacts,
            "rollover_required": comp_count >= args.max_compacts,
            "states": {
                "locale": args.locale,
                "git": args.git,
                "build": args.build,
                "live": args.live,
                "argomento": args.argomento,
            },
            **metrics,
            **extra_meta,
        }, ensure_ascii=False))
    else:
        print(f"Status bar updated ({mem_label}, {metrics['pct']}%) -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
