#!/usr/bin/env python3
"""
Shared registry and runtime engine facade for Antigravity God Mode PM.
Re-exports all modular functions and configuration from gm_core/ for 100%
backward compatibility with existing CLI callers, hooks, and tests.
"""

from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from gm_core.config import *  # noqa: F401,F403
from gm_core.storage import *  # noqa: F401,F403
from gm_core.naming import *  # noqa: F401,F403
from gm_core.adapters import *  # noqa: F401,F403
from gm_core.alerts_spool import *  # noqa: F401,F403
from gm_core.tree_registry import *  # noqa: F401,F403
from gm_core.bridge_locks import *  # noqa: F401,F403
from gm_core.snapshots import *  # noqa: F401,F403
from gm_core.entity_director import *  # noqa: F401,F403
from gm_core.snapshots import _collect_skill_snapshot_files, _is_excluded_deploy_relpath  # noqa: F401
from gm_core.storage import _backup_corrupt_json_file, _parse_iso_ts, _paths_overlap  # noqa: F401
from gm_core.tree_registry import _archive_single_tree, _lookup_tree_in_archive, _order_tree_nodes  # noqa: F401
from gm_core.adapters import _as_argv_text, _candidate_brain_dirs, _find_terminal_notifier, _tn_safe_text  # noqa: F401
from gm_core.alerts_spool import _write_alert_spool  # noqa: F401
from gm_core.bridge_locks import _pop_single_inbox_dir, _render_bridge_markdown  # noqa: F401
from gm_core import config as _cfg_mod

_cfg_mod.reload_config()
