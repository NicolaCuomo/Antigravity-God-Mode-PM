#!/usr/bin/env python3
"""Unified v2.1 sidebar title formatting, multi-version title parsing, tags, and model policies."""

import re
import time
import uuid

from gm_core import config as cfg

ORCHESTRATOR_ROLES = ("regia", "orchestrator", "orch", "release_regia", "rilasci", "release")
RELEASE_ROLES = ("release_regia", "rilasci", "release")
DIRECTOR_ROLES = ("director", "direttore")
GRANDCHILD_ROLES = ("nipote", "grandchild")
STANDALONE_ROLES = ("single", "standalone", "plain", "")

_V21_TITLE_RX = re.compile(
    r"^(?P<role_head>DIRETTORE|DIRECTOR|RILASCI|RELEASE|REGIA|ORCH(?:ESTRATOR)?|(?:Reparto|Dept)\s+(?P<seq>\d+(?:\.\d+)?))\s*\|\s*(?P<entity>.+?)\s+—\s+(?P<topic>.+)$",
    re.IGNORECASE,
)
_ARCHIVED_V21_TITLE_RX = re.compile(
    r"^X\s+(?:ARCHIVIO|ARCHIVED)\s*\|\s*(?P<entity>.+?)\s+—\s+(?P<topic>.+?)\s*\(ex-(?P<ex_role>Dir|Ril|Rel|Reg|Orch|(?:Rep|Dept)\s+(?P<seq>\d+(?:\.\d+)?))(?:\s+P(?P<gen>\d+))?\)\s*$",
    re.IGNORECASE,
)
_PART_SUFFIX_SINGLE_RX = re.compile(
    r"\s*\((?:P|Parte\s+|Part\s+)(?P<gen>\d+)\)\s*$",
    re.IGNORECASE,
)
_REDUNDANT_TOPIC_PREFIX_RX = re.compile(
    r"^(?:(?:Director|Direttore|Orchestrator|Regia|Orch|Rilasci|Release)\b(?:\s+[-:|—]\s*|\s*[:|—]\s*|\s+|$)|\[R\d+\]\s*)+",
    re.IGNORECASE,
)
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
    """Allocates the next progressive sequence (*1, *2, *3 for children; *2.1 for grandchildren)."""
    trees = reg.get("trees") or {}
    nodes = reg.get("nodes") or {}
    tree = trees.get(root_chat_id) or {}
    role_norm = str(role or "").strip().lower()

    if role_norm in DIRECTOR_ROLES:
        return 0, "**D"

    if role_norm in ORCHESTRATOR_ROLES:
        return 0, "*0"

    if role_norm in GRANDCHILD_ROLES and parent_chat_id:
        pnode = nodes.get(parent_chat_id) or {}
        p_seq_raw = str(pnode.get("seq_label") or "").lstrip("*")
        if not p_seq_raw:
            p_num = int(pnode.get("seq_num") or 1)
            p_seq_raw = str(p_num)
        existing_subs = [
            n for n in nodes.values()
            if n.get("parent_chat_id") == parent_chat_id and str(n.get("role") or "").strip().lower() in GRANDCHILD_ROLES
        ]
        next_sub = max(int(pnode.get("next_sub_seq") or 1), len(existing_subs) + 1)
        return next_sub, f"*{p_seq_raw}.{next_sub}"

    non_top_child_roles = frozenset((*ORCHESTRATOR_ROLES, *DIRECTOR_ROLES, *GRANDCHILD_ROLES))
    existing_children = [
        n for n in nodes.values()
        if n.get("root_chat_id") == root_chat_id
        and str(n.get("role") or "").strip().lower() not in non_top_child_roles
        and not n.get("superseded_by")
    ]
    max_seq = 0
    for n in nodes.values():
        if n.get("root_chat_id") == root_chat_id and str(n.get("role") or "").strip().lower() not in non_top_child_roles:
            try:
                max_seq = max(max_seq, int(n.get("seq_num") or 0))
            except (TypeError, ValueError):
                pass
    next_seq = max(int(tree.get("next_seq") or 1), max_seq + 1, len(existing_children) + 1)
    return next_seq, f"*{next_seq}"


def _extract_part_suffix(raw_topic: str) -> tuple[str, int]:
    """Extracts trailing (P<N>) / (Parte <N>) / (Part <N>) generation suffix without leaving duplicates."""
    text = str(raw_topic or "").strip()
    gen = 1
    found = False
    while True:
        m = _PART_SUFFIX_SINGLE_RX.search(text)
        if not m:
            break
        cand = text[: m.start()].strip()
        if not cand:
            break
        if not found:
            gen = int(m.group("gen") or 1)
            found = True
        text = cand
    return text, gen


