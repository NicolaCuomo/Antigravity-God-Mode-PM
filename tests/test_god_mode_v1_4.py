#!/usr/bin/env python3
"""
Focused unit & integration suite for Antigravity God Mode PM v1.4.0 features:
- Prompt diet, compact titles + annotations.tags, legacy title compatibility
- Doctor diagnostics (--access, --repair), MCP server-name-only parsing, access ledger
- Bootstrap workspace detection (--dry-run / --apply)
- Status bar CARTELLA SPOSTATA / FOLDER MOVED, hook_errors.log banner, memory sources
- Passive server-restart dormancy (0 timers) & wakeup notification
- PreToolUse secret guard (read_file/view_file/shell/write_file), 3-level verdicts, fail-closed fallback
- Lockless PostToolUse fast-path & transcriptPath multi-edition resolution
- Friendly 2-line external terminal CLI error & v1.4 repo artifact invariants
"""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import stat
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
import security_audit  # noqa: E402
import update_status_bar as usb  # noqa: E402


def _make_fake_token(prefix: str, tail: str) -> str:
    """Build synthetic credential test fixtures without embedding literal secrets."""
    return prefix + tail


class GodModeV14TestSuite(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.runtime_dir = self.base / "runtime"
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.brain_dir = self.base / "brain"
        self.brain_dir.mkdir(parents=True, exist_ok=True)
        self.workspace = self.base / "workspace"
        (self.workspace / "frontend" / "src").mkdir(parents=True, exist_ok=True)
        (self.workspace / "backend" / "api").mkdir(parents=True, exist_ok=True)
        (self.workspace / "tests").mkdir(parents=True, exist_ok=True)
        (self.workspace / "workstreams" / "main").mkdir(parents=True, exist_ok=True)

        self._orig_env = os.environ.copy()
        os.environ["GOD_MODE_RUNTIME_DIR"] = str(self.runtime_dir)
        os.environ["GOD_MODE_BRAIN_DIR"] = str(self.brain_dir)
        os.environ["GOD_MODE_LOCAL_CONFIG"] = str(self.base / "god-mode-local.json")
        os.environ["GOD_MODE_BRIDGE_FALLBACK_DIR"] = str(self.base / "spool_bridge")
        os.environ["GOD_MODE_ALERT_FALLBACK_DIR"] = str(self.base / "spool_alerts")
        os.environ["GOD_MODE_MCP_CONFIG"] = str(self.base / "mcp_config.json")
        os.environ["GOD_MODE_NO_GIT"] = "1"
        os.environ["ANTIGRAVITY_LS_ADDRESS"] = "127.0.0.1:41001"
        os.environ["ANTIGRAVITY_CSRF_TOKEN"] = "tok-v14-test"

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

    def _run_usb_json(self, argv: list[str]) -> tuple[int, dict]:
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["update_status_bar.py"] + argv):
            with redirect_stdout(buf):
                rc = usb.main()
        raw = buf.getvalue().strip()
        return rc, (json.loads(raw) if raw else {})

    def test_01_doctor_access_mcp_names_moved_folder_and_repair(self) -> None:
        mcp_secret_val = _make_fake_token("sk-", "SuperSecretValue1234567890")
        mcp_path = self.base / "mcp_config.json"
        mcp_path.write_text(
            json.dumps({
                "mcpServers": {
                    "github": {"command": "npx", "env": {"TOKEN": mcp_secret_val}},
                    "notion": {"url": "https://example.invalid/mcp"},
                }
            }),
            encoding="utf-8",
        )

        # Write corrupt registry JSON to verify CORRUPT detection and --repair backup/reset
        Path(reg_lib.REGISTRY_PATH).write_text("{corrupt_json::", encoding="utf-8")
        rc_bad, rep_bad = self._run_gm_json(["doctor", "--workspace", str(self.workspace), "--access", "--json"])
        self.assertEqual(rc_bad, 1)
        self.assertEqual(rep_bad["status"], "ISSUES_FOUND")
        self.assertEqual(rep_bad["checks"]["registry"]["status"], "CORRUPT")
        self.assertTrue(rep_bad["checks"]["hooks"]["read_file_matched"])
        self.assertEqual(rep_bad["checks"]["access"]["mcp_servers"], ["github", "notion"])
        self.assertNotIn(mcp_secret_val, json.dumps(rep_bad))

        # Repair corrupt registry and confirm .bak exists + clean reset
        rc_rep, rep_ok = self._run_gm_json(["doctor", "--workspace", str(self.workspace), "--access", "--repair", "--json"])
        self.assertEqual(rc_rep, 0)
        self.assertEqual(rep_ok["status"], "OK")
        self.assertEqual(rep_ok["checks"]["registry"]["status"], "REPAIRED")
        bak_path = rep_ok["checks"]["registry"].get("backup_path") or ""
        self.assertTrue(os.path.isfile(bak_path))

        # Non-existent workspace reports FOLDER MOVED / CARTELLA SPOSTATA hint
        rc_mv, rep_mv = self._run_gm_json(["doctor", "--workspace", str(self.base / "missing_folder"), "--json"])
        self.assertEqual(rc_mv, 1)
        ws_chk = rep_mv["checks"]["workspace"]
        self.assertFalse(ws_chk["ok"])
        self.assertIn("MOV", ws_chk["status"])

    def test_02_access_record_status_secret_rejection_and_turn1_injection(self) -> None:
        rc, saved = self._run_gm_json([
            "access-record",
            "--service", "heygen",
            "--status", "OK",
            "--account", "studio-profile",
            "--category", "browser",
            "--note", "Validated login session",
            "--json",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(saved["status"], "SAVED")
        acc_file = Path(reg_lib.VALIDATED_ACCESS_PATH)
        self.assertTrue(acc_file.is_file())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(acc_file.stat().st_mode), 0o600)

        # Literal secret must be rejected
        bad_secret = _make_fake_token("AIza", "SyFakeGoogleKey0000000000000000000")
        rc_err, err_out = self._run_gm_json([
            "access-record",
            "--service", "gemini",
            "--status", "OK",
            "--note", bad_secret,
            "--json",
        ])
        self.assertEqual(rc_err, 1)
        self.assertEqual(err_out["status"], "ERROR")

        rc_st, summary = self._run_gm_json(["access-status", "--json"])
        self.assertEqual(rc_st, 0)
        self.assertEqual(summary["ok_count"], 1)
        self.assertIn("heygen(studio-profile)", summary["summary_line"])

        # Seed Regia in registry and verify PreInvocation turn 1 surfaces [God Mode Access]
        reg = reg_lib.empty_registry()
        reg["trees"]["orch-1"] = {
            "root_chat_id": "orch-1",
            "active_regia_id": "orch-1",
            "project_title": "Studio Demo",
            "status": "ACTIVE",
        }
        reg["nodes"]["orch-1"] = {
            "chat_id": "orch-1",
            "root_chat_id": "orch-1",
            "role": "regia",
            "status": "ACTIVE",
            "title": "*0 StudioDemo — Orch Studio Demo",
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        out = god_mode_hook.handle_pre_invocation({
            "conversationId": "orch-1",
            "invocationNum": 1,
            "modelName": "gemini-pro",
        })
        steps = out.get("injectSteps") or []
        sys_msg = ((steps[0].get("systemMessage") or {}).get("systemMessage") or "") if steps else ""
        self.assertIn("[God Mode Access]", sys_msg)
        self.assertIn("heygen(studio-profile)", sys_msg)

    def test_03_bootstrap_dry_run_and_apply(self) -> None:
        rc, boot = self._run_gm_json([
            "bootstrap",
            "--workspace", str(self.workspace),
            "--project-title", "Demo Bootstrap",
            "--dry-run",
            "--json",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(boot["status"], "DRY_RUN_PREVIEW")
        self.assertTrue(boot["is_code_project"])
        self.assertEqual(boot["recommended_env_mode"], "3-tier")
        domains = {w["domain"] for w in boot["spec"]["workstreams"]}
        self.assertIn("frontend", domains)
        self.assertIn("backend", domains)

        # Apply mode writes spec.json and runs init + plan cleanly with mocked RPCs
        spec_out = self.base / "state" / "spec.json"
        state_dir = self.base / "state"
        with mock.patch.object(god_mode, "call_conversation_service", return_value={"conversation": {"id": "orch-boot", "projectId": "proj-boot"}}):
            rc_ap, ap = self._run_gm_json([
                "bootstrap",
                "--workspace", str(self.workspace),
                "--project-title", "Demo Bootstrap",
                "--out", str(spec_out),
                "--state-dir", str(state_dir),
                "--orchestrator-id", "orch-boot",
                "--apply",
                "--json",
            ])
        self.assertEqual(rc_ap, 0)
        self.assertEqual(ap["status"], "APPLIED")
        self.assertTrue(spec_out.is_file())
        self.assertTrue((state_dir / "GOD_MODE_STATE.json").is_file())

    def test_04_status_bar_moved_folder_hook_errors_and_memory_sources(self) -> None:
        # 1. Missing repo -> CARTELLA SPOSTATA (IT) and FOLDER MOVED (EN)
        out_it = self.base / "bar_it.html"
        rc_it, meta_it = self._run_usb_json([
            "--out", str(out_it),
            "--repo", str(self.base / "missing_repo"),
            "--lang", "it",
            "--json",
        ])
        self.assertEqual(rc_it, 0)
        html_it = out_it.read_text(encoding="utf-8")
        self.assertTrue(meta_it["folder_moved"])
        self.assertIn("CARTELLA SPOSTATA", html_it)
        self.assertIn("dato assente", html_it)
        self.assertNotIn("ROTTO", html_it)

        out_en = self.base / "bar_en.html"
        rc_en, meta_en = self._run_usb_json([
            "--out", str(out_en),
            "--repo", str(self.base / "missing_repo"),
            "--lang", "en",
            "--json",
        ])
        self.assertEqual(rc_en, 0)
        html_en = out_en.read_text(encoding="utf-8")
        self.assertTrue(meta_en["folder_moved"])
        self.assertIn("FOLDER MOVED", html_en)
        self.assertIn("no data", html_en)

        # 2. hook_errors.log banner
        Path(reg_lib.HOOK_ERRORS_LOG).write_text("2026-12-05T07:00:00Z [PreToolUse] RuntimeError: synthetic test\n", encoding="utf-8")
        out_err = self.base / "bar_err.html"
        rc_err, meta_err = self._run_usb_json([
            "--out", str(out_err),
            "--repo", str(self.workspace),
            "--lang", "en",
            "--json",
        ])
        self.assertEqual(rc_err, 0)
        self.assertGreaterEqual(meta_err["hook_errors_count"], 1)
        self.assertIn("Hook warning", out_err.read_text(encoding="utf-8"))

        # 3. Transcript source labels: api_tokens -> real / reale, char_estimate -> est. / stima
        ns_base = {
            "threshold": 400000,
            "max_compacts": 3,
            "nota": "",
            "locale": "OK",
            "git": "OK",
            "build": "OK",
            "live": "ATTESA",
            "argomento": "OK",
            "folder_moved": False,
            "project_type": None,
            "department": None,
        }
        tr_api = self.base / "tr_api.jsonl"
        tr_api.write_text(json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": 50000}) + "\n", encoding="utf-8")
        m_api = usb.compute_memory_metrics(str(tr_api), 400000)
        self.assertEqual(m_api["source"], "api_tokens")
        bar_real, _ = usb.build_html(types.SimpleNamespace(lang="en", **ns_base), m_api, {"git": "none", "status_ok": False, "dirty": False, "dirty_count": 0}, None, reg_lib=reg_lib)
        self.assertIn("real", bar_real)

        tr_est = self.base / "tr_est.jsonl"
        tr_est.write_text(json.dumps({"type": "USER_INPUT", "content": "hello " * 100}) + "\n", encoding="utf-8")
        m_est = usb.compute_memory_metrics(str(tr_est), 400000)
        self.assertEqual(m_est["source"], "char_estimate")
        bar_est, _ = usb.build_html(types.SimpleNamespace(lang="it", **ns_base), m_est, {"git": "none", "status_ok": False, "dirty": False, "dirty_count": 0}, None, reg_lib=reg_lib)
        self.assertIn("stima", bar_est)

    def test_05_passive_restart_dormancy_and_bridge_wake_notification(self) -> None:
        reg = reg_lib.empty_registry()
        reg["trees"]["orch-r"] = {
            "root_chat_id": "orch-r",
            "active_regia_id": "orch-r",
            "project_title": "Restart Test",
            "status": "ACTIVE",
        }
        reg["nodes"]["orch-r"] = {
            "chat_id": "orch-r",
            "root_chat_id": "orch-r",
            "role": "regia",
            "status": "ACTIVE",
            "title": "*0 RestartTest — Orch Restart",
            "ls_address": "127.0.0.1:41001",
            "project_id": "proj-1",
            "workspace_path": str(self.workspace),
        }
        reg["nodes"]["child-r"] = {
            "chat_id": "child-r",
            "root_chat_id": "orch-r",
            "parent_chat_id": "orch-r",
            "role": "figlio",
            "status": "ACTIVE",
            "title": "*1 RestartTest · Backend — Worker",
            "ls_address": "127.0.0.1:41001",
            "project_id": "proj-2",
            "workspace_path": str(self.base / "other_ws"),
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # First call records baseline server address (not a restart)
        first = reg_lib.sync_server_session_restart("127.0.0.1:41001")
        self.assertFalse(first["restarted"])
        self.assertTrue(os.path.isfile(reg_lib.SERVER_SESSION_PATH))

        # Changing LS address marks active chats dormant passively (zero timers)
        second = reg_lib.sync_server_session_restart("127.0.0.1:41999")
        self.assertTrue(second["restarted"])
        self.assertEqual(second["marked_dormant"], 2)
        updated_reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertTrue(updated_reg["nodes"]["orch-r"]["dormant_after_restart"])
        self.assertTrue(updated_reg["nodes"]["child-r"]["dormant_after_restart"])

        # Bridge send to dormant Orchestrator triggers wakeup desktop notification
        os.environ["ANTIGRAVITY_LS_ADDRESS"] = "127.0.0.1:41999"
        with mock.patch.object(reg_lib, "send_notification", return_value=(True, "ok")) as mock_notif:
            rc_bs, bs = self._run_gm_json([
                "bridge-send",
                "--from", "child-r",
                "--to", "orch-r",
                "--summary", "API done, ready to integrate",
            ])
        self.assertEqual(rc_bs, 0)
        self.assertEqual(bs["to_chat_id"], "orch-r")
        self.assertTrue(bs["is_dormant"])
        self.assertTrue(bs.get("auto_notified_dormant_regia"))
        mock_notif.assert_called_once()

    def test_06_pre_tool_use_secret_read_and_write_guard(self) -> None:
        reg = reg_lib.empty_registry()
        reg["trees"]["orch-s"] = {"root_chat_id": "orch-s", "active_regia_id": "orch-s", "status": "ACTIVE"}
        reg["nodes"]["orch-s"] = {"chat_id": "orch-s", "root_chat_id": "orch-s", "role": "regia", "status": "ACTIVE", "workspace_path": str(self.workspace)}
        reg["nodes"]["child-s"] = {
            "chat_id": "child-s",
            "root_chat_id": "orch-s",
            "role": "figlio",
            "status": "ACTIVE",
            "workspace_path": str(self.workspace),
            "owned_paths": ["frontend/src"],
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # Child read_file / view_file on secret files -> deny
        for secret_rel in (".env", ".env.production", "keys/server.key", "certs/app.p8", "service_account_credentials.json"):
            for tool_name in ("read_file", "view_file"):
                res = god_mode_hook.handle_pre_tool_use({
                    "conversationId": "child-s",
                    "cwd": str(self.workspace),
                    "toolCall": {"name": tool_name, "args": {"Path": str(self.workspace / secret_rel)}},
                })
                self.assertEqual(res["decision"], "deny", f"Expected deny for {tool_name} on {secret_rel}")

        # .env.example / .env.sample / .template -> allow
        for tpl_rel in (".env.example", ".env.sample", "config.env.template"):
            res = god_mode_hook.handle_pre_tool_use({
                "conversationId": "child-s",
                "cwd": str(self.workspace),
                "toolCall": {"name": "read_file", "args": {"Path": str(self.workspace / tpl_rel)}},
            })
            self.assertEqual(res["decision"], "allow", f"Expected allow for read_file on {tpl_rel}")

        # Shell secret read (cat .env / head server.key) -> deny
        res_cat = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-s",
            "cwd": str(self.workspace),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "cat .env.production"}},
        })
        self.assertEqual(res_cat["decision"], "deny")

        # Child write_file containing literal secret pattern -> deny
        fake_key = _make_fake_token("AIza", "SyMockSecretKey123456789012345678901")
        res_wr = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-s",
            "cwd": str(self.workspace),
            "toolCall": {
                "name": "write_file",
                "args": {"Path": str(self.workspace / "frontend/src/cfg.ts"), "Content": f"export const k = '{fake_key}';\n"},
            },
        })
        self.assertEqual(res_wr["decision"], "deny")
        self.assertIn("secret guard", res_wr["reason"].lower())

        # Regia may still inspect .env
        res_regia = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-s",
            "cwd": str(self.workspace),
            "toolCall": {"name": "read_file", "args": {"Path": str(self.workspace / ".env")}},
        })
        self.assertEqual(res_regia["decision"], "allow")

    def test_07_three_level_verdicts_and_fail_closed_fallback(self) -> None:
        prod_dir = self.base / "prod_app"
        prod_dir.mkdir(parents=True, exist_ok=True)
        reg = reg_lib.empty_registry()
        reg["trees"]["orch-3"] = {
            "root_chat_id": "orch-3",
            "active_regia_id": "orch-3",
            "status": "ACTIVE",
            "prod_paths": [str(prod_dir)],
        }
        reg["nodes"]["orch-3"] = {"chat_id": "orch-3", "root_chat_id": "orch-3", "role": "regia", "status": "ACTIVE", "workspace_path": str(self.workspace)}
        reg["nodes"]["child-3"] = {
            "chat_id": "child-3",
            "root_chat_id": "orch-3",
            "role": "figlio",
            "status": "ACTIVE",
            "workspace_path": str(self.workspace),
            "owned_paths": ["frontend/src"],
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # allow: strictly read-only (including AST-verified read-only python3 -c) & write inside owned_paths
        for safe_cmd in (
            "git status",
            "ls -la",
            "echo hi > frontend/src/note.txt",
            "python3 -c 'print(1)'",
            "python3 -c 'from pathlib import Path; print(Path(\"README.md\").read_text().replace(\"a\", \"b\"))'",
            'python3 -c \'import json\nwith open("/tmp/steps/267/output.txt") as f:\n    raw = json.load(f)\nprint(len(raw["text"]))\n\'',
        ):
            res = god_mode_hook.handle_pre_tool_use({
                "conversationId": "child-3",
                "cwd": str(self.workspace),
                "toolCall": {"name": "run_command", "args": {"CommandLine": safe_cmd}},
            })
            self.assertEqual(res["decision"], "allow", f"Expected allow for: {safe_cmd} -> {res}")

        # force_ask: indirect/ambiguous or mutating inline shell commands
        for grey_cmd in (
            "python3 -c \"open('frontend/src/x.txt', 'w').write('x')\"",
            "python3 -c \"from pathlib import Path; Path('frontend/src/x.txt').write_text('x')\"",
            "python3 -c \"from pathlib import Path; Path('frontend/src/a.txt').replace('b.txt')\"",
            "python3 -c \"import subprocess; subprocess.run(['ls'])\"",
            "python3 -c \"import os; os.remove('x.txt')\"",
            "npm install lodash",
            "curl https://example.test",
            "echo $(pwd) > frontend/src/out.txt",
        ):
            res = god_mode_hook.handle_pre_tool_use({
                "conversationId": "child-3",
                "cwd": str(self.workspace),
                "toolCall": {"name": "run_command", "args": {"CommandLine": grey_cmd}},
            })
            self.assertEqual(res["decision"], "force_ask", f"Expected force_ask for: {grey_cmd} -> {res}")

        # deny: secret read inside inline python
        res_py_sec = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-3",
            "cwd": str(self.workspace),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 -c \"print(open('.env').read())\""}},
        })
        self.assertEqual(res_py_sec["decision"], "deny", res_py_sec)

        # deny: git commit / prod_path target
        res_commit = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-3",
            "cwd": str(self.workspace),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m test"}},
        })
        self.assertEqual(res_commit["decision"], "deny")

        res_prod = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-3",
            "cwd": str(self.workspace),
            "toolCall": {"name": "write_file", "args": {"Path": str(prod_dir / "index.ts"), "Content": "x"}},
        })
        self.assertEqual(res_prod["decision"], "deny")

        # Fail-closed force_ask on PreToolUse mutative/read exception vs fail-open {} on PreInvocation
        buf_pre = io.StringIO()
        bad_payload = {"conversationId": "child-3", "toolCall": {"name": "write_file", "args": {}}}
        with mock.patch.object(sys, "argv", ["god_mode_hook.py", "--event", "PreToolUse"]), \
             mock.patch.object(god_mode_hook, "_is_disabled_fast", return_value=False), \
             mock.patch.object(god_mode_hook, "_read_stdin_json", return_value=bad_payload), \
             mock.patch.object(god_mode_hook, "handle_pre_tool_use", side_effect=RuntimeError("boom")), \
             redirect_stdout(buf_pre):
            rc = god_mode_hook.run_hook_cli()
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf_pre.getvalue())["decision"], "force_ask")

        buf_inv = io.StringIO()
        with mock.patch.object(sys, "argv", ["god_mode_hook.py", "--event", "PreInvocation"]), \
             mock.patch.object(god_mode_hook, "_is_disabled_fast", return_value=False), \
             mock.patch.object(god_mode_hook, "_read_stdin_json", return_value=bad_payload), \
             mock.patch.object(god_mode_hook, "handle_pre_invocation", side_effect=RuntimeError("boom")), \
             redirect_stdout(buf_inv):
            rc2 = god_mode_hook.run_hook_cli()
        self.assertEqual(rc2, 0)
        self.assertEqual(json.loads(buf_inv.getvalue()), {})

    def test_08_post_tool_use_lockless_fast_path_and_transcript_path(self) -> None:
        reg = reg_lib.empty_registry()
        reg["trees"]["orch-p"] = {
            "root_chat_id": "orch-p",
            "active_regia_id": "orch-p",
            "status": "ACTIVE",
            "locks": {},
        }
        reg["nodes"]["child-p"] = {
            "chat_id": "child-p",
            "root_chat_id": "orch-p",
            "role": "figlio",
            "status": "ACTIVE",
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        with mock.patch.object(reg_lib, "renew_locks_heartbeat") as mock_hb:
            res_fast = god_mode_hook.handle_post_tool_use({
                "conversationId": "child-p",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}},
            })
        self.assertEqual(res_fast, {})
        mock_hb.assert_not_called()

        # When this chat holds a lock, heartbeat IS renewed
        reg["trees"]["orch-p"]["locks"] = {"browser": {"holder_chat_id": "child-p", "expires_at": 9999999999.0}}
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        with mock.patch.object(reg_lib, "renew_locks_heartbeat") as mock_hb2:
            god_mode_hook.handle_post_tool_use({"conversationId": "child-p", "toolCall": {"name": "browser_click", "args": {}}})
        mock_hb2.assert_called_once_with("child-p")

        # Multi-edition transcriptPath pass-through
        cli_tr = self.base / "custom_editions" / "antigravity-cli" / "brain" / "chat-xyz" / ".system_generated" / "logs" / "transcript.jsonl"
        cli_tr.parent.mkdir(parents=True, exist_ok=True)
        cli_tr.write_text("", encoding="utf-8")
        resolved_brain = reg_lib.resolve_brain_dir_from_transcript(str(cli_tr))
        self.assertEqual(resolved_brain, str(self.base / "custom_editions" / "antigravity-cli" / "brain"))
        self.assertEqual(
            reg_lib.get_brain_chat_dir("chat-xyz", transcript_path=str(cli_tr)),
            str(self.base / "custom_editions" / "antigravity-cli" / "brain" / "chat-xyz"),
        )

    def test_09_compact_titles_tags_legacy_parser_and_external_error(self) -> None:
        compact = reg_lib.format_chat_title(
            "Launch App",
            "figlio",
            "frontend",
            "Build Header",
            generation=2,
            seq_label="*1",
        )
        self.assertEqual(compact, "Dept 1 | Launch App — Build Header (P2)")
        parsed_new = reg_lib.parse_chat_title(compact)
        self.assertEqual(parsed_new["format_version"], "v2.1")
        self.assertEqual(parsed_new["seq_label"], "*1")
        self.assertEqual(parsed_new["role"], "child")
        self.assertEqual(parsed_new["generation"], 2)

        parsed_v14 = reg_lib.parse_chat_title("*1 LaunchApp R2 · Frontend — Build Header")
        self.assertEqual(parsed_v14["format_version"], "v1.4")
        self.assertEqual(parsed_v14["seq_label"], "*1")
        self.assertEqual(parsed_v14["role"], "child")
        self.assertEqual(parsed_v14["generation"], 2)

        parsed_legacy = reg_lib.parse_chat_title("[GM | Launch App | Gen2 > Backend] API Work")
        self.assertEqual(parsed_legacy["project_tag"], "Launch App")
        self.assertEqual(parsed_legacy["area"], "Backend")
        self.assertEqual(parsed_legacy["generation"], 2)

        parsed_v11 = reg_lib.parse_chat_title("[GM | LaunchApp | Child *1 R2 | Backend | 261205] API Work")
        self.assertEqual(parsed_v11["seq_label"], "*1")
        self.assertEqual(parsed_v11["area"], "Backend")
        self.assertEqual(parsed_v11["generation"], 2)

        tags = reg_lib.format_chat_tags("gm-1", "Launch App", "regia", "custom", "regia", seq_label="*0", date_code="261205")
        self.assertIn("gm", tags)
        self.assertIn("god-mode", tags)
        self.assertTrue(any(t.startswith("tag:") for t in tags))
        self.assertIn("role:regia", tags)
        self.assertIn("seq:0", tags)

        # Friendly 2-line external terminal error with zero Traceback when LS env is absent
        clean_env = os.environ.copy()
        clean_env.pop("ANTIGRAVITY_LS_ADDRESS", None)
        clean_env.pop("ANTIGRAVITY_CSRF_TOKEN", None)
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "god_mode.py"), "discover-projects"],
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("Traceback", proc.stderr)
        err_lines = [ln for ln in proc.stderr.strip().splitlines() if ln.strip()]
        self.assertLessEqual(len(err_lines), 2)
        self.assertGreaterEqual(len(err_lines), 1)

    def test_10_v1_4_repo_compliance_artifacts_and_untracked_audit(self) -> None:
        skill_lines = (REPO_ROOT / "skills" / "god-mode" / "SKILL.md").read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(skill_lines), 95)

        lic_text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("Elastic License 2.0", lic_text)
        self.assertIn("Nicola Cuomo", lic_text)

        pmeta = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(pmeta["version"], "2.1.7")
        self.assertEqual(pmeta["license"], "ELv2")
        self.assertIn("Matryoshka", pmeta["description"])

        readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        for forbidden in ("Sub-5ms", "physically blocked", "before a single byte hits disk"):
            self.assertNotIn(forbidden, readme_text)

        ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("security_audit.py", ci_text)
        self.assertIn("unittest", ci_text)

        # Every file in gm_core/, docs/, references/, tests/, and CI must pass security_audit.audit_text
        extra_paths = list((REPO_ROOT / "scripts" / "gm_core").glob("*.py")) + [
            REPO_ROOT / "LICENSE",
            REPO_ROOT / "CONTRIBUTING.md",
            REPO_ROOT / "CHANGELOG.md",
            REPO_ROOT / "DEV_DIARY.md",
            REPO_ROOT / "README.md",
            REPO_ROOT / "plugin.json",
            REPO_ROOT / "docs" / "ADVANCED_ARCHITECTURE.md",
            REPO_ROOT / "skills" / "god-mode" / "SKILL.md",
            REPO_ROOT / "skills" / "god-mode" / "references" / "CLI_AND_RECOVERY.md",
            REPO_ROOT / ".github" / "workflows" / "ci.yml",
            REPO_ROOT / "tests" / "test_god_mode_v1_4.py",
        ]
        for p in extra_paths:
            rel = str(p.relative_to(REPO_ROOT))
            res = security_audit.audit_text(p.read_text(encoding="utf-8"), source_label=rel)
            self.assertEqual(res["findings"], [], f"Zero-leak audit findings on {rel}: {res['findings']}")


if __name__ == "__main__":
    unittest.main()
