#!/usr/bin/env python3
"""
Unit and integration tests for Antigravity God Mode PM v2.1.0 Release & Deploy Gatekeeper:
- release-regia-set / release-regia-status CLI, .firebaserc/firebase.json detection, duplicate rejection & --force
- Automatic rollover inheritance (R1 -> R2) in registry.json, protected_repos.json, and bridge inbox
- PreToolUse deterministic blocks on unregistered chats, children, **D Directors, and rival *0 Regias
  across repo_key, sibling git worktrees, and cross-folder cloud_targets (including deploy wrappers)
- PreToolUse block when no Release Regia is designated yet + selective git add guard
- bridge-send --deploy-env and --ports-manifest end-to-end (JSON/MD, status, PreInvocation)
- SKILL.md <= 80 lines & handover_docs.py Gatekeeper templates
"""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import god_mode  # noqa: E402
import god_mode_hook  # noqa: E402
import god_mode_registry as reg_lib  # noqa: E402
from gm_core import entity_director  # noqa: E402
from gm_core import handover_docs as hdoc  # noqa: E402


class _MockRpc:
    def __init__(self) -> None:
        self._seq = 0
        self.calls: list[tuple[str, dict]] = []

    def call(self, method: str, payload: dict) -> dict:
        self.calls.append((method, payload))
        if method == "CreateConversation":
            self._seq += 1
            return {"conversation": {"id": f"conv-roll-{self._seq:04d}"}}
        if method == "GetConversation":
            cid = payload.get("conversationId") or ""
            return {"state": {"runState": "IDLE", "summary": cid}, "annotations": {"title": cid}}
        return {}