def _strip_all_part_suffixes(raw_topic: str) -> str:
    text = str(raw_topic or "").strip()
    while True:
        m = _PART_SUFFIX_SINGLE_RX.search(text)
        if not m:
            break
        text = text[: m.start()].strip()
    return text


def _clean_entity_text(raw: str | None) -> str:
    cleaned = str(raw or "").replace("—", "-")
    cleaned = re.sub(r"[\[\]|>]+", " ", cleaned).strip()
    return re.sub(r"\s+", " ", cleaned)


def _resolve_human_entity(project_title: str, project_tag: str | None) -> str:
    """Resolves human-readable entity/brand label with natural spaces, ignoring machine CamelCase squeezes."""
    pt = _clean_entity_text(project_title)
    tag = _clean_entity_text(project_tag)
    if tag and pt:
        if " " not in tag and tag != pt and tag in (
            make_project_tag(pt, 12),
            make_project_tag(pt, 16),
            make_project_tag(pt, 64),
        ):
            return pt
        return tag
    return tag or pt or "Project"


def _extract_dept_seq(seq_label: str | None, parsed_seq: str | None, is_grandchild: bool) -> str:
    for candidate in (seq_label, parsed_seq):
        raw_s = str(candidate or "").strip()
        if not raw_s:
            continue
        m = re.search(r"(\d+(?:\.\d+)?)", raw_s)
        if m and m.group(1) != "0":
            return m.group(1)
    return "1.1" if is_grandchild else "1"


