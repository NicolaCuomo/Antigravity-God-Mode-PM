#!/usr/bin/env python3
"""
End-to-end test suite for Antigravity God Mode PM.
Runs completely isolated inside temporary directories via env overrides so
no real user runtime state, Antigravity IDE session, or notifications are affected.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
