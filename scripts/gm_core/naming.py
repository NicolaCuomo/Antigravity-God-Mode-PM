#!/usr/bin/env python3
"""Compact v1.4 sidebar title formatting, legacy [GM | ...] parsing, tags, and model policies."""

import re
import time
import uuid

from gm_core import config as cfg

_LEGACY_TITLE_RX = re.compile(
    r"^\[GM\s*\|\s*(?P<tag>[^|\]]+?)\s*(?:\|\s*(?P<role_seq>[^|\]]+?)\s*(?:\|\s*(?P<area_or_date>[^|\]]+?)\s*(?:\|\s*(?P<date>[^\]]+?))?)?)?\]\s*(?P<topic>.*)$"
)
_SHORT_TITLE_RX = re.compile(
    r"^\*(?P<seq>\d+(?:\.\d+)?)\s+(?P<tag>\S+?)(?:\s+R(?P<gen>\d+))?(?:\s+·\s+(?P<area>[^—]+?))?\s+—\s+(?P<topic>.+)$"
)
_DIRECTOR_TITLE_RX = re.compile(
    r"^\*\*D\s+(?P<tag>\S+?)(?:\s+R(?P<gen>\d+))?\s+—\s+(?P<topic>.+)$"
)



def sanitize_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", raw.lower()).strip("_")
    return slug or f"chat_{uuid.uuid4().hex[:6]}"



def status_emoji(status: str | None) -> str:
    """Returns one of the 4 minimal status emojis for native chat links."""
    return cfg.STATUS_EMOJIS.get(str(status or "ACTIVE").upper(), "🟢")



def compact_label(raw: str, max_len: int = 24) -> str:
    cleaned = re.sub(r"[\[\]|>]+", " ", str(raw or "")).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "..."



def make_project_tag(project_title: str, max_len: int = 16) -> str:
    """Builds a compact, stable, searchable project tag (e.g., DemoApp, GodModePM)."""
    cleaned = re.sub(r"[\[\]|>/\\]+", " ", str(project_title or "")).strip()
    tokens = [t for t in re.split(r"[^A-Za-z0-9À-ÖØ-öø-ÿ]+", cleaned) if t]
    if not tokens:
        return "Project"
    parts = [t[0].upper() + t[1:] if len(t) > 1 else t.upper() for t in tokens]
    joined = "".join(parts)
    if len(joined) <= max_len:
        return joined
    acc = ""
    for part in parts:
        if len(acc) + len(part) <= max_len:
            acc += part
        elif not acc:
            acc = part[:max_len]
            break
        else:
            break
    return acc or joined[:max_len]



def compact_date_code(iso_ts: str | None = None) -> str:
    """Formats an ISO timestamp (or current date) as compact YYMMDD."""
    if iso_ts:
        raw = str(iso_ts).strip()
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", raw)
        if m:
            return f"{m.group(1)[2:]}{m.group(2)}{m.group(3)}"
        m2 = re.match(r"^(\d{6})$", raw)
        if m2:
            return m2.group(1)
    return time.strftime("%y%m%d")



def next_tree_child_seq(reg: dict, root_chat_id: str, parent_chat_id: str | None = None, role: str = "figlio") -> tuple[int, str]:
    """Allocates the next progressive asterisk sequence (*1, *2, *3 for children; *2.1 for grandchildren)."""
    trees = reg.get("trees") or {}
    nodes = reg.get("nodes") or {}
    tree = trees.get(root_chat_id) or {}

    if role == "director":
        return 0, "**D"

    if role in ("regia", "orchestrator"):
        return 0, "*0"

    if role in ("nipote", "grandchild") and parent_chat_id:
        pnode = nodes.get(parent_chat_id) or {}
        p_seq_raw = str(pnode.get("seq_label") or "").lstrip("*")
        if not p_seq_raw:
            p_num = int(pnode.get("seq_num") or 1)
            p_seq_raw = str(p_num)
        existing_subs = [
            n for n in nodes.values()
            if n.get("parent_chat_id") == parent_chat_id and n.get("role") in ("nipote", "grandchild")
        ]
        next_sub = max(int(pnode.get("next_sub_seq") or 1), len(existing_subs) + 1)
        return next_sub, f"*{p_seq_raw}.{next_sub}"

    existing_children = [
        n for n in nodes.values()
        if n.get("root_chat_id") == root_chat_id
        and n.get("role") not in ("regia", "orchestrator", "director", "nipote", "grandchild")
        and not n.get("superseded_by")
    ]
    max_seq = 0
    for n in nodes.values():
        if n.get("root_chat_id") == root_chat_id and n.get("role") not in ("regia", "orchestrator", "director", "nipote", "grandchild"):
            try:
                max_seq = max(max_seq, int(n.get("seq_num") or 0))
            except (TypeError, ValueError):
                pass
    next_seq = max(int(tree.get("next_seq") or 1), max_seq + 1, len(existing_children) + 1)
    return next_seq, f"*{next_seq}"