def parse_chat_title(raw_title: str) -> dict:
    """Parses v2.1 unified titles, archived X ARCHIVIO titles, v2.0 Director titles, v1.4 compact titles, and legacy [GM | ...] titles."""
    raw = str(raw_title or "").strip()

    m_arch = _ARCHIVED_V21_TITLE_RX.match(raw)
    if m_arch:
        ex_role = m_arch.group("ex_role").strip().upper()
        seq_val = (m_arch.group("seq") or "").strip()
        entity = m_arch.group("entity").strip()
        topic = m_arch.group("topic").strip()
        gen = int(m_arch.group("gen") or 1)
        if ex_role == "DIR":
            role = "director"
            seq_label = "**D"
        elif ex_role in ("RIL", "REL"):
            role = "release_regia"
            seq_label = "*0"
        elif ex_role in ("REG", "ORCH"):
            role = "orchestrator"
            seq_label = "*0"
        else:
            role = "grandchild" if "." in seq_val else "child"
            seq_label = f"*{seq_val}"
        return {
            "is_god_mode": True,
            "is_archived_title": True,
            "format_version": "v2.1",
            "project_tag": entity,
            "role": role,
            "seq_label": seq_label,
            "generation": gen,
            "area": None,
            "date_code": None,
            "topic": topic,
        }

    m_v21 = _V21_TITLE_RX.match(raw)
    if m_v21:
        role_head = m_v21.group("role_head").strip()
        seq_val = (m_v21.group("seq") or "").strip()
        entity = m_v21.group("entity").strip()
        raw_topic = m_v21.group("topic").strip()
        topic, gen = _extract_part_suffix(raw_topic)
        up_head = role_head.upper()
        if up_head in ("DIRETTORE", "DIRECTOR"):
            role = "director"
            seq_label = "**D"
        elif up_head in ("RILASCI", "RELEASE"):
            role = "release_regia"
            seq_label = "*0"
        elif up_head in ("REGIA", "ORCH", "ORCHESTRATOR"):
            role = "orchestrator"
            seq_label = "*0"
        else:
            role = "grandchild" if "." in seq_val else "child"
            seq_label = f"*{seq_val}"
        return {
            "is_god_mode": True,
            "format_version": "v2.1",
            "project_tag": entity,
            "role": role,
            "seq_label": seq_label,
            "generation": gen,
            "area": None,
            "date_code": None,
            "topic": topic,
        }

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
    role: str | None,
    domain: str,
    title: str,
    generation: int = 1,
    parent_label: str | None = None,
    cross_project_name: str | None = None,
    *,
    project_tag: str | None = None,
    seq_label: str | None = None,
    date_code: str | None = None,
    lang: str | None = None,
) -> str:
    """Builds unified v2.1 sidebar titles (`ROLE | Entity — Short Topic (P<N>)`); machine tags live in annotations.tags."""
    _ = domain, parent_label, date_code
    role_norm = str(role or "").strip().lower()
    eff_lang = str(lang if lang is not None else (cfg.DEFAULT_LANGUAGE or "en")).strip().lower()
    is_it = eff_lang == "it"

    raw_entity = _resolve_human_entity(project_title, project_tag)
    cross_clean = _clean_entity_text(cross_project_name)
    has_cross = bool(
        cross_clean
        and cross_clean.lower() != raw_entity.lower()
        and role_norm not in (*DIRECTOR_ROLES, *ORCHESTRATOR_ROLES, *STANDALONE_ROLES)
    )
    if has_cross:
        entity_part = f"{compact_label(raw_entity, 16)}>{compact_label(cross_clean, 14)}"
    else:
        entity_part = compact_label(raw_entity, 24)

    parsed = parse_chat_title(str(title or ""))
    raw_topic = parsed["topic"] if parsed["is_god_mode"] else str(title or "")
    clean_topic = _strip_all_part_suffixes(raw_topic)
    if not parsed["is_god_mode"] and raw_entity:
        entity_prefix = f"{raw_entity} — "
        if clean_topic.lower().startswith(entity_prefix.lower()):
            clean_topic = clean_topic[len(entity_prefix):].strip()
    clean_topic = _REDUNDANT_TOPIC_PREFIX_RX.sub("", clean_topic).strip()
    clean_topic = _strip_all_part_suffixes(clean_topic)

    entity_aliases = {
        a.lower()
        for a in (
            raw_entity,
            entity_part,
            _clean_entity_text(project_title),
            _clean_entity_text(project_tag),
            make_project_tag(raw_entity, 64),
            make_project_tag(raw_entity, 16),
            make_project_tag(raw_entity, 12),
        )
        if a
    }
    if role_norm in RELEASE_ROLES and clean_topic.lower() in ("coordination", "coordinamento"):
        clean_topic = ""

    if not clean_topic or clean_topic.lower() in entity_aliases:
        if role_norm in DIRECTOR_ROLES:
            clean_topic = "Comando Generale" if is_it else "General Command"
        elif role_norm in RELEASE_ROLES:
            clean_topic = "Deploy"
        elif role_norm in ORCHESTRATOR_ROLES:
            clean_topic = "Coordinamento" if is_it else "Coordination"
        else:
            clean_topic = "Task"

    topic_short = compact_label(clean_topic, 28)
    gen_num = int(generation or 1)
    part_suffix = f" (P{gen_num})" if gen_num > 1 else ""

    if role_norm in STANDALONE_ROLES:
        return f"{entity_part} — {topic_short}{part_suffix}"

    if role_norm in DIRECTOR_ROLES:
        role_word = "DIRETTORE" if is_it else "DIRECTOR"
        return f"{role_word} | {entity_part} — {topic_short}{part_suffix}"

    if role_norm in RELEASE_ROLES:
        role_word = "RILASCI" if is_it else "RELEASE"
        return f"{role_word} | {entity_part} — {topic_short}{part_suffix}"

    if role_norm in ORCHESTRATOR_ROLES:
        role_word = "REGIA" if is_it else "ORCH"
        return f"{role_word} | {entity_part} — {topic_short}{part_suffix}"

    is_grandchild = role_norm in GRANDCHILD_ROLES
    seq_clean = _extract_dept_seq(seq_label, parsed.get("seq_label"), is_grandchild)
    dept_word = "Reparto" if is_it else "Dept"
    return f"{dept_word} {seq_clean} | {entity_part} — {topic_short}{part_suffix}"


_ACTIVE_ROLE_WORD_REPLACEMENTS = (
    (re.compile(r"\b(?:direttore|director)\b", re.IGNORECASE), "Dir"),
    (re.compile(r"\bregia\b", re.IGNORECASE), "Reg"),
    (re.compile(r"\borchestrator\b", re.IGNORECASE), "Orch"),
    (re.compile(r"\brilasci\b", re.IGNORECASE), "Ril"),
    (re.compile(r"\breparto\b", re.IGNORECASE), "Rep"),
)


def is_archived_chat_title(raw_title: str | None) -> bool:
    """Returns True if raw_title already starts with 'X ARCHIVIO |' or 'X ARCHIVED |'."""
    return bool(re.match(r"^X\s+(?:ARCHIVIO|ARCHIVED)\s*\|", str(raw_title or "").strip(), re.IGNORECASE))


def _scrub_active_role_words(text: str) -> str:
    out = str(text or "")
    for rx, repl in _ACTIVE_ROLE_WORD_REPLACEMENTS:
        out = rx.sub(repl, out)
    return re.sub(r"\s+", " ", out).strip()


