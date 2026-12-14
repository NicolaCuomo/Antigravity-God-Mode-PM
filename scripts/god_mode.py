#!/usr/bin/env python3
"""
Antigravity God Mode PM Orchestrator CLI facade.
Delegates implementation to cohesive submodules under scripts/gm_core/ while
preserving every importable symbol, test hook, and CLI flag.
"""

from pathlib import Path
import subprocess  # noqa: F401 (kept for test monkeypatching via god_mode.subprocess)
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import god_mode_registry as reg_lib  # noqa: F401
import security_audit as audit_lib  # noqa: F401

from gm_core.adapters import (  # noqa: F401
    ExternalTerminalError,
    _align_state_project_id,
    _resolve_live_conversation_info,
    _resolve_live_project_id,
    call_conversation_service,
)
from gm_core.cli import build_parser, main  # noqa: F401
from gm_core.config import LOCAL_SETUP_PRESETS  # noqa: F401
from gm_core.deploy import (  # noqa: F401
    _ensure_git_worktree,
    _flatten_multi_args,
    _inspect_env_dir,
    _is_git_repo,
    _run_promote_gate,
    cmd_env_init,
    cmd_env_status,
    cmd_list_snapshots,
    cmd_promote,
    cmd_rollback,
    cmd_snapshot,
)
from gm_core.entity_director import (  # noqa: F401
    VALID_CONVOY_STATUSES,
    VALID_GATES,
    VALID_ISOLATION_TIERS,
    check_shared_repo_customs,
    cmd_convoy_advance,
    cmd_convoy_create,
    cmd_convoy_list,
    cmd_director_attach,
    cmd_director_detach,
    cmd_director_gate,
    cmd_director_init,
    cmd_director_status,
    cmd_refinery_check,
    cmd_release_regia_set,
    cmd_release_regia_status,
    detect_cloud_targets,
    get_director_org_context,
    get_entity_peer_context,
    rebuild_protected_repos,
    resolve_canonical_repo_key,
    sync_release_regias,
    write_protected_repos_snapshot,
)
from gm_core.feedback import (  # noqa: F401
    DEFAULT_FEEDBACK_REPO_URL,
    FEEDBACK_CATEGORY_MAP,
    _anonymize_chat_ref,
    _collect_anonymized_diagnostics,
    _feedback_dir,
    _get_plugin_version,
    _github_owner_repo,
    _normalize_github_repo_url,
    _resolve_feedback_file,
    _resolve_feedback_repo_url,
    cmd_feedback_export,
    cmd_feedback_log,
)
from gm_core.handover_docs import (  # noqa: F401
    MIN_HANDOVER_CHARS,
    _check_domain_isolation_rules,
    _merge_owned_paths,
    build_bootstrap_prompt,
    collect_git_owned_snapshot,
    ensure_contract_file,
    validate_spec,
    verify_handover_non_empty,
    write_handover_file,
    write_master_map,
)
from gm_core.orchestrator_ops import (  # noqa: F401
    _print_check_report,
    _sync_live_titles_and_map,
    cmd_check,
    cmd_close_tree,
    cmd_done,
    cmd_gc,
    cmd_rollover,
    cmd_route,
    cmd_verify_integration,
)
from gm_core.orchestrator_planning import (  # noqa: F401
    _build_env_prompt,
    _load_status_bar_module,
    _spawn_one_cantiere,
    _spawn_one_workstream,
    _sync_tree_into_global_registry,
    cmd_init,
    cmd_plan,
    cmd_spawn,
    cmd_spawn_child,
    compute_memory_metrics,
    inspect_chat_health,
)
from gm_core.orchestrator_tools import (  # noqa: F401
    _collect_active_links_for_tree,
    _safe_md_link_label,
    cmd_access_record,
    cmd_access_status,
    cmd_ack,
    cmd_active_links,
    cmd_alert,
    cmd_bootstrap,
    cmd_bridge_read,
    cmd_bridge_send,
    cmd_config_info,
    cmd_disable,
    cmd_discover_projects,
    cmd_doctor,
    cmd_enable,
    cmd_force_unlock,
    cmd_lock,
    cmd_setup_local,
)
from gm_core.storage import load_state, save_json_atomic  # noqa: F401
from reality_census_local import cmd_reality_census, run_reality_census  # noqa: F401


if __name__ == "__main__":
    sys.exit(main())
