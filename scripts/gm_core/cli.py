#!/usr/bin/env python3
"""Command-line parser and graceful entrypoint for Antigravity God Mode PM."""

import argparse
import json
import sys

from gm_core import adapters
from gm_core import config as cfg
from gm_core import deploy
from gm_core import entity_director
from gm_core import feedback
from gm_core import orchestrator_ops as ops
from gm_core import orchestrator_planning as planning
from gm_core import orchestrator_tools as tools
import reality_census_local as reality_census


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Antigravity God Mode PM Orchestrator CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize primary Orchestrator and Matrioska registry")
    p_init.add_argument("--state-dir", required=True)
    p_init.add_argument("--project-title", required=True)
    p_init.add_argument("--project-tag", default=None, help="Short stable project tag (e.g., DemoApp)")
    p_init.add_argument("--project-type", default="auto", help="Project type (software_product, client_delivery, marketing_campaign, internal_ops, auto)")
    p_init.add_argument("--topic", default=None, help="Initial Orchestrator topic")
    p_init.add_argument("--orchestrator-id", default=None)
    p_init.add_argument("--project-id", default=None)
    p_init.add_argument("--workspace", default=None)
    p_init.add_argument("--soft-compacts", type=int, default=2)
    p_init.add_argument("--max-compacts", type=int, default=3)

    p_env_init = sub.add_parser("env-init", help="Configure isolated Dev / Staging / Production environments and prod_paths lock")
    p_env_init.add_argument("--state-dir", required=True)
    p_env_init.add_argument("--mode", choices=["2-tier", "3-tier"], default="3-tier")
    p_env_init.add_argument("--dev-path", default=None)
    p_env_init.add_argument("--staging-path", default=None)
    p_env_init.add_argument("--prod-paths", action="append", nargs="+", default=[], help="Protected production directory path (repeatable)")
    p_env_init.add_argument("--dev-branch", default=None)
    p_env_init.add_argument("--staging-branch", default=None)
    p_env_init.add_argument("--create-worktrees", action="store_true", help="Create clean Git worktrees for Dev and Staging when repo is Git")
    p_env_init.add_argument("--dry-run", action="store_true", help="Preview environment configuration without writing disk changes (default)")
    p_env_init.add_argument("--apply", action="store_true", help="Save configuration, arm prod_paths lock, and optionally create Git worktrees")
    p_env_init.add_argument("--migrate-schema", action="store_true", help="Upgrade a legacy tree to schema_version 1.2.0")
    p_env_init.add_argument("--json", action="store_true")

    p_env_st = sub.add_parser("env-status", help="Inspect Git state, prod_paths lock integrity, staging verdict, and snapshots")
    p_env_st.add_argument("--state-dir", required=True)
    p_env_st.add_argument("--json", action="store_true")

    p_promote = sub.add_parser("promote", help="Controlled promotion from Staging/Dev into protected target (defaults to safe dry-run)")
    p_promote.add_argument("--source", required=True)
    p_promote.add_argument("--target", required=True)
    p_promote.add_argument("--version", required=True)
    p_promote.add_argument("--note", default="")
    p_promote.add_argument("--test-cmd", default=None)
    p_promote.add_argument("--audit-cmd", default=None)
    p_promote.add_argument("--files-manifest", default=None)
    p_promote.add_argument("--state-dir", default=None)
    p_promote.add_argument("--require-release-gate", action="store_true", help="Enforce Hard Release Gatekeeper (FE+BE sign-off or single-owner-ack + production E2E matrix)")
    p_promote.add_argument("--fe-signoff", default=None, help="Frontend *1 department sign-off reference")
    p_promote.add_argument("--be-signoff", default=None, help="Backend *1 department sign-off reference")
    p_promote.add_argument("--single-owner-ack", default=None, help="Explicit single-owner responsibility declaration when single-stack")
    p_promote.add_argument("--e2e-prod-matrix", default=None, help="Verified APP_ENV=production E2E matrix proof (buttons, links, CRUD, target domains)")
    p_promote.add_argument("--dry-run", action="store_true", help="Preview promotion plan and run gates without modifying target (default)")
    p_promote.add_argument("--apply", action="store_true", help="Create pre_promote snapshot, copy files atomically, verify SHA256, and log release")
    p_promote.add_argument("--json", action="store_true")

    p_plan = sub.add_parser("plan", help="Validate spec, generate shared API contract and handovers")
    p_plan.add_argument("--state-dir", required=True)
    p_plan.add_argument("--spec", required=True)

    p_spawn = sub.add_parser("spawn", help="Create and link child Antigravity chats for planned workstreams")
    p_spawn.add_argument("--state-dir", required=True)
    p_spawn.add_argument("--workstream", "--cantiere", dest="workstream", default=None, help="Target workstream slug to spawn (legacy alias: --cantiere)")

    p_child = sub.add_parser("spawn-child", help="Spawn a child or grandchild chat inside an existing Matrioska tree")
    p_child.add_argument("--parent", default=None)
    p_child.add_argument("--title", required=True)
    p_child.add_argument("--domain", default="custom")
    p_child.add_argument("--slug", default=None)
    p_child.add_argument("--model", default="auto")
    p_child.add_argument("--owned-paths", nargs="*", default=[])
    p_child.add_argument("--read-paths", nargs="*", default=[])
    p_child.add_argument("--skills", nargs="*", default=[])
    p_child.add_argument("--first-step", default="")
    p_child.add_argument("--notes", default="")
    p_child.add_argument("--target-project-id", default=None)
    p_child.add_argument("--target-workspace", default=None)
    p_child.add_argument("--force", action="store_true")

    p_check = sub.add_parser("check", help="Check context memory and compaction counts across trees")
    p_check.add_argument("--state-dir", default=None)
    p_check.add_argument("--chat-id", default=None)
    p_check.add_argument("--all", action="store_true")
    p_check.add_argument("--include-closed", action="store_true")
    p_check.add_argument("--include-done", action="store_true")
    p_check.add_argument("--include-self", dest="include_self", action="store_true", default=True)
    p_check.add_argument("--exclude-self", dest="include_self", action="store_false")
    p_check.add_argument("--live-titles", action="store_true")
    p_check.add_argument("--live-api", action="store_true")
    p_check.add_argument("--json", action="store_true")

    p_links = sub.add_parser("active-links", help="List active chats as native [Title](conversation://<id>) links with 4 minimal status emojis")
    p_links.add_argument("--state-dir", default=None)
    p_links.add_argument("--chat-id", default=None)
    p_links.add_argument("--all", action="store_true")
    p_links.add_argument("--include-closed", action="store_true")
    p_links.add_argument("--include-done", action="store_true")
    p_links.add_argument("--include-self", action="store_true")
    p_links.add_argument("--live-titles", action="store_true")
    p_links.add_argument("--live-api", action="store_true")
    p_links.add_argument("--json", action="store_true")

    p_roll = sub.add_parser("rollover", help="Automated chat rollover with handover verification and Git snapshot")
    p_roll.add_argument("--state-dir", required=True)
    p_roll.add_argument("--workstream", "--cantiere", dest="workstream", default=None, help="Target workstream slug to roll over (legacy alias: --cantiere)")
    p_roll.add_argument("--self", dest="use_self", action="store_true")
    p_roll.add_argument("--align-project", action="store_true", help="Re-align workstream projectId to the Orchestrator's live projectId")
    p_roll.add_argument("--reason", default="")

    p_route = sub.add_parser("route", help="Route an off-topic request with circuit breaker hop_count")
    p_route.add_argument("--chat-id", default=None)
    p_route.add_argument("--project-id", default=None)
    p_route.add_argument("--topic", required=True)
    p_route.add_argument("--hop-count", type=int, default=0)
    p_route.add_argument("--send-bridge", action="store_true")

    p_done = sub.add_parser("done", help="Mark a chat done (closes tree if active Orchestrator, archives if child)")
    p_done.add_argument("--chat-id", default=None)
    p_done.add_argument("--summary", default="Completed")
    p_done.add_argument("--no-archive", dest="archive", action="store_false")
    p_done.add_argument("--force", action="store_true", help="Allow closing even if WAITING_HUMAN chats exist")

    p_close = sub.add_parser("close-tree", help="Close a Matrioska tree and optionally archive immediately")
    p_close.add_argument("--root-id", required=True)
    p_close.add_argument("--archive-now", action="store_true")
    p_close.add_argument("--force", action="store_true", help="Also mark WAITING_HUMAN nodes DONE during closure")

    p_gc = sub.add_parser("gc", help="Archive CLOSED trees older than threshold")
    p_gc.add_argument("--max-age-hours", type=float, default=24.0)

    p_vi = sub.add_parser("verify-integration", help="Record unified build/test pass on Orchestrator before commit/deploy")
    p_vi.add_argument("--root-id", default=None)
    p_vi.add_argument("--chat-id", default=None)
    p_vi.add_argument("--command", default=None)
    p_vi.add_argument("--note", default="")
    p_vi.add_argument("--allow-pending", action="store_true")

    p_alert = sub.add_parser("alert", help="Flag human intervention needed and send native notification (sandbox-safe spool fallback)")
    p_alert.add_argument("--chat-id", default=None)
    p_alert.add_argument("--code", default="ACTION_REQUIRED")
    p_alert.add_argument("--reason", required=True)
    p_alert.add_argument("--no-notify", action="store_true")

    p_ack = sub.add_parser("ack", help="Acknowledge and clear a WAITING_HUMAN alert")
    p_ack.add_argument("--chat-id", default=None)

    p_bsend = sub.add_parser("bridge-send", help="Send a cross-project disk bridge message with hop_count (sandbox-safe spool fallback)")
    p_bsend.add_argument("--from", dest="from_chat", default=None)
    p_bsend.add_argument("--to", dest="to_chat", required=True)
    p_bsend.add_argument("--kind", default="REPORT")
    p_bsend.add_argument("--summary", required=True)
    p_bsend.add_argument("--hop-count", type=int, default=0)
    p_bsend.add_argument("--artifact", dest="artifacts", action="append", default=[])
    p_bsend.add_argument("--deploy-env", choices=["local", "staging", "prod"], default=None, help="Target deployment environment context")
    p_bsend.add_argument("--deploy-order", default=None, help="Optional release step sequence (e.g. migrations->backend->hosting)")
    p_bsend.add_argument("--ports-manifest", default=None, help="Short string/JSON describing local ports and reload state (e.g. port=8080,reload=false,stale_after_commit=true)")
    p_bsend.add_argument("--fe-signoff", default=None, help="Mandatory on DEPLOY_REQUEST (unless --single-owner-ack): Frontend *1 sign-off")
    p_bsend.add_argument("--be-signoff", default=None, help="Mandatory on DEPLOY_REQUEST (unless --single-owner-ack): Backend *1 sign-off")
    p_bsend.add_argument("--single-owner-ack", default=None, help="Explicit single-owner responsibility declaration on DEPLOY_REQUEST")
    p_bsend.add_argument("--e2e-prod-matrix", default=None, help="Mandatory on DEPLOY_REQUEST: verified APP_ENV=production E2E matrix proof")
    p_bsend.add_argument("--expect-reply", action="store_true", help="Register single-shot pending_callback return receipt on recipient (hop_count=0 only)")
    p_bsend.add_argument("--notify", action="store_true", help="Send a desktop notification when manual wakeup is required")
    p_bsend.add_argument("--json", action="store_true", help="Output structured JSON (default)")

    p_bread = sub.add_parser("bridge-read", help="Read and consume pending cross-project bridge messages")
    p_bread.add_argument("--chat-id", default=None)

    sub.add_parser("discover-projects", help="Discover active projectId mappings via ListConversations")

    p_lock = sub.add_parser("lock", help="Manage exclusive resource lease locks with TTL")
    p_lock.add_argument("--action", choices=["acquire", "release", "status"], required=True)
    p_lock.add_argument("--resource", default="browser")
    p_lock.add_argument("--root-id", default=None)
    p_lock.add_argument("--chat-id", default=None)
    p_lock.add_argument("--ttl", type=int, default=cfg.DEFAULT_LOCK_TTL_SECONDS)

    p_funlock = sub.add_parser("force-unlock", help="Force-release a stuck or orphaned resource lock")
    p_funlock.add_argument("--resource", required=True)
    p_funlock.add_argument("--root-id", default=None)
    p_funlock.add_argument("--chat-id", default=None)

    p_snap = sub.add_parser("snapshot", help="Save a SHA256-verified snapshot of the plugin/skill without touching runtime/")
    p_snap.add_argument("--version", required=True, help="Version label (e.g. v1.2.0)")
    p_snap.add_argument("--note", default="", help="Short description of the snapshot")
    p_snap.add_argument("--source-dir", default=None)
    p_snap.add_argument("--snapshots-dir", default=None)
    p_snap.add_argument("--target-dir", default=None)

    p_lsnap = sub.add_parser("list-snapshots", help="List available versioned snapshots")
    p_lsnap.add_argument("--snapshots-dir", default=None)
    p_lsnap.add_argument("--json", action="store_true")

    p_rb = sub.add_parser("rollback", help="Verify and restore a SHA256 snapshot (defaults to safe dry-run)")
    p_rb.add_argument("--version", required=True, help="Version or snapshot_id to restore")
    p_rb.add_argument("--apply", action="store_true", help="Apply restore (creates an automatic pre-rollback safety snapshot first)")
    p_rb.add_argument("--snapshots-dir", default=None)
    p_rb.add_argument("--target-dir", default=None)

    p_doc = sub.add_parser("doctor", help="Verify environment, hooks, registry integrity, workspace path, and validated access")
    p_doc.add_argument("--workspace", default=None, help="Workspace path to verify (defaults to current working directory)")
    p_doc.add_argument("--access", action="store_true", help="Include validated access traffic-light & MCP server names")
    p_doc.add_argument("--repair", action="store_true", help="Back up and reset registry.json if corrupted")
    p_doc.add_argument("--fix-hierarchy", action="store_true", help="Run hierarchy integrity audit (dry-run by default; pair with --apply to repair)")
    p_doc.add_argument("--apply", action="store_true", help="Apply repairs when paired with --fix-hierarchy")
    p_doc.add_argument("--mcp-config", default=None, help="Optional mcp_config.json path override")
    p_doc.add_argument("--json", action="store_true")

    p_haud = sub.add_parser("hierarchy-audit", help="Audit and optionally repair broken regia, child, release_regia, orphan twin, and ghost-director links")
    p_haud.add_argument("--dry-run", action="store_true", help="Inspect hierarchy without modifying registry (default)")
    p_haud.add_argument("--apply", action="store_true", help="Repair broken hierarchy links atomically")
    p_haud.add_argument("--live-api", action="store_true", help="Also query ListConversations for un-registered twin orchestrator windows")
    p_haud.add_argument("--json", action="store_true")

    for radar_cmd in ("radar", "stalled-radar"):
        p_rad = sub.add_parser(radar_cmd, help="Read-only <1s stalled projects radar (unread idle inboxes, missing directors, orphan trees, unrotated handovers, overdue callbacks)")
        p_rad.add_argument("--entity-id", default=None, help="Zero-Leak filter restricted strictly to a single Company Entity")
        p_rad.add_argument("--stale-minutes", type=float, default=15.0, help="Minutes threshold for overdue pending_callbacks (default 15)")
        p_rad.add_argument("--no-live-api", action="store_true", help="Skip live ConversationService runState/archived lookup")
        p_rad.add_argument("--json", action="store_true")

    p_accrec = sub.add_parser("access-record", help="Record validated service login state (zero passwords/cookies)")
    p_accrec.add_argument("--service", required=True, help="Service name (e.g. heygen, google_flow, gmail)")
    p_accrec.add_argument("--status", choices=["OK", "LOGIN_REQUIRED", "LOGIN_RICHIESTO"], required=True)
    p_accrec.add_argument("--account", default="", help="Non-sensitive account/profile label")
    p_accrec.add_argument("--category", choices=["browser", "mcp", "cli", "plugin"], default="browser")
    p_accrec.add_argument("--note", default="")
    p_accrec.add_argument("--json", action="store_true")

    p_accst = sub.add_parser("access-status", help="Show validated service access semaphore and configured MCP servers")
    p_accst.add_argument("--mcp-config", default=None)
    p_accst.add_argument("--json", action="store_true")

    p_boot = sub.add_parser("bootstrap", help="Auto-detect project structure and generate spec.json (dry-run default)")
    p_boot.add_argument("--workspace", default=None, help="Target workspace folder (defaults to cwd)")
    p_boot.add_argument("--project-title", default=None)
    p_boot.add_argument("--project-type", default=None)
    p_boot.add_argument("--out", default=None, help="Output spec.json path when using --apply")
    p_boot.add_argument("--state-dir", default=None, help="State directory when using --apply")
    p_boot.add_argument("--orchestrator-id", default=None)
    p_boot.add_argument("--dry-run", action="store_true", help="Preview detected spec without writing disk (default)")
    p_boot.add_argument("--apply", action="store_true", help="Write spec.json and run init/plan when inside Antigravity")
    p_boot.add_argument("--json", action="store_true")

    sub.add_parser("config-info", help="Print resolved runtime paths, local overrides, and valid domains")

    p_setup = sub.add_parser("setup-local", help="Configure local departments, language, and status-bar project preset without manual JSON edits")
    p_setup.add_argument("--preset", choices=["software", "creative", "marketing", "research"], default=None)
    p_setup.add_argument("--project-type", choices=["programmazione", "grafica", "documentazione", "ricerca"], default=None)
    p_setup.add_argument("--lang", choices=["en", "it"], default=None)
    p_setup.add_argument("--brand-title", default=None)
    p_setup.add_argument("--custom-box", action="append", default=[], help="Override status box title as key=Title (e.g. locale=1. Studio)")
    p_setup.add_argument("--out", default=None, help="Output local config JSON path (defaults to GOD_MODE_LOCAL_CONFIG)")
    p_setup.add_argument("--non-interactive", action="store_true")
    p_setup.add_argument("--json", action="store_true")

    p_fblog = sub.add_parser("feedback-log", help="Save an anonymized local feedback & diagnostic bundle")
    p_fblog.add_argument("--category", choices=["ux", "status", "routing", "domains"], default="ux")
    p_fblog.add_argument("--summary", required=True, help="Concise description of observed vs expected behavior")
    p_fblog.add_argument("--chat-id", default=None, help="Optional chat_id to include anonymized run_state/dormancy diagnostics")
    p_fblog.add_argument("--extra-term", action="append", default=[], help="Additional private term to redact and block")
    p_fblog.add_argument("--json", action="store_true")

    p_fbexp = sub.add_parser("feedback-export", help="Audit an anonymized feedback bundle and generate a pre-filled GitHub Issue URL (dry-run default)")
    p_fbexp.add_argument("--file", default=None, help="Path to a specific feedback_*.json file")
    p_fbexp.add_argument("--latest", action="store_true", help="Use the most recent local feedback bundle (default when --file is omitted)")
    p_fbexp.add_argument("--repo-url", default=None, help="Target GitHub repository URL or owner/repo")
    p_fbexp.add_argument("--extra-term", action="append", default=[], help="Additional private term to forbid during audit")
    p_fbexp.add_argument("--dry-run", action="store_true", help="Preview pre-filled GitHub Issue URL without sending (default)")
    p_fbexp.add_argument("--send", action="store_true", help="Create issue via GitHub CLI ('gh issue create') when paired with --confirm-send")
    p_fbexp.add_argument("--confirm-send", action="store_true", help="Explicit confirmation required to execute --send")
    p_fbexp.add_argument("--json", action="store_true")

    p_dis = sub.add_parser("disable", help="Activate immediate global hook kill switch")
    p_dis.add_argument("--reason", default="")
    sub.add_parser("enable", help="Deactivate global hook kill switch")

    p_dinit = sub.add_parser("director-init", help="Initialize a **D Company Director entity, Zero-Leak isolation tier, and approval gates")
    p_dinit.add_argument("--entity-name", required=True)
    p_dinit.add_argument("--entity-id", default=None)
    p_dinit.add_argument("--entity-tag", default=None)
    p_dinit.add_argument("--tier", choices=list(entity_director.VALID_ISOLATION_TIERS), default="internal_platform")
    p_dinit.add_argument("--goal", default="")
    p_dinit.add_argument("--director-chat-id", default="")
    p_dinit.add_argument("--attach-roots", action="extend", nargs="*", default=[])
    p_dinit.add_argument("--force-tier", action="store_true")
    p_dinit.add_argument("--json", action="store_true")

    p_datt = sub.add_parser("director-attach", help="Attach a *0 Orchestrator root to a Company Director entity")
    p_datt.add_argument("--entity-id", required=True)
    p_datt.add_argument("--root-id", required=True)
    p_datt.add_argument("--summary", default="")
    p_datt.add_argument("--force-tier", action="store_true")
    p_datt.add_argument("--json", action="store_true")

    p_ddet = sub.add_parser("director-detach", help="Detach a *0 Orchestrator root from a Company Director entity")
    p_ddet.add_argument("--entity-id", required=True)
    p_ddet.add_argument("--root-id", required=True)
    p_ddet.add_argument("--json", action="store_true")

    p_dgate = sub.add_parser("director-gate", help="Lock or unlock an entity human-approval gate (spend, deploy, client_comm)")
    p_dgate.add_argument("--entity-id", required=True)
    p_dgate.add_argument("--gate", required=True, choices=list(entity_director.VALID_GATES))
    p_dgate.add_argument("--state", required=True, choices=["locked", "unlocked"])
    p_dgate.add_argument("--note", default="")
    p_dgate.add_argument("--json", action="store_true")

    p_dst = sub.add_parser("director-status", help="Inspect Company Director org chart, linked Regie, gates, convoys, and repo customs")
    p_dst.add_argument("--entity-id", default=None)
    p_dst.add_argument("--json", action="store_true")

    p_cvc = sub.add_parser("convoy-create", help="Create a cross-Orchestrator Convoy within the same entity and dispatch bridge notice")
    p_cvc.add_argument("--entity-id", required=True)
    p_cvc.add_argument("--title", required=True)
    p_cvc.add_argument("--from-root", required=True)
    p_cvc.add_argument("--to-root", required=True)
    p_cvc.add_argument("--goal", default="")
    p_cvc.add_argument("--step-note", default="")
    p_cvc.add_argument("--artifacts", "--artifact", dest="artifacts", action="extend", nargs="*", default=[])
    p_cvc.add_argument("--json", action="store_true")

    p_cva = sub.add_parser("convoy-advance", help="Advance a Convoy status and notify originating Orchestrator on review/closure")
    p_cva.add_argument("--convoy-id", required=True)
    p_cva.add_argument("--status", required=True, choices=["IN_PROGRESS", "READY_FOR_REVIEW", "CLOSED", "OPEN"])
    p_cva.add_argument("--step-note", default="")
    p_cva.add_argument("--notify-back", action="store_true")
    p_cva.add_argument("--artifacts", "--artifact", dest="artifacts", action="extend", nargs="*", default=[])
    p_cva.add_argument("--json", action="store_true")

    p_cvl = sub.add_parser("convoy-list", help="List Convoys optionally filtered by entity or status")
    p_cvl.add_argument("--entity-id", default=None)
    p_cvl.add_argument("--status", default=None)
    p_cvl.add_argument("--json", action="store_true")

    p_ref = sub.add_parser("refinery-check", help="Run Multi-Folder Repository Customs across all active trees and Git worktrees")
    p_ref.add_argument("--workspace", default=None)
    p_ref.add_argument("--root-id", default=None)
    p_ref.add_argument("--json", action="store_true")

    p_dhold = sub.add_parser("director-hold", help="Pause or resume a chat via Company Director hold")
    p_dhold.add_argument("--chat-id", required=True)
    hold_grp = p_dhold.add_mutually_exclusive_group(required=True)
    hold_grp.add_argument("--pause", action="store_true")
    hold_grp.add_argument("--resume", action="store_true")
    p_dhold.add_argument("--reason", default="")
    p_dhold.add_argument("--json", action="store_true")

    p_ddec = sub.add_parser("director-decide", help="Apply Company Director SI/NO decision (approve/reject) to a chat")
    p_ddec.add_argument("--chat-id", required=True)
    p_ddec.add_argument("--decision", required=True, choices=["approve", "reject"])
    p_ddec.add_argument("--note", default="")
    p_ddec.add_argument("--json", action="store_true")

    p_droll = sub.add_parser("director-rollover", help="Safely roll over a **D Company Director chat preserving entity roots, gates, rollups, and inbox")
    p_droll.add_argument("--entity-id", required=True)
    p_droll.add_argument("--handover", required=True)
    p_droll.add_argument("--reason", default="")
    p_droll.add_argument("--model", default=None)
    p_droll.add_argument("--archive-old", dest="archive_old", action="store_true", default=True, help="Rename and archive old Director window as final try/except step (default)")
    p_droll.add_argument("--no-archive-old", dest="archive_old", action="store_false", help="Skip archiving old Director window via RPC")
    p_droll.add_argument("--json", action="store_true")

    p_tsrv = sub.add_parser("tablet-serve", help="Start standalone Company Director loopback server for Android/tablet")
    p_tsrv.add_argument("--port", type=int, default=4517)
    p_tsrv.add_argument("--host", default="127.0.0.1")
    p_tsrv.add_argument("--pin", default="")

    p_rrset = sub.add_parser("release-regia-set", help="Designate the single Release & Deploy Orchestrator (*0) for a repo/cloud platform")
    p_rrset.add_argument("--chat-id", required=True, help="*0 Orchestrator chat_id or root_chat_id")
    p_rrset.add_argument("--workspace", default=None, help="Workspace path override (auto-detects .firebaserc/firebase.json)")
    p_rrset.add_argument("--cloud-target", dest="cloud_targets", action="append", nargs="+", default=[], help="Cloud project/target ID (repeatable)")
    p_rrset.add_argument("--force", action="store_true", help="Reassign platform from an existing active Release Regia")
    p_rrset.add_argument("--json", action="store_true")

    p_rrst = sub.add_parser("release-regia-status", help="Inspect active Release Regias, cloud targets, and unread handoff/ports inbox")
    p_rrst.add_argument("--workspace", default=None)
    p_rrst.add_argument("--cloud-target", default=None)
    p_rrst.add_argument("--json", action="store_true")

    p_rcen = sub.add_parser("reality-census", help="Read-only <2.5s Cloud-Twin, Blast-Radius, Bridge Collision & Pre-Mortem census")
    reality_census.add_reality_census_arguments(p_rcen)

    return p



