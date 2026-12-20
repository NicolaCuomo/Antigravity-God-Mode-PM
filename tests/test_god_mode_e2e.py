#!/usr/bin/env python3
"""
End-to-end test suite for Antigravity God Mode PM.
Runs completely isolated inside temporary directories via env overrides so
no real user runtime state, Antigravity IDE session, or notifications are affected.
"""

import argparse
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from unittest.mock import patch
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import god_mode  # noqa: E402
import god_mode_hook  # noqa: E402
import god_mode_registry as reg_lib  # noqa: E402
import security_audit  # noqa: E402
import update_status_bar as status_bar  # noqa: E402


def _new_id(prefix: str = "chat") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


class _MockConversationRPC:
    """In-memory ConversationService RPC stub compatible with sandboxed environments."""

    def __init__(self):
        self.conversations: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []

    def call(self, method: str, payload: dict) -> dict:
        self.calls.append((method, payload))
        if method == "CreateConversation":
            cid = _new_id("conv")
            conv = {
                "id": cid,
                "annotations": {"title": payload.get("title", ""), "tags": payload.get("tags", []), "archived": False},
                "metadata": {"projectId": payload.get("projectId", "")},
                "state": {"runState": "IDLE", "summary": payload.get("title", "")},
            }
            self.conversations[cid] = conv
            return {"conversation": conv}
        if method == "UpdateConversation":
            cid = payload.get("conversationId", "")
            conv = self.conversations.setdefault(
                cid,
                {"id": cid, "annotations": {}, "metadata": {}, "state": {"runState": "IDLE"}},
            )
            conv["annotations"].update(payload.get("annotations") or {})
            return {"conversation": conv}
        if method == "GetConversation":
            cid = payload.get("conversationId", "")
            return {"conversation": self.conversations.get(cid, {"id": cid, "annotations": {}, "state": {}})}
        if method == "ListConversations":
            return {"conversations": list(self.conversations.values())}
        return {}


