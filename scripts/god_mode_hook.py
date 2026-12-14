#!/usr/bin/env python3
"""
Antigravity God Mode PM Lifecycle Hook Runner facade.
Delegates policy evaluation and shell analyzers to gm_core/hook_policies.py
and gm_core/hook_shell.py while preserving all module-level globals for tests.
"""

from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from gm_core.hook_shell import *  # noqa: F401,F403
from gm_core.hook_policies import *  # noqa: F401,F403
from gm_core.hook_policies import (  # noqa: F401
    _check_unregistered_protected_repos_fast,
    _fast_load_registry_if_member,
    _format_bridge_injection,
    _get_compute_metrics,
    _get_reg_lib,
    _has_spooled_alerts_fast,
    _is_disabled_fast,
    _log_hook_error,
    _match_release_regia_entry,
    _read_last_planner_text,
    _read_stdin_json,
    _resolve_fast_runtime_dir,
    _resolve_live_release_regias_from_reg,
    _sync_own_metrics,
    run_hook_cli,
)
from gm_core.hook_shell import (  # noqa: F401
    ENTITY_LIVE_DEPLOY_RX,
    _check_prod_paths_command,
    _check_regia_commit_gate,
    _extract_extended_prod_targets,
    _extract_shell_secret_read_targets,
    _extract_shell_write_targets,
    _is_director_forbidden_spawn_cmd,
    _is_safe_internal_script_cmd,
    _is_safe_temp_target,
    _is_sanctioned_promote_or_rollback,
    _is_strictly_readonly_for_prod,
    _is_under_dir,
    _is_verified_safe_child_shell,
    _matches_commit_or_deploy,
    _prod_deny_reason,
    _resolve_effective_cwd,
    _resolve_target_token,
    _same_resolved_path,
    _scan_write_payload_for_secrets,
    _split_shell_segments,
    _strip_quoted_args,
)


def main() -> int:
    return run_hook_cli()


if __name__ == "__main__":
    sys.exit(main())
