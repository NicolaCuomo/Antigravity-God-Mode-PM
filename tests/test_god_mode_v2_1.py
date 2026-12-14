#!/usr/bin/env python3
"""
Unit and integration tests for God Mode v2.1.0 field improvements:
- Model-aware context window & lucidity threshold in update_status_bar.py and gm_core hooks
- Briefing Director label rename (SKILL.md) & <= 80-line check
- Mature Chat & 2-Wave Execution + Flash subagent guidance in SKILL.md and coding child spawns
"""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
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
from gm_core import adapters as gm_adapters  # noqa: E402
import update_status_bar as usb  # noqa: E402


class GodModeV21TestSuite(unittest.TestCase):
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
        os.environ["ANTIGRAVITY_CSRF_TOKEN"] = "tok-v21-suite"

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

    def test_01_resolve_model_context_window(self) -> None:
        self.assertEqual(usb.resolve_model_context_window("gemini-4-hydrogen-high"), 1_000_000)
        self.assertEqual(usb.resolve_model_context_window("gemini-3-pro"), 1_000_000)
        self.assertEqual(usb.resolve_model_context_window("gemini-2.5-pro"), 1_000_000)
        self.assertEqual(usb.resolve_model_context_window("gemini-2.0-flash"), 1_000_000)
        self.assertEqual(usb.resolve_model_context_window("gemini-1.5-pro"), 1_000_000)
        self.assertEqual(usb.resolve_model_context_window("claude-sonnet-4-5"), 200_000)
        self.assertEqual(usb.resolve_model_context_window("claude-opus-4-6[1m]"), 1_000_000)
        self.assertEqual(usb.resolve_model_context_window("claude-sonnet-4-1m"), 1_000_000)
        self.assertEqual(usb.resolve_model_context_window("gpt-4o"), 128_000)
        self.assertEqual(usb.resolve_model_context_window("gpt-4.1"), 1_000_000)
        self.assertEqual(usb.resolve_model_context_window("o3"), 200_000)
        self.assertEqual(usb.resolve_model_context_window("o4-mini"), 200_000)
        self.assertIsNone(usb.resolve_model_context_window(None))
        self.assertIsNone(usb.resolve_model_context_window(""))
        self.assertIsNone(usb.resolve_model_context_window("custom-unknown"))

    def test_02_model_aware_metrics_1m_lucidity_and_backward_compat(self) -> None:
        # 1) Gemini 1M model at 431k tokens -> 43.1% ATTENZIONE (not SATURA / 108%)
        tr_gem = self.base / "tr_gem.jsonl"
        tr_gem.write_text(
            json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen-high", "input_tokens": 431_000}) + "\n",
            encoding="utf-8",
        )
        m_gem = usb.compute_memory_metrics(str(tr_gem))
        self.assertEqual(m_gem["model"], "gemini-4-hydrogen-high")
        self.assertEqual(m_gem["model_window"], 1_000_000)
        self.assertEqual(m_gem["lucidity_threshold"], 400_000)
        self.assertEqual(m_gem["effective_threshold"], 1_000_000)
        self.assertTrue(m_gem["lucidity_exceeded"])
        self.assertEqual(m_gem["pct"], 43.1)

        lvl_it, color_it, width_it = usb.memory_level(
            m_gem["pct"], compactions=0, max_compacts=3, lang="it", lucidity_exceeded=m_gem["lucidity_exceeded"]
        )
        self.assertEqual(lvl_it, "ATTENZIONE")
        self.assertEqual(color_it, "var(--warning)")
        self.assertEqual(width_it, "43.1")

        lvl_en, color_en, _ = usb.memory_level(
            m_gem["pct"], compactions=0, max_compacts=3, lang="en", lucidity_exceeded=m_gem["lucidity_exceeded"]
        )
        self.assertEqual(lvl_en, "WARNING")
        self.assertEqual(color_en, "var(--warning)")

        ns = types.SimpleNamespace(
            lang="it",
            threshold=400_000,
            max_compacts=3,
            nota="",
            locale="OK",
            git="OK",
            build="OK",
            live="ATTESA",
            argomento="OK",
            folder_moved=False,
            project_type=None,
            department=None,
        )
        html_it, _ = usb.build_html(ns, m_gem, {"git": "OK", "dirty_count": 0}, None, reg_lib=reg_lib)
        self.assertNotIn("\n\n", html_it)
        self.assertIn("431k/1000k", html_it)
        self.assertIn("ATTENZIONE", html_it)
        self.assertIn("(lucidita 400k)", html_it)
        self.assertIn("400k", html_it)
        self.assertNotIn("SATURA", html_it)

        # True saturation on 1M (>85%) triggers SATURA
        tr_gem_full = self.base / "tr_gem_full.jsonl"
        tr_gem_full.write_text(
            json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen-high", "input_tokens": 860_000}) + "\n",
            encoding="utf-8",
        )
        m_full = usb.compute_memory_metrics(str(tr_gem_full))
        self.assertEqual(m_full["pct"], 86.0)
        lvl_full, _, width_full = usb.memory_level(
            m_full["pct"], compactions=0, max_compacts=3, lang="it", lucidity_exceeded=m_full["lucidity_exceeded"]
        )
        self.assertEqual(lvl_full, "SATURA")
        self.assertEqual(width_full, "100.0")

        # 2) Transcript without "model" -> uses 400_000 for 100% backward compatibility
        tr_nomodel = self.base / "tr_nomodel.jsonl"
        tr_nomodel.write_text(
            json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": 431_000}) + "\n",
            encoding="utf-8",
        )
        m_no = usb.compute_memory_metrics(str(tr_nomodel))
        self.assertIsNone(m_no["model"])
        self.assertIsNone(m_no["model_window"])
        self.assertEqual(m_no["effective_threshold"], 400_000)
        self.assertEqual(m_no["pct"], 107.7)

        # 3) Explicit custom --threshold overrides model window
        m_custom = usb.compute_memory_metrics(str(tr_gem), threshold=500_000)
        self.assertEqual(m_custom["effective_threshold"], 500_000)
        self.assertEqual(m_custom["pct"], 86.2)
        self.assertFalse(m_custom["lucidity_exceeded"])

        out_custom = self.base / "bar_custom.html"
        buf = io.StringIO()
        with mock.patch.object(
            sys,
            "argv",
            [
                "update_status_bar.py",
                "--out", str(out_custom),
                "--chat_id", "chat-custom",
                "--repo", str(self.base),
                "--threshold", "500000",
                "--json",
            ],
        ):
            # Place transcript at expected brain_dir location
            tr_c = self.brain_dir / "chat-custom" / ".system_generated" / "logs" / "transcript.jsonl"
            tr_c.parent.mkdir(parents=True, exist_ok=True)
            tr_c.write_text(
                json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen-high", "input_tokens": 250_000}) + "\n",
                encoding="utf-8",
            )
            with redirect_stdout(buf):
                rc = usb.main()
        self.assertEqual(rc, 0)
        cli_meta = json.loads(buf.getvalue())
        self.assertEqual(cli_meta["effective_threshold"], 500_000)
        self.assertEqual(cli_meta["pct"], 50.0)

    def test_03_hooks_avoid_false_satura_on_1m_models(self) -> None:
        ws = self.base / "ws_1m"
        ws.mkdir(parents=True, exist_ok=True)
        st_dir = self.base / "state_1m"
        self._run_gm_json([
            "init", "--state-dir", str(st_dir), "--project-title", "OneM App",
            "--orchestrator-id", "orch-1m", "--project-id", "proj-1m", "--workspace", str(ws),
        ])

        with mock.patch.object(gm_adapters, "_conv_rpc", return_value={"conversation": {"id": "child-1m"}}):
            rc, _ = self._run_gm_json([
                "spawn-child", "--parent", "orch-1m", "--title", "Frontend UI",
                "--domain", "frontend", "--owned-paths", str(ws / "src"),
            ])
        self.assertEqual(rc, 0)

        tr_child = self.brain_dir / "child-1m" / ".system_generated" / "logs" / "transcript.jsonl"
        tr_child.parent.mkdir(parents=True, exist_ok=True)
        tr_child.write_text(
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "model": "gemini-4-hydrogen-high",
                "input_tokens": 431_000,
                "text": "Wave 1 progress complete.",
            }) + "\n",
            encoding="utf-8",
        )

        god_mode_hook.handle_stop({
            "conversationId": "child-1m",
            "transcriptPath": str(tr_child),
            "modelName": "gemini-4-hydrogen-high",
        })
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertEqual(reg["nodes"]["child-1m"]["memory_pct"], 43.1)

        pre_child = god_mode_hook.handle_pre_invocation({
            "conversationId": "child-1m",
            "invocationNum": 2,
            "transcriptPath": str(tr_child),
            "modelName": "gemini-4-hydrogen-high",
        })
        sys_msg = "\n".join(s["systemMessage"]["systemMessage"] for s in pre_child.get("injectSteps", []))
        self.assertNotIn("Critical Context", sys_msg)

    def test_04_skill_md_briefing_director_and_2wave_spawn(self) -> None:
        skill_text = (REPO_ROOT / "skills" / "god-mode" / "SKILL.md").read_text(encoding="utf-8")
        lines = skill_text.splitlines()
        self.assertLessEqual(len(lines), 80)
        self.assertIn("Briefing Director (`**D` Vertical Tree)", skill_text)
        self.assertNotIn("Jarvis", skill_text)
        self.assertIn("2-Wave", skill_text)
        self.assertIn("Flash", skill_text)

        ws = self.base / "ws_wave"
        ws.mkdir(parents=True, exist_ok=True)
        st_dir = self.base / "state_wave"
        self._run_gm_json([
            "init", "--state-dir", str(st_dir), "--project-title", "Wave App",
            "--orchestrator-id", "orch-wave", "--project-id", "proj-wave", "--workspace", str(ws),
        ])

        captured_prompts: dict[str, str] = {}
        ids = iter(["child-fe", "child-docs"])

        def _fake_rpc(method: str, payload: dict) -> dict:
            if method == "CreateConversation":
                cid = next(ids)
                captured_prompts[cid] = payload["prompt"][0]["text"]
                return {"conversation": {"id": cid}}
            return {}

        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_fake_rpc):
            rc1, out1 = self._run_gm_json([
                "spawn-child", "--parent", "orch-wave", "--title", "UI Panel",
                "--domain", "frontend", "--owned-paths", str(ws / "fe"),
            ])
            rc2, out2 = self._run_gm_json([
                "spawn-child", "--parent", "orch-wave", "--title", "Release Notes",
                "--domain", "docs_copy", "--owned-paths", str(ws / "docs"),
            ])
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)

        fe_handover = Path(out1["handover_path"]).read_text(encoding="utf-8")
        docs_handover = Path(out2["handover_path"]).read_text(encoding="utf-8")
        self.assertIn("2-Wave", fe_handover)
        self.assertIn("Flash", fe_handover)
        self.assertIn("2-Wave", captured_prompts["child-fe"])
        self.assertIn("Flash", captured_prompts["child-fe"])
        self.assertNotIn("2-Wave", docs_handover)
        self.assertNotIn("2-Wave", captured_prompts["child-docs"])


if __name__ == "__main__":
    unittest.main()