def parse_chat_title(raw_title: str) -> dict:
    """Parses v2.0 Director titles (**D Tag — Director Name), v1.4 compact titles, and legacy [GM | ...] titles."""
    raw = str(raw_title or "").strip()
    m_dir = _DIRECTOR_TITLE_RX.match(raw)
    if m_dir:
        tag = m_dir.group("tag").strip()
        gen = int(m_dir.group("gen") or 1)
        raw_topic = m_dir.group("topic").strip()
        topic = re.sub(r"^Director\s+", "", raw_topic).strip() or raw_topic
        return {
            "is_god_mode": True,
            "format_version": "v2.0",
            "project_tag": tag,
            "role": "director",
            "seq_label": "**D",
            "generation": gen,
            "area": None,
            "date_code": None,
            "topic": topic,
        }

    m_new = _SHORT_TITLE_RX.match(raw)
    if m_new:
        seq_val = m_new.group("seq")
        tag = m_new.group("tag").strip()
        gen = int(m_new.group("gen") or 1)
        area = (m_new.group("area") or "").strip() or None
        topic = m_new.group("topic").strip()
        if seq_val == "0" and not area:
            role = "orchestrator"
            topic = re.sub(r"^(?:Orch|Regia)\s+", "", topic).strip() or topic
        elif "." in seq_val:
            role = "grandchild"
        else:
            role = "child"
        return {
            "is_god_mode": True,
            "format_version": "v1.4",
            "project_tag": tag,
            "role": role,
            "seq_label": f"*{seq_val}",
            "generation": gen,
            "area": area,
            "date_code": None,
            "topic": topic,
        }

    m_leg = _LEGACY_TITLE_RX.match(raw)
    if m_leg:
        tag = (m_leg.group("tag") or "").strip()
        role_seq = (m_leg.group("role_seq") or "").strip()
        area_or_date = (m_leg.group("area_or_date") or "").strip()
        date_val = (m_leg.group("date") or "").strip() or None
        topic = (m_leg.group("topic") or "").strip()
        role = "child"
        seq_label = None
        gen = 1
        area = None
        if role_seq:
            if ">" in role_seq:
                role_seq, right_area = [x.strip() for x in role_seq.split(">", 1)]
                if right_area and not area_or_date:
                    area = right_area
            up_rs = role_seq.upper()
            if "ORCH" in up_rs or "REGIA" in up_rs:
                role = "orchestrator"
            elif "SUB" in up_rs or "NIPOTE" in up_rs:
                role = "grandchild"
            m_sq = re.search(r"(\*\d+(?:\.\d+)?)", role_seq)
            if m_sq:
                seq_label = m_sq.group(1)
            m_gn = re.search(r"\b(?:R|GEN)(\d+)\b", role_seq, re.IGNORECASE)
            if m_gn:
                gen = int(m_gn.group(1))
        elif ">" in tag and not area_or_date:
            tag, right_area = [x.strip() for x in tag.split(">", 1)]
            area = right_area or None
        if area_or_date:
            if not date_val and re.match(r"^\d{6}$", area_or_date):
                date_val = area_or_date
            else:
                area = area_or_date
        return {
            "is_god_mode": True,
            "format_version": "legacy_v1_1",
            "project_tag": tag,
            "role": role,
            "seq_label": seq_label,
            "generation": gen,
            "area": area,
            "date_code": date_val,
            "topic": topic,
        }

    return {
        "is_god_mode": False,
        "format_version": "plain",
        "project_tag": None,
        "role": None,
        "seq_label": None,
        "generation": 1,
        "area": None,
        "date_code": None,
        "topic": raw,
    }



