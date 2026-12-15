#!/usr/bin/env python3
"""
Unit and integration test suite for Antigravity God Mode PM v2.0.0:
- Company Director (**D), Zero-Leak isolation tiers, and v2.0.0 registry schema normalization
- Director PreToolUse code-write & child-spawn blocks + Entity Approval Gate ('deploy') guard
- Cross-Orchestrator Convoys (DISPATCH/REPORT bridge delivery, rollups, active-links & PreInvocation)
- projects_map.json non-clobbering across shared Antigravity project_id
- Multi-Folder Repository Customs (git worktree common-dir resolution, dirty overlap, unregistered force_ask)
- Cross-platform Windows fcntl-absent file_lock fallback & v2.0.0 Zero-Leak / SKILL.md <=80 lines audit
"""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import god_mode  # noqa: E402
import god_mode_hook  # noqa: E402
import god_mode_registry as reg_lib  # noqa: E402
from gm_core import storage as gm_storage  # noqa: E402
import security_audit  # noqa: E402


class GodModeV20TestSuite(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.runtime_dir = self.base / "runtime"
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.brain_dir = self.base / "brain"
        self.brain_dir.mkdir(parents=True, exist_ok=True)

        self._orig_env = os.environ.copy()
        os.environ["GOD_MODE_RUNTIME_DIR"] = str(self.runtime_dir)
        os.environ["GOD_MODE_BRAIN_DIR"] = str(self.brain_dir)
        os.environ["GOD_MODE_LOCAL_CONFIG"] = str(self.base / "god-mode-local.json")
        os.environ["GOD_MODE_BRIDGE_FALLBACK_DIR"] = str(self.base / "spool_bridge")
        os.environ["GOD_MODE_ALERT_FALLBACK_DIR"] = str(self.base / "spool_alerts")
        os.environ["GOD_MODE_MCP_CONFIG"] = str(self.base / "mcp_config.json")
        os.environ["GOD_MODE_NOTIFY_BACKEND"] = "noop"
        os.environ["ANTIGRAVITY_LS_ADDRESS"] = "127.0.0.1:42001"
        os.environ["ANTIGRAVITY_CSRF_TOKEN"] = "tok-v20-suite"

        reg_lib.reload_config()
        self._sync_hook_paths()

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._orig_env)
        reg_lib.reload_config()
        self._sync_hook_paths()
        self._tmp.cleanup()

    def _sync_hook_paths(self) -> None:
        god_mode_hook.RUNTIME_DIR = reg_lib.RUNTIME_DIR
        god_mode_hook.REGISTRY_PATH = reg_lib.REGISTRY_PATH
        god_mode_hook.DISABLED_SENTINEL = reg_lib.DISABLED_SENTINEL_PATH
        god_mode_hook.HOOK_ERRORS_LOG = reg_lib.HOOK_ERRORS_LOG
        god_mode_hook.BRIDGE_FALLBACK_INBOX_DIR = reg_lib.BRIDGE_FALLBACK_INBOX_DIR
        god_mode_hook.ALERT_FALLBACK_SPOOL_DIR = reg_lib.ALERT_FALLBACK_SPOOL_DIR

    def _run_gm_json(self, argv: list[str]) -> tuple[int, dict]:
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["god_mode.py"] + argv):
            with redirect_stdout(buf):
                rc = god_mode.main()
        raw = buf.getvalue().strip()
        return rc, (json.loads(raw) if raw else {})

    def _init_tree(self, name_slug: str, title: str, orch_id: str, ws_dir: Path, project_id: str = "proj-alpha") -> Path:
        ws_dir.mkdir(parents=True, exist_ok=True)
        st_dir = self.base / f"state_{name_slug}"
        rc, out = self._run_gm_json([
            "init",
            "--state-dir", str(st_dir),
            "--project-title", title,
            "--orchestrator-id", orch_id,
            "--project-id", project_id,
            "--workspace", str(ws_dir),
        ])
        self.assertEqual(rc, 0, out)
        return st_dir

    def test_01_director_init_attach_naming_and_zero_leak_tiers(self) -> None:
        self._init_tree("helios", "Project Helios", "orch-helios", self.base / "ws_helios", "proj-ent-1")
        self._init_tree("portal", "Store Portal", "orch-portal", self.base / "ws_portal", "proj-ent-2")
        self._init_tree("oss", "Open Toolkit", "orch-oss", self.base / "ws_oss", "proj-oss-1")
        self._init_tree("internal", "Core Engine", "orch-internal", self.base / "ws_internal", "proj-int-1")

        # Initialize Enterprise Company Director with --director-chat-id and attached root
        rc, d_ent = self._run_gm_json([
            "director-init",
            "--entity-name", "Acme Corp",
            "--tier", "enterprise_client",
            "--goal", "Unify commerce platform",
            "--director-chat-id", "dir-acme-1",
            "--attach-roots", "orch-helios",
            "--json",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(d_ent["entity_id"], "ent-acme-corp")
        self.assertEqual(d_ent["director_title"], "DIRECTOR | Acme Corp — General Command")

        parsed_dir = reg_lib.parse_chat_title(d_ent["director_title"])
        self.assertTrue(parsed_dir["is_god_mode"])
        self.assertEqual(parsed_dir["format_version"], "v2.1")
        self.assertEqual(parsed_dir["role"], "director")
        self.assertEqual(parsed_dir["seq_label"], "**D")
        self.assertEqual(parsed_dir["project_tag"], "Acme Corp")

        parsed_v20 = reg_lib.parse_chat_title("**D AcmeCorp — Director Acme Corp")
        self.assertTrue(parsed_v20["is_god_mode"])
        self.assertEqual(parsed_v20["format_version"], "v2.0")
        self.assertEqual(parsed_v20["role"], "director")
        self.assertEqual(parsed_v20["seq_label"], "**D")
        self.assertEqual(parsed_v20["project_tag"], "AcmeCorp")

        # Attach second enterprise Orchestrator root
        rc_att, att_out = self._run_gm_json([
            "director-attach",
            "--entity-id", "ent-acme-corp",
            "--root-id", "orch-portal",
            "--summary", "Status 🟢 | Storefront ready",
            "--json",
        ])
        self.assertEqual(rc_att, 0)
        self.assertEqual(att_out["regia_roots"], ["orch-helios", "orch-portal"])

        # Initialize Public OSS entity and Internal Platform entity
        rc_oss, _ = self._run_gm_json([
            "director-init",
            "--entity-name", "Open Source Labs",
            "--entity-id", "ent-oss-labs",
            "--tier", "public_oss",
            "--attach-roots", "orch-oss",
            "--json",
        ])
        self.assertEqual(rc_oss, 0)

        rc_int, _ = self._run_gm_json([
            "director-init",
            "--entity-name", "Platform Infra",
            "--entity-id", "ent-platform",
            "--tier", "internal_platform",
            "--attach-roots", "orch-internal",
            "--json",
        ])
        self.assertEqual(rc_int, 0)

        # HARD ZERO-LEAK: enterprise_client <-> public_oss MUST fail even with --force-tier
        rc_leak1, err1 = self._run_gm_json([
            "director-attach",
            "--entity-id", "ent-oss-labs",
            "--root-id", "orch-helios",
            "--json",
        ])
        self.assertEqual(rc_leak1, 1)
        self.assertIn("Zero-Leak", err1["error"])

        rc_leak2, err2 = self._run_gm_json([
            "director-attach",
            "--entity-id", "ent-oss-labs",
            "--root-id", "orch-helios",
            "--force-tier",
            "--json",
        ])
        self.assertEqual(rc_leak2, 1)
        self.assertIn("NEVER", err2["error"])

        rc_leak3, err3 = self._run_gm_json([
            "director-attach",
            "--entity-id", "ent-acme-corp",
            "--root-id", "orch-oss",
            "--force-tier",
            "--json",
        ])
        self.assertEqual(rc_leak3, 1)
        self.assertIn("NEVER", err3["error"])

        # internal_platform -> public_oss blocked without --force-tier, allowed with --force-tier
        rc_blk_int, _ = self._run_gm_json([
            "director-attach",
            "--entity-id", "ent-oss-labs",
            "--root-id", "orch-internal",
            "--json",
        ])
        self.assertEqual(rc_blk_int, 1)

        rc_ok_int, ok_int = self._run_gm_json([
            "director-attach",
            "--entity-id", "ent-oss-labs",
            "--root-id", "orch-internal",
            "--force-tier",
            "--json",
        ])
        self.assertEqual(rc_ok_int, 0)
        self.assertIn("orch-internal", ok_int["regia_roots"])

        # Detach works cleanly and clears tree.entity_id
        rc_det, det_out = self._run_gm_json([
            "director-detach",
            "--entity-id", "ent-oss-labs",
            "--root-id", "orch-internal",
            "--json",
        ])
        self.assertEqual(rc_det, 0)
        self.assertTrue(det_out["detached"])
        reg_now = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        self.assertIsNone(reg_now["trees"]["orch-internal"]["entity_id"])

    def test_02_director_role_guard_and_deploy_approval_gate(self) -> None:
        ws_dir = self.base / "ws_gated"
        self._init_tree("gated", "Project Helios", "orch-gated", ws_dir, "proj-gated")
        self._run_gm_json([
            "director-init",
            "--entity-name", "Acme Corp",
            "--entity-id", "ent-acme",
            "--tier", "enterprise_client",
            "--director-chat-id", "dir-acme",
            "--attach-roots", "orch-gated",
            "--json",
        ])

        dir_art = self.base / "dir_artifacts"
        dir_art.mkdir(parents=True, exist_ok=True)

        # 1. Director allowed to write inside its own artifact_dir, DENIED on repository code files
        allow_art = god_mode_hook.handle_pre_tool_use({
            "conversationId": "dir-acme",
            "artifactDirectoryPath": str(dir_art),
            "toolCall": {"name": "write_file", "args": {"Path": str(dir_art / "org_plan.md"), "Content": "# Plan"}},
        })
        self.assertEqual(allow_art["decision"], "allow")

        deny_repo = god_mode_hook.handle_pre_tool_use({
            "conversationId": "dir-acme",
            "artifactDirectoryPath": str(dir_art),
            "toolCall": {"name": "write_file", "args": {"Path": str(ws_dir / "src" / "app.py"), "Content": "x = 1"}},
        })
        self.assertEqual(deny_repo["decision"], "deny")
        self.assertIn("Director", deny_repo["reason"])

        # 2. Director DENIED on god_mode.py spawn / spawn-child (both PreToolUse and CLI)
        for spawn_cmd in (
            f"python3 {SCRIPTS_DIR / 'god_mode.py'} spawn --state-dir {self.base / 'state_gated'}",
            f"python3 {SCRIPTS_DIR / 'god_mode.py'} spawn-child --title 'Frontend UI' --domain frontend",
        ):
            res_sp = god_mode_hook.handle_pre_tool_use({
                "conversationId": "dir-acme",
                "toolCall": {"name": "run_command", "args": {"CommandLine": spawn_cmd}},
            })
            self.assertEqual(res_sp["decision"], "deny")

        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            rc_cli_sp, _ = self._run_gm_json([
                "spawn-child",
                "--parent", "dir-acme",
                "--title", "Illegal Child",
                "--domain", "frontend",
            ])
        self.assertEqual(rc_cli_sp, 1)
        self.assertIn("Company Director", err_buf.getvalue())

        # Director allowed to run director-status
        ok_status_cmd = god_mode_hook.handle_pre_tool_use({
            "conversationId": "dir-acme",
            "toolCall": {"name": "run_command", "args": {"CommandLine": f"python3 {SCRIPTS_DIR / 'god_mode.py'} director-status --json"}},
        })
        self.assertEqual(ok_status_cmd["decision"], "allow")

        # 3. Entity Approval Gate: 'deploy' is LOCKED by default -> blocks live deploy commands even in *0 Regia
        for deploy_cmd in (
            "firebase deploy --only hosting",
            "gcloud run deploy helios-api --source .",
            "gcloud functions deploy syncFn",
            "npm publish --access public",
            "vercel --prod",
            "netlify deploy --prod --dir=dist",
        ):
            res_dep = god_mode_hook.handle_pre_tool_use({
                "conversationId": "orch-gated",
                "cwd": str(ws_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": deploy_cmd}},
            })
            self.assertEqual(res_dep["decision"], "deny", f"Expected deploy gate block for: {deploy_cmd}")
            self.assertEqual(
                res_dep["reason"],
                "God Mode Company Director gate: 'deploy' gate is LOCKED for entity 'Acme Corp'. Unlock via director-gate after human approval.",
            )

        # Unlocking 'deploy' gate via director-gate immediately permits *0 Regia deploy
        rc_ug, ug_out = self._run_gm_json([
            "director-gate",
            "--entity-id", "ent-acme",
            "--gate", "deploy",
            "--state", "unlocked",
            "--note", "Human release approval granted",
            "--json",
        ])
        self.assertEqual(rc_ug, 0)
        self.assertFalse(ug_out["locked"])

        # Unlocking 'deploy' gate requires designating the Release Regia before live deploy is allowed
        res_need_rr = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-gated",
            "cwd": str(ws_dir),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "firebase deploy --only hosting"}},
        })
        self.assertEqual(res_need_rr["decision"], "deny")
        self.assertIn("release-regia-set", res_need_rr["reason"])

        rc_rr, rr_out = self._run_gm_json([
            "release-regia-set",
            "--chat-id", "orch-gated",
            "--workspace", str(ws_dir),
            "--json",
        ])
        self.assertEqual(rc_rr, 0, rr_out)

        res_dep_ok = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-gated",
            "cwd": str(ws_dir),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "firebase deploy --only hosting"}},
        })
        self.assertEqual(res_dep_ok["decision"], "allow")

    def test_03_convoys_bridge_delivery_active_links_and_pre_invocation_isolation(self) -> None:
        self._init_tree("api", "Helios API", "orch-api", self.base / "ws_api", "proj-a")
        self._init_tree("web", "Store Portal", "orch-web", self.base / "ws_web", "proj-b")
        self._init_tree("other", "Other Org App", "orch-other", self.base / "ws_other", "proj-c")

        self._run_gm_json([
            "director-init",
            "--entity-name", "Acme Corp",
            "--entity-id", "ent-acme",
            "--tier", "enterprise_client",
            "--director-chat-id", "dir-acme",
            "--attach-roots", "orch-api", "orch-web",
            "--json",
        ])
        self._run_gm_json([
            "director-init",
            "--entity-name", "Separate Org",
            "--entity-id", "ent-separate",
            "--tier", "internal_platform",
            "--director-chat-id", "dir-separate",
            "--attach-roots", "orch-other",
            "--json",
        ])

        # Cross-entity convoy MUST be rejected
        rc_bad_cv, err_cv = self._run_gm_json([
            "convoy-create",
            "--entity-id", "ent-acme",
            "--title", "Illegal Cross-Entity Convoy",
            "--from-root", "orch-api",
            "--to-root", "orch-other",
            "--json",
        ])
        self.assertEqual(rc_bad_cv, 1)
        self.assertIn("Zero-Leak", err_cv["error"])

        # Valid convoy dispatches DISPATCH bridge message to orch-web and updates rollups
        contract_f = str(self.base / "ws_api" / "openapi.json")
        rc_cv, cv_out = self._run_gm_json([
            "convoy-create",
            "--entity-id", "ent-acme",
            "--title", "Sync Checkout Contract",
            "--from-root", "orch-api",
            "--to-root", "orch-web",
            "--goal", "Align v2 checkout fields",
            "--step-note", "Consume updated payload schema",
            "--artifacts", contract_f,
            "--json",
        ])
        self.assertEqual(rc_cv, 0)
        cv_id = cv_out["convoy_id"]
        self.assertTrue(cv_id.startswith("cv-"))

        # Verify active-links on orch-web lists **D Director, Sister Regia orch-api, and open Convoy — NEVER orch-other!
        rc_al, al_out = self._run_gm_json([
            "active-links",
            "--chat-id", "orch-web",
            "--json",
        ])
        self.assertEqual(rc_al, 0)
        self.assertEqual(al_out["entity_id"], "ent-acme")
        self.assertEqual(al_out["director"]["chat_id"], "dir-acme")
        sister_ids = [s["chat_id"] for s in al_out["sister_regie"]]
        self.assertEqual(sister_ids, ["orch-api"])
        self.assertNotIn("orch-other", al_out["markdown"])
        self.assertNotIn("dir-separate", al_out["markdown"])
        self.assertIn(cv_id, al_out["markdown"])
        self.assertIn("dir-acme", al_out["markdown"])

        # Verify PreInvocation on orch-web injects both the DISPATCH bridge message AND Entity/Director/Sister/Convoy context
        pre_out = god_mode_hook.handle_pre_invocation({
            "conversationId": "orch-web",
            "invocationNum": 1,
            "modelName": "gemini-pro",
        })
        steps = pre_out.get("injectSteps") or []
        sys_msg = ((steps[0].get("systemMessage") or {}).get("systemMessage") or "") if steps else ""
        self.assertIn("[God Mode Cross-Project Bridge]", sys_msg)
        self.assertIn("DISPATCH", sys_msg)
        self.assertIn(cv_id, sys_msg)
        self.assertIn("[God Mode Company Entity] Acme Corp", sys_msg)
        self.assertIn("conversation://dir-acme", sys_msg)
        self.assertIn("conversation://orch-api", sys_msg)
        self.assertNotIn("orch-other", sys_msg)
        self.assertNotIn("Separate Org", sys_msg)

        # Advance convoy to IN_PROGRESS (no report back yet), then READY_FOR_REVIEW (deposits REPORT back to orch-api)
        rc_adv1, adv1 = self._run_gm_json([
            "convoy-advance",
            "--convoy-id", cv_id,
            "--status", "IN_PROGRESS",
            "--step-note", "Implementing frontend types",
            "--json",
        ])
        self.assertEqual(rc_adv1, 0)
        self.assertFalse(adv1["reported_back"])

        rc_adv2, adv2 = self._run_gm_json([
            "convoy-advance",
            "--convoy-id", cv_id,
            "--status", "READY_FOR_REVIEW",
            "--step-note", "Checkout UI verified against schema",
            "--json",
        ])
        self.assertEqual(rc_adv2, 0)
        self.assertTrue(adv2["reported_back"])
        self.assertEqual(adv2["reported_to_chat_id"], "orch-api")

        # Verify REPORT bridge message is waiting in orch-api's inbox
        api_msgs = reg_lib.pop_unread_bridge_messages("orch-api")
        self.assertEqual(len(api_msgs), 1)
        self.assertEqual(api_msgs[0]["kind"], "REPORT")
        self.assertIn("READY_FOR_REVIEW", api_msgs[0]["summary"])

        # Close convoy and verify director-status & convoy-list reflect closure
        rc_adv3, _ = self._run_gm_json([
            "convoy-advance",
            "--convoy-id", cv_id,
            "--status", "CLOSED",
            "--step-note", "Merged and signed off",
            "--json",
        ])
        self.assertEqual(rc_adv3, 0)

        rc_cl, cl_out = self._run_gm_json(["convoy-list", "--entity-id", "ent-acme", "--json"])
        self.assertEqual(rc_cl, 0)
        self.assertEqual(cl_out["count"], 1)
        self.assertEqual(cl_out["open_count"], 0)

        rc_ds, ds_out = self._run_gm_json(["director-status", "--entity-id", "ent-acme", "--json"])
        self.assertEqual(rc_ds, 0)
        self.assertEqual(ds_out["active_regie_count"], 2)
        self.assertEqual(ds_out["open_convoys_count"], 0)

    def test_04_projects_map_non_clobbering_across_shared_project_id(self) -> None:
        ws_one = self.base / "folder_helios"
        ws_two = self.base / "folder_portal"
        ws_one.mkdir(parents=True, exist_ok=True)
        ws_two.mkdir(parents=True, exist_ok=True)

        reg_lib.register_project_workspace([str(ws_one)], "proj-shared-id", "Project Helios")
        pmap = reg_lib.register_project_workspace([str(ws_two)], "proj-shared-id", "Store Portal")

        proj_entry = pmap["projects"]["proj-shared-id"]
        # Primary project_name MUST NOT be clobbered by the second folder sharing the same project_id
        self.assertEqual(proj_entry["project_name"], "Project Helios")
        norm_one = reg_lib.normalize_path(str(ws_one))
        norm_two = reg_lib.normalize_path(str(ws_two))
        self.assertEqual(proj_entry["workspaces"], [norm_one, norm_two])
        self.assertEqual(proj_entry["workspace_paths"], [norm_one, norm_two])
        self.assertEqual(proj_entry["workspaces_map"][norm_one]["project_name"], "Project Helios")
        self.assertEqual(proj_entry["workspaces_map"][norm_two]["project_name"], "Store Portal")

        # SessionStart registering without explicit project_name must also preserve both titles
        pmap_after = reg_lib.register_project_workspace([str(ws_two)], "proj-shared-id", None)
        self.assertEqual(pmap_after["projects"]["proj-shared-id"]["project_name"], "Project Helios")
        self.assertEqual(pmap_after["workspaces"][norm_two]["project_name"], "Store Portal")

        # resolve_project_target returns workspace-specific title when target_workspace is provided
        _, _, resolved_two = reg_lib.resolve_project_target(str(ws_two), "proj-shared-id")
        self.assertEqual(resolved_two, "Store Portal")

    def test_05_multi_folder_repo_customs_git_worktrees_and_dirty_overlap(self) -> None:
        repo_main = self.base / "helios_repo"
        repo_wt_b = self.base / "helios_wt_partner"
        (repo_main / "src").mkdir(parents=True, exist_ok=True)
        (repo_main / "src" / "shared_engine.py").write_text("VALUE = 1\n", encoding="utf-8")
        (repo_main / "src" / "only_a.py").write_text("A = 1\n", encoding="utf-8")
        (repo_main / "src" / "only_b.py").write_text("B = 1\n", encoding="utf-8")

        subprocess.run(["git", "-C", str(repo_main), "init"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_main), "config", "user.name", "Test Bot"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_main), "config", "user.email", "bot.local"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_main), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_main), "commit", "-m", "initial"], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(repo_main), "worktree", "add", "-b", "feature/partner", str(repo_wt_b)],
            check=True,
            capture_output=True,
        )

        # Two separate Git worktrees MUST resolve to the exact same canonical repo key
        key_a = reg_lib.resolve_canonical_repo_key(str(repo_main))
        key_b = reg_lib.resolve_canonical_repo_key(str(repo_wt_b))
        self.assertTrue(key_a)
        self.assertEqual(key_a, key_b)

        # Register two distinct active trees across two different entities pointing to the two worktrees
        self._init_tree("tree_a", "Helios Core", "orch-wt-a", repo_main, "proj-wt-a")
        self._init_tree("tree_b", "Store Portal", "orch-wt-b", repo_wt_b, "proj-wt-b")
        self._run_gm_json(["director-init", "--entity-name", "Acme Corp", "--entity-id", "ent-a", "--attach-roots", "orch-wt-a"])
        self._run_gm_json(["director-init", "--entity-name", "Platform Group", "--entity-id", "ent-b", "--attach-roots", "orch-wt-b"])

        # Modify overlapping file in both worktrees + non-overlapping files
        (repo_main / "src" / "shared_engine.py").write_text("VALUE = 2\n", encoding="utf-8")
        (repo_main / "src" / "only_a.py").write_text("A = 2\n", encoding="utf-8")
        (repo_wt_b / "src" / "shared_engine.py").write_text("VALUE = 3\n", encoding="utf-8")
        (repo_wt_b / "src" / "only_b.py").write_text("B = 3\n", encoding="utf-8")

        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        targeted = reg_lib.check_shared_repo_customs(reg, target_workspace_or_file=str(repo_main), caller_root_id="orch-wt-a")
        self.assertEqual(targeted["status"], "OVERLAP_DETECTED")
        self.assertTrue(targeted["has_shared_repo"])
        self.assertTrue(targeted["has_dirty_overlap"])
        self.assertEqual([t["root_chat_id"] for t in targeted["shared_trees"]], ["orch-wt-b"])
        self.assertEqual(targeted["overlapping_dirty_files"], ["src/shared_engine.py"])
        self.assertIn("src/only_b.py", targeted["other_dirty_files"])

        # CLI refinery-check across entire machine
        rc_ref, ref_out = self._run_gm_json(["refinery-check", "--json"])
        self.assertEqual(rc_ref, 0)
        self.assertEqual(ref_out["status"], "OVERLAP_DETECTED")
        self.assertEqual(ref_out["overlapping_dirty_files"], ["src/shared_engine.py"])
        self.assertEqual(len(ref_out["shared_trees"]), 2)

    def test_06_unregistered_chat_protected_repos_force_ask_guard(self) -> None:
        prod_repo = self.base / "protected_helios"
        (prod_repo / "src").mkdir(parents=True, exist_ok=True)
        (prod_repo / "src" / "index.py").write_text("ok = True\n", encoding="utf-8")

        st_dir = self._init_tree("prot", "Project Helios", "orch-prot", prod_repo, "proj-prot")
        rc_env, env_out = self._run_gm_json([
            "env-init",
            "--state-dir", str(st_dir),
            "--mode", "2-tier",
            "--apply",
            "--json",
        ])
        self.assertEqual(rc_env, 0, env_out)

        snap_file = Path(reg_lib.PROTECTED_REPOS_PATH)
        self.assertTrue(snap_file.is_file())

        # Unregistered chat editing inside locked prod_paths triggers force_ask
        res_ask = god_mode_hook.handle_pre_tool_use({
            "conversationId": "unregistered-chat-42",
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": str(prod_repo / "src" / "index.py")},
            },
        })
        self.assertEqual(res_ask["decision"], "force_ask")
        self.assertEqual(
            res_ask["reason"],
            "God Mode Multi-Folder Customs: this file belongs to a repository currently protected by active God Mode Orchestrator 'Project Helios'. Confirm to proceed.",
        )

        # Unregistered chat writing outside protected repo or when protected_repos.json is absent stays allow
        outside_f = self.base / "scratch_notes" / "todo.md"
        res_allow = god_mode_hook.handle_pre_tool_use({
            "conversationId": "unregistered-chat-42",
            "toolCall": {"name": "write_file", "args": {"Path": str(outside_f), "Content": "ok"}},
        })
        self.assertEqual(res_allow["decision"], "allow")

        snap_file.unlink()
        res_missing = god_mode_hook.handle_pre_tool_use({
            "conversationId": "unregistered-chat-42",
            "toolCall": {"name": "write_file", "args": {"Path": str(prod_repo / "src" / "index.py"), "Content": "ok"}},
        })
        self.assertEqual(res_missing["decision"], "allow")

    def test_07_legacy_registry_normalization_and_windows_lock_fallback(self) -> None:
        # 1. Legacy v1.2/v1.4 registry without entities/convoys/protected_repos normalizes non-destructively
        legacy_reg = {
            "version": "2.1",
            "trees": {
                "orch-legacy": {
                    "root_chat_id": "orch-legacy",
                    "active_regia_id": "orch-legacy",
                    "project_title": "Legacy App",
                    "status": "ACTIVE",
                }
            },
            "nodes": {
                "orch-legacy": {
                    "chat_id": "orch-legacy",
                    "root_chat_id": "orch-legacy",
                    "role": "regia",
                    "status": "ACTIVE",
                }
            },
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, legacy_reg)
        loaded = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        self.assertEqual(loaded["entities"], {})
        self.assertEqual(loaded["convoys"], {})
        self.assertEqual(loaded["protected_repos"], {})
        self.assertIsNone(loaded["trees"]["orch-legacy"]["entity_id"])
        self.assertEqual(loaded["trees"]["orch-legacy"]["project_title"], "Legacy App")

        # 2. Windows fallback when fcntl is None (both no-op fallback and simulated msvcrt locking)
        target_json = self.base / "win_lock_test.json"
        with mock.patch.object(gm_storage, "fcntl", None), mock.patch.object(gm_storage, "msvcrt", None):
            out_noop = gm_storage.update_json_locked(
                str(target_json),
                {"count": 0},
                lambda d: {**d, "count": int(d.get("count") or 0) + 1},
            )
        self.assertEqual(out_noop["count"], 1)

        calls: list[tuple[int, int]] = []
        fake_msvcrt = types.SimpleNamespace(
            LK_LOCK=1,
            LK_UNLCK=0,
            locking=lambda fd, mode, nbytes: calls.append((mode, nbytes)),
        )
        with mock.patch.object(gm_storage, "fcntl", None), mock.patch.object(gm_storage, "msvcrt", fake_msvcrt):
            out_ms = gm_storage.update_json_locked(
                str(target_json),
                {"count": 0},
                lambda d: {**d, "count": int(d.get("count") or 0) + 1},
            )
        self.assertEqual(out_ms["count"], 2)
        self.assertEqual(calls, [(1, 1), (0, 1)])

    def test_08_v2_0_skill_budget_ci_bash_and_zero_leak_audit(self) -> None:
        skill_path = REPO_ROOT / "skills" / "god-mode" / "SKILL.md"
        skill_text = skill_path.read_text(encoding="utf-8")
        skill_lines = skill_text.splitlines()
        self.assertLessEqual(len(skill_lines), 80, f"SKILL.md exceeded 80-line budget ({len(skill_lines)} lines)")
        self.assertIn("v2.0.0", skill_text)
        self.assertIn("director-init", skill_text)
        self.assertIn("convoy-create", skill_text)
        self.assertIn("refinery-check", skill_text)

        ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertGreaterEqual(ci_text.count("shell: bash"), 3)

        paths_to_audit = [
            REPO_ROOT / "scripts" / "gm_core" / "entity_director.py",
            REPO_ROOT / "scripts" / "gm_core" / "hook_policies.py",
            REPO_ROOT / "scripts" / "gm_core" / "hook_shell.py",
            REPO_ROOT / "scripts" / "gm_core" / "storage.py",
            REPO_ROOT / "scripts" / "gm_core" / "tree_registry.py",
            REPO_ROOT / "skills" / "god-mode" / "SKILL.md",
            REPO_ROOT / "skills" / "god-mode" / "references" / "CLI_AND_RECOVERY.md",
            REPO_ROOT / ".github" / "workflows" / "ci.yml",
            Path(__file__).resolve(),
        ]
        for p in paths_to_audit:
            rel = str(p.relative_to(REPO_ROOT))
            audit = security_audit.audit_text(p.read_text(encoding="utf-8"), source_label=rel)
            self.assertEqual(audit["findings"], [], f"Zero-Leak violation in {rel}: {audit['findings']}")

    def test_09_v2_1_director_hold_decide_and_pre_tool_use_enforcement(self) -> None:
        ws_dir = self.base / "ws_hold"
        st_dir = self._init_tree("hold", "Hold App", "orch-hold", ws_dir, "proj-hold")
        self._run_gm_json([
            "director-init",
            "--entity-name", "Hold Org",
            "--entity-id", "ent-hold",
            "--director-chat-id", "dir-hold",
            "--attach-roots", "orch-hold",
            "--json",
        ])

        # Register a child chat under orch-hold
        from gm_core import adapters as gm_adapters
        def _fake_rpc(method: str, payload: dict) -> dict:
            if method == "CreateConversation":
                return {"conversation": {"id": "child-hold-1"}}
            return {}
        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_fake_rpc):
            rc_sc, _ = self._run_gm_json([
                "spawn-child",
                "--parent", "orch-hold",
                "--title", "Worker UI",
                "--domain", "frontend",
                "--owned-paths", str(ws_dir / "ui"),
            ])
        self.assertEqual(rc_sc, 0)

        # Pause orch-hold via director-hold --pause
        rc_p, out_p = self._run_gm_json([
            "director-hold",
            "--chat-id", "orch-hold",
            "--pause",
            "--reason", "Director pause test",
            "--json",
        ])
        self.assertEqual(rc_p, 0)
        self.assertTrue(out_p["paused"])

        expected_reason = "God Mode Director Hold: chat is paused by Company Director. Wait for Resume/Approve."
        for target_cid in ("orch-hold", "child-hold-1"):
            r_allow = god_mode_hook.handle_pre_tool_use({
                "conversationId": target_cid,
                "cwd": str(ws_dir),
                "toolCall": {"name": "read_file", "args": {"Path": str(ws_dir / "README.md")}},
            })
            self.assertEqual(r_allow["decision"], "allow")

            r_ro = god_mode_hook.handle_pre_tool_use({
                "conversationId": target_cid,
                "cwd": str(ws_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
            })
            self.assertEqual(r_ro["decision"], "allow")

            w_deny = god_mode_hook.handle_pre_tool_use({
                "conversationId": target_cid,
                "cwd": str(ws_dir),
                "toolCall": {"name": "write_file", "args": {"Path": str(ws_dir / "ui" / "app.tsx"), "Content": "x"}},
            })
            self.assertEqual(w_deny["decision"], "deny")
            self.assertEqual(w_deny["reason"], expected_reason)

            e_deny = god_mode_hook.handle_pre_tool_use({
                "conversationId": target_cid,
                "cwd": str(ws_dir),
                "toolCall": {"name": "edit_file", "args": {"Path": str(ws_dir / "ui" / "app.tsx")}},
            })
            self.assertEqual(e_deny["decision"], "deny")
            self.assertEqual(e_deny["reason"], expected_reason)

            cmd_deny = god_mode_hook.handle_pre_tool_use({
                "conversationId": target_cid,
                "cwd": str(ws_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "touch hacked.txt"}},
            })
            self.assertEqual(cmd_deny["decision"], "deny")
            self.assertEqual(cmd_deny["reason"], expected_reason)

        # Resume via director-hold --resume
        rc_r, out_r = self._run_gm_json([
            "director-hold",
            "--chat-id", "orch-hold",
            "--resume",
            "--json",
        ])
        self.assertEqual(rc_r, 0)
        self.assertFalse(out_r["paused"])

        w_ok = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-hold-1",
            "cwd": str(ws_dir),
            "toolCall": {"name": "write_file", "args": {"Path": str(ws_dir / "ui" / "app.tsx"), "Content": "x"}},
        })
        self.assertEqual(w_ok["decision"], "allow")

        # Test director-decide reject/approve on WAITING_HUMAN child
        self._run_gm_json(["alert", "--chat-id", "child-hold-1", "--reason", "Check build", "--no-notify"])
        rc_rej, out_rej = self._run_gm_json([
            "director-decide",
            "--chat-id", "child-hold-1",
            "--decision", "reject",
            "--note", "Hold child",
            "--json",
        ])
        self.assertEqual(rc_rej, 0)
        self.assertTrue(out_rej["paused"])

        w_rej = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-hold-1",
            "cwd": str(ws_dir),
            "toolCall": {"name": "write_file", "args": {"Path": str(ws_dir / "ui" / "app.tsx"), "Content": "x"}},
        })
        self.assertEqual(w_rej["decision"], "deny")

        rc_app, out_app = self._run_gm_json([
            "director-decide",
            "--chat-id", "child-hold-1",
            "--decision", "approve",
            "--note", "Approved",
            "--json",
        ])
        self.assertEqual(rc_app, 0)
        self.assertFalse(out_app["paused"])
        self.assertEqual(out_app["status"], "ACTIVE")

        w_app = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-hold-1",
            "cwd": str(ws_dir),
            "toolCall": {"name": "write_file", "args": {"Path": str(ws_dir / "ui" / "app.tsx"), "Content": "x"}},
        })
        self.assertEqual(w_app["decision"], "allow")

    def test_10_v2_1_jarvis_open_children_customs_summary_and_pre_invocation(self) -> None:
        from gm_core import adapters as gm_adapters
        from gm_core.entity_director import build_single_entity_status, get_director_org_context

        # Shared Git repo + worktree for Customs testing, plus an unrelated solo repo
        repo_main = self.base / "jarvis_repo_main"
        repo_wt_b = self.base / "jarvis_repo_wt_b"
        repo_solo = self.base / "jarvis_repo_solo"
        (repo_main / "src").mkdir(parents=True, exist_ok=True)
        for fname in ("overlap_1.py", "overlap_2.py", "extra_a1.py", "extra_a2.py", "extra_b1.py"):
            (repo_main / "src" / fname).write_text("X = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo_main), "init"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_main), "config", "user.name", "Test Bot"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_main), "config", "user.email", "bot.local"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_main), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_main), "commit", "-m", "init"], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(repo_main), "worktree", "add", "-b", "feature/b", str(repo_wt_b)],
            check=True,
            capture_output=True,
        )

        (repo_solo / "src").mkdir(parents=True, exist_ok=True)
        (repo_solo / "src" / "solo.py").write_text("S = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo_solo), "init"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_solo), "config", "user.name", "Test Bot"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_solo), "config", "user.email", "bot.local"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_solo), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_solo), "commit", "-m", "init"], check=True, capture_output=True)
        (repo_solo / "src" / "solo.py").write_text("S = 2\n", encoding="utf-8")

        self._init_tree("j_a", "Helios Core", "orch-j-a", repo_main, "proj-j-a")
        self._init_tree("j_b", "Store Portal", "orch-j-b", repo_wt_b, "proj-j-b")
        self._init_tree("j_solo", "Solo App", "orch-j-solo", repo_solo, "proj-j-solo")

        self._run_gm_json([
            "director-init",
            "--entity-name", "Jarvis Org",
            "--entity-id", "ent-jarvis",
            "--tier", "enterprise_client",
            "--director-chat-id", "dir-jarvis",
            "--attach-roots", "orch-j-a", "orch-j-b",
            "--json",
        ])
        self._run_gm_json([
            "director-init",
            "--entity-name", "Solo Org",
            "--entity-id", "ent-solo",
            "--tier", "internal_platform",
            "--director-chat-id", "dir-solo",
            "--attach-roots", "orch-j-solo",
            "--json",
        ])

        spawn_ids = iter(["child-j-ui", "gc-j-qa", "gc-j-done", "child-j-api", "child-j-arch"])

        def _fake_rpc(method: str, payload: dict) -> dict:
            if method == "CreateConversation":
                return {"conversation": {"id": next(spawn_ids)}}
            return {}

        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_fake_rpc):
            self.assertEqual(self._run_gm_json([
                "spawn-child", "--parent", "orch-j-a", "--title", "Frontend UI",
                "--domain", "frontend", "--owned-paths", str(repo_main / "src"),
            ])[0], 0)
            self.assertEqual(self._run_gm_json([
                "spawn-child", "--parent", "child-j-ui", "--title", "UI QA",
                "--domain", "qa_testing", "--owned-paths", str(repo_main / "tests"),
            ])[0], 0)
            self.assertEqual(self._run_gm_json([
                "spawn-child", "--parent", "child-j-ui", "--title", "Closed QA",
                "--domain", "qa_testing", "--owned-paths", str(repo_main / "tests_done"),
            ])[0], 0)
            self._run_gm_json(["done", "--chat-id", "gc-j-done", "--summary", "Completed"])
            self.assertEqual(self._run_gm_json([
                "spawn-child", "--parent", "orch-j-a", "--title", "Backend API",
                "--domain", "backend", "--owned-paths", str(repo_main / "api"),
            ])[0], 0)
            self.assertEqual(self._run_gm_json([
                "spawn-child", "--parent", "orch-j-a", "--title", "Archived Docs",
                "--domain", "docs_copy", "--owned-paths", str(repo_main / "docs"),
            ])[0], 0)

        # Mark gc-j-qa WAITING_HUMAN + high memory, child-j-api PAUSED, child-j-arch ARCHIVED
        self._run_gm_json(["alert", "--chat-id", "gc-j-qa", "--reason", "Confirm test plan", "--no-notify"])
        self._run_gm_json(["director-hold", "--chat-id", "child-j-api", "--pause", "--reason", "Wait schema", "--json"])

        def _tweak_nodes(cur: dict) -> dict:
            nodes = cur.get("nodes") or {}
            nodes["orch-j-a"]["memory_pct"] = 45.0
            nodes["child-j-ui"]["memory_pct"] = 42.0
            nodes["gc-j-qa"]["memory_pct"] = 86.0
            nodes["child-j-api"]["memory_pct"] = 55.0
            nodes["child-j-arch"]["status"] = "ARCHIVED"
            return cur

        reg_lib.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _tweak_nodes)

        # Create 2 overlapping dirty files + 3 non-overlapping dirty files across the shared worktrees
        (repo_main / "src" / "overlap_1.py").write_text("X = 2\n", encoding="utf-8")
        (repo_main / "src" / "overlap_2.py").write_text("X = 2\n", encoding="utf-8")
        (repo_main / "src" / "extra_a1.py").write_text("X = 2\n", encoding="utf-8")
        (repo_main / "src" / "extra_a2.py").write_text("X = 2\n", encoding="utf-8")
        (repo_wt_b / "src" / "overlap_1.py").write_text("X = 3\n", encoding="utf-8")
        (repo_wt_b / "src" / "overlap_2.py").write_text("X = 3\n", encoding="utf-8")
        (repo_wt_b / "src" / "extra_b1.py").write_text("X = 3\n", encoding="utf-8")

        self._run_gm_json([
            "convoy-create", "--entity-id", "ent-jarvis", "--title", "Align Schema",
            "--from-root", "orch-j-a", "--to-root", "orch-j-b", "--json",
        ])

        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        status_full = build_single_entity_status(reg, "ent-jarvis", include_customs=True)
        org_ctx = get_director_org_context(reg, "dir-jarvis")
        self.assertIsNotNone(org_ctx)

        reg_a = next(r for r in org_ctx["linked_regie"] if r["root_chat_id"] == "orch-j-a")
        kids = reg_a["open_children"]
        # Hierarchical DFS order: child-j-ui -> gc-j-qa -> child-j-api (excludes orch-j-a, DONE, ARCHIVED)
        self.assertEqual([k["chat_id"] for k in kids], ["child-j-ui", "gc-j-qa", "child-j-api"])
        self.assertEqual([k["depth"] for k in kids], [1, 2, 1])

        for item in kids:
            for req_key in (
                "chat_id", "parent_chat_id", "depth", "title", "markdown_link",
                "role", "status", "paused", "hold_reason", "memory_pct", "compactions", "active_alert",
            ):
                self.assertIn(req_key, item)

        self.assertFalse(kids[0]["paused"])
        self.assertFalse(kids[0]["active_alert"])
        self.assertEqual(kids[1]["parent_chat_id"], "child-j-ui")
        self.assertEqual(kids[1]["status"], "WAITING_HUMAN")
        self.assertEqual(kids[1]["memory_pct"], 86.0)
        self.assertTrue(kids[1]["active_alert"])
        self.assertTrue(kids[2]["paused"])
        self.assertEqual(kids[2]["hold_reason"], "Wait schema")

        cs = org_ctx["customs_summary"]
        self.assertEqual(cs, status_full["customs_summary"])
        self.assertEqual(cs["shared_trees_count"], 2)
        self.assertEqual(cs["overlapping_dirty_count"], 2)
        self.assertTrue(cs["has_conflict"])
        self.assertEqual(len(cs["critical_files"]), 3)
        self.assertEqual(cs["critical_files"][:2], ["src/overlap_1.py", "src/overlap_2.py"])

        # Solo entity with dirty file but NO tree sharing must stay clean in customs_summary
        solo_ctx = get_director_org_context(reg, "dir-solo")
        self.assertEqual(solo_ctx["customs_summary"], {
            "shared_trees_count": 0,
            "overlapping_dirty_count": 0,
            "has_conflict": False,
            "critical_files": [],
        })

        # Verify Director PreInvocation vertical Jarvis format
        pre_out = god_mode_hook.handle_pre_invocation({
            "conversationId": "dir-jarvis",
            "invocationNum": 1,
            "modelName": "gemini-pro",
        })
        steps = pre_out.get("injectSteps") or []
        sys_msg = ((steps[0].get("systemMessage") or {}).get("systemMessage") or "") if steps else ""
        self.assertIn("[God Mode Company Director] Jarvis Org", sys_msg)
        self.assertIn("Avvisi prioritari:", sys_msg)
        self.assertIn("UI QA", sys_msg)
        self.assertIn("WAITING_HUMAN", sys_msg)
        self.assertIn("mem 86%", sys_msg)
        self.assertIn("Backend API", sys_msg)
        self.assertIn("PAUSED", sys_msg)
        self.assertIn("- 🟢 [ORCH | ", sys_msg)
        self.assertIn("conversation://orch-j-a)", sys_msg)
        self.assertIn("  - --- [", sys_msg)
        self.assertIn("conversation://child-j-ui)", sys_msg)
        self.assertIn("    - --- --- [", sys_msg)
        self.assertIn("conversation://gc-j-qa)", sys_msg)
        self.assertIn("conversation://child-j-api)", sys_msg)
        self.assertNotIn("gc-j-done", sys_msg)
        self.assertNotIn("child-j-arch", sys_msg)
        self.assertIn("- Dogana: 2 alberi condivisi, 2 conflitti | file critici: src/overlap_1.py, src/overlap_2.py,", sys_msg)
        self.assertIn("Convoy `cv-", sys_msg)

        for line in sys_msg.splitlines():
            self.assertLessEqual(line.count("conversation://"), 1, f"Two conversation:// links on same line: {line}")

        # Mid-turn must not re-inject tree
        mid_out = god_mode_hook.handle_pre_invocation({
            "conversationId": "dir-jarvis",
            "invocationNum": 2,
            "modelName": "gemini-pro",
        })
        self.assertEqual(mid_out, {})

        # Solo Director without alerts/sharing must omit Avvisi prioritari and Dogana lines
        solo_pre = god_mode_hook.handle_pre_invocation({
            "conversationId": "dir-solo",
            "invocationNum": 1,
            "modelName": "gemini-pro",
        })
        solo_msg = ((solo_pre["injectSteps"][0]["systemMessage"] or {}).get("systemMessage") or "")
        self.assertIn("[God Mode Company Director] Solo Org", solo_msg)
        self.assertNotIn("Avvisi prioritari:", solo_msg)
        self.assertNotIn("- Dogana:", solo_msg)

    def test_11_v2_1_director_pre_tool_use_governance_cli_and_guards(self) -> None:
        ws_dir = self.base / "ws_gov"
        self._init_tree("gov", "Gov App", "orch-gov", ws_dir, "proj-gov")
        self._run_gm_json([
            "director-init",
            "--entity-name", "Gov Org",
            "--entity-id", "ent-gov",
            "--director-chat-id", "dir-gov",
            "--attach-roots", "orch-gov",
            "--json",
        ])

        gm_script = SCRIPTS_DIR / "god_mode.py"
        allowed_gov_cmds = [
            f"python3 {gm_script} director-hold --chat-id orch-gov --pause --reason 'Pause check' --json",
            f"python3 {gm_script} director-gate --entity-id ent-gov --gate deploy --state unlocked --note 'Approved' --json",
            f"python3 {gm_script} convoy-create --entity-id ent-gov --title 'Sync' --from-root orch-gov --to-root orch-gov --json",
            f"python3 {gm_script} convoy-advance --convoy-id cv-test --status IN_PROGRESS --json",
            f"python3 {gm_script} director-status --entity-id ent-gov --json",
            f"python3 {gm_script} director-status --json 2>&1",
            f"python3 {gm_script} refinery-check --json",
            f"python3 {gm_script} active-links --chat-id dir-gov --json",
        ]
        for cmd in allowed_gov_cmds:
            res = god_mode_hook.handle_pre_tool_use({
                "conversationId": "dir-gov",
                "cwd": str(ws_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            })
            self.assertEqual(res["decision"], "allow", f"Expected allow for Director CLI: {cmd} -> {res}")

        denied_cmds = [
            f"python3 {gm_script} spawn --state-dir {self.base / 'state_gov'}",
            f"python3 {gm_script} spawn-child --parent orch-gov --title 'UI' --domain frontend",
            "git commit -m 'bad'",
            "firebase deploy --only hosting",
            "python3 -c \"open('evil.py', 'w').write('x=1')\"",
            "echo 'x=1' > src/evil.py",
        ]
        for cmd in denied_cmds:
            res = god_mode_hook.handle_pre_tool_use({
                "conversationId": "dir-gov",
                "cwd": str(ws_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            })
            self.assertEqual(res["decision"], "deny", f"Expected deny for Director cmd: {cmd} -> {res}")

        for tool_name in ("write_file", "edit_file"):
            res_w = god_mode_hook.handle_pre_tool_use({
                "conversationId": "dir-gov",
                "cwd": str(ws_dir),
                "toolCall": {"name": tool_name, "args": {"Path": str(ws_dir / "src" / "main.py"), "Content": "x = 1"}},
            })
            self.assertEqual(res_w["decision"], "deny")


if __name__ == "__main__":
    unittest.main()
