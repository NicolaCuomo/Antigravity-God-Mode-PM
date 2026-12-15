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

    def test_05_v2_1_unified_chat_titles_all_roles_it_en_and_fallbacks(self) -> None:
        # 1. All 5 roles in English (generation=1 -> no (P1); generation>1 -> (P<N>))
        self.assertEqual(
            reg_lib.format_chat_title("Acme Corp", "director", "operations", "Roadmap 2027", lang="en"),
            "DIRECTOR | Acme Corp — Roadmap 2027",
        )
        self.assertEqual(
            reg_lib.format_chat_title("Acme Corp", "director", "operations", "Acme Corp", generation=2, lang="en"),
            "DIRECTOR | Acme Corp — General Command (P2)",
        )
        self.assertEqual(
            reg_lib.format_chat_title("Demo App", "release_regia", "devops_infra", "Cloud Run", lang="en"),
            "RELEASE | Demo App — Cloud Run",
        )
        self.assertEqual(
            reg_lib.format_chat_title("Demo App", "release", "devops_infra", "", generation=3, lang="en"),
            "RELEASE | Demo App — Deploy (P3)",
        )
        self.assertEqual(
            reg_lib.format_chat_title("Partner Alpha", "orchestrator", "custom", "API Migration", lang="en"),
            "ORCH | Partner Alpha — API Migration",
        )
        self.assertEqual(
            reg_lib.format_chat_title("Partner Alpha", "regia", "custom", "Partner Alpha", generation=1, lang="en"),
            "ORCH | Partner Alpha — Coordination",
        )
        self.assertEqual(
            reg_lib.format_chat_title("Demo App", "child", "frontend", "Settings UI", seq_label="*1", lang="en"),
            "Dept 1 | Demo App — Settings UI",
        )
        self.assertEqual(
            reg_lib.format_chat_title("Demo App", "figlio", "backend", "Demo App", generation=6, seq_label="*11", lang="en"),
            "Dept 11 | Demo App — Task (P6)",
        )
        self.assertEqual(
            reg_lib.format_chat_title("Demo App", "grandchild", "qa_testing", "Smoke Suite", generation=2, seq_label="*2.1", lang="en"),
            "Dept 2.1 | Demo App — Smoke Suite (P2)",
        )
        self.assertEqual(
            reg_lib.format_chat_title("Personal", "single", "custom", "Quarterly Audit", lang="en"),
            "Personal — Quarterly Audit",
        )
        self.assertEqual(
            reg_lib.format_chat_title("Personal", "standalone", "custom", "Quarterly Audit", generation=2, lang="en"),
            "Personal — Quarterly Audit (P2)",
        )
        self.assertEqual(
            reg_lib.format_chat_title("Antigravity", None, "custom", "", lang="en"),
            "Antigravity — Task",
        )

        # 2. All 5 roles in Italian via DEFAULT_LANGUAGE="it" and explicit lang="it"
        cfg_it = Path(os.environ["GOD_MODE_LOCAL_CONFIG"])
        cfg_it.write_text(json.dumps({"language": "it"}), encoding="utf-8")
        reg_lib.reload_config()
        try:
            self.assertEqual(reg_lib.DEFAULT_LANGUAGE, "it")
            self.assertEqual(
                reg_lib.format_chat_title("Acme Corp", "director", "operations", "Acme Corp"),
                "DIRETTORE | Acme Corp — Comando Generale",
            )
            self.assertEqual(
                reg_lib.format_chat_title("Acme Corp", "director", "operations", "Direttore - Governance", generation=2),
                "DIRETTORE | Acme Corp — Governance (P2)",
            )
            self.assertEqual(
                reg_lib.format_chat_title("Demo App", "rilasci", "devops_infra", "Rilasci"),
                "RILASCI | Demo App — Deploy",
            )
            self.assertEqual(
                reg_lib.format_chat_title("Demo App", "release_regia", "devops_infra", "Rilasci - Produzione", generation=2),
                "RILASCI | Demo App — Produzione (P2)",
            )
            self.assertEqual(
                reg_lib.format_chat_title("Partner Alpha", "regia", "custom", "Partner Alpha"),
                "REGIA | Partner Alpha — Coordinamento",
            )
            self.assertEqual(
                reg_lib.format_chat_title("Partner Alpha", "regia", "custom", "[R2] Regia: Piano Lancio", generation=2),
                "REGIA | Partner Alpha — Piano Lancio (P2)",
            )
            self.assertEqual(
                reg_lib.format_chat_title("Demo App", "figlio", "frontend", "Modale Utenti", seq_label="*3"),
                "Reparto 3 | Demo App — Modale Utenti",
            )
            self.assertEqual(
                reg_lib.format_chat_title("Demo App", "nipote", "qa_testing", "Test E2E", generation=4),
                "Reparto 1.1 | Demo App — Test E2E (P4)",
            )
            self.assertEqual(
                reg_lib.format_chat_title(
                    "Demo App", "figlio", "backend", "Webhook Sync",
                    cross_project_name="Partner Alpha", seq_label="*2",
                ),
                "Reparto 2 | Demo App>Partner Alpha — Webhook Sync",
            )
            self.assertEqual(
                reg_lib.format_chat_title("Personal", "plain", "custom", "Revisione Budget", generation=2),
                "Personal — Revisione Budget (P2)",
            )
        finally:
            cfg_it.unlink(missing_ok=True)
            reg_lib.reload_config()

        # 3. Explicit human project_tag override vs machine CamelCase project_tag ignored in visible title
        self.assertEqual(
            reg_lib.format_chat_title(
                "Backend Monorepo", "regia", "custom", "Core API",
                project_tag="Partner Alpha", lang="en",
            ),
            "ORCH | Partner Alpha — Core API",
        )
        self.assertEqual(
            reg_lib.format_chat_title(
                "Demo App", "regia", "custom", "Core API",
                project_tag="DemoApp", lang="en",
            ),
            "ORCH | Demo App — Core API",
        )
        tags = reg_lib.format_chat_tags("gm-v21", "Demo App", "release_regia", "devops_infra", "release", generation=2)
        self.assertIn("tag:DemoApp", tags)
        self.assertIn("seq:0", tags)
        self.assertIn("r2", tags)

    def test_06_v2_1_parse_chat_title_backward_compat_and_multi_rollover(self) -> None:
        # 1. Parse v2.1 across IT/EN roles and (P<N>) / (Parte <N>) / (Part <N>)
        cases_v21 = [
            (
                "DIRETTORE | Acme Corp — Comando Generale",
                {"role": "director", "seq_label": "**D", "generation": 1, "project_tag": "Acme Corp", "topic": "Comando Generale"},
            ),
            (
                "DIRECTOR | Acme Corp — Roadmap (P2)",
                {"role": "director", "seq_label": "**D", "generation": 2, "project_tag": "Acme Corp", "topic": "Roadmap"},
            ),
            (
                "RILASCI | Demo App — Deploy (Parte 3)",
                {"role": "release_regia", "seq_label": "*0", "generation": 3, "project_tag": "Demo App", "topic": "Deploy"},
            ),
            (
                "RELEASE | Demo App — Cloud Run (Part 4)",
                {"role": "release_regia", "seq_label": "*0", "generation": 4, "project_tag": "Demo App", "topic": "Cloud Run"},
            ),
            (
                "REGIA | Partner Alpha — Piano Lancio (P2)",
                {"role": "orchestrator", "seq_label": "*0", "generation": 2, "project_tag": "Partner Alpha", "topic": "Piano Lancio"},
            ),
            (
                "ORCH | Partner Alpha — Main Plan",
                {"role": "orchestrator", "seq_label": "*0", "generation": 1, "project_tag": "Partner Alpha", "topic": "Main Plan"},
            ),
            (
                "Reparto 11 | Demo App — Settings UI (P5)",
                {"role": "child", "seq_label": "*11", "generation": 5, "project_tag": "Demo App", "topic": "Settings UI"},
            ),
            (
                "Dept 2.1 | Demo App — Smoke Suite (P2)",
                {"role": "grandchild", "seq_label": "*2.1", "generation": 2, "project_tag": "Demo App", "topic": "Smoke Suite"},
            ),
        ]
        for raw_t, expected in cases_v21:
            p = reg_lib.parse_chat_title(raw_t)
            self.assertTrue(p["is_god_mode"], raw_t)
            self.assertEqual(p["format_version"], "v2.1", raw_t)
            self.assertIsNone(p["area"], raw_t)
            self.assertIsNone(p["date_code"], raw_t)
            for k, v in expected.items():
                self.assertEqual(p[k], v, f"{raw_t} -> {k}")

        # 2. Parse v2.0, v1.4, legacy_v1_1, and plain without regression
        p_v20 = reg_lib.parse_chat_title("**D AcmeCorp R2 — Director Roadmap")
        self.assertEqual((p_v20["format_version"], p_v20["role"], p_v20["seq_label"], p_v20["generation"], p_v20["topic"]),
                         ("v2.0", "director", "**D", 2, "Roadmap"))

        p_v14_orch = reg_lib.parse_chat_title("*0 DemoApp R2 — Regia Piano Lancio")
        self.assertEqual((p_v14_orch["format_version"], p_v14_orch["role"], p_v14_orch["seq_label"], p_v14_orch["generation"], p_v14_orch["topic"]),
                         ("v1.4", "orchestrator", "*0", 2, "Piano Lancio"))

        p_v14_child = reg_lib.parse_chat_title("*1 DemoApp R2 · Frontend — Settings UI")
        self.assertEqual((p_v14_child["format_version"], p_v14_child["role"], p_v14_child["seq_label"], p_v14_child["area"], p_v14_child["generation"]),
                         ("v1.4", "child", "*1", "Frontend", 2))

        p_v14_gc = reg_lib.parse_chat_title("*2.1 DemoApp · QA/Test — Smoke Suite")
        self.assertEqual((p_v14_gc["format_version"], p_v14_gc["role"], p_v14_gc["seq_label"], p_v14_gc["area"], p_v14_gc["generation"]),
                         ("v1.4", "grandchild", "*2.1", "QA/Test", 1))

        p_v11 = reg_lib.parse_chat_title("[GM | DemoApp | REGIA *0 R2 | 261204] Main Topic")
        self.assertEqual((p_v11["format_version"], p_v11["role"], p_v11["seq_label"], p_v11["generation"], p_v11["date_code"], p_v11["topic"]),
                         ("legacy_v1_1", "orchestrator", "*0", 2, "261204", "Main Topic"))

        p_plain = reg_lib.parse_chat_title("Personal — Quick Notes")
        self.assertFalse(p_plain["is_god_mode"])
        self.assertEqual(p_plain["format_version"], "plain")
        self.assertEqual(p_plain["topic"], "Personal — Quick Notes")

        # 3. Multi-rollover P1 -> P2 -> P3 -> P4 and upgrade from v1.1 / v1.4 / v2.0 without duplicate prefixes or (P<N>)
        t1 = reg_lib.format_chat_title("Demo App", "regia", "custom", "Launch Plan", generation=1, lang="it")
        self.assertEqual(t1, "REGIA | Demo App — Launch Plan")
        t2 = reg_lib.format_chat_title("Demo App", "regia", "custom", t1, generation=2, lang="it")
        self.assertEqual(t2, "REGIA | Demo App — Launch Plan (P2)")
        t3 = reg_lib.format_chat_title("Demo App", "regia", "custom", t2, generation=3, lang="it")
        self.assertEqual(t3, "REGIA | Demo App — Launch Plan (P3)")
        t4 = reg_lib.format_chat_title("Demo App", "regia", "custom", "REGIA | Demo App — Launch Plan (Parte 3)", generation=4, lang="it")
        self.assertEqual(t4, "REGIA | Demo App — Launch Plan (P4)")

        from_v20 = reg_lib.format_chat_title("Acme Corp", "director", "operations", "**D AcmeCorp R2 — Director Acme Corp", generation=3, lang="en")
        self.assertEqual(from_v20, "DIRECTOR | Acme Corp — General Command (P3)")
        from_v14 = reg_lib.format_chat_title("Demo App", "figlio", "frontend", "*2 DemoApp R2 · Frontend — Settings UI", generation=3, lang="en")
        self.assertEqual(from_v14, "Dept 2 | Demo App — Settings UI (P3)")
        from_v11 = reg_lib.format_chat_title("Demo App", "regia", "custom", "[GM | DemoApp | REGIA *0 R2 | 261204] Main Topic", generation=3, lang="en")
        self.assertEqual(from_v11, "ORCH | Demo App — Main Topic (P3)")
        standalone_p3 = reg_lib.format_chat_title("Personal", "single", "custom", "Personal — Tax Notes (P2)", generation=3, lang="en")
        self.assertEqual(standalone_p3, "Personal — Tax Notes (P3)")

    def test_07_v2_1_cli_release_regia_and_workstream_rollover_p2_p3(self) -> None:
        ws = self.base / "ws_roll_v21"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / ".firebaserc").write_text(json.dumps({"projects": {"default": "demo-app-prod"}}), encoding="utf-8")
        st_dir = self.base / "state_roll_v21"

        rc_init, out_init = self._run_gm_json([
            "init", "--state-dir", str(st_dir), "--project-title", "Demo App",
            "--orchestrator-id", "orch-v21-p1", "--project-id", "proj-v21", "--workspace", str(ws),
        ])
        self.assertEqual(rc_init, 0)
        self.assertEqual(out_init["regia_title"], "ORCH | Demo App — Coordination")

        rc_rr, out_rr = self._run_gm_json(["release-regia-set", "--chat-id", "orch-v21-p1", "--json"])
        self.assertEqual(rc_rr, 0)
        self.assertEqual(out_rr["record"]["regia_title"], "RELEASE | Demo App — Deploy")

        handover_orch = st_dir / "HANDOVER_0_orchestrator.md"
        handover_orch.write_text("# Handover\n" + ("Release control tower active. " * 5), encoding="utf-8")

        seq_ids = iter(["orch-v21-p2", "orch-v21-p3"])

        def _fake_rpc(method: str, payload: dict) -> dict:
            if method == "CreateConversation":
                return {"conversation": {"id": next(seq_ids)}}
            return {}

        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_fake_rpc):
            rc_r2, out_r2 = self._run_gm_json([
                "rollover", "--state-dir", str(st_dir), "--self", "--reason", "Context saturation P1->P2",
            ])
            self.assertEqual(rc_r2, 0)
            self.assertEqual(out_r2["title"], "RELEASE | Demo App — Deploy (P2)")

            rc_r3, out_r3 = self._run_gm_json([
                "rollover", "--state-dir", str(st_dir), "--self", "--reason", "Context saturation P2->P3",
            ])
            self.assertEqual(rc_r3, 0)
            self.assertEqual(out_r3["title"], "RELEASE | Demo App — Deploy (P3)")


if __name__ == "__main__":
    unittest.main()