def format_chat_title(
    project_title: str,
    role: str,
    domain: str,
    title: str,
    generation: int = 1,
    parent_label: str | None = None,
    cross_project_name: str | None = None,
    *,
    project_tag: str | None = None,
    seq_label: str | None = None,
    date_code: str | None = None,
) -> str:
    """Builds compact v1.4 sidebar titles (*0 Tag — Orch Topic / *N Tag · Area — Topic); metadata lives in annotations.tags."""
    _ = parent_label, date_code
    tag = make_project_tag(project_tag or project_title, 12)
    parsed = parse_chat_title(str(title or ""))
    raw_topic = parsed["topic"] if parsed["is_god_mode"] else str(title or "")
    clean_title = re.sub(
        r"^(?:Director\s*-\s*|Director\s+|Orchestrator\s*-\s*|Regia\s*-\s*|Orch\s+|Regia\s+|\[R\d+\]\s*)+",
        "",
        raw_topic,
    ).strip() or "Task"
    topic_short = compact_label(clean_title, 24)
    gen_tag = f" R{int(generation)}" if int(generation or 1) > 1 else ""
    is_it = cfg.DEFAULT_LANGUAGE == "it"

    if role == "director":
        seq = seq_label or "**D"
        return f"{seq} {tag}{gen_tag} — Director {topic_short}"

    if role in ("regia", "orchestrator"):
        seq = seq_label or "*0"
        role_word = "Regia" if is_it else "Orch"
        return f"{seq} {tag}{gen_tag} — {role_word} {topic_short}"

    dom_label = cfg.DOMAIN_LABELS.get(domain, domain.replace("_", " ").title())
    if cross_project_name:
        target_tag = make_project_tag(cross_project_name, 10)
        area = f"{dom_label}>{target_tag}"
    else:
        area = dom_label

    if role in ("nipote", "grandchild"):
        seq = seq_label or "*1.1"
        return f"{seq} {tag}{gen_tag} · {area} — {topic_short}"

    seq = seq_label or "*1"
    return f"{seq} {tag}{gen_tag} · {area} — {topic_short}"



def format_chat_tags(
    matrioska_id: str,
    project_title: str,
    role: str,
    domain: str,
    slug: str,
    generation: int = 1,
    *,
    project_tag: str | None = None,
    seq_label: str | None = None,
    date_code: str | None = None,
) -> list[str]:
    tag = make_project_tag(project_tag or project_title, 16)
    dcode = compact_date_code(date_code)
    default_seq = "**D" if role == "director" else ("*0" if role in ("regia", "orchestrator") else "*1")
    seq_val = (seq_label or default_seq).lstrip("*")
    return [
        "gm",
        "god-mode",
        f"gm:{sanitize_slug(matrioska_id)}",
        f"proj:{sanitize_slug(project_title)[:24]}",
        f"tag:{tag}",
        f"role:{role}",
        f"domain:{domain}",
        f"seq:{seq_val}",
        f"date:{dcode}",
        slug,
        f"r{int(generation or 1)}",
    ]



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
    if domain in cfg.FLASH_DEFAULT_DOMAINS:
        return "flash"
    if inherited_model and "flash" not in inherited_model.lower():
        return inherited_model
    return "pro"



def resolve_rollover_model(chat_id: str | None, stored_model: str | None = None) -> str:
    """Inherits the exact model of the outgoing chat during rollover."""
    from gm_core.adapters import detect_chat_model_from_transcript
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
    if domain in cfg.HEAVY_CODING_DOMAINS:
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