class GodModeE2ETests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.runtime_dir = self.tmp_path / "runtime"
        self.brain_dir = self.tmp_path / "brain"
        self.workspace_dir = self.tmp_path / "workspace"
        self.state_dir = self.tmp_path / "state"
        self.local_cfg_path = self.tmp_path / "god-mode-local.json"

        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.brain_dir.mkdir(parents=True, exist_ok=True)
        (self.workspace_dir / "frontend").mkdir(parents=True, exist_ok=True)
        (self.workspace_dir / "backend").mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.local_cfg_path.write_text("{}", encoding="utf-8")

        self._env_backup = dict(os.environ)
        os.environ["GOD_MODE_RUNTIME_DIR"] = str(self.runtime_dir)
        os.environ["GOD_MODE_BRAIN_DIR"] = str(self.brain_dir)
        os.environ["GOD_MODE_LOCAL_CONFIG"] = str(self.local_cfg_path)
        os.environ["GOD_MODE_BRIDGE_FALLBACK_DIR"] = str(self.tmp_path / "fallback_bridge_inbox")
        os.environ["GOD_MODE_ALERT_FALLBACK_DIR"] = str(self.tmp_path / "fallback_alert_spool")
        os.environ["GOD_MODE_NOTIFY_BACKEND"] = "noop"
        for k in ("GOD_MODE_DISABLED", "ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_PROJECT_ID", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN", "CHAT_ID"):
            os.environ.pop(k, None)

        reg_lib.reload_config()
        self._sync_hook_paths()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env_backup)
        reg_lib.reload_config()
        self._sync_hook_paths()
        self._tmp.cleanup()

    def _sync_hook_paths(self):
        god_mode_hook.RUNTIME_DIR = reg_lib.RUNTIME_DIR
        god_mode_hook.REGISTRY_PATH = reg_lib.REGISTRY_PATH
        god_mode_hook.DISABLED_SENTINEL = reg_lib.DISABLED_SENTINEL_PATH
        god_mode_hook.HOOK_ERRORS_LOG = reg_lib.HOOK_ERRORS_LOG
        god_mode_hook.BRIDGE_FALLBACK_INBOX_DIR = reg_lib.BRIDGE_FALLBACK_INBOX_DIR
        god_mode_hook.ALERT_FALLBACK_SPOOL_DIR = reg_lib.ALERT_FALLBACK_SPOOL_DIR

    def _write_transcript(self, chat_id: str, compactions: int = 0, input_tokens: int = 20_000, model: str = "pro", last_text: str = "Done"):
        log_dir = self.brain_dir / chat_id / ".system_generated" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        lines = []
        for idx in range(compactions):
            lines.append(json.dumps({"type": "CHECKPOINT", "index": idx + 1}))
        lines.append(json.dumps({
            "type": "PLANNER_RESPONSE",
            "model": model,
            "input_tokens": input_tokens,
            "cache_read_tokens": 0,
            "output_tokens": 1_500,
            "content": last_text,
        }))
        (log_dir / "transcript.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(log_dir / "transcript.jsonl")

    def test_01_local_override_domains_and_isolation(self):
        self.assertIn("frontend", reg_lib.VALID_DOMAINS)
        self.assertIn("backend", reg_lib.VALID_DOMAINS)
        self.assertNotIn("custom_store_prod", reg_lib.VALID_DOMAINS)

        override = {
            "brand_title": "Custom Workspace Orchestrator",
            "language": "en",
            "extra_domains": {
                "custom_store_prod": {
                    "label": "Store Prod",
                    "keywords": ["storefront", "checkout"],
                    "heavy_coding": False,
                    "default_model": "flash",
                    "risky": True,
                },
                "custom_store_staging": {
                    "label": "Store Staging",
                    "keywords": ["staging", "sandbox"],
                    "heavy_coding": False,
                    "default_model": "flash",
                },
            },
            "environment_isolation_pairs": [
                {
                    "domains": ["custom_store_prod", "custom_store_staging"],
                    "rules": {
                        "custom_store_prod": {"forbidden_terms": ["staging.example.internal"]},
                        "custom_store_staging": {"forbidden_terms": ["prod.example.internal"]},
                    },
                    "mixed_terms_a": ["prod.example.internal"],
                    "mixed_terms_b": ["staging.example.internal"],
                }
            ],
            "extra_protected_manifests": ["Helmfile.yaml"],
            "status_bar": {"lang": "it"},
        }
        self.local_cfg_path.write_text(json.dumps(override), encoding="utf-8")
        reg_lib.reload_config()

        self.assertIn("custom_store_prod", reg_lib.VALID_DOMAINS)
        self.assertEqual(reg_lib.BRAND_TITLE, "Custom Workspace Orchestrator")
        self.assertEqual(reg_lib.STATUS_BAR_LANG, "it")
        self.assertEqual(reg_lib.choose_model_for_domain("custom_store_prod"), "flash")

        prot, _ = reg_lib.is_protected_shared_path(str(self.workspace_dir / "Helmfile.yaml"), str(self.workspace_dir))
        self.assertTrue(prot)

        bad_spec = {
            "cantieri": [
                {
                    "slug": "prod_task",
                    "domain": "custom_store_prod",
                    "title": "Edit prod settings",
                    "notes": "Do not touch staging.example.internal",
                }
            ]
        }
        with self.assertRaises(ValueError):
            god_mode.validate_spec(bad_spec, workspace_path=str(self.workspace_dir), check_global_reg=False)

        mixed_spec = {
            "cantieri": [
                {
                    "slug": "mixed",
                    "domain": "backend",
                    "title": "Sync prod.example.internal and staging.example.internal",
                }
            ]
        }
        with self.assertRaises(ValueError):
            god_mode.validate_spec(mixed_spec, workspace_path=str(self.workspace_dir), check_global_reg=False)

    def test_02_full_lifecycle_plan_spawn_rollover_bridge_and_done(self):
        orch_id = _new_id("orch")
        proj_id = _new_id("proj")
        self._write_transcript(orch_id, compactions=0, model="gemini-pro-preview")

        rpc = _MockConversationRPC()
        with patch.object(god_mode, "call_conversation_service", side_effect=rpc.call):
            os.environ["ANTIGRAVITY_CONVERSATION_ID"] = orch_id
            os.environ["ANTIGRAVITY_PROJECT_ID"] = proj_id

            res_init = god_mode.cmd_init(god_mode.build_parser().parse_args([
                "init",
                "--state-dir", str(self.state_dir),
                "--project-title", "Demo App",
                "--orchestrator-id", orch_id,
                "--project-id", proj_id,
                "--workspace", str(self.workspace_dir),
            ]))
            self.assertEqual(res_init, 0)
            self.assertTrue((self.state_dir / "GOD_MODE_STATE.json").exists())

            spec_path = self.state_dir / "spec.json"
            spec_data = {
                "cantieri": [
                    {
                        "slug": "ui",
                        "domain": "frontend",
                        "title": "Build settings modal",
                        "owned_paths": [str(self.workspace_dir / "frontend")],
                        "first_step": "Create SettingsModal component",
                    },
                    {
                        "slug": "api",
                        "domain": "backend",
                        "title": "Add settings endpoint",
                        "owned_paths": [str(self.workspace_dir / "backend")],
                        "first_step": "Implement /api/settings route",
                    },
                ]
            }
            spec_path.write_text(json.dumps(spec_data), encoding="utf-8")

            self.assertEqual(
                god_mode.cmd_plan(god_mode.build_parser().parse_args([
                    "plan", "--state-dir", str(self.state_dir), "--spec", str(spec_path),
                ])),
                0,
            )
            _, planned_state = god_mode.load_state(str(self.state_dir))
            contract = Path(planned_state["contract_path"])
            self.assertTrue(contract.exists())
            self.assertIn(str(contract), planned_state["cantieri"][0]["read_paths"])
            self.assertIn(str(contract), planned_state["cantieri"][1]["read_paths"])

            self.assertEqual(
                god_mode.cmd_spawn(god_mode.build_parser().parse_args([
                    "spawn", "--state-dir", str(self.state_dir),
                ])),
                0,
            )
            _, spawned_state = god_mode.load_state(str(self.state_dir))
            ui_chat = spawned_state["cantieri"][0]["chat_id"]
            api_chat = spawned_state["cantieri"][1]["chat_id"]
            self.assertTrue(ui_chat and api_chat)

            # Rollover UI chat preserving exact detected model from transcript
            self._write_transcript(ui_chat, compactions=2, input_tokens=150_000, model="custom-pro-v2")
            self.assertEqual(
                god_mode.cmd_rollover(god_mode.build_parser().parse_args([
                    "rollover", "--state-dir", str(self.state_dir), "--cantiere", "ui", "--reason", "test rollover",
                ])),
                0,
            )
            _, rolled_state = god_mode.load_state(str(self.state_dir))
            new_ui_chat = rolled_state["cantieri"][0]["chat_id"]
            self.assertNotEqual(new_ui_chat, ui_chat)
            self.assertEqual(rolled_state["cantieri"][0]["generation"], 2)
            self.assertEqual(rolled_state["cantieri"][0]["model"], "custom-pro-v2")
            self.assertTrue(rpc.conversations[ui_chat]["annotations"]["archived"])

            # Spawn grandchild under backend child, verify depth circuit breaker
            os.environ["ANTIGRAVITY_CONVERSATION_ID"] = api_chat
            self.assertEqual(
                god_mode.cmd_spawn_child(god_mode.build_parser().parse_args([
                    "spawn-child", "--parent", api_chat, "--title", "Write API tests", "--domain", "qa_testing",
                ])),
                0,
            )
            reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
            qa_chat = reg["nodes"][api_chat]["children_ids"][0]
            with self.assertRaises(ValueError):
                god_mode.cmd_spawn_child(god_mode.build_parser().parse_args([
                    "spawn-child", "--parent", qa_chat, "--title", "Too deep", "--domain", "docs_copy",
                ]))

            # Complete all coding workstreams and verify integration gate
            for cid in (new_ui_chat, api_chat, qa_chat):
                god_mode.cmd_done(god_mode.build_parser().parse_args([
                    "done", "--chat-id", cid, "--summary", "Finished cleanly",
                ]))

            # Active links should report no other active chats once children are archived
            self.assertEqual(
                god_mode.cmd_active_links(god_mode.build_parser().parse_args([
                    "active-links", "--chat-id", orch_id, "--live-titles",
                ])),
                0,
            )

            self.assertEqual(
                god_mode.cmd_verify_integration(god_mode.build_parser().parse_args([
                    "verify-integration", "--root-id", orch_id, "--note", "all tests green",
                ])),
                0,
            )

            # Close tree & archive immediately
            res_close = reg_lib.close_tree_in_registry(orch_id, archive_now=True)
            self.assertTrue(res_close["closed"])
            self.assertTrue(res_close["archive_path"] and os.path.exists(res_close["archive_path"]))

    def test_03_hook_guardrails_locks_bridge_and_alerts(self):
        orch_id = _new_id("orch")
        child_id = _new_id("child")
        child2_id = _new_id("child2")
        stranger_id = _new_id("stranger")
        proj_id = _new_id("proj")

        child_handover = self.state_dir / "HANDOVER_1_fe.md"
        child_handover.write_text("# Handover\nWork on frontend components.\n", encoding="utf-8")

        reg = {
            "version": "2.1",
            "trees": {
                orch_id: {
                    "root_chat_id": orch_id,
                    "active_regia_id": orch_id,
                    "matrioska_id": "gm-test",
                    "group_id": "gm-test",
                    "project_title": "Hook Guard Test",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "state_dir": str(self.state_dir),
                    "status": "ACTIVE",
                    "soft_compacts": 2,
                    "max_compacts": 3,
                    "integration_verified_at": None,
                    "locks": {},
                }
            },
            "nodes": {
                orch_id: {
                    "chat_id": orch_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": None,
                    "children_ids": [child_id, child2_id],
                    "depth": 0,
                    "role": "regia",
                    "slug": "regia",
                    "domain": "custom",
                    "title": "[GM | Hook Guard] Orchestrator - Main",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "owned_paths": [],
                    "status": "ACTIVE",
                },
                child_id: {
                    "chat_id": child_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "fe",
                    "domain": "frontend",
                    "title": "[GM | Hook Guard > Frontend] UI",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "owned_paths": [str(self.workspace_dir / "frontend")],
                    "handover_path": str(child_handover),
                    "status": "ACTIVE",
                },
                child2_id: {
                    "chat_id": child2_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "be",
                    "domain": "backend",
                    "title": "[GM | Hook Guard > Backend] API",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "owned_paths": [str(self.workspace_dir / "backend")],
                    "status": "ACTIVE",
                },
            },
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # Stranger fast-path
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": stranger_id,
                "toolCall": {"name": "write_file", "args": {"Path": "/etc/passwd"}},
            })["decision"],
            "allow",
        )

        # Child allowed inside owned_paths, artifactDir, handover
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "artifactDirectoryPath": str(self.tmp_path / "artifacts"),
                "toolCall": {"name": "write_file", "args": {"Path": str(self.workspace_dir / "frontend" / "App.tsx")}},
            })["decision"],
            "allow",
        )
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "toolCall": {"name": "write_file", "args": {"Path": str(child_handover)}},
            })["decision"],
            "allow",
        )

        # Child denied outside owned_paths, on .env.local, and on root package.json
        for bad_path in (
            str(self.workspace_dir / "backend" / "app.py"),
            str(self.workspace_dir / "frontend" / ".env.local"),
            str(self.workspace_dir / "package.json"),
        ):
            res = god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "toolCall": {"name": "write_file", "args": {"Path": bad_path}},
            })
            self.assertEqual(res["decision"], "deny", f"Expected deny for {bad_path}")

        # Child shell command rules
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m 'bad'"}},
            })["decision"],
            "deny",
        )
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "cwd": str(self.workspace_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo hi > backend/leak.txt"}},
            })["decision"],
            "deny",
        )
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "cwd": str(self.workspace_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "ls -la 2>&1 > /dev/null"}},
            })["decision"],
            "allow",
        )
        status_cmd = f"python3 {SCRIPTS_DIR / 'update_status_bar.py'} --out {self.brain_dir / child_id / 'stato_5_voci.html'}"
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "toolCall": {"name": "run_command", "args": {"CommandLine": status_cmd}},
            })["decision"],
            "allow",
        )
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "toolCall": {"name": "run_command", "args": {"CommandLine": f"{status_cmd}; git push"}},
            })["decision"],
            "deny",
        )

        # Resource lock contention & heartbeat
        reg_lib.manage_resource_lock(orch_id, "browser", "acquire", child_id, title="UI")
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child2_id,
                "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "browser"}},
            })["decision"],
            "deny",
        )
        god_mode_hook.handle_post_tool_use({"conversationId": child_id, "toolCall": {"name": "browser_click", "args": {}}})
        reg_lib.manage_resource_lock(orch_id, "browser", "force_unlock", "manual")
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child2_id,
                "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "browser"}},
            })["decision"],
            "allow",
        )

        # Orchestrator integration gate
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": orch_id,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m 'early'"}},
            })["decision"],
            "deny",
        )
        for cid in (child_id, child2_id):
            god_mode.cmd_done(god_mode.build_parser().parse_args(["done", "--chat-id", cid, "--no-archive"]))
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": orch_id,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m 'unverified'"}},
            })["decision"],
            "deny",
        )
        god_mode.cmd_verify_integration(god_mode.build_parser().parse_args(["verify-integration", "--root-id", orch_id]))
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": orch_id,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m 'verified'"}},
            })["decision"],
            "allow",
        )
        # Modifying a repo file in Orchestrator invalidates verification
        god_mode_hook.handle_post_tool_use({
            "conversationId": orch_id,
            "toolCall": {"name": "edit_file", "args": {"Path": str(self.workspace_dir / "README.md")}},
        })
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": orch_id,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m 'stale'"}},
            })["decision"],
            "deny",
        )

        # Stop hook detects CAPTCHA blocker & PreInvocation auto-ACKs on user reply
        child2_tr = self._write_transcript(child2_id, last_text="Blocked by CAPTCHA_REQUIRED on login screen.")
        reg_lib.update_json_locked(
            reg_lib.REGISTRY_PATH,
            reg_lib.empty_registry(),
            lambda cur: (cur["nodes"][child2_id].update({"status": "ACTIVE"}), cur)[1],
        )
        god_mode_hook.handle_stop({"conversationId": child2_id, "transcriptPath": child2_tr})
        reg_after_stop = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        self.assertEqual(reg_after_stop["nodes"][child2_id]["status"], "WAITING_HUMAN")

        pre_orch = god_mode_hook.handle_pre_invocation({"conversationId": orch_id})
        sys_msgs = "\n".join(s["systemMessage"]["systemMessage"] for s in pre_orch.get("injectSteps", []))
        self.assertIn(f"conversation://{child2_id}", sys_msgs)

        god_mode_hook.handle_pre_invocation({
            "conversationId": child2_id,
            "invocationNum": 1,
            "lastUserInput": "I solved it",
            "transcriptPath": child2_tr,
        })
        reg_after_ack = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        self.assertEqual(reg_after_ack["nodes"][child2_id]["status"], "ACTIVE")

        # Kill switch disables hooks immediately
        god_mode.cmd_disable(god_mode.build_parser().parse_args(["disable", "--reason", "test"]))
        self.assertTrue(god_mode_hook._is_disabled_fast())
        god_mode.cmd_enable(god_mode.build_parser().parse_args(["enable"]))
        self.assertFalse(god_mode_hook._is_disabled_fast())

    def test_04_status_bar_rendering_and_compaction_tracking(self):
        chat_id = _new_id("sb")
        self._write_transcript(chat_id, compactions=1, input_tokens=260_000)
        out_html = self.brain_dir / chat_id / "stato_5_voci.html"

        res = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "update_status_bar.py"),
                "--out", str(out_html),
                "--repo", str(self.workspace_dir),
                "--locale", "OK",
                "--git", "OK",
                "--build", "OK",
                "--live", "ATTESA",
                "--argomento", "OK",
                "--lang", "en",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(res.stdout)
        self.assertEqual(data["compactions"], 1)
        self.assertEqual(data["lang"], "en")
        html_txt = out_html.read_text(encoding="utf-8")
        self.assertNotIn("\n\n", html_txt)
        self.assertIn("LOCAL OK", html_txt)
        self.assertIn("Compact 1/3", html_txt)
        self.assertIn("Memory ", html_txt)

    def test_05_security_audit_catches_leaks_and_passes_clean_repo(self):
        dirty_dir = self.tmp_path / "dirty_repo"
        dirty_dir.mkdir()
        fake_tok = "ghp_" + ("1234567890" * 3)
        (dirty_dir / "leak.py").write_text(
            f"secret = '{fake_tok}'\n"
            "brand = 'forbidden_private_token'\n",
            encoding="utf-8",
        )
        dirty_report = security_audit.run_audit(dirty_dir, extra_terms=["forbidden_private_token"])
        self.assertEqual(dirty_report["status"], "FAIL")
        rules = {f["rule"] for f in dirty_report["findings"]}
        self.assertIn("github_token", rules)
        self.assertIn("extra_forbidden_term", rules)

        clean_report = security_audit.run_audit(REPO_ROOT)
        self.assertEqual(clean_report["status"], "PASS", f"Findings: {clean_report['findings']}")

    def test_06_english_workstreams_spec_and_cli_alias(self):
        spec = {
            "project": "demo_app",
            "workstreams": [
                {
                    "id": "backend",
                    "domain": "backend",
                    "title": "Core API",
                    "owned_paths": [str(self.workspace_dir / "src" / "api")],
                    "goal": "Implement REST endpoints and request validation.",
                },
                {
                    "id": "frontend",
                    "domain": "frontend",
                    "title": "Web Dashboard",
                    "owned_paths": [str(self.workspace_dir / "src" / "ui")],
                    "goal": "Build UI views consuming the Core API.",
                },
            ],
        }
        validated = god_mode.validate_spec(spec, workspace_path=str(self.workspace_dir), check_global_reg=False)
        self.assertEqual([w["slug"] for w in validated], ["backend", "frontend"])
        self.assertEqual(validated[0]["first_step"], "Implement REST endpoints and request validation.")

        parser = god_mode.build_parser()
        a_new = parser.parse_args(["rollover", "--state-dir", str(self.state_dir), "--workstream", "frontend"])
        a_old = parser.parse_args(["rollover", "--state-dir", str(self.state_dir), "--cantiere", "frontend"])
        self.assertEqual(a_new.workstream, "frontend")
        self.assertEqual(a_old.workstream, "frontend")
        s_new = parser.parse_args(["spawn", "--state-dir", str(self.state_dir), "--workstream", "backend"])
        s_old = parser.parse_args(["spawn", "--state-dir", str(self.state_dir), "--cantiere", "backend"])
        self.assertEqual(s_new.workstream, "backend")
        self.assertEqual(s_old.workstream, "backend")

    def test_07_v1_1_naming_tags_relative_owned_paths_and_no_broken_button(self):
        # 1. Verify v2.1 unified sidebar title format (EN), annotations.tags searchability, and legacy recognition
        t_orch = reg_lib.format_chat_title(
            "Demo App", "regia", "custom", "Main Plan",
            project_tag="DemoApp", seq_label="*0", date_code="261130",
        )
        self.assertEqual(t_orch, "ORCH | Demo App — Main Plan")

        t_child = reg_lib.format_chat_title(
            "Demo App", "figlio", "frontend", "Settings UI",
            project_tag="DemoApp", seq_label="*1", date_code="261130",
        )
        self.assertEqual(t_child, "Dept 1 | Demo App — Settings UI")

        t_cross = reg_lib.format_chat_title(
            "Demo App", "figlio", "design_media", "Promo Video",
            cross_project_name="Brand Hub",
            project_tag="DemoApp", seq_label="*2", date_code="261130",
        )
        self.assertEqual(t_cross, "Dept 2 | Demo App>Brand Hub — Promo Video")

        t_roll = reg_lib.format_chat_title(
            "Demo App", "figlio", "marketing", "Launch Plan",
            generation=2, project_tag="DemoApp", seq_label="*3", date_code="261201",
        )
        self.assertEqual(t_roll, "Dept 3 | Demo App — Launch Plan (P2)")

        t_sub = reg_lib.format_chat_title(
            "Demo App", "nipote", "qa_testing", "Smoke Suite",
            project_tag="DemoApp", seq_label="*2.1", date_code="261201",
        )
        self.assertEqual(t_sub, "Dept 2.1 | Demo App — Smoke Suite")

        # Legacy [GM | ...] and v1.4 titles are still recognized and cleanly re-formatted to v2.1 without double prefixes
        parsed_leg = reg_lib.parse_chat_title("[GM | DemoApp | CHILD *3 R2 | Marketing | 261201] Launch Plan")
        self.assertTrue(parsed_leg["is_god_mode"])
        self.assertEqual(parsed_leg["format_version"], "legacy_v1_1")
        self.assertEqual(parsed_leg["project_tag"], "DemoApp")
        self.assertEqual(parsed_leg["seq_label"], "*3")
        self.assertEqual(parsed_leg["generation"], 2)
        self.assertEqual(parsed_leg["topic"], "Launch Plan")
        self.assertEqual(
            reg_lib.format_chat_title("Demo App", "regia", "custom", "*0 DemoApp — Orch Main Plan", generation=2),
            "ORCH | Demo App — Main Plan (P2)",
        )

        tags = reg_lib.format_chat_tags(
            "gm-1234", "Demo App", "figlio", "marketing", "launch",
            generation=2, project_tag="DemoApp", seq_label="*3", date_code="261201",
        )
        self.assertIn("gm", tags)
        self.assertIn("tag:DemoApp", tags)
        self.assertIn("role:figlio", tags)
        self.assertIn("domain:marketing", tags)
        self.assertIn("seq:3", tags)
        self.assertIn("date:261201", tags)

        # 2. Verify business domains are built-in
        for dom in ("marketing", "sales", "operations", "logistics"):
            self.assertIn(dom, reg_lib.VALID_DOMAINS)

        # 3. Verify relative owned_paths are allowed by PreToolUse hook even when process cwd != workspace_path
        orch_id = _new_id("orch")
        rel_child_id = _new_id("relchild")
        proj_id = _new_id("proj")
        (self.workspace_dir / "frontend" / "components").mkdir(parents=True, exist_ok=True)
        reg = {
            "version": "2.2",
            "trees": {
                orch_id: {
                    "root_chat_id": orch_id,
                    "active_regia_id": orch_id,
                    "project_title": "Rel Path Test",
                    "project_tag": "RelPath",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "status": "ACTIVE",
                    "soft_compacts": 2,
                    "max_compacts": 3,
                    "locks": {},
                }
            },
            "nodes": {
                orch_id: {
                    "chat_id": orch_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": None,
                    "children_ids": [rel_child_id],
                    "depth": 0,
                    "role": "regia",
                    "slug": "regia",
                    "domain": "custom",
                    "title": "[GM | RelPath | ORCH *0 | 261130] Main",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "owned_paths": [],
                    "status": "ACTIVE",
                },
                rel_child_id: {
                    "chat_id": rel_child_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "fe",
                    "domain": "frontend",
                    "title": "[GM | RelPath | CHILD *1 | Frontend | 261130] UI",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "owned_paths": ["frontend/components", "frontend/App.tsx"],
                    "status": "WAITING_HUMAN",
                    "needs_human": {"code": "ACTION_REQUIRED", "reason": "Need user check", "ack": False},
                },
            },
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # Allowed relative file and directory match
        for ok_p in (
            str(self.workspace_dir / "frontend" / "App.tsx"),
            str(self.workspace_dir / "frontend" / "components" / "Modal.tsx"),
        ):
            res = god_mode_hook.handle_pre_tool_use({
                "conversationId": rel_child_id,
                "cwd": "/",
                "toolCall": {"name": "edit_file", "args": {"Path": ok_p}},
            })
            self.assertEqual(res["decision"], "allow", f"Expected allow for relative owned path {ok_p}")

        # Denied outside relative owned_paths
        deny_res = god_mode_hook.handle_pre_tool_use({
            "conversationId": rel_child_id,
            "cwd": "/",
            "toolCall": {"name": "edit_file", "args": {"Path": str(self.workspace_dir / "backend" / "server.py")}},
        })
        self.assertEqual(deny_res["decision"], "deny")

        # 4. Verify PreInvocation uses minimal status emoji + native Markdown link, and status bar has NO broken conversation:// anchor
        pre_orch = god_mode_hook.handle_pre_invocation({"conversationId": orch_id})
        sys_msgs = "\n".join(s["systemMessage"]["systemMessage"] for s in pre_orch.get("injectSteps", []))
        self.assertIn(f"🟡 [[GM | RelPath | CHILD *1 | Frontend | 261130] UI](conversation://{rel_child_id})", sys_msgs)

        out_html = self.brain_dir / orch_id / "stato_5_voci.html"
        subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "update_status_bar.py"),
                "--out", str(out_html),
                "--chat_id", orch_id,
                "--repo", str(self.workspace_dir),
                "--locale", "OK",
                "--git", "OK",
                "--build", "OK",
                "--live", "ATTESA",
                "--argomento", "OK",
                "--lang", "en",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        bar_html = out_html.read_text(encoding="utf-8")
        self.assertNotIn("href=\"conversation://", bar_html)
        self.assertIn("Link in chat below", bar_html)
        self.assertIn("🟡", bar_html)

    def test_08_relative_owned_paths_shell_cd_and_handover_realpath(self):
        orch_id = _new_id("orch")
        child_id = _new_id("child")
        proj_id = _new_id("proj")
        (self.workspace_dir / "frontend" / "components").mkdir(parents=True, exist_ok=True)
        (self.workspace_dir / "backend" / "services").mkdir(parents=True, exist_ok=True)
        handover_p = self.state_dir / "HANDOVER_1_fe.md"
        handover_p.write_text("# Handover\n" + "x" * 100, encoding="utf-8")

        reg = {
            "version": "2.2",
            "trees": {
                orch_id: {
                    "root_chat_id": orch_id,
                    "active_regia_id": orch_id,
                    "project_title": "Shell Rel Test",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "status": "ACTIVE",
                    "soft_compacts": 2,
                    "max_compacts": 3,
                    "locks": {},
                }
            },
            "nodes": {
                child_id: {
                    "chat_id": child_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "fe",
                    "domain": "frontend",
                    "title": "[GM | ShellRel | CHILD *1 | Frontend | 261130] UI",
                    "project_id": proj_id,
                    "workspace_path": "",  # intentionally empty to test tree workspace_path fallback
                    "handover_path": str(handover_p),
                    "owned_paths": ["frontend/components"],
                    "status": "ACTIVE",
                }
            },
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # Shell redirect after `cd frontend` inside relative owned_paths -> allow
        res_allow_cd = god_mode_hook.handle_pre_tool_use({
            "conversationId": child_id,
            "cwd": str(self.workspace_dir),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "cd frontend && echo ok > components/Button.tsx"}},
        })
        self.assertEqual(res_allow_cd["decision"], "allow")

        # Shell redirect after `cd backend` outside relative owned_paths -> deny
        res_deny_cd = god_mode_hook.handle_pre_tool_use({
            "conversationId": child_id,
            "cwd": str(self.workspace_dir),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "cd backend && echo bad > services/api.py"}},
        })
        self.assertEqual(res_deny_cd["decision"], "deny")

        # Writing to handover_path via realpath -> allow
        res_handover = god_mode_hook.handle_pre_tool_use({
            "conversationId": child_id,
            "cwd": "/",
            "toolCall": {"name": "write_file", "args": {"Path": os.path.realpath(str(handover_p))}},
        })
        self.assertEqual(res_handover["decision"], "allow")

    def test_09_project_id_alignment_sandbox_bridge_spool_and_rollover_reanchor(self):
        orch_id = _new_id("orch")
        real_pid = _new_id("realproj")
        stale_pid = _new_id("staleproj")

        # Pre-seed stale projects_map entry pointing workspace_dir to stale_pid
        reg_lib.register_project_workspace([str(self.workspace_dir)], stale_pid, "StaleMap")

        # 1. cmd_init must preserve real ANTIGRAVITY_PROJECT_ID even if --project-id passes stale_pid
        os.environ["ANTIGRAVITY_CONVERSATION_ID"] = orch_id
        os.environ["ANTIGRAVITY_PROJECT_ID"] = real_pid
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            god_mode.main_args = None
            parser = god_mode.build_parser()
            args = parser.parse_args([
                "init",
                "--state-dir", str(self.state_dir),
                "--project-title", "Aligned App",
                "--orchestrator-id", orch_id,
                "--project-id", stale_pid,
                "--workspace", str(self.workspace_dir),
            ])
            god_mode.cmd_init(args)
        init_out = json.loads(buf.getvalue())
        self.assertEqual(init_out["project_id"], real_pid)
        self.assertIn("project_id_warning", init_out)

        # 2. cmd_plan with target_workspace == workspace_dir must keep real_pid (never stale projects_map)
        spec_path = self.state_dir / "spec.json"
        spec_path.write_text(json.dumps({
            "cantieri": [
                {
                    "slug": "api_srv",
                    "domain": "backend",
                    "title": "API Service",
                    "owned_paths": ["backend/api.py"],
                    "target_workspace": str(self.workspace_dir),
                    "first_step": "Build API",
                }
            ]
        }), encoding="utf-8")
        with mock.patch("sys.stdout", io.StringIO()):
            god_mode.cmd_plan(parser.parse_args(["plan", "--state-dir", str(self.state_dir), "--spec", str(spec_path)]))
        _, state = god_mode.load_state(str(self.state_dir))
        self.assertEqual(state["cantieri"][0]["target_project_id"], real_pid)

        # 3. Simulate a legacy misaligned child stuck on stale_pid and verify rollover --align-project re-anchors R2 to real_pid
        legacy_child_id = _new_id("oldchild")
        state["project_id"] = stale_pid
        state["cantieri"][0]["chat_id"] = legacy_child_id
        state["cantieri"][0]["target_project_id"] = stale_pid
        god_mode.save_json_atomic(str(self.state_dir / "GOD_MODE_STATE.json"), state)
        god_mode._sync_tree_into_global_registry(state)

        captured_create_payloads = []

        def fake_conv_service(method, payload):
            if method == "GetConversation":
                return {"conversation": {"id": orch_id, "metadata": {"projectId": real_pid}}}
            if method == "CreateConversation":
                captured_create_payloads.append(payload)
                return {"conversation": {"id": _new_id("newchild")}}
            return {}

        buf_roll = io.StringIO()
        with mock.patch.object(god_mode, "call_conversation_service", side_effect=fake_conv_service), mock.patch("sys.stdout", buf_roll):
            god_mode.cmd_rollover(parser.parse_args([
                "rollover",
                "--state-dir", str(self.state_dir),
                "--workstream", "api_srv",
                "--align-project",
                "--reason", "Re-anchor projectId",
            ]))
        roll_out = json.loads(buf_roll.getvalue())
        self.assertEqual(roll_out["project_id"], real_pid)
        self.assertEqual(captured_create_payloads[0]["projectId"], real_pid)

        # 4. Simulate sandbox PermissionError on primary BRIDGE_INBOX_DIR -> fallback spool + hook PreInvocation delivery
        orig_makedirs = os.makedirs

        def selective_makedirs(path, *a, **kw):
            if str(path).startswith(str(reg_lib.BRIDGE_INBOX_DIR)):
                raise PermissionError("Simulated sandbox denial")
            return orig_makedirs(path, *a, **kw)

        cross_target = _new_id("crosschat")
        with mock.patch("os.makedirs", side_effect=selective_makedirs):
            msg = reg_lib.write_bridge_message(
                from_chat_id=orch_id,
                from_project_id=real_pid,
                to_chat_id=cross_target,
                to_project_id=stale_pid,
                kind="DISPATCH",
                summary="Wake up from sandbox bridge",
            )
        self.assertEqual(msg["storage"], "temp_sandbox_spool")

        # Hook PreInvocation must pick up the fallback spool message even without registry membership
        pre_cross = god_mode_hook.handle_pre_invocation({"conversationId": cross_target})
        injected = "\n".join(s["systemMessage"]["systemMessage"] for s in pre_cross.get("injectSteps", []))
        self.assertIn("Wake up from sandbox bridge", injected)

        # 5. cmd_bridge_send on cross-project target reports wakeup_required=True and clickable wakeup_link
        buf_bs = io.StringIO()
        with mock.patch("sys.stdout", buf_bs):
            god_mode.cmd_bridge_send(parser.parse_args([
                "bridge-send",
                "--from", orch_id,
                "--to", cross_target,
                "--kind", "DISPATCH",
                "--summary", "Ping cross-project",
            ]))
        bs_out = json.loads(buf_bs.getvalue())
        self.assertTrue(bs_out["wakeup_required"])
        self.assertIn(f"(conversation://{cross_target})", bs_out["wakeup_link"])

    def test_10_snapshot_list_and_sha256_rollback_protects_runtime(self):
        fake_skill = self.tmp_path / "mock_skill"
        (fake_skill / "scripts").mkdir(parents=True, exist_ok=True)
        (fake_skill / "runtime").mkdir(parents=True, exist_ok=True)
        script_f = fake_skill / "scripts" / "core.py"
        doc_f = fake_skill / "SKILL.md"
        runtime_f = fake_skill / "runtime" / "registry.json"
        snaps_dir = self.tmp_path / "snapshots"

        script_f.write_text("VERSION = '1.0.0'\n", encoding="utf-8")
        doc_f.write_text("# Skill v1.0.0\n", encoding="utf-8")
        runtime_f.write_text('{"live_chat": "must_stay_intact"}\n', encoding="utf-8")

        snap = reg_lib.create_skill_snapshot(
            version="v1.0.0",
            note="Baseline before upgrade",
            source_dir=str(fake_skill),
            snapshots_dir=str(snaps_dir),
        )
        self.assertEqual(snap["status"], "SNAPSHOT_CREATED")
        self.assertEqual(snap["files_count"], 2)  # runtime/ excluded!

        snaps = reg_lib.list_skill_snapshots(snapshots_dir=str(snaps_dir))
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["version"], "v1.0.0")

        # Upgrade files and update live runtime state
        script_f.write_text("VERSION = '1.1.0-broken'\n", encoding="utf-8")
        runtime_f.write_text('{"live_chat": "updated_live_state"}\n', encoding="utf-8")

        # Dry-run rollback verifies SHA256 without overwriting
        dry = reg_lib.rollback_skill_snapshot("v1.0.0", apply=False, snapshots_dir=str(snaps_dir), target_dir=str(fake_skill))
        self.assertEqual(dry["status"], "DRY_RUN_OK")
        self.assertIn("1.1.0-broken", script_f.read_text(encoding="utf-8"))

        # Apply rollback restores code, creates automatic pre_rollback safety snapshot, and leaves runtime/ intact
        applied = reg_lib.rollback_skill_snapshot("v1.0.0", apply=True, snapshots_dir=str(snaps_dir), target_dir=str(fake_skill))
        self.assertEqual(applied["status"], "ROLLED_BACK")
        self.assertTrue(applied["runtime_untouched"])
        self.assertIsNotNone(applied["safety_snapshot"])
        self.assertEqual(script_f.read_text(encoding="utf-8"), "VERSION = '1.0.0'\n")
        self.assertEqual(runtime_f.read_text(encoding="utf-8"), '{"live_chat": "updated_live_state"}\n')

        # Tampering with a backed-up file must abort rollback on SHA256 mismatch
        manifest_path = Path(snap["manifest_path"])
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        Path(manifest["files"][0]["dst"]).write_text("CORRUPTED\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            reg_lib.rollback_skill_snapshot(snap["snapshot_id"], apply=True, snapshots_dir=str(snaps_dir), target_dir=str(fake_skill))

    def test_11_step0_code_detection_and_env_init_2tier_and_3tier_with_worktrees(self):
        parser = god_mode.build_parser()

        # Non-code marketing workspace should NOT prompt for env isolation on init
        mkt_ws = self.tmp_path / "mkt_ws"
        mkt_ws.mkdir()
        mkt_state = self.tmp_path / "mkt_state"
        orch_mkt = _new_id("orchmkt")
        os.environ["ANTIGRAVITY_CONVERSATION_ID"] = orch_mkt
        os.environ["ANTIGRAVITY_PROJECT_ID"] = _new_id("projmkt")
        buf_mkt = io.StringIO()
        with patch("sys.stdout", buf_mkt):
            god_mode.cmd_init(parser.parse_args([
                "init",
                "--state-dir", str(mkt_state),
                "--project-title", "Launch Campaign",
                "--project-type", "marketing_campaign",
                "--workspace", str(mkt_ws),
            ]))
        mkt_out = json.loads(buf_mkt.getvalue())
        self.assertFalse(mkt_out["environment_setup_required"])
        self.assertEqual(mkt_out["schema_version"], "1.2.0")

        # Git + software workspace triggers Step 0 detection on init and plan
        prod_repo = self.tmp_path / "prod_repo"
        prod_repo.mkdir()
        (prod_repo / "app.py").write_text("print('prod')\n", encoding="utf-8")
        dummy_email = "ci" + "@" + "example.invalid"
        subprocess.run(["git", "-C", str(prod_repo), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(prod_repo), "config", "user.name", "CI"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(prod_repo), "config", "user.email", dummy_email], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(prod_repo), "add", "app.py"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(prod_repo), "commit", "-m", "init"], check=True, capture_output=True)

        orch_code = _new_id("orchcode")
        os.environ["ANTIGRAVITY_CONVERSATION_ID"] = orch_code
        os.environ["ANTIGRAVITY_PROJECT_ID"] = _new_id("projcode")
        code_state = self.tmp_path / "code_state"
        buf_init = io.StringIO()
        with patch("sys.stdout", buf_init):
            god_mode.cmd_init(parser.parse_args([
                "init",
                "--state-dir", str(code_state),
                "--project-title", "Core App",
                "--project-type", "software_product",
                "--workspace", str(prod_repo),
            ]))
        init_out = json.loads(buf_init.getvalue())
        self.assertTrue(init_out["environment_setup_required"])
        self.assertEqual(init_out["recommended_mode"], "3-tier")
        self.assertIn("prompt_for_user", init_out)

        # env-init defaults to safe dry-run without touching state or creating worktrees
        dev_wt = self.tmp_path / "prod_repo_dev"
        stg_wt = self.tmp_path / "prod_repo_staging"
        buf_dry = io.StringIO()
        with patch("sys.stdout", buf_dry):
            god_mode.cmd_env_init(parser.parse_args([
                "env-init",
                "--state-dir", str(code_state),
                "--mode", "3-tier",
                "--dev-path", str(dev_wt),
                "--staging-path", str(stg_wt),
                "--prod-paths", str(prod_repo),
                "--dev-branch", "dev/v1.2.0",
                "--staging-branch", "staging/v1.2.0",
                "--create-worktrees",
            ]))
        dry_out = json.loads(buf_dry.getvalue())
        self.assertEqual(dry_out["status"], "DRY_RUN_OK")
        self.assertTrue(dry_out["dry_run"])
        self.assertFalse(dev_wt.exists())

        # env-init --apply creates real worktrees, updates state, registry, and 0_MAPPA_GOD_MODE.md
        buf_apply = io.StringIO()
        with patch("sys.stdout", buf_apply):
            god_mode.cmd_env_init(parser.parse_args([
                "env-init",
                "--state-dir", str(code_state),
                "--mode", "3-tier",
                "--dev-path", str(dev_wt),
                "--staging-path", str(stg_wt),
                "--prod-paths", str(prod_repo),
                "--dev-branch", "dev/v1.2.0",
                "--staging-branch", "staging/v1.2.0",
                "--create-worktrees",
                "--apply",
            ]))
        apply_out = json.loads(buf_apply.getvalue())
        self.assertEqual(apply_out["status"], "ENVIRONMENTS_CONFIGURED")
        self.assertTrue((dev_wt / "app.py").exists())
        self.assertTrue((stg_wt / "app.py").exists())
        map_txt = (code_state / "0_MAPPA_GOD_MODE.md").read_text(encoding="utf-8")
        self.assertIn("Environments & Production Lock", map_txt)
        self.assertIn("LOCKED", map_txt)

        # After env-init, cmd_plan marks environment_setup_required=False
        spec_p = code_state / "spec.json"
        spec_p.write_text(json.dumps({
            "workstreams": [{
                "id": "be",
                "domain": "backend",
                "title": "Dev work",
                "owned_paths": [str(dev_wt)],
                "first_step": "Edit app.py in dev",
            }]
        }), encoding="utf-8")
        buf_plan = io.StringIO()
        with patch("sys.stdout", buf_plan):
            god_mode.cmd_plan(parser.parse_args([
                "plan", "--state-dir", str(code_state), "--spec", str(spec_p),
            ]))
        plan_out = json.loads(buf_plan.getvalue())
        self.assertFalse(plan_out["environment_setup_required"])

        # env-status verifies Git branches and Production lock integrity
        buf_st = io.StringIO()
        with patch("sys.stdout", buf_st):
            god_mode.cmd_env_status(parser.parse_args(["env-status", "--state-dir", str(code_state)]))
        st_out = json.loads(buf_st.getvalue())
        self.assertTrue(st_out["configured"])
        self.assertEqual(st_out["mode"], "3-tier")
        self.assertTrue(st_out["prod_lock_integrity"]["lock_armed_in_registry"])
        self.assertEqual(st_out["dev"]["branch"], "dev/v1.2.0")
        self.assertEqual(st_out["staging"]["branch"], "staging/v1.2.0")

        # 2-tier mode works cleanly without staging_path
        state_2t = self.tmp_path / "state_2t"
        orch_2t = _new_id("orch2t")
        os.environ["ANTIGRAVITY_CONVERSATION_ID"] = orch_2t
        with patch("sys.stdout", io.StringIO()):
            god_mode.cmd_init(parser.parse_args([
                "init", "--state-dir", str(state_2t), "--project-title", "Two Tier",
                "--project-type", "software_product", "--workspace", str(prod_repo),
            ]))
        buf_2t = io.StringIO()
        with patch("sys.stdout", buf_2t):
            god_mode.cmd_env_init(parser.parse_args([
                "env-init", "--state-dir", str(state_2t), "--mode", "2-tier",
                "--dev-path", str(self.tmp_path / "two_dev"),
                "--prod-paths", str(prod_repo),
                "--apply",
            ]))
        out_2t = json.loads(buf_2t.getvalue())
        self.assertEqual(out_2t["environments"]["mode"], "2-tier")
        self.assertEqual(out_2t["environments"]["staging_path"], "")

    def test_12_prod_paths_lock_blocks_children_and_orchestrator_and_rejects_overlap(self):
        orch_id = _new_id("orch")
        child_id = _new_id("child")
        proj_id = _new_id("proj")
        dev_dir = self.tmp_path / "env_dev"
        prod_dir = self.tmp_path / "env_prod"
        live_skill_dir = self.tmp_path / "live_skill"
        (dev_dir / "scripts").mkdir(parents=True, exist_ok=True)
        (prod_dir / "scripts").mkdir(parents=True, exist_ok=True)
        (live_skill_dir / "scripts").mkdir(parents=True, exist_ok=True)
        (prod_dir / "app.py").write_text("PROD = True\n", encoding="utf-8")
        (live_skill_dir / "SKILL.md").write_text("# Live\n", encoding="utf-8")

        reg = {
            "version": "2.2",
            "trees": {
                orch_id: {
                    "root_chat_id": orch_id,
                    "active_regia_id": orch_id,
                    "schema_version": "1.2.0",
                    "project_title": "Prod Lock Test",
                    "project_id": proj_id,
                    "workspace_path": str(dev_dir),
                    "state_dir": str(self.state_dir),
                    "status": "ACTIVE",
                    "soft_compacts": 2,
                    "max_compacts": 3,
                    "prod_paths": [str(prod_dir), str(live_skill_dir)],
                    "environments": {
                        "mode": "3-tier",
                        "dev_path": str(dev_dir),
                        "staging_path": str(self.tmp_path / "env_staging"),
                        "prod_paths": [str(prod_dir), str(live_skill_dir)],
                        "prod_locked": True,
                    },
                    "locks": {},
                }
            },
            "nodes": {
                orch_id: {
                    "chat_id": orch_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": None,
                    "children_ids": [child_id],
                    "depth": 0,
                    "role": "regia",
                    "slug": "regia",
                    "domain": "custom",
                    "title": "[GM | Lock | ORCH *0 | 261130] Main",
                    "project_id": proj_id,
                    "workspace_path": str(dev_dir),
                    "owned_paths": [],
                    "status": "ACTIVE",
                },
                child_id: {
                    "chat_id": child_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "dev_be",
                    "domain": "backend",
                    "title": "[GM | Lock | CHILD *1 | Backend | 261130] Dev",
                    "project_id": proj_id,
                    "workspace_path": str(dev_dir),
                    "owned_paths": [str(dev_dir)],
                    "status": "ACTIVE",
                },
            },
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # v2.1.7: Child (*1) edits source in dev_dir ("allow"); non-Release Orchestrator (*0) edits contracts ("allow") but is denied on direct app source
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "toolCall": {"name": "write_file", "args": {"Path": str(dev_dir / "scripts" / "new.py")}},
            })["decision"],
            "allow",
        )
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": orch_id,
                "toolCall": {"name": "write_file", "args": {"Path": str(dev_dir / "CONTRACT_api.md")}},
            })["decision"],
            "allow",
        )
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": orch_id,
                "toolCall": {"name": "write_file", "args": {"Path": str(dev_dir / "scripts" / "new.py")}},
            })["decision"],
            "deny",
        )

        # write_file and edit_file to ANY prod_path are DENIED even for the Orchestrator itself!
        for actor in (orch_id, child_id):
            for tname in ("write_file", "edit_file"):
                for target in (prod_dir / "app.py", live_skill_dir / "SKILL.md"):
                    res = god_mode_hook.handle_pre_tool_use({
                        "conversationId": actor,
                        "toolCall": {"name": tname, "args": {"Path": str(target)}},
                    })
                    self.assertEqual(res["decision"], "deny", f"{actor} {tname} on {target} must be denied")
                    self.assertIn("promote", res["reason"])
                    self.assertIn(str(dev_dir), res["reason"])

        # Mutative run_command (redirects, cp, rm, mutative git, inline python -c) against prod_paths DENIED for BOTH Orchestrator & child
        bad_cmds = [
            (str(dev_dir), f"echo hack > {prod_dir / 'app.py'}"),
            (str(dev_dir), f"cp {dev_dir / 'x.py'} {prod_dir / 'app.py'}"),
            (str(dev_dir), f"rm {live_skill_dir / 'SKILL.md'}"),
            (str(prod_dir), "git commit -m 'direct prod commit'"),
            (str(dev_dir), f"git -C \"{prod_dir}\" reset --hard"),
            (str(dev_dir), f"python3 -c \"open('{prod_dir}/app.py', 'w').write('x')\""),
        ]
        for actor in (orch_id, child_id):
            for cmd_cwd, bad_cmd in bad_cmds:
                res = god_mode_hook.handle_pre_tool_use({
                    "conversationId": actor,
                    "cwd": cmd_cwd,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": bad_cmd}},
                })
                self.assertEqual(res["decision"], "deny", f"Expected deny for {actor}: {bad_cmd}")

        # Read-only commands in/on prod_paths remain allowed (and reading FROM prod into dev contract via cp is allowed for *0, while app_copy.py belongs to *1 child)
        for ro_cmd in (
            f"git -C {prod_dir} status",
            f"cat {prod_dir / 'app.py'}",
            f"cp {prod_dir / 'app.py'} {dev_dir / 'CONTRACT_prod_ref.md'}",
        ):
            res = god_mode_hook.handle_pre_tool_use({
                "conversationId": orch_id,
                "cwd": str(dev_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": ro_cmd}},
            })
            self.assertEqual(res["decision"], "allow", f"Expected allow for read-only cmd: {ro_cmd}")
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "cwd": str(dev_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": f"cp {prod_dir / 'app.py'} {dev_dir / 'app_copy.py'}"}},
            })["decision"],
            "allow",
        )

        # Sanctioned `god_mode.py promote --apply` denied from child, gated on coding child completion + verify-integration for Orchestrator
        promote_cmd = (
            f"python3 {SCRIPTS_DIR / 'god_mode.py'} promote "
            f"--source {dev_dir} --target {prod_dir} --version v1.2.0 --apply"
        )
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "cwd": str(dev_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": promote_cmd}},
            })["decision"],
            "deny",
        )
        res_open_child = god_mode_hook.handle_pre_tool_use({
            "conversationId": orch_id,
            "cwd": str(dev_dir),
            "toolCall": {"name": "run_command", "args": {"CommandLine": promote_cmd}},
        })
        self.assertEqual(res_open_child["decision"], "deny")
        self.assertIn("coding child chats are still open", res_open_child["reason"])

        reg["nodes"][child_id]["status"] = "DONE"
        reg["trees"][orch_id]["integration_verified_at"] = reg_lib.now_iso()
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": orch_id,
                "cwd": str(dev_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": promote_cmd}},
            })["decision"],
            "allow",
        )
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": child_id,
                "cwd": str(dev_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": promote_cmd}},
            })["decision"],
            "deny",
        )

        # Chained promote masquerade is still denied
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": orch_id,
                "cwd": str(dev_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": f"{promote_cmd}; rm {prod_dir / 'app.py'}"}},
            })["decision"],
            "deny",
        )

        # validate_spec and spawn-child must reject owned_paths pointing to or overlapping prod_paths
        with self.assertRaises(ValueError):
            god_mode.validate_spec(
                {"workstreams": [{"id": "bad", "domain": "backend", "title": "Bad", "owned_paths": [str(prod_dir / "scripts")]}]},
                workspace_path=str(dev_dir),
                check_global_reg=False,
                prod_paths=[str(prod_dir)],
            )
        with self.assertRaises(ValueError):
            god_mode.cmd_spawn_child(god_mode.build_parser().parse_args([
                "spawn-child", "--parent", orch_id, "--title", "Overlap Prod",
                "--domain", "backend", "--owned-paths", str(prod_dir / "scripts"),
            ]))

    def test_13_promote_dry_run_test_gate_apply_snapshot_and_rollback(self):
        parser = god_mode.build_parser()
        staging_dir = self.tmp_path / "staging_skill"
        sim_prod = self.tmp_path / "simulated_prod_skill"
        (staging_dir / "scripts").mkdir(parents=True, exist_ok=True)
        (staging_dir / "runtime").mkdir(parents=True, exist_ok=True)
        (staging_dir / "__pycache__").mkdir(parents=True, exist_ok=True)
        (sim_prod / "scripts").mkdir(parents=True, exist_ok=True)
        (sim_prod / "runtime").mkdir(parents=True, exist_ok=True)

        # Old prod files + live runtime/registry.json that MUST NEVER be touched
        (sim_prod / "SKILL.md").write_text("# Skill v1.1.0\n", encoding="utf-8")
        (sim_prod / "scripts" / "engine.py").write_text("VERSION = '1.1.0'\n", encoding="utf-8")
        live_reg_payload = '{"live_tree": "must_stay_untouched"}\n'
        (sim_prod / "runtime" / "registry.json").write_text(live_reg_payload, encoding="utf-8")

        # New staging files + excluded artifacts (.env, HANDOVER, GOD_MODE_STATE.json, runtime/, __pycache__)
        (staging_dir / "SKILL.md").write_text("# Skill v1.2.0\n", encoding="utf-8")
        (staging_dir / "scripts" / "engine.py").write_text("VERSION = '1.2.0'\n", encoding="utf-8")
        (staging_dir / "scripts" / "guard.py").write_text("LOCK = True\n", encoding="utf-8")
        (staging_dir / ".env.local").write_text("SECRET=never_promote\n", encoding="utf-8")
        (staging_dir / "HANDOVER_1_dev.md").write_text("# Handover\n", encoding="utf-8")
        (staging_dir / "GOD_MODE_STATE.json").write_text("{}\n", encoding="utf-8")
        (staging_dir / "runtime" / "registry.json").write_text('{"staging": true}\n', encoding="utf-8")
        (staging_dir / "__pycache__" / "engine.cpython-312.pyc").write_bytes(b"pyc")

        # 1. Dry-run executes gates and compares SHA256 without writing a single byte to target
        buf_dry = io.StringIO()
        with patch("sys.stdout", buf_dry):
            god_mode.cmd_promote(parser.parse_args([
                "promote",
                "--source", str(staging_dir),
                "--target", str(sim_prod),
                "--version", "v1.2.0",
                "--note", "Simulated prod dry-run",
                "--test-cmd", f"{sys.executable} -c \"print('tests ok')\"",
                "--audit-cmd", f"{sys.executable} -c \"print('audit ok')\"",
            ]))
        dry_out = json.loads(buf_dry.getvalue())
        self.assertEqual(dry_out["status"], "DRY_RUN_OK")
        self.assertTrue(dry_out["dry_run"])
        self.assertTrue(dry_out["gates_passed"])
        self.assertEqual(dry_out["summary"]["ADD"], 1)
        self.assertEqual(dry_out["summary"]["UPDATE"], 2)
        self.assertEqual((sim_prod / "scripts" / "engine.py").read_text(encoding="utf-8"), "VERSION = '1.1.0'\n")
        self.assertFalse((sim_prod / "scripts" / "guard.py").exists())

        # 2. Failed --test-cmd blocks promote --apply completely
        with self.assertRaises(RuntimeError):
            god_mode.cmd_promote(parser.parse_args([
                "promote",
                "--source", str(staging_dir),
                "--target", str(sim_prod),
                "--version", "v1.2.0",
                "--test-cmd", f"{sys.executable} -c \"import sys; sys.exit(1)\"",
                "--apply",
            ]))
        self.assertEqual((sim_prod / "scripts" / "engine.py").read_text(encoding="utf-8"), "VERSION = '1.1.0'\n")

        # 3. Successful promote --apply creates pre_promote_<v>_<ts> snapshot, copies atomically, verifies SHA256, logs release
        buf_apply = io.StringIO()
        with patch("sys.stdout", buf_apply):
            god_mode.cmd_promote(parser.parse_args([
                "promote",
                "--source", str(staging_dir),
                "--target", str(sim_prod),
                "--version", "v1.2.0",
                "--note", "Release v1.2.0 to simulated prod",
                "--test-cmd", f"{sys.executable} -c \"print('tests ok')\"",
                "--audit-cmd", f"{sys.executable} -c \"print('audit ok')\"",
                "--apply",
            ]))
        promo_out = json.loads(buf_apply.getvalue())
        self.assertEqual(promo_out["status"], "PROMOTED")
        self.assertTrue(promo_out["post_copy_verified"])
        snap_id = promo_out["snapshot"]["snapshot_id"]
        self.assertTrue(snap_id.startswith("pre_promote_v1.2.0_"))
        self.assertTrue((sim_prod / "runtime" / "snapshots" / snap_id / "MANIFEST.json").exists())
        self.assertEqual((sim_prod / "scripts" / "engine.py").read_text(encoding="utf-8"), "VERSION = '1.2.0'\n")
        self.assertEqual((sim_prod / "scripts" / "guard.py").read_text(encoding="utf-8"), "LOCK = True\n")
        self.assertEqual((sim_prod / "runtime" / "registry.json").read_text(encoding="utf-8"), live_reg_payload)
        self.assertFalse((sim_prod / ".env.local").exists())
        self.assertFalse((sim_prod / "HANDOVER_1_dev.md").exists())
        self.assertFalse((sim_prod / "GOD_MODE_STATE.json").exists())

        promo_log = sim_prod / "runtime" / "promotions_log.jsonl"
        self.assertTrue(promo_log.exists())
        log_records = [json.loads(ln) for ln in promo_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(log_records[-1]["version"], "v1.2.0")
        self.assertIn("rollback", promo_out["rollback_command"])

        # 4. Rollback using snapshot target_dir automatically (without passing target_dir explicitly!) restores v1.1.0 & keeps runtime/
        rb_res = reg_lib.rollback_skill_snapshot(
            snap_id,
            apply=True,
            snapshots_dir=str(sim_prod / "runtime" / "snapshots"),
        )
        self.assertEqual(rb_res["status"], "ROLLED_BACK")
        self.assertEqual(Path(rb_res["target_dir"]).resolve(), sim_prod.resolve())
        self.assertEqual((sim_prod / "scripts" / "engine.py").read_text(encoding="utf-8"), "VERSION = '1.1.0'\n")
        self.assertEqual((sim_prod / "SKILL.md").read_text(encoding="utf-8"), "# Skill v1.1.0\n")
        self.assertEqual((sim_prod / "runtime" / "registry.json").read_text(encoding="utf-8"), live_reg_payload)

        # 5. --files-manifest promotes only selected files and rejects forbidden paths
        manifest_ok = self.tmp_path / "manifest_ok.json"
        manifest_ok.write_text(json.dumps(["scripts/engine.py"]), encoding="utf-8")
        buf_man = io.StringIO()
        with patch("sys.stdout", buf_man):
            god_mode.cmd_promote(parser.parse_args([
                "promote",
                "--source", str(staging_dir),
                "--target", str(sim_prod),
                "--version", "v1.2.1",
                "--files-manifest", str(manifest_ok),
                "--apply",
            ]))
        man_out = json.loads(buf_man.getvalue())
        self.assertEqual(man_out["summary"]["total"], 1)
        self.assertEqual((sim_prod / "scripts" / "engine.py").read_text(encoding="utf-8"), "VERSION = '1.2.0'\n")
        self.assertEqual((sim_prod / "SKILL.md").read_text(encoding="utf-8"), "# Skill v1.1.0\n")

        manifest_bad = self.tmp_path / "manifest_bad.json"
        manifest_bad.write_text(json.dumps([".env.local"]), encoding="utf-8")
        with self.assertRaises(ValueError):
            god_mode.cmd_promote(parser.parse_args([
                "promote",
                "--source", str(staging_dir),
                "--target", str(sim_prod),
                "--version", "v1.2.2",
                "--files-manifest", str(manifest_bad),
            ]))

    def test_14_schema_version_pinning_preserves_legacy_trees(self):
        parser = god_mode.build_parser()
        legacy_state_dir = self.tmp_path / "legacy_state"
        legacy_state_dir.mkdir(parents=True, exist_ok=True)
        legacy_ws = self.tmp_path / "legacy_ws"
        legacy_ws.mkdir(parents=True, exist_ok=True)
        (legacy_ws / "main.py").write_text("print('legacy')\n", encoding="utf-8")

        legacy_orch = _new_id("legorch")
        legacy_child = _new_id("legchild")
        legacy_state = {
            "version": "2.2",
            "project_title": "Legacy Client",
            "project_tag": "LegacyClient",
            "project_type": "software_product",
            "next_seq": 2,
            "orchestrator_id": legacy_orch,
            "root_orchestrator_id": legacy_orch,
            "regia_formatted_title": "[GM | LegacyClient | REGIA *0 | 261129] Legacy Client",
            "regia_model": "pro",
            "project_id": _new_id("legproj"),
            "workspace_path": str(legacy_ws),
            "group_id": "gm-legacy01",
            "state_dir": str(legacy_state_dir),
            "soft_compacts": 2,
            "max_compacts": 3,
            "status": "ACTIVE",
            "previous_orchestrator_ids": [],
            "excluded_domains": [],
            "cantieri": [
                {
                    "index": 1,
                    "slug": "ui",
                    "domain": "frontend",
                    "title": "Legacy UI",
                    "model": "pro",
                    "owned_paths": [str(legacy_ws / "ui")],
                    "read_paths": [],
                    "skills": [],
                    "forbidden_domains": [],
                    "first_step": "Continue legacy UI",
                    "notes": "",
                    "chat_id": legacy_child,
                    "generation": 1,
                }
            ],
        }
        god_mode.save_json_atomic(str(legacy_state_dir / "GOD_MODE_STATE.json"), legacy_state)
        god_mode._sync_tree_into_global_registry(legacy_state)

        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        legacy_tree = reg["trees"][legacy_orch]
        self.assertEqual(reg_lib.get_schema_version(legacy_tree), "1.1.0")
        self.assertTrue(reg_lib.is_legacy_schema(legacy_tree))

        # Running cmd_plan on a legacy state without schema_version keeps 1.1.0 compatibility (no forced env prompt)
        spec_p = legacy_state_dir / "spec.json"
        spec_p.write_text(json.dumps({
            "cantieri": [{
                "slug": "ui",
                "domain": "frontend",
                "title": "Legacy UI",
                "owned_paths": [str(legacy_ws / "ui")],
                "first_step": "Continue legacy UI",
            }]
        }), encoding="utf-8")
        buf_plan = io.StringIO()
        with patch("sys.stdout", buf_plan):
            god_mode.cmd_plan(parser.parse_args([
                "plan", "--state-dir", str(legacy_state_dir), "--spec", str(spec_p),
            ]))
        plan_out = json.loads(buf_plan.getvalue())
        self.assertEqual(plan_out["schema_version"], "1.1.0")
        self.assertFalse(plan_out["environment_setup_required"])

        # Re-syncing keeps legacy tree pinned at 1.1.0 (not overwritten to 1.2.0)
        _, reloaded = god_mode.load_state(str(legacy_state_dir))
        god_mode._sync_tree_into_global_registry(reloaded)
        reg2 = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        self.assertEqual(reg_lib.get_schema_version(reg2["trees"][legacy_orch]), "1.1.0")

    def test_15_backlog_v1_1_1_bridge_inheritance_waiting_human_and_sandbox_alert_spool(self):
        parser = god_mode.build_parser()
        orch_r1 = _new_id("orch_r1")
        child_wait = _new_id("child_wait")
        child_done = _new_id("child_done")
        proj_id = _new_id("proj")

        os.environ["ANTIGRAVITY_CONVERSATION_ID"] = orch_r1
        os.environ["ANTIGRAVITY_PROJECT_ID"] = proj_id
        with patch("sys.stdout", io.StringIO()):
            god_mode.cmd_init(parser.parse_args([
                "init",
                "--state-dir", str(self.state_dir),
                "--project-title", "MultiGen Tree",
                "--orchestrator-id", orch_r1,
                "--project-id", proj_id,
                "--workspace", str(self.workspace_dir),
            ]))

        spec_p = self.state_dir / "spec.json"
        spec_p.write_text(json.dumps({
            "workstreams": [
                {"id": "ops_wait", "domain": "operations", "title": "Ops Check", "owned_paths": [str(self.workspace_dir / "frontend")]},
                {"id": "be_work", "domain": "backend", "title": "Backend API", "owned_paths": [str(self.workspace_dir / "backend")]},
            ]
        }), encoding="utf-8")
        with patch("sys.stdout", io.StringIO()):
            god_mode.cmd_plan(parser.parse_args(["plan", "--state-dir", str(self.state_dir), "--spec", str(spec_p)]))

        rpc = _MockConversationRPC()
        with patch.object(god_mode, "call_conversation_service", side_effect=rpc.call):
            with patch("sys.stdout", io.StringIO()):
                god_mode.cmd_spawn(parser.parse_args(["spawn", "--state-dir", str(self.state_dir)]))
            _, st1 = god_mode.load_state(str(self.state_dir))
            child_wait = st1["cantieri"][0]["chat_id"]
            child_done = st1["cantieri"][1]["chat_id"]

            # 1. Sandbox-safe `god_mode.py alert`: simulate PermissionError on REGISTRY_PATH -> 0700 spool -> drained by PreInvocation
            orig_locked = reg_lib.update_json_locked

            def fail_reg_lock(path, *a, **kw):
                if os.path.abspath(path) == os.path.abspath(reg_lib.REGISTRY_PATH):
                    raise PermissionError("Simulated sandbox denial on registry.json")
                return orig_locked(path, *a, **kw)

            buf_alert = io.StringIO()
            with patch.object(reg_lib, "update_json_locked", side_effect=fail_reg_lock), patch("sys.stdout", buf_alert):
                god_mode.cmd_alert(parser.parse_args([
                    "alert", "--chat-id", child_wait, "--code", "ACTION_REQUIRED",
                    "--reason", "Waiting for human approval in sandbox", "--no-notify",
                ]))
            alert_out = json.loads(buf_alert.getvalue())
            self.assertEqual(alert_out["storage"], "temp_sandbox_spool")
            self.assertTrue(os.path.exists(alert_out["spool_path"]))
            if os.name != "nt":
                self.assertEqual(os.stat(reg_lib.ALERT_FALLBACK_SPOOL_DIR).st_mode & 0o777, 0o700)

            # Hook PreInvocation on Orchestrator drains alert spool and surfaces WAITING_HUMAN link
            pre_r1 = god_mode_hook.handle_pre_invocation({"conversationId": orch_r1})
            sys_r1 = "\n".join(s["systemMessage"]["systemMessage"] for s in pre_r1.get("injectSteps", []))
            self.assertIn(f"conversation://{child_wait}", sys_r1)
            reg_drained = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
            self.assertEqual(reg_drained["nodes"][child_wait]["status"], "WAITING_HUMAN")

            # 2. Send an unread bridge message to R1 BEFORE rollover R1 -> R2 -> R3
            reg_lib.write_bridge_message(
                from_chat_id=child_done,
                from_project_id=proj_id,
                to_chat_id=orch_r1,
                to_project_id=proj_id,
                kind="REPORT",
                summary="Unread critical report from R1 era",
            )

            # Roll over Orchestrator R1 -> R2 -> R3
            handover_orch = self.state_dir / "HANDOVER_0_orchestrator.md"
            handover_orch.write_text("# Orchestrator Handover\n" + ("Continue coordination across rollovers. " * 4), encoding="utf-8")

            buf_r2 = io.StringIO()
            with patch("sys.stdout", buf_r2):
                god_mode.cmd_rollover(parser.parse_args(["rollover", "--state-dir", str(self.state_dir), "--self", "--reason", "R2"]))
            r2_out = json.loads(buf_r2.getvalue())
            orch_r2 = r2_out["new_chat_id"]
            self.assertEqual(r2_out["migrated_bridge_messages"], 1)

            buf_r3 = io.StringIO()
            with patch("sys.stdout", buf_r3):
                god_mode.cmd_rollover(parser.parse_args(["rollover", "--state-dir", str(self.state_dir), "--self", "--reason", "R3"]))
            r3_out = json.loads(buf_r3.getvalue())
            orch_r3 = r3_out["new_chat_id"]
            self.assertEqual(r3_out["migrated_bridge_messages"], 1)

            # New R3 Orchestrator receives the migrated unread message on SessionStart/PreInvocation!
            pre_r3 = god_mode_hook.handle_pre_invocation({"conversationId": orch_r3})
            sys_r3 = "\n".join(s["systemMessage"]["systemMessage"] for s in pre_r3.get("injectSteps", []))
            self.assertIn("Unread critical report from R1 era", sys_r3)

            # 3. Calling `done` on superseded R1/R2 MUST NOT close the tree or mark WAITING_HUMAN child as DONE!
            buf_old_done = io.StringIO()
            with patch("sys.stdout", buf_old_done):
                god_mode.cmd_done(parser.parse_args(["done", "--chat-id", orch_r2, "--summary", "Old gen closed"]))
            old_done_out = json.loads(buf_old_done.getvalue())
            self.assertTrue(old_done_out["superseded_orchestrator"])
            self.assertFalse(old_done_out["tree_closed"])

            reg_after = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
            self.assertEqual(reg_after["trees"][orch_r1]["status"], "ACTIVE")
            self.assertEqual(reg_after["nodes"][child_wait]["status"], "WAITING_HUMAN")

            # Calling `done` on active R3 or on the WAITING_HUMAN child without --force must refuse premature DONE closure
            with self.assertRaises(RuntimeError):
                god_mode.cmd_done(parser.parse_args(["done", "--chat-id", orch_r3]))
            with self.assertRaises(RuntimeError):
                god_mode.cmd_done(parser.parse_args(["done", "--chat-id", child_wait]))

            # Direct close_tree without force also preserves WAITING_HUMAN status
            close_res = reg_lib.close_tree_in_registry(orch_r1, archive_now=False, force=False)
            self.assertIn(child_wait, close_res["preserved_waiting_human"])
            reg_closed = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
            self.assertEqual(reg_closed["nodes"][child_wait]["status"], "WAITING_HUMAN")

    def test_16_legacy_map_sync_synced_live_titles_and_unified_check_active_links_flags(self):
        parser = god_mode.build_parser()
        orch_id = _new_id("leg_orch")
        child_id = _new_id("leg_child")
        proj_id = _new_id("leg_proj")

        leg_state = {
            "version": "2.1",
            "project_title": "Legacy Sync",
            "project_tag": "LegacySync",
            "next_seq": 2,
            "orchestrator_id": orch_id,
            "root_orchestrator_id": orch_id,
            "regia_formatted_title": "Old Map Orch Title",
            "project_id": proj_id,
            "workspace_path": str(self.workspace_dir),
            "group_id": "gm-legsync",
            "state_dir": str(self.state_dir),
            "soft_compacts": 2,
            "max_compacts": 3,
            "status": "ACTIVE",
            "cantieri": [{
                "index": 1,
                "slug": "fe",
                "domain": "frontend",
                "title": "Old Child",
                "formatted_title": "Old Map Child Title",
                "model": "pro",
                "owned_paths": ["frontend"],
                "chat_id": child_id,
                "generation": 1,
            }],
        }
        god_mode.save_json_atomic(str(self.state_dir / "GOD_MODE_STATE.json"), leg_state)
        god_mode.write_master_map(leg_state)

        # Seed a legacy registry node missing title_source and schema_version with stale title
        reg = {
            "version": "2.0",
            "trees": {
                orch_id: {
                    "root_chat_id": orch_id,
                    "active_regia_id": orch_id,
                    "project_title": "Legacy Sync",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "state_dir": str(self.state_dir),
                    "status": "ACTIVE",
                    "soft_compacts": 2,
                    "max_compacts": 3,
                    "locks": {},
                }
            },
            "nodes": {
                orch_id: {
                    "chat_id": orch_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": None,
                    "children_ids": [child_id],
                    "depth": 0,
                    "role": "regia",
                    "slug": "regia",
                    "domain": "custom",
                    "title": "Old Map Orch Title",
                    "status": "ACTIVE",
                },
                child_id: {
                    "chat_id": child_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "fe",
                    "domain": "frontend",
                    "title": "Old Map Child Title",
                    "status": "ACTIVE",
                },
            },
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        rpc = _MockConversationRPC()
        rpc.conversations[orch_id] = {
            "id": orch_id,
            "annotations": {"title": "[GM | LegacySync | ORCH *0 | 261130] Live Orch Title", "archived": False},
            "state": {"runState": "IDLE"},
        }
        rpc.conversations[child_id] = {
            "id": child_id,
            "annotations": {"title": "[GM | LegacySync | CHILD *1 | Frontend | 261130] Live Child Title", "archived": False},
            "state": {"runState": "IDLE"},
        }

        with patch.object(god_mode, "call_conversation_service", side_effect=rpc.call):
            # active-links supports --state-dir and --live-titles, syncing registry + state + 0_MAPPA_GOD_MODE.md
            buf_links = io.StringIO()
            with patch("sys.stdout", buf_links):
                god_mode.cmd_active_links(parser.parse_args([
                    "active-links", "--state-dir", str(self.state_dir), "--live-titles", "--json",
                ]))
            links_out = json.loads(buf_links.getvalue())
            self.assertEqual(links_out["synced_live_titles"], 1)
            self.assertTrue(links_out["map_synced"])
            self.assertIn("Live Child Title", (self.state_dir / "0_MAPPA_GOD_MODE.md").read_text(encoding="utf-8"))

            # Unified flags: check accepts --chat-id, --live-titles, --include-done, --exclude-self, --json
            buf_chk = io.StringIO()
            with patch("sys.stdout", buf_chk):
                god_mode.cmd_check(parser.parse_args([
                    "check", "--chat-id", orch_id, "--live-titles", "--include-done", "--json",
                ]))
            chk_out = json.loads(buf_chk.getvalue())
            self.assertEqual(chk_out["schema_version"], "1.1.0")
            self.assertEqual(chk_out["synced_live_titles"], 1)
            self.assertTrue(chk_out["map_synced"])
            self.assertIn("Live Orch Title", (self.state_dir / "0_MAPPA_GOD_MODE.md").read_text(encoding="utf-8"))

            # active-links also accepts --all, --include-closed, --live-api
            buf_all = io.StringIO()
            with patch("sys.stdout", buf_all):
                god_mode.cmd_active_links(parser.parse_args([
                    "active-links", "--all", "--include-self", "--include-closed", "--live-api", "--json",
                ]))
            all_out = json.loads(buf_all.getvalue())
            self.assertGreaterEqual(all_out["count"], 2)

    def test_17_sandbox_plugin_root_local_config_fallback_and_exclude(self):
        fake_root = self.tmp_path / "fake_plugin_root"
        fake_root.mkdir(parents=True, exist_ok=True)
        local_cfg = fake_root / "god-mode-local.json"
        custom_rt = self.tmp_path / "custom_skill_runtime"
        local_cfg.write_text(
            json.dumps({
                "brand_title": "Sandbox Fallback GM",
                "language": "it",
                "runtime_dir": str(custom_rt),
                "status_bar": {"lang": "it"},
            }),
            encoding="utf-8",
        )
        (fake_root / "SKILL.md").write_text("# Demo Skill\n", encoding="utf-8")

        self.assertTrue(reg_lib._is_excluded_deploy_relpath("god-mode-local.json"))
        promotable = [rel for rel, _ in reg_lib.collect_promotable_files(str(fake_root))]
        self.assertIn("SKILL.md", promotable)
        self.assertNotIn("god-mode-local.json", promotable)

        missing_default = str(self.tmp_path / "blocked_default" / "god-mode-local.json")
        orig_env = os.environ.pop("GOD_MODE_LOCAL_CONFIG", None)
        orig_rt = os.environ.pop("GOD_MODE_RUNTIME_DIR", None)
        try:
            with patch.object(reg_lib, "PLUGIN_ROOT", fake_root), \
                 patch.object(reg_lib, "DEFAULT_LOCAL_CONFIG_PATH", missing_default), \
                 patch.object(god_mode_hook, "SCRIPT_DIR", fake_root / "scripts"), \
                 patch.object(god_mode_hook, "DEFAULT_LOCAL_CONFIG_PATH", missing_default):
                resolved = reg_lib.resolve_local_config_path()
                self.assertEqual(resolved, str(local_cfg))
                reg_lib.reload_config()
                self.assertEqual(reg_lib.DEFAULT_LANGUAGE, "it")
                self.assertEqual(reg_lib.RUNTIME_DIR, str(custom_rt))
                self.assertEqual(god_mode_hook._resolve_fast_runtime_dir(), str(custom_rt))
        finally:
            if orig_env is not None:
                os.environ["GOD_MODE_LOCAL_CONFIG"] = orig_env
            if orig_rt is not None:
                os.environ["GOD_MODE_RUNTIME_DIR"] = orig_rt
            reg_lib.reload_config(str(self.local_cfg_path))

    def test_18_pre_invocation_single_compact_block_mid_turn_suppression_and_quoted_gate(self):
        orch_id = _new_id("orch18")
        child_wait = _new_id("cwait18")
        child_ok = _new_id("cok18")
        proj_id = _new_id("proj18")

        reg = {
            "version": "2.2",
            "trees": {
                orch_id: {
                    "root_chat_id": orch_id,
                    "active_regia_id": orch_id,
                    "project_title": "Hook Compact",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "state_dir": str(self.state_dir),
                    "status": "ACTIVE",
                    "soft_compacts": 2,
                    "max_compacts": 3,
                    "locks": {},
                }
            },
            "nodes": {
                orch_id: {
                    "chat_id": orch_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": None,
                    "children_ids": [child_wait, child_ok],
                    "depth": 0,
                    "role": "regia",
                    "slug": "regia",
                    "domain": "custom",
                    "title": "[GM | HookCompact | ORCH *0] Main",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "owned_paths": [],
                    "status": "ACTIVE",
                },
                child_wait: {
                    "chat_id": child_wait,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "fe",
                    "domain": "frontend",
                    "title": "[GM | HookCompact | CHILD *1 | Frontend] UI",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "owned_paths": [str(self.workspace_dir / "frontend")],
                    "status": "WAITING_HUMAN",
                    "needs_human": {"code": "ACTION_REQUIRED", "reason": "Approve UI layout", "ack": False},
                },
                child_ok: {
                    "chat_id": child_ok,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "be",
                    "domain": "backend",
                    "title": "[GM | HookCompact | CHILD *2 | Backend] API",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "owned_paths": [str(self.workspace_dir / "backend")],
                    "status": "ACTIVE",
                },
            },
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        reg_lib.write_bridge_message(
            from_chat_id=child_ok,
            from_project_id=proj_id,
            to_chat_id=orch_id,
            to_project_id=proj_id,
            kind="REPORT",
            summary="API schema ready",
        )

        # Turn start (invocationNum=1): bridge + Action Required + Active Chats merged into 1 block without duplicates
        pre1 = god_mode_hook.handle_pre_invocation({"conversationId": orch_id, "invocationNum": 1})
        steps1 = pre1.get("injectSteps", [])
        self.assertEqual(len(steps1), 1)
        msg1 = steps1[0]["systemMessage"]["systemMessage"]
        self.assertIn("API schema ready", msg1)
        self.assertIn("[God Mode Action Required]", msg1)
        self.assertIn("[God Mode Active Chats]", msg1)
        self.assertEqual(msg1.count(f"conversation://{child_wait}"), 1)
        self.assertEqual(msg1.count(f"conversation://{child_ok}"), 1)

        # Mid-turn (invocationNum=2) with no new events: returns empty dict (no redundant re-injection)
        pre2 = god_mode_hook.handle_pre_invocation({"conversationId": orch_id, "invocationNum": 2})
        self.assertEqual(pre2, {})

        # Mid-turn (invocationNum=2) with a newly arrived bridge message: injects only the new bridge message
        reg_lib.write_bridge_message(
            from_chat_id=child_ok,
            from_project_id=proj_id,
            to_chat_id=orch_id,
            to_project_id=proj_id,
            kind="REPORT",
            summary="Mid-turn update arrived",
        )
        pre3 = god_mode_hook.handle_pre_invocation({"conversationId": orch_id, "invocationNum": 2})
        self.assertEqual(len(pre3.get("injectSteps", [])), 1)
        msg3 = pre3["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Mid-turn update arrived", msg3)
        self.assertNotIn("[God Mode Active Chats]", msg3)

        # Quoted strings inside Orchestrator / child CLI args must not trigger REGIA_COMMIT_DEPLOY_RX false positives
        for safe_cmd in (
            'python3 scripts/god_mode.py spawn-child --first-step "Never run git commit or firebase deploy"',
            "python3 scripts/god_mode.py bridge-send --summary 'ready before git push'",
        ):
            self.assertEqual(
                god_mode_hook.handle_pre_tool_use({
                    "conversationId": orch_id,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": safe_cmd}},
                })["decision"],
                "allow",
            )

        # Real unquoted git commit with quoted repo path and commit message is still denied while child is open
        self.assertEqual(
            god_mode_hook.handle_pre_tool_use({
                "conversationId": orch_id,
                "toolCall": {"name": "run_command", "args": {"CommandLine": 'git -C "/tmp/repo path" commit -m "wip"'}},
            })["decision"],
            "deny",
        )

        # Child blocked on git commit gets explicit baton-handoff guidance (Block 6)
        child_deny = god_mode_hook.handle_pre_tool_use({
            "conversationId": child_ok,
            "toolCall": {"name": "run_command", "args": {"CommandLine": 'git commit -m "done"'}},
        })
        self.assertEqual(child_deny["decision"], "deny")
        self.assertIn(orch_id, child_deny["reason"])
        self.assertIn("send_message", child_deny["reason"])
        self.assertIn("god_mode.py done", child_deny["reason"])

    def test_19_owned_paths_rollover_preservation_and_dedicated_subfolders(self):
        parser = god_mode.build_parser()
        orch_r1 = _new_id("orch19")
        proj_id = _new_id("proj19")
        os.environ["ANTIGRAVITY_CONVERSATION_ID"] = orch_r1
        os.environ["ANTIGRAVITY_PROJECT_ID"] = proj_id

        with patch("sys.stdout", io.StringIO()):
            god_mode.cmd_init(parser.parse_args([
                "init", "--state-dir", str(self.state_dir),
                "--project-title", "Owned Preservation",
                "--orchestrator-id", orch_r1,
                "--project-id", proj_id,
                "--workspace", str(self.workspace_dir),
            ]))

        # Omitting owned_paths in spec auto-assigns a dedicated workstreams/<slug> subfolder
        spec_p = self.state_dir / "spec.json"
        spec_p.write_text(json.dumps({
            "workstreams": [{
                "id": "api_core",
                "domain": "backend",
                "title": "API Core",
                "constraints": ["Keep v1 response schema locked"],
                "first_step": "Build API core handler",
            }]
        }), encoding="utf-8")
        with patch("sys.stdout", io.StringIO()):
            god_mode.cmd_plan(parser.parse_args(["plan", "--state-dir", str(self.state_dir), "--spec", str(spec_p)]))
        _, st_planned = god_mode.load_state(str(self.state_dir))
        self.assertEqual(st_planned["cantieri"][0]["owned_paths"], ["workstreams/api_core"])

        rpc = _MockConversationRPC()
        with patch.object(god_mode, "call_conversation_service", side_effect=rpc.call):
            with patch("sys.stdout", io.StringIO()):
                god_mode.cmd_spawn(parser.parse_args(["spawn", "--state-dir", str(self.state_dir)]))
                # Ad-hoc child without --owned-paths also gets dedicated subfolder
                god_mode.cmd_spawn_child(parser.parse_args([
                    "spawn-child", "--parent", orch_r1, "--title", "UI Assets", "--domain", "design_media",
                ]))

            _, st_spawned = god_mode.load_state(str(self.state_dir))
            api_chat = st_spawned["cantieri"][0]["chat_id"]
            handover_txt = Path(st_spawned["cantieri"][0]["handover_path"]).read_text(encoding="utf-8")
            self.assertIn("Constraints & Locked Data", handover_txt)
            self.assertIn("Keep v1 response schema locked", handover_txt)
            self.assertIn("Never attempt `git commit`", handover_txt)

            # Give Orchestrator an explicit owned_paths in registry and roll over R1 -> R2
            reg_lib.update_json_locked(
                reg_lib.REGISTRY_PATH,
                reg_lib.empty_registry(),
                lambda cur: (cur["nodes"][orch_r1].update({"owned_paths": [str(self.workspace_dir / "docs")]}), cur)[1],
            )
            handover_orch = self.state_dir / "HANDOVER_0_orchestrator.md"
            handover_orch.write_text("# Orchestrator Handover\n" + ("Continue orchestration cleanly. " * 4), encoding="utf-8")
            buf_r2 = io.StringIO()
            with patch("sys.stdout", buf_r2):
                god_mode.cmd_rollover(parser.parse_args(["rollover", "--state-dir", str(self.state_dir), "--self", "--reason", "R2"]))
            orch_r2_out = json.loads(buf_r2.getvalue())
            self.assertEqual(orch_r2_out["owned_paths"], [str(self.workspace_dir / "docs")])

            # Roll over BOTH the planned workstream and the spawn-child workstream; verify owned_paths preserved
            buf_api_r2 = io.StringIO()
            with patch("sys.stdout", buf_api_r2):
                god_mode.cmd_rollover(parser.parse_args(["rollover", "--state-dir", str(self.state_dir), "--workstream", "api_core"]))
            api_r2_out = json.loads(buf_api_r2.getvalue())
            self.assertEqual(api_r2_out["owned_paths"], ["workstreams/api_core"])

            buf_ui_r2 = io.StringIO()
            with patch("sys.stdout", buf_ui_r2):
                god_mode.cmd_rollover(parser.parse_args(["rollover", "--state-dir", str(self.state_dir), "--workstream", "ui_assets"]))
            ui_r2_out = json.loads(buf_ui_r2.getvalue())
            self.assertEqual(ui_r2_out["owned_paths"], ["workstreams/ui_assets"])

            # PreToolUse still allows child edit inside preserved owned_paths after R1 -> R2
            self.assertEqual(
                god_mode_hook.handle_pre_tool_use({
                    "conversationId": api_r2_out["new_chat_id"],
                    "toolCall": {"name": "edit_file", "args": {"Path": str(self.workspace_dir / "workstreams" / "api_core" / "routes.py")}},
                })["decision"],
                "allow",
            )
            self.assertNotEqual(api_r2_out["new_chat_id"], api_chat)

    def test_20_read_only_alert_spool_applescript_safe_and_done_unread_bridge_guard(self):
        parser = god_mode.build_parser()
        orch_id = _new_id("orch20")
        child_id = _new_id("child20")
        proj_id = _new_id("proj20")

        reg = {
            "version": "2.2",
            "trees": {
                orch_id: {
                    "root_chat_id": orch_id,
                    "active_regia_id": orch_id,
                    "project_title": "Spool Guard",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "state_dir": str(self.state_dir),
                    "status": "ACTIVE",
                    "soft_compacts": 2,
                    "max_compacts": 3,
                    "locks": {},
                }
            },
            "nodes": {
                orch_id: {
                    "chat_id": orch_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": None,
                    "children_ids": [child_id],
                    "depth": 0,
                    "role": "regia",
                    "slug": "regia",
                    "domain": "custom",
                    "title": "[GM | SpoolGuard | ORCH *0] Main",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "owned_paths": [],
                    "status": "ACTIVE",
                },
                child_id: {
                    "chat_id": child_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "ops",
                    "domain": "operations",
                    "title": "[GM | SpoolGuard | CHILD *1 | Ops] Check",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "owned_paths": [],
                    "status": "ACTIVE",
                },
            },
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # 1. Spool an alert simulating sandbox denial on registry.json (do NOT drain yet)
        orig_locked = reg_lib.update_json_locked

        def fail_reg_lock(path, *a, **kw):
            if os.path.abspath(path) == os.path.abspath(reg_lib.REGISTRY_PATH):
                raise PermissionError("Sandbox read-only registry")
            return orig_locked(path, *a, **kw)

        with patch.object(reg_lib, "update_json_locked", side_effect=fail_reg_lock), patch("sys.stdout", io.StringIO()):
            god_mode.cmd_alert(parser.parse_args([
                "alert", "--chat-id", child_id, "--code", "ACTION_REQUIRED",
                "--reason", "Need approval in sandbox", "--no-notify",
            ]))

        # active-links and status bar see spooled WAITING_HUMAN immediately even if drain cannot write registry.json
        buf_links = io.StringIO()
        with patch.object(reg_lib, "drain_spooled_alerts", side_effect=PermissionError("no write")), patch("sys.stdout", buf_links):
            god_mode.cmd_active_links(parser.parse_args(["active-links", "--chat-id", orch_id, "--json"]))
        links_out = json.loads(buf_links.getvalue())
        self.assertEqual(links_out["items"][0]["status"], "WAITING_HUMAN")
        self.assertEqual(links_out["items"][0]["status_emoji"], "🟡")

        sb_args = argparse.Namespace(
            out=str(self.brain_dir / orch_id / "stato_5_voci.html"),
            locale="OK", git="OK", build="OK", live="ATTESA", argomento="OK",
            nota="", lang="en", threshold=400_000, max_compacts=3,
        )
        sb_html, sb_meta = status_bar.build_html(
            sb_args,
            {"pct": 25.0, "active_tokens": 100_000, "compactions": 0},
            {"dirty_count": 0},
            orch_id,
            reg_lib=reg_lib,
        )
        self.assertEqual(sb_meta["active_alerts"], 1)
        self.assertIn("Need approval in sandbox", sb_html)

        # 2. AppleScript escaping & osascript argv sanitization
        escaped = reg_lib.escape_applescript_string('Alert "test" \\ [GM]\nline2')
        self.assertEqual(escaped, 'Alert \\"test\\" \\\\ [GM] line2')
        with patch.object(sys, "platform", "darwin"), \
             patch.dict(os.environ, {"GOD_MODE_NOTIFY_BACKEND": "osascript"}), \
             patch("subprocess.run") as mock_run:
            mock_run.return_value = subprocess.CompletedProcess([], 0, "", "")
            ok_n, err_n = reg_lib.send_notification(
                "GM\nTitle",
                '[Sub] "1"',
                "Body\tline1\r\nline2",
                sound="Glass;rm",
                priority="critical",
                debounce_seconds=0,
            )
            self.assertTrue(ok_n, err_n)
            called_cmd = mock_run.call_args[0][0]
            self.assertNotIn("\n", called_cmd[3])
            self.assertNotIn("\r", called_cmd[3])
            self.assertNotIn(";", called_cmd[6])

        # 3. cmd_done refuses premature closure while unread bridge messages remain pending in inbox
        reg_lib.drain_spooled_alerts()
        god_mode.cmd_ack(parser.parse_args(["ack", "--chat-id", child_id]))
        reg_lib.write_bridge_message(
            from_chat_id=orch_id,
            from_project_id=proj_id,
            to_chat_id=child_id,
            to_project_id=proj_id,
            kind="DISPATCH",
            summary="Please verify second item before closing",
        )
        with self.assertRaises(RuntimeError):
            god_mode.cmd_done(parser.parse_args(["done", "--chat-id", child_id, "--no-archive"]))

        # Reading the bridge message clears the guard and allows clean done
        with patch("sys.stdout", io.StringIO()):
            god_mode.cmd_bridge_read(parser.parse_args(["bridge-read", "--chat-id", child_id]))
            god_mode.cmd_done(parser.parse_args(["done", "--chat-id", child_id, "--no-archive"]))

    def test_21_dormant_chat_detection_run_state_idle_transcript_and_bridge_warning(self):
        parser = god_mode.build_parser()
        orch_id = _new_id("orch21")
        child_idle = _new_id("idle21")
        child_run = _new_id("run21")
        child_old_tr = _new_id("oldtr21")
        proj_id = _new_id("proj21")

        # Write an old transcript (> 10 minutes old) for child_old_tr
        old_tr_path = Path(reg_lib.get_transcript_path(child_old_tr))
        old_tr_path.parent.mkdir(parents=True, exist_ok=True)
        old_tr_path.write_text(json.dumps({"type": "PLANNER_RESPONSE", "timestamp": "2025-01-01T00:00:00+00:00"}) + "\n", encoding="utf-8")

        reg = {
            "version": "2.2",
            "trees": {
                orch_id: {
                    "root_chat_id": orch_id,
                    "active_regia_id": orch_id,
                    "project_title": "Dormant Test",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "state_dir": str(self.state_dir),
                    "status": "ACTIVE",
                    "soft_compacts": 2,
                    "max_compacts": 3,
                    "locks": {},
                }
            },
            "nodes": {
                orch_id: {
                    "chat_id": orch_id,
                    "root_chat_id": orch_id,
                    "parent_chat_id": None,
                    "children_ids": [child_idle, child_run, child_old_tr],
                    "depth": 0,
                    "role": "regia",
                    "slug": "regia",
                    "domain": "custom",
                    "title": "[GM | Dormant | ORCH *0] Main",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "status": "ACTIVE",
                },
                child_idle: {
                    "chat_id": child_idle,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "fe",
                    "domain": "frontend",
                    "title": "[GM | Dormant | CHILD *1] Paused UI",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "status": "ACTIVE",
                },
                child_run: {
                    "chat_id": child_run,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "be",
                    "domain": "backend",
                    "title": "[GM | Dormant | CHILD *2] Live API",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "status": "ACTIVE",
                },
                child_old_tr: {
                    "chat_id": child_old_tr,
                    "root_chat_id": orch_id,
                    "parent_chat_id": orch_id,
                    "children_ids": [],
                    "depth": 1,
                    "role": "cantiere",
                    "slug": "docs",
                    "domain": "docs_copy",
                    "title": "[GM | Dormant | CHILD *3] Stale Docs",
                    "project_id": proj_id,
                    "workspace_path": str(self.workspace_dir),
                    "status": "ACTIVE",
                },
            },
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        def fake_conv_service(method, payload):
            cid = payload.get("conversationId")
            if method == "GetConversation":
                if cid == child_idle:
                    return {"conversation": {"annotations": {"title": "[GM | Dormant | CHILD *1] Paused UI"}, "state": {"runState": "IDLE"}}}
                if cid == child_run:
                    return {"conversation": {"annotations": {"title": "[GM | Dormant | CHILD *2] Live API"}, "state": {"runState": "RUNNING"}}}
                return {"conversation": {"annotations": {"title": "[GM | Dormant | CHILD *3] Stale Docs"}, "state": {}}}
            return {}

        buf = io.StringIO()
        with patch.object(god_mode, "call_conversation_service", side_effect=fake_conv_service), patch("sys.stdout", buf):
            god_mode.cmd_active_links(parser.parse_args(["active-links", "--chat-id", orch_id, "--live-titles", "--json"]))
        out = json.loads(buf.getvalue())
        by_cid = {it["chat_id"]: it for it in out["items"]}
        self.assertTrue(by_cid[child_idle]["is_dormant"])
        self.assertEqual(by_cid[child_idle]["execution_state"], "dormant")
        self.assertIn("paused after turn end", by_cid[child_idle]["status_label"])
        self.assertFalse(by_cid[child_run]["is_dormant"])
        self.assertEqual(by_cid[child_run]["execution_state"], "running")
        self.assertTrue(by_cid[child_old_tr]["is_dormant"])
        self.assertEqual(by_cid[child_old_tr]["dormant_reason"], "transcript_idle")

        # Same-project bridge-send prioritizes live send_message wake without false dormant_warning
        buf_bs = io.StringIO()
        with patch.dict(os.environ, {"ANTIGRAVITY_PROJECT_ID": proj_id}, clear=False), patch("sys.stdout", buf_bs):
            god_mode.cmd_bridge_send(parser.parse_args([
                "bridge-send", "--from", orch_id, "--to", child_old_tr, "--kind", "DISPATCH", "--summary", "Wake check",
            ]))
        bs_out = json.loads(buf_bs.getvalue())
        self.assertTrue(bs_out["same_project"])
        self.assertFalse(bs_out["is_dormant"])
        self.assertNotIn("dormant_warning", bs_out)
        self.assertEqual(bs_out["delivery_mode"], "bridge_queued_call_send_message_now")

        # Cross-project bridge-send still emits explicit dormant_warning
        reg["nodes"][child_old_tr]["project_id"] = "proj-cross-dormant"
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        buf_xp = io.StringIO()
        with patch.dict(os.environ, {"ANTIGRAVITY_PROJECT_ID": proj_id}, clear=False), patch("sys.stdout", buf_xp):
            god_mode.cmd_bridge_send(parser.parse_args([
                "bridge-send", "--from", orch_id, "--to", child_old_tr, "--kind", "DISPATCH", "--summary", "Cross wake check",
            ]))
        bs_xp = json.loads(buf_xp.getvalue())
        self.assertFalse(bs_xp["same_project"])
        self.assertTrue(bs_xp["is_dormant"])
        self.assertTrue(bs_xp.get("dormant_warning"))

    def test_22_project_type_presets_custom_boxes_and_setup_local(self):
        parser = god_mode.build_parser()
        custom_cfg = self.tmp_path / "custom_local.json"
        buf_setup = io.StringIO()
        with patch("sys.stdout", buf_setup):
            god_mode.cmd_setup_local(parser.parse_args([
                "setup-local",
                "--preset", "research",
                "--lang", "it",
                "--brand-title", "Studio Local",
                "--custom-box", "locale=1. Obiettivo Studio",
                "--out", str(custom_cfg),
                "--non-interactive",
                "--json",
            ]))
        setup_out = json.loads(buf_setup.getvalue())
        self.assertEqual(setup_out["status"], "SAVED")
        self.assertEqual(setup_out["project_type"], "ricerca")
        self.assertEqual(setup_out["custom_titles"]["locale"], "1. Obiettivo Studio")

        chat_id = _new_id("sb22")
        self._write_transcript(chat_id, compactions=0, input_tokens=80_000)
        sb_out = self.brain_dir / chat_id / "stato_5_voci.html"
        env_sub = dict(os.environ, GOD_MODE_LOCAL_CONFIG=str(custom_cfg))
        res = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "update_status_bar.py"),
                "--out", str(sb_out),
                "--repo", str(self.workspace_dir),
                "--locale", "OK", "--git", "OK", "--build", "OK", "--live", "ATTESA", "--argomento", "OK",
                "--lang", "it", "--json",
            ],
            capture_output=True, text=True, check=True, env=env_sub,
        )
        sb_data = json.loads(res.stdout)
        self.assertEqual(sb_data["project_type"], "ricerca")
        self.assertEqual(sb_data["box_titles"]["locale"], "1. Obiettivo Studio")
        self.assertEqual(sb_data["box_titles"]["git"], "2. Fonti Reali")
        html_txt = sb_out.read_text(encoding="utf-8")
        self.assertIn("1. Obiettivo Studio", html_txt)
        self.assertIn("2. Fonti Reali", html_txt)
        self.assertIn("Tipo: Ricerca", html_txt)

        # Also test grafica preset via CLI flag --project-type
        res_gfx = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "update_status_bar.py"),
                "--out", str(sb_out),
                "--repo", str(self.workspace_dir),
                "--project-type", "grafica",
                "--locale", "OK", "--git", "OK", "--build", "OK", "--live", "ORA", "--argomento", "OK",
                "--lang", "it", "--json",
            ],
            capture_output=True, text=True, check=True,
        )
        gfx_data = json.loads(res_gfx.stdout)
        self.assertEqual(gfx_data["box_titles"]["git"], "2. Brand Kit")
        self.assertIn("ANTEPRIMA OK", sb_out.read_text(encoding="utf-8"))
        reg_lib.reload_config(str(self.local_cfg_path))

    def test_23_active_links_all_deduplication_and_hybrid_docs(self):
        parser = god_mode.build_parser()
        orch_r3 = _new_id("orchr3")
        orch_r4 = _new_id("orchr4")
        shared_child = _new_id("shared23")
        proj_id = _new_id("proj23")

        reg = {
            "version": "2.2",
            "trees": {
                orch_r3: {
                    "root_chat_id": orch_r3,
                    "active_regia_id": orch_r3,
                    "project_title": "Tree A",
                    "project_id": proj_id,
                    "status": "ACTIVE",
                },
                orch_r4: {
                    "root_chat_id": orch_r4,
                    "active_regia_id": orch_r4,
                    "project_title": "Tree B",
                    "project_id": proj_id,
                    "status": "ACTIVE",
                },
            },
            "nodes": {
                orch_r3: {"chat_id": orch_r3, "root_chat_id": orch_r3, "children_ids": [shared_child], "depth": 0, "role": "regia", "title": "Regia R3", "status": "ACTIVE"},
                orch_r4: {"chat_id": orch_r4, "root_chat_id": orch_r4, "children_ids": [shared_child], "depth": 0, "role": "regia", "title": "Regia R4", "status": "ACTIVE"},
                shared_child: {"chat_id": shared_child, "root_chat_id": orch_r3, "parent_chat_id": orch_r3, "children_ids": [], "depth": 1, "role": "cantiere", "slug": "ui", "domain": "frontend", "title": "Shared UI", "status": "ACTIVE"},
            },
        }
        # Inject duplicate membership into tree walk by pointing a second node key or overlapping tree reference
        reg["nodes"][orch_r4]["children_ids"] = [shared_child]
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            god_mode.cmd_active_links(parser.parse_args(["active-links", "--all", "--json"]))
        out = json.loads(buf.getvalue())
        ids = [it["chat_id"] for it in out["items"]]
        self.assertEqual(ids.count(shared_child), 1)

        readme_txt = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        skill_txt = (REPO_ROOT / "skills" / "god-mode" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("/teamwork [skip-interview]", readme_txt)
        self.assertIn("/teamwork [skip-interview]", skill_txt)
        self.assertIn("1_Incarico", skill_txt)
        self.assertIn("4_Consegna", skill_txt)

    def test_24_feedback_log_anonymization_and_export_gate(self):
        parser = god_mode.build_parser()
        dirty_chat = str(uuid.uuid4())
        dirty_path = "/" + "Users" + "/demo_user/private_repo"
        dirty_email = "demo.person" + "@" + "example.org"
        dirty_phone = "+39" + " 333 987 6543"
        dirty_secret = "AIza" + "SyDummyTestKey1234567890123456789"
        private_term = "AcmePrivateBrand"

        reg = {
            "version": "2.2",
            "trees": {
                dirty_chat: {
                    "root_chat_id": dirty_chat,
                    "active_regia_id": dirty_chat,
                    "project_title": private_term,
                    "status": "ACTIVE",
                }
            },
            "nodes": {
                dirty_chat: {
                    "chat_id": dirty_chat,
                    "root_chat_id": dirty_chat,
                    "role": "regia",
                    "domain": "backend",
                    "title": private_term,
                    "workspace_path": dirty_path,
                    "status": "ACTIVE",
                    "depth": 0,
                }
            },
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        dirty_summary = (
            f"Dormant chat mismatch at {dirty_path} for {dirty_email} "
            f"phone {dirty_phone} chat {dirty_chat} key {dirty_secret} on {private_term}"
        )

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            rc = god_mode.cmd_feedback_log(
                parser.parse_args([
                    "feedback-log",
                    "--category", "status",
                    "--summary", dirty_summary,
                    "--chat-id", dirty_chat,
                    "--extra-term", private_term,
                    "--json",
                ])
            )
        self.assertEqual(rc, 0)
        log_out = json.loads(buf.getvalue())
        self.assertEqual(log_out["status"], "LOGGED")
        self.assertEqual(log_out["audit"]["status"], "PASS")
        fb_path = Path(log_out["file_path"])
        self.assertTrue(fb_path.is_file())
        if os.name != "nt":
            self.assertEqual(os.stat(fb_path).st_mode & 0o777, 0o600)

        saved_text = fb_path.read_text(encoding="utf-8")
        for forbidden in (dirty_path, dirty_email, dirty_phone, dirty_chat, dirty_secret, private_term):
            self.assertNotIn(forbidden, saved_text)
        self.assertEqual(
            security_audit.audit_text(saved_text, extra_terms=[private_term], source_label="saved_fb")["findings_count"],
            0,
        )
        self.assertTrue(log_out["record"]["diagnostics"]["target_node"]["chat_ref"].startswith("chat_"))

        # Dry-run export succeeds without calling subprocess.run
        exp_buf = io.StringIO()
        with patch("god_mode.subprocess.run") as mock_run, patch("sys.stdout", exp_buf):
            rc_exp = god_mode.cmd_feedback_export(
                parser.parse_args([
                    "feedback-export",
                    "--latest",
                    "--repo-url", "https://github.com/example-org/example-repo",
                    "--extra-term", private_term,
                    "--json",
                ])
            )
        self.assertEqual(rc_exp, 0)
        mock_run.assert_not_called()
        exp_out = json.loads(exp_buf.getvalue())
        self.assertEqual(exp_out["status"], "DRY_RUN_READY")
        self.assertTrue(exp_out["dry_run"])
        self.assertIn("template=ux_feedback.yml", exp_out["issue_url"])
        self.assertEqual(exp_out["audit"]["status"], "PASS")

        # --send without --confirm-send must require confirmation and NOT execute gh
        conf_buf = io.StringIO()
        with patch("god_mode.subprocess.run") as mock_run, patch("sys.stdout", conf_buf):
            rc_conf = god_mode.cmd_feedback_export(
                parser.parse_args([
                    "feedback-export",
                    "--file", str(fb_path),
                    "--repo-url", "https://github.com/example-org/example-repo",
                    "--send",
                    "--json",
                ])
            )
        self.assertEqual(rc_conf, 2)
        mock_run.assert_not_called()
        self.assertEqual(json.loads(conf_buf.getvalue())["status"], "CONFIRMATION_REQUIRED")

        # --send --confirm-send runs gh issue create
        send_buf = io.StringIO()
        fake_proc = mock.MagicMock(returncode=0, stdout="https://github.com/example-org/example-repo/issues/42\n", stderr="")
        with patch("god_mode.subprocess.run", return_value=fake_proc) as mock_run, patch("sys.stdout", send_buf):
            rc_send = god_mode.cmd_feedback_export(
                parser.parse_args([
                    "feedback-export",
                    "--file", str(fb_path),
                    "--repo-url", "https://github.com/example-org/example-repo",
                    "--send",
                    "--confirm-send",
                    "--json",
                ])
            )
        self.assertEqual(rc_send, 0)
        mock_run.assert_called_once()
        cmd_called = mock_run.call_args[0][0]
        self.assertEqual(cmd_called[:3], ["gh", "issue", "create"])
        self.assertEqual(json.loads(send_buf.getvalue())["status"], "SENT")

        # Tampered un-sanitized feedback file must be blocked by audit gate
        dirty_file = fb_path.parent / "feedback_tampered.json"
        dirty_file.write_text(json.dumps({"category": "ux", "summary": f"Leak {dirty_email}", "diagnostics": {}}), encoding="utf-8")
        blk_buf = io.StringIO()
        with patch("god_mode.subprocess.run") as mock_run, patch("sys.stdout", blk_buf):
            rc_blk = god_mode.cmd_feedback_export(
                parser.parse_args([
                    "feedback-export",
                    "--file", str(dirty_file),
                    "--repo-url", "https://github.com/example-org/example-repo",
                    "--send", "--confirm-send", "--json",
                ])
            )
        self.assertEqual(rc_blk, 2)
        mock_run.assert_not_called()
        self.assertEqual(json.loads(blk_buf.getvalue())["status"], "BLOCKED_BY_AUDIT")

        # Validate GitHub Issue Template structure & Zero-Leak cleanliness
        tpl_path = REPO_ROOT / ".github" / "ISSUE_TEMPLATE" / "ux_feedback.yml"
        self.assertTrue(tpl_path.is_file())
        tpl_txt = tpl_path.read_text(encoding="utf-8")
        for expected_cat in (
            "Dormant chat / status mismatch",
            "Custom domains / lights",
            "Bridge / handover",
            "Bug",
        ):
            self.assertIn(expected_cat, tpl_txt)
        self.assertEqual(security_audit.audit_text(tpl_txt, source_label="ux_feedback.yml")["findings_count"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
