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
        self.assertIn("R2", rr_recs[0]["regia_title"])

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


if __name__ == "__main__":
    unittest.main()