def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    dispatch = {
        "init": planning.cmd_init,
        "env-init": deploy.cmd_env_init,
        "env-status": deploy.cmd_env_status,
        "promote": deploy.cmd_promote,
        "plan": planning.cmd_plan,
        "spawn": planning.cmd_spawn,
        "spawn-child": planning.cmd_spawn_child,
        "check": ops.cmd_check,
        "active-links": tools.cmd_active_links,
        "rollover": ops.cmd_rollover,
        "route": ops.cmd_route,
        "done": ops.cmd_done,
        "close-tree": ops.cmd_close_tree,
        "gc": ops.cmd_gc,
        "verify-integration": ops.cmd_verify_integration,
        "alert": tools.cmd_alert,
        "ack": tools.cmd_ack,
        "bridge-send": tools.cmd_bridge_send,
        "bridge-read": tools.cmd_bridge_read,
        "discover-projects": tools.cmd_discover_projects,
        "lock": tools.cmd_lock,
        "force-unlock": tools.cmd_force_unlock,
        "snapshot": deploy.cmd_snapshot,
        "list-snapshots": deploy.cmd_list_snapshots,
        "rollback": deploy.cmd_rollback,
        "doctor": tools.cmd_doctor,
        "hierarchy-audit": entity_director.cmd_hierarchy_audit,
        "radar": entity_director.cmd_stalled_radar,
        "stalled-radar": entity_director.cmd_stalled_radar,
        "access-record": tools.cmd_access_record,
        "access-status": tools.cmd_access_status,
        "bootstrap": tools.cmd_bootstrap,
        "config-info": tools.cmd_config_info,
        "setup-local": tools.cmd_setup_local,
        "feedback-log": feedback.cmd_feedback_log,
        "feedback-export": feedback.cmd_feedback_export,
        "disable": tools.cmd_disable,
        "enable": tools.cmd_enable,
        "director-init": entity_director.cmd_director_init,
        "director-attach": entity_director.cmd_director_attach,
        "director-detach": entity_director.cmd_director_detach,
        "director-gate": entity_director.cmd_director_gate,
        "director-status": entity_director.cmd_director_status,
        "convoy-create": entity_director.cmd_convoy_create,
        "convoy-advance": entity_director.cmd_convoy_advance,
        "convoy-list": entity_director.cmd_convoy_list,
        "refinery-check": entity_director.cmd_refinery_check,
        "director-hold": entity_director.cmd_director_hold,
        "director-decide": entity_director.cmd_director_decide,
        "director-rollover": entity_director.cmd_director_rollover,
        "tablet-serve": entity_director.cmd_tablet_serve,
        "release-regia-set": entity_director.cmd_release_regia_set,
        "release-regia-status": entity_director.cmd_release_regia_status,
        "reality-census": reality_census.cmd_reality_census,
    }
    handler = dispatch.get(args.cmd)
    if handler is None:
        raise ValueError(f"Unknown command: {args.cmd}")
    try:
        return handler(args)
    except (adapters.ExternalTerminalError, ValueError, FileNotFoundError, RuntimeError) as exc:
        if getattr(args, "json", False):
            print(json.dumps({"status": "ERROR", "error": str(exc)}, ensure_ascii=False))
        else:
            lines = [ln.strip() for ln in str(exc).splitlines() if ln.strip()][:2]
            for ln in lines or [str(exc)]:
                print(ln, file=sys.stderr)
        return 1