def format_archived_chat_title(
    raw_title: str | None,
    *,
    project_title: str | None = None,
    project_tag: str | None = None,
    role: str | None = None,
    seq_label: str | None = None,
    generation: int | None = None,
    lang: str | None = None,
) -> str:
    """Formats an archived/superseded chat title (`X ARCHIVIO | Entity — Topic (ex-Dir P5)`) omitted by active role searches."""
    raw = str(raw_title or "").strip()
    if is_archived_chat_title(raw):
        return raw

    eff_lang = str(lang if lang is not None else (cfg.DEFAULT_LANGUAGE or "en")).strip().lower()
    is_it = eff_lang == "it"
    parsed = parse_chat_title(raw)

    eff_role = str(role or parsed.get("role") or "child").strip().lower()
    if parsed.get("role") == "release_regia" and eff_role in ("regia", "orchestrator", "orch"):
        eff_role = "release_regia"
    eff_gen = int(generation if generation is not None else (parsed.get("generation") or 1))

    if project_title or project_tag:
        raw_entity = _resolve_human_entity(project_title or "", project_tag or parsed.get("project_tag"))
    else:
        raw_entity = _clean_entity_text(parsed.get("project_tag")) or "Project"
    entity_part = compact_label(_scrub_active_role_words(raw_entity) or "Project", 24)

    raw_topic = parsed["topic"] if parsed["is_god_mode"] else raw
    clean_topic = _strip_all_part_suffixes(raw_topic)
    if not parsed["is_god_mode"] and raw_entity:
        entity_prefix = f"{raw_entity} — "
        if clean_topic.lower().startswith(entity_prefix.lower()):
            clean_topic = clean_topic[len(entity_prefix):].strip()
    clean_topic = _REDUNDANT_TOPIC_PREFIX_RX.sub("", clean_topic).strip()
    clean_topic = _strip_all_part_suffixes(clean_topic)

    entity_aliases = {
        a.lower()
        for a in (
            raw_entity,
            entity_part,
            _clean_entity_text(project_title),
            _clean_entity_text(project_tag),
            make_project_tag(raw_entity, 64),
            make_project_tag(raw_entity, 16),
            make_project_tag(raw_entity, 12),
        )
        if a
    }
    if not clean_topic or clean_topic.lower() in entity_aliases:
        if eff_role in DIRECTOR_ROLES:
            clean_topic = "Comando Generale" if is_it else "General Command"
        elif eff_role in RELEASE_ROLES:
            clean_topic = "Deploy"
        elif eff_role in ORCHESTRATOR_ROLES:
            clean_topic = "Coordinamento" if is_it else "Coordination"
        else:
            clean_topic = "Task"

    topic_short = compact_label(_scrub_active_role_words(clean_topic) or "Task", 28)

    if eff_role in DIRECTOR_ROLES:
        ex_badge = "ex-Dir"
    elif eff_role in RELEASE_ROLES:
        ex_badge = "ex-Ril" if is_it else "ex-Rel"
    elif eff_role in ORCHESTRATOR_ROLES:
        ex_badge = "ex-Reg" if is_it else "ex-Orch"
    else:
        is_grandchild = eff_role in GRANDCHILD_ROLES
        seq_clean = _extract_dept_seq(seq_label, parsed.get("seq_label"), is_grandchild)
        ex_badge = f"ex-Rep {seq_clean}" if is_it else f"ex-Dept {seq_clean}"

    if eff_gen > 1:
        ex_badge = f"{ex_badge} P{eff_gen}"

    head = "X ARCHIVIO" if is_it else "X ARCHIVED"
    return f"{head} | {entity_part} — {topic_short} ({ex_badge})"


def format_archived_node_title(node: dict | None, tree: dict | None = None, *, is_release_regia: bool = False, lang: str | None = None) -> str:
    """Formats the archived title for a registry node dict using node + tree metadata."""
    n = node if isinstance(node, dict) else {}
    t = tree if isinstance(tree, dict) else {}
    role_val = "release_regia" if is_release_regia else (n.get("role") or "child")
    return format_archived_chat_title(
        n.get("title") or n.get("original_title") or t.get("project_title") or "Project",
        project_title=n.get("project_name") or t.get("project_title"),
        project_tag=n.get("project_tag") or t.get("project_tag"),
        role=str(role_val),
        seq_label=n.get("seq_label"),
        generation=int(n.get("generation") or 1),
        lang=lang,
    )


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
    role_norm = str(role or "").strip().lower()
    if role_norm in DIRECTOR_ROLES:
        default_seq = "**D"
    elif role_norm in ORCHESTRATOR_ROLES:
        default_seq = "*0"
    elif role_norm in GRANDCHILD_ROLES:
        default_seq = "*1.1"
    else:
        default_seq = "*1"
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