class ReleaseGatekeeperTestSuite(unittest.TestCase):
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
        os.environ["ANTIGRAVITY_CSRF_TOKEN"] = "tok-v21-gatekeeper"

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

    def _init_git_repo(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "-C", str(path), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(path), "config", "user.email", "dev" + "@" + "example.test"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(path), "config", "user.name", "Dev Bot"], check=True, capture_output=True)
        (path / "README.md").write_text("# Demo\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(path), "add", "README.md"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(path), "commit", "-m", "init"], check=True, capture_output=True)

    def _init_tree(self, slug: str, title: str, orch_id: str, ws_dir: Path, project_id: str = "proj-demo") -> Path:
        ws_dir.mkdir(parents=True, exist_ok=True)
        st_dir = self.base / f"state_{slug}"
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

    def test_01_release_regia_set_firebaserc_duplicate_force_and_status(self) -> None:
        repo_main = self.base / "repo_alpha"
        self._init_git_repo(repo_main)
        (repo_main / ".firebaserc").write_text(
            json.dumps({"projects": {"default": "Demo-Alpha-Prod", "staging": "demo-alpha-stg"}}),
            encoding="utf-8",
        )
        (repo_main / "firebase.json").write_text(
            json.dumps({"hosting": [{"site": "demo-alpha-web"}]}),
            encoding="utf-8",
        )

        # Sibling git worktree on same repo + unrelated folder sharing only a cloud_target
        wt_feature = self.base / "repo_alpha_wt"
        subprocess.run(
            ["git", "-C", str(repo_main), "worktree", "add", "-b", "feat/ui", str(wt_feature)],
            check=True,
            capture_output=True,
        )
        separate_repo = self.base / "repo_separate"
        self._init_git_repo(separate_repo)
        (separate_repo / ".firebaserc").write_text(
            json.dumps({"projects": {"default": "demo-alpha-prod"}}),
            encoding="utf-8",
        )

        self._init_tree("alpha", "Alpha Platform", "orch-alpha-r1", repo_main, "proj-a")
        self._init_tree("feat", "Alpha Feature", "orch-feat-1", wt_feature, "proj-b")
        self._init_tree("sep", "Separate Repo", "orch-sep-1", separate_repo, "proj-c")

        # Register a child chat and Director to verify role validation rejects them
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        reg["nodes"]["child-alpha-1"] = {
            "chat_id": "child-alpha-1",
            "root_chat_id": "orch-alpha-r1",
            "role": "cantiere",
            "domain": "frontend",
            "status": "ACTIVE",
            "workspace_path": str(repo_main),
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        self._run_gm_json([
            "director-init",
            "--entity-name", "Demo Corp",
            "--entity-id", "ent-demo",
            "--director-chat-id", "dir-demo-1",
            "--attach-roots", "orch-alpha-r1",
            "--json",
        ])

        for bad_cid in ("child-alpha-1", "dir-demo-1"):
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_bad, bad_out = self._run_gm_json(["release-regia-set", "--chat-id", bad_cid, "--json"])
            self.assertEqual(rc_bad, 1)
            self.assertIn("Orchestrator", bad_out.get("error", ""))

        # Designate orch-alpha-r1 as Release Regia with auto-detected .firebaserc + explicit --cloud-target
        rc_set, set_out = self._run_gm_json([
            "release-regia-set",
            "--chat-id", "orch-alpha-r1",
            "--cloud-target", "CloudRun-Alpha-API",
            "--json",
        ])
        self.assertEqual(rc_set, 0, set_out)
        self.assertEqual(set_out["status"], "RELEASE_REGIA_SET")
        rec = set_out["record"]
        self.assertEqual(rec["root_chat_id"], "orch-alpha-r1")
        self.assertEqual(rec["active_regia_id"], "orch-alpha-r1")
        self.assertEqual(
            rec["cloud_targets"],
            ["cloudrun-alpha-api", "demo-alpha-prod", "demo-alpha-stg", "demo-alpha-web"],
        )

        # Verify protected_repos.json includes release_regias snapshot for <1ms lockless hook reads
        snap = json.loads(Path(reg_lib.PROTECTED_REPOS_PATH).read_text(encoding="utf-8"))
        self.assertIn(set_out["platform_key"], snap["release_regias"])
        snap_entry = snap["release_regias"][set_out["platform_key"]]
        self.assertEqual(snap_entry["active_regia_id"], "orch-alpha-r1")
        self.assertIn("conversation://orch-alpha-r1", snap_entry["markdown_link"])

        # Same root_chat_id can re-run release-regia-set safely without --force
        rc_upd, upd_out = self._run_gm_json([
            "release-regia-set",
            "--chat-id", "orch-alpha-r1",
            "--cloud-target", "cloudrun-alpha-api",
            "extra-target",
            "--json",
        ])
        self.assertEqual(rc_upd, 0, upd_out)
        self.assertIn("extra-target", upd_out["record"]["cloud_targets"])

        # Duplicate attempt from sibling worktree (same repo_key) FAILS without --force and links existing Release Regia
        rc_dup_wt, dup_wt_out = self._run_gm_json(["release-regia-set", "--chat-id", "orch-feat-1", "--json"])
        self.assertEqual(rc_dup_wt, 1)
        self.assertIn("conversation://orch-alpha-r1", dup_wt_out["error"])

        # Duplicate attempt from separate folder (overlapping cloud_target) FAILS without --force
        rc_dup_ct, dup_ct_out = self._run_gm_json(["release-regia-set", "--chat-id", "orch-sep-1", "--json"])
        self.assertEqual(rc_dup_ct, 1)
        self.assertIn("conversation://orch-alpha-r1", dup_ct_out["error"])

        # --force reassigns platform cleanly to orch-sep-1 and removes superseded entry
        rc_frc, frc_out = self._run_gm_json(["release-regia-set", "--chat-id", "orch-sep-1", "--force", "--json"])
        self.assertEqual(rc_frc, 0, frc_out)
        self.assertEqual(frc_out["record"]["active_regia_id"], "orch-sep-1")

        # Reassign back to orch-alpha-r1 and check release-regia-status + unread inbox
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-alpha-r1", "--force", "--json"])
        rc_bs, _ = self._run_gm_json([
            "bridge-send",
            "--from", "orch-feat-1",
            "--to", "orch-alpha-r1",
            "--kind", "HANDOFF",
            "--summary", "Frontend modal ready on feat/ui",
            "--deploy-env", "staging",
            "--ports-manifest", "8080:no-autoreload",
        ])
        self.assertEqual(rc_bs, 0)

        rc_st, st_out = self._run_gm_json([
            "release-regia-status",
            "--cloud-target", "demo-alpha-prod",
            "--json",
        ])
        self.assertEqual(rc_st, 0)
        self.assertEqual(st_out["count"], 1)
        rr_st = st_out["release_regias"][0]
        self.assertEqual(rr_st["active_regia_id"], "orch-alpha-r1")
        self.assertEqual(rr_st["unread_count"], 1)
        self.assertEqual(rr_st["unread_inbox"][0]["deploy_env"], "staging")
        self.assertEqual(rr_st["unread_inbox"][0]["ports_manifest"], "8080:no-autoreload")

    def test_02_rollover_inherits_release_regia_and_blocks_superseded_r1(self) -> None:
        ws = self.base / "repo_roll"
        self._init_git_repo(ws)
        (ws / ".firebaserc").write_text(json.dumps({"projects": {"default": "demo-roll-prod"}}), encoding="utf-8")
        st_dir = self._init_tree("roll", "Rollover App", "orch-roll-r1", ws, "proj-roll")

        self._run_gm_json(["release-regia-set", "--chat-id", "orch-roll-r1", "--json"])
        self._run_gm_json([
            "bridge-send",
            "--from", "child-ext",
            "--to", "orch-roll-r1",
            "--kind", "HANDOFF",
            "--summary", "Pending release delta before rollover",
            "--deploy-env", "local",
            "--ports-manifest", '{"8000":"no-autoreload"}',
        ])

        handover_orch = st_dir / "HANDOVER_0_orchestrator.md"
        handover_orch.write_text("# Orch Handover\n" + ("Keep Release Gatekeeper active across R2. " * 4), encoding="utf-8")

        rpc = _MockRpc()
        buf_roll = io.StringIO()
        with mock.patch.object(god_mode, "call_conversation_service", side_effect=rpc.call):
            with mock.patch.object(sys, "argv", [
                "god_mode.py", "rollover", "--state-dir", str(st_dir), "--self", "--reason", "Context saturation"
            ]):
                with redirect_stdout(buf_roll):
                    rc_roll = god_mode.main()
        self.assertEqual(rc_roll, 0)
        roll_out = json.loads(buf_roll.getvalue())
        r2_id = roll_out["new_chat_id"]
        self.assertEqual(roll_out["migrated_bridge_messages"], 1)

        # registry.json & protected_repos.json updated automatically to R2 while root_chat_id stays R1
        reg_after = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        rr_recs = list(reg_after["release_regias"].values())
        self.assertEqual(len(rr_recs), 1)
        self.assertEqual(rr_recs[0]["root_chat_id"], "orch-roll-r1")
        self.assertEqual(rr_recs[0]["active_regia_id"], r2_id)
        self.assertIn("(P2)", rr_recs[0]["regia_title"])
        self.assertTrue(rr_recs[0]["regia_title"].startswith("RELEASE | "))

        snap_after = json.loads(Path(reg_lib.PROTECTED_REPOS_PATH).read_text(encoding="utf-8"))
        snap_rec = next(iter(snap_after["release_regias"].values()))
        self.assertEqual(snap_rec["active_regia_id"], r2_id)
        self.assertIn(f"conversation://{r2_id}", snap_rec["markdown_link"])

        # release-regia-status shows R2 and migrated unread message
        _, st_after = self._run_gm_json(["release-regia-status", "--workspace", str(ws), "--json"])
        self.assertEqual(st_after["release_regias"][0]["active_regia_id"], r2_id)
        self.assertEqual(st_after["release_regias"][0]["unread_count"], 1)

        # Superseded R1 is now DENIED on deploy and pointed to R2; authorized R2 is ALLOWED
        res_r1 = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-roll-r1",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "firebase deploy --only hosting"}},
        })
        self.assertEqual(res_r1["decision"], "deny")
        self.assertIn(f"conversation://{r2_id}", res_r1["reason"])

        res_r2 = god_mode_hook.handle_pre_tool_use({
            "conversationId": r2_id,
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "firebase deploy --only hosting"}},
        })
        self.assertEqual(res_r2["decision"], "allow")

    def test_03_pretooluse_blocks_unregistered_children_directors_and_wrappers(self) -> None:
        repo_main = self.base / "repo_main"
        self._init_git_repo(repo_main)
        (repo_main / ".firebaserc").write_text(json.dumps({"projects": {"default": "demo-shared-cloud"}}), encoding="utf-8")
        wt_sibling = self.base / "repo_wt"
        subprocess.run(
            ["git", "-C", str(repo_main), "worktree", "add", "-b", "feat/api", str(wt_sibling)],
            check=True,
            capture_output=True,
        )
        other_folder = self.base / "other_deploy_folder"
        other_folder.mkdir(parents=True, exist_ok=True)
        (other_folder / ".firebaserc").write_text(json.dumps({"projects": {"default": "demo-shared-cloud"}}), encoding="utf-8")
        sub_dir = repo_main / "functions"
        sub_dir.mkdir(parents=True, exist_ok=True)

        self._init_tree("main", "Main Platform", "orch-main-1", repo_main, "proj-m")
        self._init_tree("rival", "Rival Orch", "orch-rival-1", other_folder, "proj-r")
        self._run_gm_json([
            "director-init",
            "--entity-name", "Platform Org",
            "--entity-id", "ent-plat",
            "--director-chat-id", "dir-plat-1",
            "--attach-roots", "orch-main-1",
            "--json",
        ])
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        reg["nodes"]["child-be-1"] = {
            "chat_id": "child-be-1",
            "root_chat_id": "orch-main-1",
            "role": "cantiere",
            "domain": "backend",
            "status": "ACTIVE",
            "workspace_path": str(repo_main),
            "owned_paths": ["functions"],
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-main-1", "--json"])

        deploy_cmds = [
            (str(repo_main), "firebase deploy --only hosting"),
            (str(wt_sibling), "gcloud run deploy api-svc --source ."),
            (str(repo_main), "cd functions && firebase deploy --only functions"),
            (str(wt_sibling), "./deploy.sh"),
            (str(repo_main), "bash scripts/deploy_prod.sh"),
            (str(repo_main), "npm run deploy:prod"),
            (str(repo_main), "pnpm deploy --prod"),
            (str(repo_main), "yarn deploy"),
            (str(repo_main), "make deploy"),
            (str(repo_main), "wrangler deploy"),
            (str(repo_main), "vercel --prod"),
            (str(repo_main), "netlify deploy --prod --dir=dist"),
            # Match ONLY by cloud_target from an unrelated folder
            (str(other_folder), "firebase deploy --only hosting"),
            (str(self.base), "firebase deploy --project demo-shared-cloud"),
        ]
        for actor in ("unregistered-chat-99", "child-be-1", "dir-plat-1", "orch-rival-1"):
            for cmd_cwd, cmd in deploy_cmds:
                res = god_mode_hook.handle_pre_tool_use({
                    "conversationId": actor,
                    "cwd": cmd_cwd,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                })
                self.assertEqual(res["decision"], "deny", f"Expected deny for {actor} running '{cmd}' in {cmd_cwd}")
                self.assertIn("conversation://orch-main-1", res["reason"])
                self.assertIn("bridge-send --to orch-main-1 --kind HANDOFF", res["reason"])
                self.assertIn("git add .", res["reason"])

        # Quoted strings & non-deploy scripts must NOT trigger false positives
        for safe_cmd in (
            'echo "firebase deploy"',
            'git commit -m "docs: mention deploy.sh"',
            "npm run build && npm test",
        ):
            res_safe = god_mode_hook.handle_pre_tool_use({
                "conversationId": "unregistered-chat-99",
                "cwd": str(repo_main),
                "toolCall": {"name": "run_command", "args": {"CommandLine": safe_cmd}},
            })
            self.assertEqual(res_safe["decision"], "allow", f"Unexpected block for safe cmd: {safe_cmd} -> {res_safe}")

    def test_04_authorized_regia_still_respects_verify_integration_and_entity_gate(self) -> None:
        ws = self.base / "repo_gated"
        self._init_git_repo(ws)
        self._init_tree("gated", "Gated Platform", "orch-gated-1", ws, "proj-g")
        self._run_gm_json([
            "director-init",
            "--entity-name", "Gate Corp",
            "--entity-id", "ent-gate",
            "--director-chat-id", "dir-gate-1",
            "--attach-roots", "orch-gated-1",
            "--json",
        ])
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        reg["nodes"]["child-code-1"] = {
            "chat_id": "child-code-1",
            "root_chat_id": "orch-gated-1",
            "role": "cantiere",
            "domain": "backend",
            "status": "ACTIVE",
            "workspace_path": str(ws),
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-gated-1", "--json"])

        # 1. Entity deploy gate locked -> denied even for authorized Release Regia
        res_locked = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-gated-1",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "./deploy.sh"}},
        })
        self.assertEqual(res_locked["decision"], "deny")
        self.assertIn("LOCKED", res_locked["reason"])

        # 2. Unlock entity deploy gate, but coding child still open -> integration gate denies
        self._run_gm_json([
            "director-gate", "--entity-id", "ent-gate", "--gate", "deploy", "--state", "unlocked", "--json",
        ])
        res_child_open = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-gated-1",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "npm run deploy"}},
        })
        self.assertEqual(res_child_open["decision"], "deny")
        self.assertIn("coding child chats are still open", res_child_open["reason"])

        # 3. Close child -> still needs verify-integration
        self._run_gm_json(["done", "--chat-id", "child-code-1", "--no-archive"])
        res_unverified = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-gated-1",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "npm run deploy"}},
        })
        self.assertEqual(res_unverified["decision"], "deny")
        self.assertIn("verify-integration", res_unverified["reason"])

        # 4. verify-integration passes -> authorized Release Regia is ALLOWED
        self._run_gm_json(["verify-integration", "--root-id", "orch-gated-1"])
        res_ok = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-gated-1",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "npm run deploy"}},
        })
        self.assertEqual(res_ok["decision"], "allow")

    def test_05_undesignated_deploy_denied_and_selective_git_add_guard(self) -> None:
        ws = self.base / "repo_none"
        self._init_git_repo(ws)

        # 1. No Release Regia designated anywhere -> unregistered cloud deploy denied
        for cmd in (
            "firebase deploy --only hosting",
            "gcloud run deploy api --source .",
            "vercel --prod",
            "wrangler deploy",
            "netlify deploy --prod",
            "./deploy.sh",
        ):
            res_unreg = god_mode_hook.handle_pre_tool_use({
                "conversationId": "unreg-new-chat",
                "cwd": str(ws),
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            })
            self.assertEqual(res_unreg["decision"], "deny", f"Expected undesignated deny for: {cmd}")
            self.assertIn("release-regia-set", res_unreg["reason"])

        # 2. Registered *0 Regia without release-regia-set also denied on cloud deploy
        self._init_tree("noreg", "No Reg App", "orch-noreg-1", ws, "proj-nr")
        res_reg_none = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-noreg-1",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "firebase deploy"}},
        })
        self.assertEqual(res_reg_none["decision"], "deny")
        self.assertIn("release-regia-set", res_reg_none["reason"])

        # 3. Selective git add guard
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        reg["nodes"]["child-fe-1"] = {
            "chat_id": "child-fe-1",
            "root_chat_id": "orch-noreg-1",
            "role": "cantiere",
            "domain": "frontend",
            "status": "ACTIVE",
            "workspace_path": str(ws),
        }
        reg["nodes"]["child-docs-1"] = {
            "chat_id": "child-docs-1",
            "root_chat_id": "orch-noreg-1",
            "role": "cantiere",
            "domain": "docs_copy",
            "status": "ACTIVE",
            "workspace_path": str(ws),
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-noreg-1", "--json"])

        for blanket_cmd in ("git add .", "git add -A", "git add --all", "git add -- .", "git -C . add *"):
            res_coding = god_mode_hook.handle_pre_tool_use({
                "conversationId": "child-fe-1",
                "cwd": str(ws),
                "toolCall": {"name": "run_command", "args": {"CommandLine": blanket_cmd}},
            })
            self.assertEqual(res_coding["decision"], "deny", f"Coding child must deny '{blanket_cmd}'")

            res_docs = god_mode_hook.handle_pre_tool_use({
                "conversationId": "child-docs-1",
                "cwd": str(ws),
                "toolCall": {"name": "run_command", "args": {"CommandLine": blanket_cmd}},
            })
            self.assertEqual(res_docs["decision"], "force_ask")

            res_regia = god_mode_hook.handle_pre_tool_use({
                "conversationId": "orch-noreg-1",
                "cwd": str(ws),
                "toolCall": {"name": "run_command", "args": {"CommandLine": blanket_cmd}},
            })
            self.assertEqual(res_regia["decision"], "force_ask")

            res_unreg_add = god_mode_hook.handle_pre_tool_use({
                "conversationId": "unreg-new-chat",
                "cwd": str(ws),
                "toolCall": {"name": "run_command", "args": {"CommandLine": blanket_cmd}},
            })
            self.assertEqual(res_unreg_add["decision"], "force_ask")

        # Selective git add stays allowed for Release Regia and unregistered chat
        for actor in ("orch-noreg-1", "unreg-new-chat"):
            res_sel = god_mode_hook.handle_pre_tool_use({
                "conversationId": actor,
                "cwd": str(ws),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git add src/app.py README.md"}},
            })
            self.assertEqual(res_sel["decision"], "allow")

    def test_06_bridge_send_ports_manifest_pre_invocation_and_docs(self) -> None:
        ws = self.base / "repo_bridge"
        st_dir = self._init_tree("br", "Bridge App", "orch-br-1", ws, "proj-br1")
        self._init_tree("src", "Sender App", "orch-src-1", self.base / "repo_src", "proj-br2")

        rc_bs, bs_out = self._run_gm_json([
            "bridge-send",
            "--from", "orch-src-1",
            "--to", "orch-br-1",
            "--kind", "HANDOFF",
            "--summary", "Backend router updated; restart shared uvicorn cleanly",
            "--deploy-env", "local",
            "--ports-manifest", "8080:no-autoreload",
        ])
        self.assertEqual(rc_bs, 0)
        self.assertEqual(bs_out["deploy_env"], "local")
        self.assertEqual(bs_out["ports_manifest"], "8080:no-autoreload")
        md_txt = Path(bs_out["md_path"]).read_text(encoding="utf-8")
        self.assertIn("Deploy env: `local`", md_txt)
        self.assertIn("Ports manifest: `8080:no-autoreload`", md_txt)

        # PreInvocation injects deploy_env & ports_manifest immediately into Release Regia
        pre_inv = god_mode_hook.handle_pre_invocation({
            "conversationId": "orch-br-1",
            "invocationNum": 1,
            "modelName": "gemini-pro",
        })
        sys_msg = pre_inv["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("deploy_env=local", sys_msg)
        self.assertIn("ports_manifest=8080:no-autoreload", sys_msg)

        # SKILL.md stays <= 80 lines and documents Gatekeeper + ports manifest
        skill_lines = (REPO_ROOT / "skills" / "god-mode" / "SKILL.md").read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(skill_lines), 80)
        skill_txt = "\n".join(skill_lines)
        self.assertIn("release-regia-set", skill_txt)
        self.assertIn("--ports-manifest", skill_txt)

        # handover_docs templates include Release Gatekeeper & ports manifest notes
        c_path = hdoc.write_handover_file(
            "Bridge App",
            "gm-test",
            "orch-br-1",
            str(st_dir),
            {"index": 1, "slug": "be", "domain": "backend", "title": "API", "owned_paths": ["src/api"]},
        )
        c_txt = Path(c_path).read_text(encoding="utf-8")
        self.assertIn("--ports-manifest", c_txt)
        self.assertIn("git add .", c_txt)
        map_txt = Path(hdoc.write_master_map({
            "project_title": "Bridge App",
            "orchestrator_id": "orch-br-1",
            "root_orchestrator_id": "orch-br-1",
            "group_id": "gm-test",
            "state_dir": str(st_dir),
            "soft_compacts": 2,
            "max_compacts": 3,
            "cantieri": [],
        })).read_text(encoding="utf-8")
        self.assertIn("Release & Deploy Gatekeeper", map_txt)
        self.assertIn("ports_manifest", map_txt)
        self.assertIn("reload=false", c_txt)
        self.assertIn("stale_after_commit=true", c_txt)

    def test_07_subshell_double_quote_interception_inline_code_and_zero_false_positives(self) -> None:
        ws = self.base / "repo_parser"
        self._init_git_repo(ws)
        (ws / ".firebaserc").write_text(json.dumps({"projects": {"default": "demo-parser-cloud"}}), encoding="utf-8")
        self._init_tree("parser", "Parser App", "orch-parser-1", ws, "proj-p")
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        reg["nodes"]["child-parser-1"] = {
            "chat_id": "child-parser-1",
            "root_chat_id": "orch-parser-1",
            "role": "cantiere",
            "domain": "backend",
            "status": "ACTIVE",
            "workspace_path": str(ws),
            "owned_paths": ["src"],
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-parser-1", "--json"])

        # 1. CRITICAL: $() and backticks inside double-quoted descriptive flags MUST be blocked!
        subshell_bypasses = [
            'python3 scripts/god_mode.py bridge-send --to orch-parser-1 --summary "$(firebase deploy)"',
            'git commit -m "$(gcloud run deploy api-svc --source .)"',
            'echo "`wrangler publish`"',
            'python3 scripts/god_mode.py spawn-child --notes "$(echo "$(terraform apply -auto-approve)")"',
            'echo "hello"\nfirebase deploy --only hosting',
            "python3 -c \"import subprocess; subprocess.run(['firebase', 'deploy'])\"",
            "python -c \"import os; os.system('./deploy_cloud_run.sh')\"",
            "node -e \"require('child_process').execSync('gcloud run deploy api')\"",
            "python3 -c \"import os; os.system('firebase deploy')\" --dry-run",
        ]
        for actor in ("unreg-parser-99", "child-parser-1"):
            for bad_cmd in subshell_bypasses:
                res = god_mode_hook.handle_pre_tool_use({
                    "conversationId": actor,
                    "cwd": str(ws),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": bad_cmd}},
                })
                self.assertEqual(res["decision"], "deny", f"Bypass NOT blocked for {actor}: {bad_cmd} -> {res}")

        # 2. Descriptive flags, single-quoted non-expanded literals, read-only & syntax checks -> ZERO false positives
        safe_commands = [
            'python3 scripts/god_mode.py spawn-child --notes "preparare firebase deploy e git commit"',
            "git commit -m '$(gcloud run deploy not-expanded-in-single-quotes)'",
            'git commit -m "blocco firebase deploy -a"',
            "bash -n deploy_cloud_run.sh",
            "sh -n scripts/release_prod.sh",
            "zsh -n automations/publish_live.sh",
            "git diff deploy_cloud_run.sh",
            "git log -n 3 -- deploy_cloud_run.sh",
            "git show HEAD:README.md",
            "git status",
            'grep "firebase deploy" README.md',
            'rg "gcloud run deploy" README.md',
            "firebase deploy --help",
            "./deploy_cloud_run.sh --dry-run",
            'python3 scripts/update_status_bar.py --nota "preparare firebase deploy"',
        ]
        for safe_cmd in safe_commands:
            res_unreg = god_mode_hook.handle_pre_tool_use({
                "conversationId": "unreg-parser-99",
                "cwd": str(ws),
                "toolCall": {"name": "run_command", "args": {"CommandLine": safe_cmd}},
            })
            self.assertEqual(res_unreg["decision"], "allow", f"False positive for unreg on: {safe_cmd} -> {res_unreg}")

    def test_08_cd_tracking_and_composite_key_blocks_cross_repo_shared_cloud_target(self) -> None:
        repo_a = self.base / "repo_twin_a"
        repo_b = self.base / "repo_twin_b"
        repo_no_fb = self.base / "repo_no_fb"
        self._init_git_repo(repo_a)
        self._init_git_repo(repo_b)
        self._init_git_repo(repo_no_fb)

        (repo_a / ".firebaserc").write_text(json.dumps({"projects": {"default": "shared-gcp-x"}}), encoding="utf-8")
        (repo_b / ".firebaserc").write_text(json.dumps({"projects": {"default": "shared-gcp-x"}}), encoding="utf-8")
        deep_sub_a = repo_a / "packages" / "api" / "src" / "handlers" / "v2" / "sub"
        deep_sub_a.mkdir(parents=True, exist_ok=True)

        self._init_tree("twina", "Twin A", "orch-twin-a", repo_a, "proj-ta")
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-twin-a", "--json"])

        # Deep subfolder inside Repo_A without local .firebaserc walks up to Repo_A root -> ALLOWED for orch-twin-a
        res_deep_a = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-twin-a",
            "cwd": str(deep_sub_a),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "firebase deploy --only functions"}},
        })
        self.assertEqual(res_deep_a["decision"], "allow", res_deep_a)

        # CRITICAL: orch-twin-a is authorized ONLY for (Repo_A, shared-gcp-x).
        # Deploying from Repo_B via cd / --prefix / --project-dir or targeting a foreign --project MUST BE DENIED!
        cross_repo_or_foreign_cmds = [
            f"cd {repo_b} && firebase deploy --project shared-gcp-x",
            f"cd {repo_b}; firebase deploy --only hosting",
            f"npm --prefix {repo_b} run deploy",
            f"firebase --project-dir {repo_b} deploy --project shared-gcp-x",
            f"cd {repo_no_fb} && ./deploy_prod.sh",
            "firebase deploy --project foreign-unregistered-gcp",
        ]
        for cross_cmd in cross_repo_or_foreign_cmds:
            res_cross = god_mode_hook.handle_pre_tool_use({
                "conversationId": "orch-twin-a",
                "cwd": str(repo_a),
                "toolCall": {"name": "run_command", "args": {"CommandLine": cross_cmd}},
            })
            self.assertEqual(res_cross["decision"], "deny", f"Expected composite-key deny for orch-twin-a on: {cross_cmd}")

        # Verify _match_release_regia_entry directly returns None on Repo_B even with shared-gcp-x
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        rr_live = god_mode_hook._resolve_live_release_regias_from_reg(reg)
        self.assertIsNone(
            god_mode_hook._match_release_regia_entry(
                rr_live,
                f"cd {repo_b} && firebase deploy --project shared-gcp-x",
                str(repo_a),
            )
        )

    def test_09_complete_cloud_mutators_promote_staging_vs_prod_and_safe_dev_allowlist(self) -> None:
        repo_dev = self.base / "app_dev"
        repo_stg = self.base / "app-staging"
        repo_prod = self.base / "app_prod"
        for d in (repo_dev, repo_stg, repo_prod):
            self._init_git_repo(d)
            (d / ".firebaserc").write_text(json.dumps({"projects": {"default": "demo-full-cloud"}}), encoding="utf-8")

        st_prod = self._init_tree("fullprod", "Full Prod", "orch-full-prod", repo_prod, "proj-fp")
        self._run_gm_json([
            "env-init",
            "--state-dir", str(st_prod),
            "--mode", "3-tier",
            "--dev-path", str(repo_dev),
            "--staging-path", str(repo_stg),
            "--prod-paths", str(repo_prod),
            "--apply",
        ])
        self._init_tree("fulldev", "Full Dev Orch", "orch-full-dev", repo_dev, "proj-fd")
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        reg["nodes"]["child-dev-1"] = {
            "chat_id": "child-dev-1",
            "root_chat_id": "orch-full-dev",
            "role": "cantiere",
            "domain": "backend",
            "status": "ACTIVE",
            "workspace_path": str(repo_dev),
            "owned_paths": ["src"],
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-full-prod", "--json"])

        mutating_cloud_cmds = [
            "npx " + "firebase-tools" + "@latest deploy",
            "pnpx wrangler publish",
            "yarn dlx vercel --prod",
            "pnpm dlx netlify deploy",
            "yarn firebase hosting:channel:deploy preview-branch",
            "pnpm firebase hosting:clone src:live dst:live",
            "env CI=1 sudo /opt/homebrew/bin/firebase hosting:disable",
            "firebase apphosting:backends:create",
            "firebase apphosting:backends:delete",
            "firebase apphosting:rollouts:create",
            "firebase apphosting:secrets:set API_SECRET",
            "firebase functions:delete legacyFn",
            "firebase functions:secrets:destroy API_SECRET",
            "firebase functions:config:set app.mode=prod",
            "firebase firestore:delete --all-collections",
            "/usr/local/bin/gcloud builds submit --tag gcr.io/demo/api",
            "gcloud run services update api --concurrency=80",
            "gcloud run services update-traffic api --to-latest",
            "gcloud run services delete api",
            "gcloud run jobs create sync-job --image gcr.io/demo/job",
            "gcloud run jobs execute sync-job --wait",
            "gcloud functions delete myFn",
            "gcloud scheduler jobs run nightly-cron",
            "gcloud scheduler jobs pause nightly-cron",
            "gcloud secrets create my-sec",
            "gcloud secrets versions add my-sec --data-file=/tmp/sec",
            "gcloud projects add-iam-policy-binding demo-full-cloud --member=allUsers --role=roles/viewer",
            "gcloud run services remove-iam-policy-binding api --member=allUsers --role=roles/run.invoker",
            "docker push gcr.io/demo-full-cloud/api:v2",
            "terraform apply -auto-approve",
            "terraform destroy",
            "vercel",
            "netlify deploy --dir=dist",
            "./automations/new_lead_pipeline/deploy_presales_live.sh",
            "microservices/auth/deploy.sh",
            "bash scripts/release_v2.sh",
            "zsh scripts/publish_static.sh",
            "python3 scripts/deploy_workers.py",
            "launchctl kickstart -k system/com.example.daemon",
        ]
        for bad_cmd in mutating_cloud_cmds:
            for actor in ("unreg-99", "child-dev-1", "orch-full-dev"):
                res = god_mode_hook.handle_pre_tool_use({
                    "conversationId": actor,
                    "cwd": str(repo_dev),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": bad_cmd}},
                })
                self.assertEqual(res["decision"], "deny", f"Expected deny for {actor} on '{bad_cmd}' -> {res}")

        # promote --apply to local STAGING worktree is ALLOWED for dev *0 Orchestrator,
        # while promote --apply to PROD path is DENIED outside Release Regia!
        promote_to_stg = (
            f"python3 {SCRIPTS_DIR / 'god_mode.py'} promote "
            f"--source {repo_dev} --target {repo_stg} --version v2.1.0 --apply"
        )
        res_stg = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-full-dev",
            "cwd": str(repo_dev),
            "toolCall": {"name": "run_command", "args": {"CommandLine": promote_to_stg}},
        })
        self.assertEqual(res_stg["decision"], "allow", res_stg)

        promote_to_prod = (
            f"python3 {SCRIPTS_DIR / 'god_mode.py'} promote "
            f"--source {repo_stg} --target {repo_prod} --version v2.1.0 --apply"
        )
        res_prod_rival = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-full-dev",
            "cwd": str(repo_dev),
            "toolCall": {"name": "run_command", "args": {"CommandLine": promote_to_prod}},
        })
        self.assertEqual(res_prod_rival["decision"], "deny", res_prod_rival)

        # Safe local dev allowlist MUST be allowed across unregistered, *0 Regia, AND *1 child chat
        safe_dev_cmds = [
            "npm run build",
            "npm run preview",
            "npm --prefix frontend run build",
            "npm --prefix frontend run preview",
            "firebase emulators:start --only firestore,functions",
            'firebase emulators:exec "pytest"',
            "firebase hosting:channel:list",
            "firebase projects:list",
            "docker build -t local-app .",
            "docker compose up -d",
            "docker compose down",
            "docker compose ps",
            "docker compose logs",
            "pytest -q",
            "python3 -m unittest discover -s tests",
            "npx playwright test",
            "python3 scripts/pre_deploy_check.py",
            "bash -n scripts/deploy_safe.sh",
            'gcloud logging read "severity>=ERROR" --limit=5',
            "gcloud secrets list",
            "gcloud run jobs executions list --job=sync-job",
            "gcloud run jobs executions describe sync-job-001",
            "uvicorn src.app:app --host 127.0.0.1 --port 8000",
            "launchctl kickstart -k gui/501/com.demo.localagent",
            "launchctl kickstart -k gui/$(id -u)/com.demo.localagent",
        ]
        for safe_cmd in safe_dev_cmds:
            for actor in ("unreg-99", "orch-full-dev", "child-dev-1"):
                res_s = god_mode_hook.handle_pre_tool_use({
                    "conversationId": actor,
                    "cwd": str(repo_dev),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": safe_cmd}},
                })
                self.assertEqual(res_s["decision"], "allow", f"Safe dev cmd blocked for {actor}: '{safe_cmd}' -> {res_s}")

    def test_10_selective_git_destructive_git_integration_verified_and_high_conflict_force_ask(self) -> None:
        ws = self.base / "repo_git_guards"
        self._init_git_repo(ws)
        (ws / "src").mkdir(parents=True, exist_ok=True)
        (ws / "src" / "main.py").write_text("app = 1\n", encoding="utf-8")
        (ws / "src" / "feature.py").write_text("feat = 1\n", encoding="utf-8")
        (ws / "Changelog.md").write_text("# Changelog\n", encoding="utf-8")
        (ws / "PROJECT_TOPOGRAPHY.md").write_text("# Topography\n", encoding="utf-8")
        (ws / "graphify-out").mkdir(parents=True, exist_ok=True)
        (ws / "graphify-out" / "graph.json").write_text("{}\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(ws), "add", "src/main.py", "src/feature.py", "Changelog.md", "PROJECT_TOPOGRAPHY.md", "graphify-out/graph.json"],
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "-C", str(ws), "commit", "-m", "seed files"], check=True, capture_output=True)

        self._init_tree("gitmain", "Git Main", "orch-git-rr", ws, "proj-gm")
        self._init_tree("gitsis", "Git Sister", "orch-git-sister", ws, "proj-gs")
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        reg["nodes"]["child-coding-git"] = {
            "chat_id": "child-coding-git",
            "root_chat_id": "orch-git-rr",
            "role": "cantiere",
            "domain": "backend",
            "status": "ACTIVE",
            "workspace_path": str(ws),
            "owned_paths": ["src/main.py"],
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-git-rr", "--json"])

        # 1. Blanket git add (-u / --update) & git commit (-a / -am / -sam / --all / -o .) caught
        for blanket_git in (
            "git add -u",
            "git add --update",
            'git commit -a -m "wip"',
            'git commit -am "wip"',
            'git commit -sam "wip"',
            'git commit --all -m "wip"',
            'git commit -o . -m "wip"',
        ):
            self.assertEqual(
                god_mode_hook.handle_pre_tool_use({
                    "conversationId": "child-coding-git",
                    "cwd": str(ws),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": blanket_git}},
                })["decision"],
                "deny",
                blanket_git,
            )
            for actor in ("orch-git-sister", "unreg-git-chat"):
                self.assertEqual(
                    god_mode_hook.handle_pre_tool_use({
                        "conversationId": actor,
                        "cwd": str(ws),
                        "toolCall": {"name": "run_command", "args": {"CommandLine": blanket_git}},
                    })["decision"],
                    "force_ask",
                    f"{actor}: {blanket_git}",
                )

        # Explicit file staging MUST NEVER be blocked
        for explicit_add in ("git add ./config.py", "git add tests/test_*.py", "git add src/app.py"):
            for actor in ("orch-git-rr", "orch-git-sister", "unreg-git-chat"):
                self.assertEqual(
                    god_mode_hook.handle_pre_tool_use({
                        "conversationId": actor,
                        "cwd": str(ws),
                        "toolCall": {"name": "run_command", "args": {"CommandLine": explicit_add}},
                    })["decision"],
                    "allow",
                )

        # 2. Destructive Git & push to production branches outside Release Regia -> DENY
        for danger_git in (
            "git push --force origin feat/x",
            "git push -f origin feat/x",
            "git push --force-with-lease origin feat/x",
            "git reset --hard HEAD~1",
            "git push origin main",
            "git push origin HEAD:production",
        ):
            for actor in ("child-coding-git", "orch-git-sister", "unreg-git-chat"):
                res_d = god_mode_hook.handle_pre_tool_use({
                    "conversationId": actor,
                    "cwd": str(ws),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": danger_git}},
                })
                self.assertEqual(res_d["decision"], "deny", f"Expected deny for {actor} on '{danger_git}'")

        # 3. High-conflict shared entrypoint (src/main.py claimed by child-coding-git) triggers force_ask for non-RR commit
        (ws / "src" / "main.py").write_text("app = 2\n", encoding="utf-8")
        res_hc_sister = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-git-sister",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": 'git add src/main.py && git commit -m "touch main"'}},
        })
        self.assertEqual(res_hc_sister["decision"], "force_ask", res_hc_sister)
        self.assertIn("main.py", res_hc_sister["reason"])
        (ws / "src" / "main.py").write_text("app = 1\n", encoding="utf-8")

        # Generated files (Changelog*.md, *TOPOGRAPHY*.md, graphify-out/*) & unclaimed normal files NEVER get force_ask
        (ws / "Changelog.md").write_text("# Changelog\n- Entry\n", encoding="utf-8")
        (ws / "PROJECT_TOPOGRAPHY.md").write_text("# Topography\n- Synced\n", encoding="utf-8")
        (ws / "graphify-out" / "graph.json").write_text('{"nodes":[]}\n', encoding="utf-8")
        (ws / "src" / "feature.py").write_text("feat = 2\n", encoding="utf-8")
        non_blocking_commit = (
            'git add Changelog.md PROJECT_TOPOGRAPHY.md graphify-out/graph.json src/feature.py '
            '&& git commit -m "chore: update generated docs and feature"'
        )
        for actor in ("orch-git-sister", "unreg-git-chat"):
            res_nb = god_mode_hook.handle_pre_tool_use({
                "conversationId": actor,
                "cwd": str(ws),
                "toolCall": {"name": "run_command", "args": {"CommandLine": non_blocking_commit}},
            })
            self.assertEqual(res_nb["decision"], "allow", f"Unexpected block on generated/unclaimed files for {actor}: {res_nb}")

        # 4. PostToolUse preserves integration_verified_at across update_status_bar.py, git add <files>, git status/diff
        self._run_gm_json(["done", "--chat-id", "child-coding-git", "--no-archive"])
        self._run_gm_json(["verify-integration", "--root-id", "orch-git-rr"])
        for harmless_post_cmd in (
            f'python3 "{SCRIPTS_DIR / "update_status_bar.py"}" --out "{self.base / "bar.html"}" --nota "ready"',
            "git status && git diff",
            "git add src/feature.py Changelog.md",
            f'cd "{ws}" && git log -n 2',
        ):
            god_mode_hook.handle_post_tool_use({
                "conversationId": "orch-git-rr",
                "cwd": str(ws),
                "toolCall": {"name": "run_command", "args": {"CommandLine": harmless_post_cmd}},
            })
        reg_post = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertIsNotNone(reg_post["trees"]["orch-git-rr"]["integration_verified_at"])
        res_commit_rr = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-git-rr",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": 'git commit -m "release commit"'}},
        })
        self.assertEqual(res_commit_rr["decision"], "allow", res_commit_rr)

    def test_11_bridge_send_deploy_order_and_structured_ports_manifest(self) -> None:
        ws = self.base / "repo_do"
        self._init_tree("do", "Deploy Order App", "orch-do-1", ws, "proj-do1")
        self._init_tree("dosrc", "Sender DO", "orch-do-src", self.base / "repo_dosrc", "proj-do2")
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-do-1", "--cloud-target", "do-cloud", "--json"])

        rc_bs, bs_out = self._run_gm_json([
            "bridge-send",
            "--from", "orch-do-src",
            "--to", "orch-do-1",
            "--kind", "HANDOFF",
            "--summary", "Schema + API delta ready",
            "--deploy-env", "staging",
            "--deploy-order", "migrations->functions->hosting",
            "--ports-manifest", "port=8080,reload=false,stale_after_commit=true",
        ])
        self.assertEqual(rc_bs, 0)
        self.assertEqual(bs_out["deploy_order"], "migrations->functions->hosting")
        self.assertEqual(bs_out["ports_manifest"], "port=8080,reload=false,stale_after_commit=true")
        md_txt = Path(bs_out["md_path"]).read_text(encoding="utf-8")
        self.assertIn("Deploy order: `migrations->functions->hosting`", md_txt)
        self.assertIn("reload=false,stale_after_commit=true", md_txt)

        _, st_out = self._run_gm_json(["release-regia-status", "--cloud-target", "do-cloud", "--json"])
        inbox_item = st_out["release_regias"][0]["unread_inbox"][0]
        self.assertEqual(inbox_item["deploy_order"], "migrations->functions->hosting")

        pre_inv = god_mode_hook.handle_pre_invocation({
            "conversationId": "orch-do-1",
            "invocationNum": 1,
            "modelName": "gemini-pro",
        })
        sys_msg = pre_inv["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("deploy_order=migrations->functions->hosting", sys_msg)
        self.assertIn("ports_manifest=port=8080,reload=false,stale_after_commit=true", sys_msg)

    def test_12_posix_subshells_brace_groups_quoted_redirects_env_subshell_and_git_global_flags(self) -> None:
        repo_a = self.base / "repo_f1_a"
        repo_b = self.base / "repo_f1_b"
        self._init_git_repo(repo_a)
        self._init_git_repo(repo_b)
        (repo_a / ".firebaserc").write_text(json.dumps({"projects": {"default": "f1-proj-a"}}), encoding="utf-8")
        (repo_b / ".firebaserc").write_text(json.dumps({"projects": {"default": "f1-proj-b"}}), encoding="utf-8")
        (repo_b / "src").mkdir(parents=True, exist_ok=True)
        (repo_b / "src" / "main.py").write_text("x = 1\n", encoding="utf-8")
        (repo_b / ".env").write_text("DEMO_KEY=placeholder\n", encoding="utf-8")

        self._init_tree("f1b", "Finding1 B", "orch-f1-b", repo_b, "proj-f1b")
        self._run_gm_json([
            "director-init",
            "--entity-name", "Finding1 Corp",
            "--entity-id", "ent-f1",
            "--director-chat-id", "dir-f1-1",
            "--attach-roots", "orch-f1-b",
            "--json",
        ])
        self._run_gm_json([
            "director-gate", "--entity-id", "ent-f1", "--gate", "deploy", "--state", "unlocked", "--json",
        ])
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        reg["nodes"]["child-f1-1"] = {
            "chat_id": "child-f1-1",
            "root_chat_id": "orch-f1-b",
            "role": "cantiere",
            "domain": "backend",
            "status": "ACTIVE",
            "workspace_path": str(repo_b),
            "owned_paths": ["tests"],
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-f1-b", "--json"])

        # 1. POSIX (...) subshells and { ...; } brace groups ALWAYS intercepted
        grouped_deploys_and_mutations = [
            "(firebase deploy)",
            f"(cd {repo_b} && firebase deploy)",
            "{ firebase deploy; }",
            "(git push -f origin main)",
            "{ git push origin main; }",
            '(python3 -c "import os; os.system(\'firebase deploy\')")',
        ]
        for actor in ("unreg-f1", "child-f1-1", "dir-f1-1"):
            for cmd in grouped_deploys_and_mutations:
                res = god_mode_hook.handle_pre_tool_use({
                    "conversationId": actor,
                    "cwd": str(repo_b),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                })
                self.assertEqual(res["decision"], "deny", f"Expected deny for {actor} on '{cmd}' -> {res}")

        for blanket_grp in ("{ git add .; }", "(git add -A)", "{ git commit -am \"wip\"; }"):
            self.assertEqual(
                god_mode_hook.handle_pre_tool_use({
                    "conversationId": "child-f1-1",
                    "cwd": str(repo_b),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": blanket_grp}},
                })["decision"],
                "deny",
                blanket_grp,
            )
            self.assertEqual(
                god_mode_hook.handle_pre_tool_use({
                    "conversationId": "unreg-f1",
                    "cwd": str(repo_b),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": blanket_grp}},
                })["decision"],
                "force_ask",
                blanket_grp,
            )

        # Read-only (python3 -c "...") in child chat -> allow; mutating python3 -c -> force_ask; Director -> deny
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": "child-f1-1",
                "cwd": str(repo_b),
                "toolCall": {"name": "run_command", "args": {"CommandLine": '(python3 -c "print(123)")'}},
            })["decision"],
            "allow",
        )
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": "child-f1-1",
                "cwd": str(repo_b),
                "toolCall": {"name": "run_command", "args": {"CommandLine": '(python3 -c "open(\'x.txt\', \'w\').write(\'1\')")'}},
            })["decision"],
            "force_ask",
        )
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": "dir-f1-1",
                "cwd": str(repo_b),
                "toolCall": {"name": "run_command", "args": {"CommandLine": '(python3 -c "print(123)")'}},
            })["decision"],
            "deny",
        )

        # 2. Subshell cd scope isolation: `(cd repo_b) && firebase deploy` from repo_a MUST still resolve to repo_a!
        self.assertEqual(
            god_mode_hook._resolve_effective_cwd(f"(cd {repo_b}) && pwd", str(repo_a)),
            str(repo_a),
        )
        hits_isolated = god_mode_hook.detect_all_deploy_commands(
            f"(cd {repo_b}) && firebase deploy",
            cwd=str(repo_a),
        )
        self.assertEqual(len(hits_isolated), 1)
        self.assertEqual(os.path.realpath(hits_isolated[0]["effective_dir"]), os.path.realpath(str(repo_a)))

        # 3. Subshell .env read & quote-aware child subshell detection
        secret_bypasses = [
            '"$(cat .env)"',
            'echo "$(cat .env)"',
            'echo "\'" "$(cat .env)" "\'"',
            'echo "\'" "`cat .env`" "\'"',
            "cat <(cat .env)",
            "cat < .env",
        ]
        for s_cmd in secret_bypasses:
            res_sec = god_mode_hook.handle_pre_tool_use({
                "conversationId": "child-f1-1",
                "cwd": str(repo_b),
                "toolCall": {"name": "run_command", "args": {"CommandLine": s_cmd}},
            })
            self.assertEqual(res_sec["decision"], "deny", f"Secret read NOT denied on: {s_cmd} -> {res_sec}")
            self.assertIn("secret guard", res_sec["reason"].lower())

        # Quote-aware _is_verified_safe_child_shell must NOT swallow "$(whoami)" between "'" and "'"
        res_q_trick = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-f1-1",
            "cwd": str(repo_b),
            "toolCall": {"name": "run_command", "args": {"CommandLine": 'echo "\'" "$(whoami)" "\'"'}},
        })
        self.assertEqual(res_q_trick["decision"], "force_ask", res_q_trick)

        # 4. Global Git flags (`git -c key=val`, `git --no-pager`, `--git-dir`, `--work-tree`)
        git_flag_cmds = [
            'git -c commit.gpgsign=false commit -m "x"',
            "git --no-pager push origin feat/x",
            f'git -C "{repo_b}" -c user.name="Bot" --no-pager commit -m "x"',
            "(git --no-pager -c push.default=simple push)",
        ]
        for g_cmd in git_flag_cmds:
            for actor in ("child-f1-1", "dir-f1-1", "orch-f1-b"):
                # Note: orch-f1-b currently has child-f1-1 ACTIVE, so Regia integration gate must also deny!
                res_g = god_mode_hook.handle_pre_tool_use({
                    "conversationId": actor,
                    "cwd": str(repo_b),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": g_cmd}},
                })
                self.assertEqual(res_g["decision"], "deny", f"Git global flag bypassed gate for {actor}: {g_cmd} -> {res_g}")

        # 5. Quoted '>' / '>>' MUST NEVER produce false-positive write targets or reset integration_verified_at!
        quoted_gt_cmds = [
            'git commit -m "perf: hit rate > 95%"',
            'pytest -k "x > 0"',
            'grep "a > src/main.py" README.md',
            "grep 'a >> src/main.py' README.md",
        ]
        for q_cmd in quoted_gt_cmds:
            self.assertEqual(
                god_mode_hook._extract_extended_prod_targets(q_cmd, str(repo_b), ws_path=str(repo_b)),
                [],
                f"False-positive write target extracted from quoted '>': {q_cmd}",
            )

        for ro_q_cmd in ('pytest -k "x > 0"', 'grep "a > src/main.py" README.md'):
            for actor in ("child-f1-1", "dir-f1-1"):
                res_ro = god_mode_hook.handle_pre_tool_use({
                    "conversationId": actor,
                    "cwd": str(repo_b),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": ro_q_cmd}},
                })
                self.assertEqual(res_ro["decision"], "allow", f"False-positive write block for {actor} on {ro_q_cmd}: {res_ro}")

        # Verify PostToolUse NEVER clears integration_verified_at on quoted '>' (while real '>' DOES clear it)
        self._run_gm_json(["done", "--chat-id", "child-f1-1", "--no-archive"])
        self._run_gm_json(["verify-integration", "--root-id", "orch-f1-b"])
        for q_cmd in quoted_gt_cmds:
            god_mode_hook.handle_post_tool_use({
                "conversationId": "orch-f1-b",
                "cwd": str(repo_b),
                "toolCall": {"name": "run_command", "args": {"CommandLine": q_cmd}},
            })
        reg_after_q = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertIsNotNone(reg_after_q["trees"]["orch-f1-b"]["integration_verified_at"])

        # Real unquoted redirect inside repo MUST clear integration_verified_at
        god_mode_hook.handle_post_tool_use({
            "conversationId": "orch-f1-b",
            "cwd": str(repo_b),
            "toolCall": {"name": "run_command", "args": {"CommandLine": 'echo "mutated" > src/main.py'}},
        })
        reg_after_real_redir = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertIsNone(reg_after_real_redir["trees"]["orch-f1-b"]["integration_verified_at"])

    def test_13_multi_deploy_chains_temporal_subshell_cwd_and_prod_promote_gates(self) -> None:
        repo_a = self.base / "repo_f2_a"
        repo_b = self.base / "repo_f2_b"
        repo_unreg = self.base / "repo_f2_unreg"
        repo_stg = self.base / "repo_f2_staging"
        repo_prod = self.base / "repo_f2_prod"
        for r in (repo_a, repo_b, repo_unreg, repo_stg, repo_prod):
            self._init_git_repo(r)

        (repo_a / ".firebaserc").write_text(json.dumps({"projects": {"default": "f2-cloud-a"}}), encoding="utf-8")
        (repo_b / ".firebaserc").write_text(json.dumps({"projects": {"default": "f2-cloud-b"}}), encoding="utf-8")
        (repo_stg / ".firebaserc").write_text(json.dumps({"projects": {"default": "f2-cloud-b"}}), encoding="utf-8")
        (repo_prod / ".firebaserc").write_text(json.dumps({"projects": {"default": "f2-cloud-b"}}), encoding="utf-8")

        self._init_tree("f2a", "F2 Platform A", "orch-f2-a", repo_a, "proj-f2a")
        st_b = self._init_tree("f2b", "F2 Platform B", "orch-f2-b", repo_b, "proj-f2b")
        self._run_gm_json([
            "env-init",
            "--state-dir", str(st_b),
            "--mode", "3-tier",
            "--dev-path", str(repo_b),
            "--staging-path", str(repo_stg),
            "--prod-paths", str(repo_prod),
            "--apply",
        ])
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-f2-a", "--json"])
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-f2-b", "--json"])

        # 1. Multi-deploy chain smuggling & temporal $() cwd order
        multi_chain_a = f"cd {repo_b} && firebase hosting:channel:deploy preview && cd {repo_a} && firebase deploy"
        all_hits = god_mode_hook.detect_all_deploy_commands(multi_chain_a, cwd=str(self.base))
        self.assertEqual(len(all_hits), 2)
        self.assertEqual(os.path.realpath(all_hits[0]["effective_dir"]), os.path.realpath(str(repo_b)))
        self.assertEqual(os.path.realpath(all_hits[1]["effective_dir"]), os.path.realpath(str(repo_a)))

        temporal_sub_cmd = f'echo "$(firebase deploy)" && cd {repo_b}'
        sub_hits = god_mode_hook.detect_all_deploy_commands(temporal_sub_cmd, cwd=str(repo_a))
        self.assertEqual(len(sub_hits), 1)
        self.assertEqual(os.path.realpath(sub_hits[0]["effective_dir"]), os.path.realpath(str(repo_a)))

        smuggled_chains = [
            multi_chain_a,
            f"cd {repo_b} && firebase hosting:channel:deploy preview && cd {repo_unreg} && firebase deploy",
            f"cd {repo_b} && firebase deploy --project f2-cloud-b && firebase deploy --project foreign-f2-proj",
            temporal_sub_cmd,
            f'cd {repo_b} && echo "$(cd {repo_a} && firebase deploy)"',
            f"(cd {repo_b} && firebase hosting:channel:deploy preview) && firebase deploy",
        ]
        for actor in ("orch-f2-b", "unreg-f2-99"):
            for bad_chain in smuggled_chains:
                res_chain = god_mode_hook.handle_pre_tool_use({
                    "conversationId": actor,
                    "cwd": str(repo_a),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": bad_chain}},
                })
                self.assertEqual(res_chain["decision"], "deny", f"Smuggled chain NOT denied for {actor}: {bad_chain} -> {res_chain}")

        # Legitimate multi-step deploy where ALL invocations target orch-f2-b's authorized repo_b IS allowed
        legit_chain_b = f"cd {repo_b} && firebase hosting:channel:deploy preview && firebase deploy --only hosting"
        res_legit_b = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-f2-b",
            "cwd": str(repo_a),
            "toolCall": {"name": "run_command", "args": {"CommandLine": legit_chain_b}},
        })
        self.assertEqual(res_legit_b["decision"], "allow", res_legit_b)

        # 2. `god_mode.py promote --apply` to Production MUST respect Entity `deploy` gate AND `_check_regia_commit_gate`
        self._run_gm_json([
            "director-init",
            "--entity-name", "F2 Entity",
            "--entity-id", "ent-f2",
            "--director-chat-id", "dir-f2-1",
            "--attach-roots", "orch-f2-b",
            "--json",
        ])
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        reg["nodes"]["child-f2-be"] = {
            "chat_id": "child-f2-be",
            "root_chat_id": "orch-f2-b",
            "role": "cantiere",
            "domain": "backend",
            "status": "ACTIVE",
            "workspace_path": str(repo_b),
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        promote_stg_cmd = (
            f"python3 {SCRIPTS_DIR / 'god_mode.py'} promote "
            f"--source {repo_b} --target {repo_stg} --version v2.1.0 --apply"
        )
        promote_prod_cmd = (
            f"python3 {SCRIPTS_DIR / 'god_mode.py'} promote "
            f"--source {repo_stg} --target {repo_prod} --version v2.1.0 --apply"
        )

        # Entity deploy gate is LOCKED: promote to local staging is ALLOWED, promote to prod is DENIED!
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": "orch-f2-b",
                "cwd": str(repo_b),
                "toolCall": {"name": "run_command", "args": {"CommandLine": promote_stg_cmd}},
            })["decision"],
            "allow",
        )
        res_lock_prod = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-f2-b",
            "cwd": str(repo_b),
            "toolCall": {"name": "run_command", "args": {"CommandLine": promote_prod_cmd}},
        })
        self.assertEqual(res_lock_prod["decision"], "deny")
        self.assertIn("LOCKED", res_lock_prod["reason"])

        # Unlock Entity deploy gate -> child-f2-be is still ACTIVE -> integration gate DENIES prod promote (staging still ALLOWED)
        self._run_gm_json([
            "director-gate", "--entity-id", "ent-f2", "--gate", "deploy", "--state", "unlocked", "--json",
        ])
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": "orch-f2-b",
                "cwd": str(repo_b),
                "toolCall": {"name": "run_command", "args": {"CommandLine": promote_stg_cmd}},
            })["decision"],
            "allow",
        )
        res_open_child = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-f2-b",
            "cwd": str(repo_b),
            "toolCall": {"name": "run_command", "args": {"CommandLine": promote_prod_cmd}},
        })
        self.assertEqual(res_open_child["decision"], "deny")
        self.assertIn("coding child chats are still open", res_open_child["reason"])

        # Close child-f2-be -> still unverified -> integration gate DENIES prod promote
        self._run_gm_json(["done", "--chat-id", "child-f2-be", "--no-archive"])
        res_unver_prod = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-f2-b",
            "cwd": str(repo_b),
            "toolCall": {"name": "run_command", "args": {"CommandLine": promote_prod_cmd}},
        })
        self.assertEqual(res_unver_prod["decision"], "deny")
        self.assertIn("verify-integration", res_unver_prod["reason"])

        # Record verify-integration -> prod promote by designated Release Regia is ALLOWED
        self._run_gm_json(["verify-integration", "--root-id", "orch-f2-b"])
        res_ok_prod = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-f2-b",
            "cwd": str(repo_b),
            "toolCall": {"name": "run_command", "args": {"CommandLine": promote_prod_cmd}},
        })
        self.assertEqual(res_ok_prod["decision"], "allow", res_ok_prod)

    def test_14_release_regia_cd_out_of_prod_paths_deploy_allowed(self) -> None:
        acme_prod = self.base / "acme_prod"
        acme_release = self.base / "acme_prod-release"
        acme_dev = self.base / "acme_prod-dev"
        acme_stg = self.base / "acme_prod-staging"
        self._init_git_repo(acme_prod)
        subprocess.run(
            ["git", "-C", str(acme_prod), "worktree", "add", "-b", "release/acme", str(acme_release)],
            check=True,
            capture_output=True,
        )
        for d in (acme_dev, acme_stg):
            d.mkdir(parents=True, exist_ok=True)
        for r in (acme_prod, acme_release):
            (r / ".firebaserc").write_text(json.dumps({"projects": {"default": "acme-cloud-prod"}}), encoding="utf-8")

        st_acme = self._init_tree("acme-rel", "Acme Release Regia", "orch-acme-rel", acme_prod, "proj-acme-rel")
        self._run_gm_json([
            "env-init",
            "--state-dir", str(st_acme),
            "--mode", "3-tier",
            "--dev-path", str(acme_dev),
            "--staging-path", str(acme_stg),
            "--prod-paths", str(acme_prod),
            "--apply",
        ])
        self._run_gm_json([
            "director-init",
            "--entity-name", "Acme Entity",
            "--entity-id", "ent-acme",
            "--director-chat-id", "dir-acme-1",
            "--attach-roots", "orch-acme-rel",
            "--json",
        ])
        self._run_gm_json([
            "director-gate", "--entity-id", "ent-acme", "--gate", "deploy", "--state", "unlocked", "--json",
        ])
        self._run_gm_json([
            "release-regia-set", "--chat-id", "orch-acme-rel", "--cloud-target", "acme-svc", "--json",
        ])
        self._run_gm_json(["verify-integration", "--root-id", "orch-acme-rel"])

        # Direct deploy from prod_paths MUST still be DENIED
        res_direct_prod = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-acme-rel",
            "cwd": str(acme_prod),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "firebase deploy --only hosting"}},
        })
        self.assertEqual(res_direct_prod["decision"], "deny", res_direct_prod)

        # Release Regia starting with cwd in prod_paths but cd-ing into clean release worktree MUST be ALLOWED
        for clean_cmd in (
            f"cd {acme_release} && firebase deploy --only hosting",
            f"cd {acme_release} && gcloud run deploy acme-svc --source .",
        ):
            res_clean_rel = god_mode_hook.handle_pre_tool_use({
                "conversationId": "orch-acme-rel",
                "cwd": str(acme_prod),
                "toolCall": {"name": "run_command", "args": {"CommandLine": clean_cmd}},
            })
            self.assertEqual(res_clean_rel["decision"], "allow", f"False-positive prod_paths deny for {clean_cmd}: {res_clean_rel}")

        # Mixed chain where one deploy still executes inside prod_paths MUST remain DENIED
        res_mixed_prod = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-acme-rel",
            "cwd": str(acme_prod),
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": f"cd {acme_release} && firebase deploy --only hosting && cd {acme_prod} && gcloud run deploy acme-svc --source ."},
            },
        })
        self.assertEqual(res_mixed_prod["decision"], "deny", res_mixed_prod)


if __name__ == "__main__":
    unittest.main()
