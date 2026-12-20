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
from gm_core import bridge_locks as gm_bridge  # noqa: E402
from gm_core import entity_director as gm_ed  # noqa: E402
from gm_core import handover_docs as gm_hdoc  # noqa: E402
from gm_core import orchestrator_planning as gm_plan  # noqa: E402
from gm_core import storage as gm_storage  # noqa: E402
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

    def test_08_rollover_call_order_strictly_before_archive_self_and_child(self) -> None:
        ws = self.base / "ws_order"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "ui").mkdir(parents=True, exist_ok=True)
        (ws / ".firebaserc").write_text(json.dumps({"projects": {"default": "order-prod"}}), encoding="utf-8")
        st_dir = self.base / "state_order"
        st_sister = self.base / "state_sister"

        self._run_gm_json(["init", "--state-dir", str(st_dir), "--project-title", "Order App", "--orchestrator-id", "orch-ord-1", "--project-id", "proj-ord", "--workspace", str(ws)])
        self._run_gm_json(["init", "--state-dir", str(st_sister), "--project-title", "Sister App", "--orchestrator-id", "orch-sis-1", "--project-id", "proj-sis", "--workspace", str(ws)])
        self._run_gm_json(["director-init", "--entity-name", "Order Corp", "--entity-id", "ent-order-corp", "--director-chat-id", "dir-ord-1", "--attach-roots", "orch-ord-1", "orch-sis-1"])
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-ord-1", "--json"])

        spec_p = self.base / "spec_ord.json"
        spec_p.write_text(json.dumps({"workstreams": [{"id": "ui", "domain": "frontend", "title": "Build UI", "owned_paths": ["ui"]}]}), encoding="utf-8")
        self._run_gm_json(["plan", "--state-dir", str(st_dir), "--spec", str(spec_p)])

        spawn_seq = iter(["child-ui-1", "orch-ord-2", "child-ui-2"])
        events: list[str] = []

        orig_migrate = gm_bridge.migrate_unread_bridge_messages
        orig_save = gm_storage.save_json_atomic
        orig_sync = gm_plan._sync_tree_into_global_registry
        orig_map = gm_hdoc.write_master_map
        orig_wmsg = gm_bridge.write_bridge_message

        def _fake_rpc(method: str, payload: dict) -> dict:
            if method == "CreateConversation":
                return {"conversation": {"id": next(spawn_seq)}}
            if method == "UpdateConversation" and (payload.get("annotations") or {}).get("archived"):
                events.append(f"archive:{payload.get('conversationId')}")
            return {}

        def _spy_migrate(f_id: str, t_id: str) -> dict:
            events.append(f"migrate:{f_id}->{t_id}")
            return orig_migrate(f_id, t_id)

        def _spy_save(path: str, data: dict) -> None:
            if os.path.basename(path) == "GOD_MODE_STATE.json" and not data.get("pending_self_rollover"):
                events.append(f"save:{data.get('orchestrator_id')}")
            return orig_save(path, data)

        def _spy_sync(st: dict, **kw) -> None:
            events.append(f"sync:{st.get('orchestrator_id')}")
            return orig_sync(st, **kw)

        def _spy_map(st: dict) -> str:
            events.append(f"map:{st.get('orchestrator_id')}")
            return orig_map(st)

        def _spy_wmsg(*a, **kw) -> dict:
            if kw.get("kind") == "STATUS_UPDATE":
                events.append(f"status_update:{kw.get('to_chat_id')}")
            return orig_wmsg(*a, **kw)

        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_fake_rpc):
            self._run_gm_json(["spawn", "--state-dir", str(st_dir)])
            (st_dir / "HANDOVER_0_orchestrator.md").write_text("# Handover\n" + ("Keep state consistent. " * 4), encoding="utf-8")
            (st_dir / "HANDOVER_1_ui.md").write_text("# UI Handover\n" + ("Keep UI path clean. " * 4), encoding="utf-8")

            events.clear()
            with mock.patch.object(gm_bridge, "migrate_unread_bridge_messages", side_effect=_spy_migrate), \
                 mock.patch.object(gm_storage, "save_json_atomic", side_effect=_spy_save), \
                 mock.patch.object(gm_plan, "_sync_tree_into_global_registry", side_effect=_spy_sync), \
                 mock.patch.object(gm_hdoc, "write_master_map", side_effect=_spy_map), \
                 mock.patch.object(gm_bridge, "write_bridge_message", side_effect=_spy_wmsg):
                rc_self, out_self = self._run_gm_json(["rollover", "--state-dir", str(st_dir), "--self", "--reason", "Order self test"])
            self.assertEqual(rc_self, 0)
            self.assertEqual(out_self["new_chat_id"], "orch-ord-2")

            arch_idx = events.index("archive:orch-ord-1")
            for must_before in (
                "migrate:orch-ord-1->orch-ord-2",
                "save:orch-ord-2",
                "sync:orch-ord-2",
                "map:orch-ord-2",
                "status_update:child-ui-1",
                "status_update:orch-sis-1",
            ):
                self.assertIn(must_before, events, f"Missing event {must_before} in {events}")
                self.assertLess(events.index(must_before), arch_idx, f"{must_before} ran after archive in {events}")

            events.clear()
            with mock.patch.object(gm_bridge, "migrate_unread_bridge_messages", side_effect=_spy_migrate), \
                 mock.patch.object(gm_storage, "save_json_atomic", side_effect=_spy_save), \
                 mock.patch.object(gm_plan, "_sync_tree_into_global_registry", side_effect=_spy_sync), \
                 mock.patch.object(gm_hdoc, "write_master_map", side_effect=_spy_map):
                rc_ch, out_ch = self._run_gm_json(["rollover", "--state-dir", str(st_dir), "--workstream", "ui", "--reason", "Order child test"])
            self.assertEqual(rc_ch, 0)
            self.assertEqual(out_ch["new_chat_id"], "child-ui-2")

            ch_arch_idx = events.index("archive:child-ui-1")
            for must_before in (
                "migrate:child-ui-1->child-ui-2",
                "save:orch-ord-2",
                "sync:orch-ord-2",
                "map:orch-ord-2",
            ):
                self.assertLess(events.index(must_before), ch_arch_idx, f"{must_before} ran after child archive in {events}")

    def test_09_rollover_resilience_when_archive_old_raises_cancel_exception(self) -> None:
        ws = self.base / "ws_resil"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "api").mkdir(parents=True, exist_ok=True)
        (ws / ".firebaserc").write_text(json.dumps({"projects": {"default": "resil-prod"}}), encoding="utf-8")
        st_dir = self.base / "state_resil"

        self._run_gm_json(["init", "--state-dir", str(st_dir), "--project-title", "Resil App", "--orchestrator-id", "orch-res-1", "--project-id", "proj-res", "--workspace", str(ws)])
        self._run_gm_json(["director-init", "--entity-name", "Resil Corp", "--entity-id", "ent-resil", "--director-chat-id", "dir-res-1", "--attach-roots", "orch-res-1"])
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-res-1", "--json"])
        spec_p = self.base / "spec_res.json"
        spec_p.write_text(json.dumps({"workstreams": [{"id": "api", "domain": "backend", "title": "API", "owned_paths": ["api"]}]}), encoding="utf-8")
        self._run_gm_json(["plan", "--state-dir", str(st_dir), "--spec", str(spec_p)])

        spawn_seq = iter(["child-res-1", "orch-res-2"])

        def _rpc_cancel_on_archive(method: str, payload: dict) -> dict:
            if method == "CreateConversation":
                return {"conversation": {"id": next(spawn_seq)}}
            if method == "UpdateConversation" and payload.get("conversationId") == "orch-res-1" and (payload.get("annotations") or {}).get("archived"):
                raise RuntimeError("Step was canceled")
            return {}

        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_rpc_cancel_on_archive):
            self._run_gm_json(["spawn", "--state-dir", str(st_dir)])
            gm_bridge.write_bridge_message(
                from_chat_id="child-res-1", from_project_id="proj-res",
                to_chat_id="orch-res-1", to_project_id="proj-res",
                kind="REPORT", summary="Pending delta before cancel",
            )
            (st_dir / "HANDOVER_0_orchestrator.md").write_text("# Handover\n" + ("Resilient rollover. " * 4), encoding="utf-8")
            rc, out = self._run_gm_json(["rollover", "--state-dir", str(st_dir), "--self", "--reason", "Cancel resilience"])

        self.assertEqual(rc, 0)
        self.assertEqual(out["new_chat_id"], "orch-res-2")
        self.assertIn("Step was canceled", out.get("archive_warning", ""))

        st_saved = json.loads((st_dir / "GOD_MODE_STATE.json").read_text(encoding="utf-8"))
        self.assertEqual(st_saved["orchestrator_id"], "orch-res-2")
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertEqual(reg["trees"]["orch-res-1"]["active_regia_id"], "orch-res-2")
        self.assertEqual(reg["nodes"]["child-res-1"]["parent_chat_id"], "orch-res-2")
        rr_entry = next(iter(reg["release_regias"].values()))
        self.assertEqual(rr_entry["active_regia_id"], "orch-res-2")
        self.assertEqual(len(gm_bridge.peek_unread_bridge_messages("orch-res-2")), 1)
        self.assertEqual(len(gm_bridge.peek_unread_bridge_messages("child-res-1")), 1)

    def test_10_rollover_idempotent_anti_twin_guard(self) -> None:
        ws = self.base / "ws_twin"
        ws.mkdir(parents=True, exist_ok=True)
        st_dir = self.base / "state_twin"
        self._run_gm_json(["init", "--state-dir", str(st_dir), "--project-title", "Twin Guard", "--orchestrator-id", "orch-twin-1", "--workspace", str(ws)])
        (st_dir / "HANDOVER_0_orchestrator.md").write_text("# Handover\n" + ("Prevent twin windows. " * 4), encoding="utf-8")

        create_calls: list[dict] = []

        def _rpc_count(method: str, payload: dict) -> dict:
            if method == "CreateConversation":
                create_calls.append(payload)
                return {"conversation": {"id": f"orch-twin-{len(create_calls) + 1}"}}
            return {}

        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_rpc_count):
            rc1, out1 = self._run_gm_json(["rollover", "--state-dir", str(st_dir), "--self", "--reason", "Context saturation"])
            rc2, out2 = self._run_gm_json(["rollover", "--state-dir", str(st_dir), "--self", "--reason", "Context saturation"])

        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)
        self.assertEqual(len(create_calls), 1)
        self.assertEqual(out1["new_chat_id"], "orch-twin-2")
        self.assertEqual(out2["new_chat_id"], "orch-twin-2")
        self.assertTrue(out2.get("idempotent_reuse"))

    def test_11_director_rollover_and_hierarchy_audit_repairs(self) -> None:
        ws = self.base / "ws_dir_aud"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / ".firebaserc").write_text(json.dumps({"projects": {"default": "dir-aud-prod"}}), encoding="utf-8")
        st_dir = self.base / "state_dir_aud"

        self._run_gm_json(["init", "--state-dir", str(st_dir), "--project-title", "Audit App", "--orchestrator-id", "orch-aud-1", "--project-id", "proj-aud", "--workspace", str(ws)])
        self._run_gm_json([
            "director-init", "--entity-name", "Audit Corp", "--entity-id", "ent-audit-corp",
            "--director-chat-id", "dir-aud-1", "--attach-roots", "orch-aud-1",
        ])
        self._run_gm_json(["director-gate", "--entity-id", "ent-audit-corp", "--gate", "deploy", "--state", "unlocked", "--note", "Approved", "--json"])
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-aud-1", "--json"])

        gm_bridge.write_bridge_message(
            from_chat_id="orch-aud-1", from_project_id="proj-aud",
            to_chat_id="dir-aud-1", to_project_id="proj-aud",
            kind="ESCALATION", summary="Unread message for Director R1",
        )
        d_handover = self.base / "HANDOVER_DIRECTOR.md"
        d_handover.write_text("# Director Handover\n" + ("Continue entity oversight safely. " * 4), encoding="utf-8")

        rpc_calls: list[tuple[str, dict]] = []

        def _rpc_dir(method: str, payload: dict) -> dict:
            rpc_calls.append((method, payload))
            if method == "CreateConversation":
                return {"conversation": {"id": "dir-aud-2"}}
            return {}

        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_rpc_dir):
            rc_dr, out_dr = self._run_gm_json([
                "director-rollover", "--entity-id", "ent-audit-corp", "--handover", str(d_handover),
                "--reason", "Director context saturation", "--json",
            ])
        self.assertEqual(rc_dr, 0)
        self.assertEqual(out_dr["status"], "DIRECTOR_ROLLED_OVER")
        self.assertEqual(out_dr["new_director_id"], "dir-aud-2")
        self.assertEqual(out_dr["regia_roots"], ["orch-aud-1"])
        self.assertFalse(out_dr["gates"]["deploy"]["locked"])
        self.assertEqual(out_dr["migrated_bridge_messages"], 1)
        self.assertEqual(out_dr["notified_regie"], 1)
        self.assertTrue(out_dr["archived_old"])
        self.assertTrue(any(
            m == "UpdateConversation"
            and p.get("conversationId") == "dir-aud-1"
            and (p.get("annotations") or {}).get("archived") is True
            and str((p.get("annotations") or {}).get("title") or "").startswith(("X ARCHIVED |", "X ARCHIVIO |"))
            for m, p in rpc_calls
        ))
        self.assertEqual(len(gm_bridge.peek_unread_bridge_messages("dir-aud-2")), 1)
        self.assertEqual(len(gm_bridge.peek_unread_bridge_messages("orch-aud-1")), 1)

        # Inject all 5 corruption types into registry.json and GOD_MODE_STATE.json
        def _corrupt(cur: dict) -> dict:
            cur["nodes"]["orch-aud-1"]["status"] = "ARCHIVED"
            cur["nodes"]["orch-aud-1"]["superseded_by"] = "orch-aud-2"
            cur["nodes"]["orch-aud-2"] = {
                **cur["nodes"]["orch-aud-1"],
                "chat_id": "orch-aud-2",
                "status": "ACTIVE",
                "superseded_by": None,
                "generation": 2,
                "children_ids": [],
            }
            cur["nodes"]["child-aud-1"] = {
                "chat_id": "child-aud-1",
                "root_chat_id": "orch-aud-1",
                "parent_chat_id": "orch-aud-1",
                "children_ids": [],
                "depth": 1,
                "role": "cantiere",
                "slug": "be",
                "domain": "backend",
                "status": "ACTIVE",
            }
            cur["trees"]["orch-aud-1"]["entity_id"] = None
            cur["nodes"]["dir-ghost-0"] = {
                "chat_id": "dir-ghost-0",
                "root_chat_id": "dir-ghost-0",
                "role": "director",
                "entity_id": "ent-audit-corp",
                "status": "ACTIVE",
            }
            for rec in cur["release_regias"].values():
                rec["active_regia_id"] = "orch-aud-1"
                rec["entity_id"] = None
            return cur

        gm_storage.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _corrupt)
        st_orphan = json.loads((st_dir / "GOD_MODE_STATE.json").read_text(encoding="utf-8"))
        st_orphan["pending_self_rollover"] = {"from_id": "orch-aud-1", "to_id": "orch-aud-twin", "ts": 1.0}
        gm_storage.save_json_atomic(str(st_dir / "GOD_MODE_STATE.json"), st_orphan)

        dry = gm_ed.run_hierarchy_audit(apply=False)
        self.assertEqual(dry["status"], "ISSUES_FOUND")
        kinds = {i["kind"] for i in dry["issues"]}
        for exp_k in ("dead_active_regia", "orphaned_active_child", "stale_release_regia", "unlinked_tree_entity", "orphan_rollover_twin", "ghost_director"):
            self.assertIn(exp_k, kinds, f"Missing {exp_k} in {dry['issues']}")

        rc_doc, doc_out = self._run_gm_json(["doctor", "--workspace", str(ws), "--fix-hierarchy", "--apply", "--json"])
        self.assertEqual(rc_doc, 0, doc_out)
        self.assertEqual(doc_out["checks"]["hierarchy"]["status"], "REPAIRED")
        self.assertEqual(doc_out["checks"]["hierarchy"]["remaining_issues_count"], 0)

        reg_fixed = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertEqual(reg_fixed["trees"]["orch-aud-1"]["active_regia_id"], "orch-aud-2")
        self.assertEqual(reg_fixed["trees"]["orch-aud-1"]["entity_id"], "ent-audit-corp")
        self.assertEqual(reg_fixed["nodes"]["child-aud-1"]["parent_chat_id"], "orch-aud-2")
        self.assertEqual(reg_fixed["nodes"]["dir-ghost-0"]["status"], "ARCHIVED")
        self.assertEqual(reg_fixed["nodes"]["dir-ghost-0"]["superseded_by"], "dir-aud-2")
        rr_fixed = next(iter(reg_fixed["release_regias"].values()))
        self.assertEqual(rr_fixed["active_regia_id"], "orch-aud-2")
        self.assertEqual(rr_fixed["entity_id"], "ent-audit-corp")

    def test_12_ghost_director_blocked_in_org_context_and_pre_invocation(self) -> None:
        ws = self.base / "ws_ghost"
        ws.mkdir(parents=True, exist_ok=True)
        st_dir = self.base / "state_ghost"
        self._run_gm_json(["init", "--state-dir", str(st_dir), "--project-title", "Ghost Test", "--orchestrator-id", "orch-gh-1", "--workspace", str(ws)])
        self._run_gm_json([
            "director-init", "--entity-name", "Ghost Corp", "--entity-id", "ent-ghost-corp",
            "--director-chat-id", "dir-old-1", "--attach-roots", "orch-gh-1",
        ])
        self._run_gm_json([
            "director-init", "--entity-name", "Ghost Corp", "--entity-id", "ent-ghost-corp",
            "--director-chat-id", "dir-new-2",
        ])

        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertEqual(reg["nodes"]["dir-old-1"]["status"], "ARCHIVED")
        self.assertEqual(reg["nodes"]["dir-old-1"]["superseded_by"], "dir-new-2")
        self.assertIsNone(gm_ed.get_director_org_context(reg, "dir-old-1"))
        self.assertIsNotNone(gm_ed.get_director_org_context(reg, "dir-new-2"))

        pre_old = god_mode_hook.handle_pre_invocation({"conversationId": "dir-old-1"})
        old_txt = "\n".join(s["systemMessage"]["systemMessage"] for s in pre_old.get("injectSteps", []))
        self.assertNotIn("Ghost Corp", old_txt)
        self.assertNotIn("ent-ghost-corp", old_txt)

        pre_new = god_mode_hook.handle_pre_invocation({"conversationId": "dir-new-2"})
        new_txt = "\n".join(s["systemMessage"]["systemMessage"] for s in pre_new.get("injectSteps", []))
        self.assertIn("Ghost Corp", new_txt)

    def test_13_same_project_bridge_send_prioritizes_live_send_message_without_false_dormant(self) -> None:
        from gm_core import hook_policies as gm_hp

        os.environ.pop("ANTIGRAVITY_PROJECT_ID", None)
        ws = self.base / "ws_live_wake"
        ws.mkdir(parents=True, exist_ok=True)
        reg = reg_lib.empty_registry()
        reg["trees"]["orch-sp-1"] = {
            "root_chat_id": "orch-sp-1",
            "active_regia_id": "orch-sp-1",
            "project_id": "proj-same-live",
            "project_title": "Wake Core",
            "workspace_path": str(ws),
            "status": "ACTIVE",
        }
        reg["trees"]["orch-sp-2"] = {
            "root_chat_id": "orch-sp-2",
            "active_regia_id": "orch-sp-2",
            "project_id": "proj-same-live",
            "project_title": "Wake Peer",
            "workspace_path": str(ws),
            "status": "ACTIVE",
        }
        reg["nodes"]["orch-sp-1"] = {
            "chat_id": "orch-sp-1",
            "root_chat_id": "orch-sp-1",
            "role": "regia",
            "title": "ORCH | Wake Core — Main",
            "project_id": "proj-same-live",
            "workspace_path": str(ws),
            "status": "ACTIVE",
        }
        reg["nodes"]["orch-sp-2"] = {
            "chat_id": "orch-sp-2",
            "root_chat_id": "orch-sp-2",
            "role": "regia",
            "title": "ORCH | Wake Peer — Main",
            "project_id": "proj-same-live",
            "workspace_path": str(ws),
            "status": "ACTIVE",
        }
        reg["nodes"]["child-sp-1"] = {
            "chat_id": "child-sp-1",
            "root_chat_id": "orch-sp-1",
            "parent_chat_id": "orch-sp-1",
            "role": "cantiere",
            "domain": "backend",
            "title": "Dept 1 | Wake Core — API",
            "project_id": "proj-same-live",
            "workspace_path": str(ws),
            "status": "ACTIVE",
        }
        reg["nodes"]["child-xp-1"] = {
            "chat_id": "child-xp-1",
            "root_chat_id": "orch-sp-1",
            "parent_chat_id": "orch-sp-1",
            "role": "cantiere",
            "domain": "frontend",
            "title": "Dept 2 | Wake Core — Cross UI",
            "project_id": "proj-other-remote",
            "workspace_path": str(self.base / "ws_other"),
            "status": "ACTIVE",
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # Make child-sp-1 transcript 3 hours old so evaluate_chat_activity sees transcript_idle
        tr_dir = self.brain_dir / "child-sp-1" / ".system_generated" / "logs"
        tr_dir.mkdir(parents=True, exist_ok=True)
        tr_file = tr_dir / "transcript.jsonl"
        tr_file.write_text('{"type":"USER_INPUT","content":"hello"}\n', encoding="utf-8")
        stale_ts = os.path.getmtime(tr_file) - 10800.0
        os.utime(tr_file, (stale_ts, stale_ts))

        rc_sp, bs_sp = self._run_gm_json([
            "bridge-send", "--from", "orch-sp-1", "--to", "child-sp-1",
            "--kind", "DISPATCH", "--summary", "Deploy check delta",
        ])
        self.assertEqual(rc_sp, 0)
        self.assertTrue(bs_sp["same_project"])
        self.assertTrue(bs_sp["can_use_send_message"])
        self.assertFalse(bs_sp["is_dormant"])
        self.assertNotIn("dormant_warning", bs_sp)
        self.assertEqual(bs_sp["delivery_mode"], "bridge_queued_call_send_message_now")
        self.assertEqual(
            bs_sp.get("immediate_action"),
            "CALL send_message(Recipient='child-sp-1', Message='Deploy check delta') NOW to deliver and wake up the chat live",
        )

        # Cross-project chat still reports dormant_warning + bridge_on_next_turn
        rc_xp, bs_xp = self._run_gm_json([
            "bridge-send", "--from", "orch-sp-1", "--to", "child-xp-1",
            "--kind", "DISPATCH", "--summary", "Cross project ping",
        ])
        self.assertEqual(rc_xp, 0)
        self.assertFalse(bs_xp["same_project"])
        self.assertTrue(bs_xp["is_dormant"])
        self.assertTrue(bs_xp.get("dormant_warning"))
        self.assertEqual(bs_xp["delivery_mode"], "bridge_on_next_turn")

        # Policy deny reason, convoy notices, release-regia conflict hint, and SKILL.md mandate send_message
        deny_txt = gm_hp._build_release_regia_deny_reason({"active_regia_id": "orch-sp-1", "regia_title": "RELEASE | Wake"})
        self.assertIn("send_message", deny_txt)

        self._run_gm_json([
            "director-init", "--entity-name", "Wake Entity", "--entity-id", "ent-wake",
            "--director-chat-id", "dir-wake", "--attach-roots", "orch-sp-1", "orch-sp-2",
        ])
        rc_cv, out_cv = self._run_gm_json([
            "convoy-create", "--entity-id", "ent-wake", "--title", "Sync Schema",
            "--from-root", "orch-sp-1", "--to-root", "orch-sp-2", "--json",
        ])
        self.assertEqual(rc_cv, 0)
        self.assertEqual(out_cv.get("delivery_mode"), "bridge_queued_call_send_message_now")
        self.assertIn("send_message(Recipient='orch-sp-2'", str(out_cv.get("immediate_action") or ""))

        self._run_gm_json(["release-regia-set", "--chat-id", "orch-sp-1", "--cloud-target", "wake-cloud-1", "--json"])
        rc_rr, out_rr = self._run_gm_json(["release-regia-set", "--chat-id", "orch-sp-2", "--cloud-target", "wake-cloud-1", "--json"])
        self.assertEqual(rc_rr, 1)
        self.assertIn("send_message", str(out_rr.get("error") or ""))

        skill_md = (REPO_ROOT / "skills" / "god-mode" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("send_message", skill_md)
        self.assertLessEqual(len(skill_md.splitlines()), 80)

    def test_14_peer_context_deduplicates_director_and_sister_regie(self) -> None:
        ws = self.base / "ws_dedup"
        ws.mkdir(parents=True, exist_ok=True)
        reg = reg_lib.empty_registry()
        reg["entities"]["ent-dedup"] = {
            "entity_id": "ent-dedup",
            "entity_name": "Dedup Entity",
            "isolation_tier": "public_oss",
            "director_chat_id": "dir-main-p6",
            "regia_roots": ["orch-a", "orch-b", "orch-b", "dir-legacy-tree"],
            "gates": {
                "spend": {"locked": False},
                "deploy": {"locked": False},
                "client_comm": {"locked": False},
            },
        }
        reg["trees"]["orch-a"] = {"root_chat_id": "orch-a", "active_regia_id": "orch-a", "entity_id": "ent-dedup", "project_title": "Alpha", "status": "ACTIVE"}
        reg["trees"]["orch-b"] = {"root_chat_id": "orch-b", "active_regia_id": "orch-b", "entity_id": "ent-dedup", "project_title": "Beta", "status": "ACTIVE"}
        reg["trees"]["dir-legacy-tree"] = {"root_chat_id": "dir-legacy-tree", "active_regia_id": "dir-main-p6", "entity_id": "ent-dedup", "project_title": "Comando", "status": "ACTIVE"}
        reg["nodes"]["dir-main-p6"] = {"chat_id": "dir-main-p6", "root_chat_id": "dir-main-p6", "role": "director", "entity_id": "ent-dedup", "title": "DIRETTORE | Dedup — Comando (P6)", "status": "ACTIVE"}
        reg["nodes"]["orch-a"] = {"chat_id": "orch-a", "root_chat_id": "orch-a", "role": "regia", "title": "REGIA | Alpha", "workspace_path": str(ws), "status": "ACTIVE"}
        reg["nodes"]["orch-b"] = {"chat_id": "orch-b", "root_chat_id": "orch-b", "role": "regia", "title": "REGIA | Beta", "workspace_path": str(ws), "status": "ACTIVE"}
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        peer = gm_ed.get_entity_peer_context(reg, "orch-a")
        self.assertIsNotNone(peer)
        self.assertEqual(peer["director"]["chat_id"], "dir-main-p6")
        self.assertEqual([sr["chat_id"] for sr in peer["sister_regie"]], ["orch-b"])

        pre = god_mode_hook.handle_pre_invocation({"conversationId": "orch-a"})
        inj_txt = "\n".join(s["systemMessage"]["systemMessage"] for s in pre.get("injectSteps", []))
        self.assertEqual(inj_txt.count("conversation://dir-main-p6"), 1)
        self.assertIn("(Company Director)", inj_txt)
        self.assertNotIn("dir-main-p6) (Sister Orchestrator)", inj_txt)
        self.assertEqual(inj_txt.count("conversation://orch-b"), 1)

    def test_15_child_shell_allows_readonly_xargs_and_blocks_mutative_xargs(self) -> None:
        ws = self.base / "ws_xargs"
        (ws / "frontend" / "src").mkdir(parents=True, exist_ok=True)
        reg = reg_lib.empty_registry()
        reg["trees"]["orch-x"] = {"root_chat_id": "orch-x", "active_regia_id": "orch-x", "status": "ACTIVE"}
        reg["nodes"]["orch-x"] = {"chat_id": "orch-x", "root_chat_id": "orch-x", "role": "regia", "workspace_path": str(ws), "status": "ACTIVE"}
        reg["nodes"]["child-x"] = {
            "chat_id": "child-x",
            "root_chat_id": "orch-x",
            "parent_chat_id": "orch-x",
            "role": "cantiere",
            "domain": "frontend",
            "workspace_path": str(ws),
            "owned_paths": ["frontend/src"],
            "status": "ACTIVE",
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        readonly_cmds = [
            "find frontend/src -name '*.tsx' -print0 | xargs -0 grep -n 'useState'",
            "git ls-files '*.py' | xargs rg 'def run_'",
            "find frontend/src -type f | xargs -n 20 wc -l",
            "printf '%s\\n' README.md | xargs head -n 5",
            "find frontend/src -maxdepth 1 -type f | xargs stat",
            "find frontend/src -maxdepth 1 -type f | xargs file",
        ]
        for cmd in readonly_cmds:
            res = god_mode_hook.handle_pre_tool_use({
                "conversationId": "child-x",
                "cwd": str(ws),
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            })
            self.assertEqual(res.get("decision"), "allow", f"Expected allow for '{cmd}', got {res}")

        unsafe_cmds = [
            "find frontend/src -type f | xargs rm -f",
            "find frontend/src -name '*.ts' | xargs sed -i '' 's/foo/bar/g'",
            "printf 'echo hi\\n' | xargs sh -c",
            "find frontend/src -type f | xargs chmod +x",
        ]
        for cmd in unsafe_cmds:
            res = god_mode_hook.handle_pre_tool_use({
                "conversationId": "child-x",
                "cwd": str(ws),
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
            })
            self.assertEqual(res.get("decision"), "force_ask", f"Expected force_ask for '{cmd}', got {res}")

    def test_16_hierarchy_audit_detects_and_repairs_manual_transcript_rollover(self) -> None:
        ws = self.base / "ws_manual_ro"
        ws.mkdir(parents=True, exist_ok=True)
        st_dir = self.brain_dir / "orch-man-1" / "gm_manual_proj"
        self._run_gm_json([
            "init", "--state-dir", str(st_dir), "--project-title", "Manual Rollover App",
            "--orchestrator-id", "orch-man-1", "--workspace", str(ws),
        ])

        manual_tr_dir = self.brain_dir / "orch-man-r2" / ".system_generated" / "logs"
        manual_tr_dir.mkdir(parents=True, exist_ok=True)
        first_rec = {
            "step_index": 0,
            "source": "USER_EXPLICIT",
            "type": "USER_INPUT",
            "status": "DONE",
            "content": (
                "<USER_REQUEST>\n"
                "[GOD MODE ROLLOVER ORCHESTRATOR R2] Reason: Manual rollover window opened without CLI\n"
                f"Read ONLY: {st_dir}/HANDOVER_0_orchestrator.md and {st_dir}/0_MAPPA_GOD_MODE.md.\n"
                "Update the status bar on every reply.\n"
                "</USER_REQUEST>"
            ),
        }
        (manual_tr_dir / "transcript.jsonl").write_text(json.dumps(first_rec) + "\n", encoding="utf-8")

        dry = gm_ed.run_hierarchy_audit(apply=False)
        self.assertEqual(dry["status"], "ISSUES_FOUND")
        manual_issues = [
            i for i in dry["issues"]
            if i.get("kind") == "orphan_rollover_twin" and i.get("reason") == "manual_transcript_rollover_not_in_registry"
        ]
        self.assertEqual(len(manual_issues), 1, dry["issues"])
        self.assertEqual(manual_issues[0]["chat_id"], "orch-man-r2")
        self.assertEqual(manual_issues[0]["root_chat_id"], "orch-man-1")

        rep = gm_ed.run_hierarchy_audit(apply=True)
        self.assertEqual(rep["status"], "REPAIRED", rep)
        self.assertEqual(rep["remaining_issues_count"], 0)
        reg_after = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertIn("orch-man-r2", reg_after["nodes"])

    def test_17_archived_chat_titles_renamed_to_x_archivio_and_hidden_from_role_search(self) -> None:
        from gm_core import naming as gm_naming

        self.assertTrue(hasattr(gm_naming, "format_archived_chat_title"))
        t_dir = gm_naming.format_archived_chat_title(
            "DIRETTORE | Antigravity — Comando Generale (P5)", role="director", generation=5, lang="it"
        )
        self.assertEqual(t_dir, "X ARCHIVIO | Antigravity — Comando Generale (ex-Dir P5)")
        self.assertNotIn("direttore", t_dir.lower())
        self.assertNotIn("director", t_dir.lower())
        self.assertEqual(gm_naming.format_archived_chat_title(t_dir, role="director", generation=5, lang="it"), t_dir)

        t_leg_dir = gm_naming.format_archived_chat_title(
            "**D AntigravityN R5 — Director Antigravity Night", project_title="Antigravity", role="director", generation=5, lang="it"
        )
        self.assertTrue(t_leg_dir.startswith("X ARCHIVIO |"))
        self.assertTrue(t_leg_dir.endswith("(ex-Dir P5)"))
        self.assertNotIn("director", t_leg_dir.lower())
        self.assertNotIn("direttore", t_leg_dir.lower())

        t_reg = gm_naming.format_archived_chat_title(
            "REGIA | Antigravity — God Mode PM (P4)", role="regia", generation=4, lang="it"
        )
        self.assertEqual(t_reg, "X ARCHIVIO | Antigravity — God Mode PM (ex-Reg P4)")
        self.assertNotIn("regia", t_reg.lower())

        t_leg_reg = gm_naming.format_archived_chat_title(
            "[GM | Antigravity > Copy] Regia Scrittura", project_title="Antigravity", role="figlio", seq_label="*3", lang="it"
        )
        self.assertTrue(t_leg_reg.startswith("X ARCHIVIO |"))
        self.assertNotIn("regia", t_leg_reg.lower())
        self.assertNotIn("reparto", t_leg_reg.lower())

        t_ril = gm_naming.format_archived_chat_title(
            "RILASCI | God Mode Skill — Deploy", role="release_regia", generation=1, lang="it"
        )
        self.assertEqual(t_ril, "X ARCHIVIO | God Mode Skill — Deploy (ex-Ril)")
        self.assertNotIn("rilasci", t_ril.lower())

        t_rep = gm_naming.format_archived_chat_title(
            "Reparto 6 | Antigravity — Caroselli IG", role="figlio", seq_label="*6", generation=1, lang="it"
        )
        self.assertEqual(t_rep, "X ARCHIVIO | Antigravity — Caroselli IG (ex-Rep 6)")
        self.assertNotIn("reparto", t_rep.lower())

        parsed_arch = gm_naming.parse_chat_title(t_dir)
        self.assertTrue(parsed_arch["is_god_mode"])
        self.assertTrue(parsed_arch.get("is_archived_title"))
        self.assertEqual(parsed_arch["role"], "director")
        self.assertEqual(parsed_arch["generation"], 5)
        self.assertEqual(parsed_arch["project_tag"], "Antigravity")

        # Verify rollover --self, child done, and hierarchy-audit --apply --live-api rename archived chats via UpdateConversation
        (self.base / "god-mode-local.json").write_text(json.dumps({"language": "it"}), encoding="utf-8")
        reg_lib.reload_config()
        self._sync_hook_paths()

        ws = self.base / "ws_arch_title"
        ws.mkdir(parents=True, exist_ok=True)
        st_dir = self.base / "state_arch_title"
        self._run_gm_json([
            "init", "--state-dir", str(st_dir), "--project-title", "Antigravity",
            "--orchestrator-id", "orch-at-1", "--project-id", "proj-at", "--workspace", str(ws),
        ])
        (st_dir / "HANDOVER_0_orchestrator.md").write_text("# Handover\n" + ("Rollover archive title test. " * 4), encoding="utf-8")

        updates_by_cid: dict[str, list[dict]] = {}

        def _rpc_capture(method: str, payload: dict) -> dict:
            if method == "CreateConversation":
                return {"conversation": {"id": "orch-at-2"}}
            if method == "UpdateConversation":
                cid = str(payload.get("conversationId") or "")
                updates_by_cid.setdefault(cid, []).append(dict(payload.get("annotations") or {}))
                return {}
            if method == "ListConversations":
                if payload.get("includeArchived"):
                    return {
                        "conversations": [
                            {
                                "id": "gc-old-regia-99",
                                "annotations": {
                                    "title": "REGIA | Antigravity — Vecchia Stanza GC (P2)",
                                    "archived": True,
                                },
                            }
                        ]
                    }
                return {"conversations": []}
            return {}

        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_rpc_capture):
            rc_ro, _ = self._run_gm_json(["rollover", "--state-dir", str(st_dir), "--self", "--reason", "Archive rename check"])
        self.assertEqual(rc_ro, 0)
        self.assertIn("orch-at-1", updates_by_cid)
        old_ann = updates_by_cid["orch-at-1"][-1]
        self.assertTrue(old_ann.get("archived"))
        self.assertTrue(str(old_ann.get("title") or "").startswith("X ARCHIVIO |"), old_ann)
        self.assertNotIn("regia", str(old_ann.get("title") or "").lower())

        # Inject a legacy unprefixed ARCHIVED director + child and verify hierarchy-audit --apply --live-api backfills them
        def _inject_legacy_archived(cur: dict) -> dict:
            cur["nodes"]["old-dir-p4"] = {
                "chat_id": "old-dir-p4",
                "root_chat_id": "old-dir-p4",
                "role": "director",
                "generation": 4,
                "title": "DIRETTORE | Antigravity — Comando Generale (P4)",
                "status": "ARCHIVED",
                "superseded_by": "dir-live-p5",
            }
            cur["nodes"]["done-child-3"] = {
                "chat_id": "done-child-3",
                "root_chat_id": "orch-at-1",
                "parent_chat_id": "orch-at-2",
                "role": "cantiere",
                "seq_label": "*3",
                "title": "Reparto 3 | Antigravity — Vecchia Grafica",
                "status": "ARCHIVED",
            }
            return cur

        gm_storage.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _inject_legacy_archived)
        updates_by_cid.clear()
        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_rpc_capture):
            rep_backfill = gm_ed.run_hierarchy_audit(apply=True, include_live_api=True)
        self.assertEqual(rep_backfill["status"], "REPAIRED", rep_backfill)
        self.assertIn("old-dir-p4", updates_by_cid)
        self.assertEqual(updates_by_cid["old-dir-p4"][-1]["title"], "X ARCHIVIO | Antigravity — Comando Generale (ex-Dir P4)")
        self.assertTrue(updates_by_cid["old-dir-p4"][-1]["archived"])
        self.assertIn("done-child-3", updates_by_cid)
        self.assertEqual(updates_by_cid["done-child-3"][-1]["title"], "X ARCHIVIO | Antigravity — Vecchia Grafica (ex-Rep 3)")
        self.assertIn("gc-old-regia-99", updates_by_cid)
        self.assertEqual(
            updates_by_cid["gc-old-regia-99"][-1]["title"],
            "X ARCHIVIO | Antigravity — Vecchia Stanza GC (ex-Reg P2)",
        )

    def test_18_archived_chats_unlinked_from_group_and_never_receive_updates_for_life(self) -> None:
        os.environ.pop("ANTIGRAVITY_PROJECT_ID", None)
        ws = self.base / "ws_unplug"
        ws.mkdir(parents=True, exist_ok=True)
        st_dir = self.base / "state_unplug"
        self._run_gm_json([
            "init", "--state-dir", str(st_dir), "--project-title", "Unplug App",
            "--orchestrator-id", "orch-ul-1", "--project-id", "proj-ul", "--workspace", str(ws),
        ])
        spec_p = self.base / "spec_unplug.json"
        spec_p.write_text(json.dumps({
            "project_title": "Unplug App",
            "cantieri": [
                {"slug": "done_be", "title": "Old API", "domain": "docs_copy", "owned_paths": []},
                {"slug": "live_fe", "title": "Live UI", "domain": "docs_copy", "owned_paths": []},
            ],
        }), encoding="utf-8")
        self._run_gm_json(["plan", "--state-dir", str(st_dir), "--spec", str(spec_p)])

        updates_by_cid: dict[str, list[dict]] = {}
        spawn_ids = iter(["child-ul-done", "child-ul-live", "orch-ul-2"])

        def _rpc_unplug(method: str, payload: dict) -> dict:
            if method == "CreateConversation":
                return {"conversation": {"id": next(spawn_ids)}}
            if method == "UpdateConversation":
                cid = str(payload.get("conversationId") or "")
                updates_by_cid.setdefault(cid, []).append(dict(payload.get("annotations") or {}))
                return {}
            if method == "ListConversations":
                if payload.get("includeArchived"):
                    return {
                        "conversations": [
                            {
                                "id": "gc-still-grouped-1",
                                "annotations": {
                                    "title": "X ARCHIVIO | Unplug App — Old Room (ex-Reg P1)",
                                    "archived": True,
                                    "conversationGroupId": "gm-stale-group",
                                },
                            }
                        ]
                    }
                return {"conversations": []}
            return {}

        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_rpc_unplug):
            self._run_gm_json(["spawn", "--state-dir", str(st_dir)])
            self._run_gm_json([
                "director-init", "--entity-name", "Unplug Corp", "--entity-id", "ent-unplug",
                "--director-chat-id", "dir-ul-1", "--attach-roots", "orch-ul-1",
            ])
            self._run_gm_json(["done", "--chat-id", "child-ul-done", "--summary", "Completed and closed"])
            (st_dir / "HANDOVER_0_orchestrator.md").write_text("# Handover\n" + ("Unplug R1 completely. " * 4), encoding="utf-8")
            self._run_gm_json(["rollover", "--state-dir", str(st_dir), "--self", "--reason", "Fresh R2"])

        # 1. UpdateConversation on archived child & superseded R1 MUST clear conversationGroupId=""
        self.assertEqual(updates_by_cid["child-ul-done"][-1].get("conversationGroupId"), "")
        self.assertEqual(updates_by_cid["orch-ul-1"][-1].get("conversationGroupId"), "")
        reg_now = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertEqual(reg_now["nodes"]["orch-ul-1"].get("group_id"), "")
        self.assertEqual(reg_now["nodes"]["child-ul-done"].get("group_id"), "")
        self.assertNotIn("child-ul-done", reg_now["nodes"]["orch-ul-2"].get("children_ids") or [])

        # 2. PreInvocation and PostToolUse on archived/superseded chats return {} (zero updates for life!)
        gm_bridge.write_bridge_message(
            from_chat_id="child-ul-live", from_project_id="proj-ul",
            to_chat_id="orch-ul-1", to_project_id="proj-ul",
            kind="REPORT", summary="Stray message sent directly to file inbox",
        )
        self.assertEqual(god_mode_hook.handle_pre_invocation({"conversationId": "orch-ul-1", "invocationNum": 1}), {})
        self.assertEqual(god_mode_hook.handle_post_tool_use({"conversationId": "orch-ul-1"}), {})
        self.assertEqual(god_mode_hook.handle_pre_invocation({"conversationId": "child-ul-done", "invocationNum": 1}), {})
        self.assertEqual(len(gm_bridge.peek_unread_bridge_messages("orch-ul-1")), 0)
        self.assertEqual(len(gm_bridge.peek_unread_bridge_messages("orch-ul-2")), 1)
        gm_bridge.pop_unread_bridge_messages("orch-ul-2")

        # 3. bridge-send to superseded R1 redirects automatically to live R2; bridge-send to closed child is rejected
        rc_redir, bs_redir = self._run_gm_json([
            "bridge-send", "--from", "child-ul-live", "--to", "orch-ul-1",
            "--kind", "REPORT", "--summary", "Auto redirect to R2",
        ])
        self.assertEqual(rc_redir, 0)
        self.assertEqual(bs_redir["to_chat_id"], "orch-ul-2")
        self.assertEqual(bs_redir.get("redirected_from_chat_id"), "orch-ul-1")
        self.assertIn("Recipient='orch-ul-2'", bs_redir.get("immediate_action", ""))
        self.assertEqual(len(gm_bridge.peek_unread_bridge_messages("orch-ul-1")), 0)

        rc_closed, out_closed = self._run_gm_json([
            "bridge-send", "--from", "orch-ul-2", "--to", "child-ul-done",
            "--kind", "DISPATCH", "--summary", "Must never wake archived child",
        ])
        self.assertEqual(rc_closed, 1)
        self.assertEqual(len(gm_bridge.peek_unread_bridge_messages("child-ul-done")), 0)

        # 4. hierarchy-audit --apply --live-api clears lingering conversationGroupId on already-renamed archived chats
        updates_by_cid.clear()
        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_rpc_unplug):
            rep_ul = gm_ed.run_hierarchy_audit(apply=True, include_live_api=True)
        self.assertEqual(rep_ul["status"], "REPAIRED", rep_ul)
        self.assertIn("gc-still-grouped-1", updates_by_cid)
        self.assertEqual(updates_by_cid["gc-still-grouped-1"][-1].get("conversationGroupId"), "")

    def test_19_single_shot_callback_return_receipt_anti_ping_pong(self) -> None:
        os.environ.pop("ANTIGRAVITY_PROJECT_ID", None)
        ws = self.base / "ws_cb"
        ws.mkdir(parents=True, exist_ok=True)
        reg = reg_lib.empty_registry()
        reg["trees"]["orch-cb"] = {
            "root_chat_id": "orch-cb",
            "active_regia_id": "orch-cb",
            "project_id": "proj-cb",
            "project_title": "Callback App",
            "workspace_path": str(ws),
            "status": "ACTIVE",
        }
        reg["nodes"]["dir-cb"] = {
            "chat_id": "dir-cb",
            "root_chat_id": "dir-cb",
            "role": "director",
            "title": "DIRETTORE | Callback — Comando",
            "project_id": "proj-cb",
            "status": "ACTIVE",
        }
        reg["nodes"]["orch-cb"] = {
            "chat_id": "orch-cb",
            "root_chat_id": "orch-cb",
            "role": "regia",
            "title": "REGIA | Callback App — Coord",
            "project_id": "proj-cb",
            "workspace_path": str(ws),
            "status": "ACTIVE",
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # 1. Director sends DIRECTIVE (hop_count=0) -> creates pending_callback on orch-cb
        rc_d, out_d = self._run_gm_json([
            "bridge-send", "--from", "dir-cb", "--to", "orch-cb",
            "--kind", "DIRECTIVE", "--summary", "Ship hotfix v2.1.5",
        ])
        self.assertEqual(rc_d, 0)
        self.assertTrue(out_d.get("callback_registered"))
        reg_mid = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        cb_map = reg_mid["nodes"]["orch-cb"].get("pending_callbacks") or {}
        self.assertIn("dir-cb", cb_map)
        self.assertEqual(cb_map["dir-cb"]["reply_to_chat_id"], "dir-cb")

        # 2. PreInvocation on orch-cb injects [God Mode Callback Required] with dir-cb
        pre_orch = god_mode_hook.handle_pre_invocation({"conversationId": "orch-cb", "invocationNum": 1})
        inj_txt = "\n".join(s["systemMessage"]["systemMessage"] for s in pre_orch.get("injectSteps", []))
        self.assertIn("[God Mode Callback Required]", inj_txt)
        self.assertIn("dir-cb", inj_txt)

        # 3. Single-Shot Anti-Ping-Pong: orch-cb replies with REPORT -> closes callback on orch-cb AND NEVER creates callback on dir-cb!
        rc_r, out_r = self._run_gm_json([
            "bridge-send", "--from", "orch-cb", "--to", "dir-cb",
            "--kind", "REPORT", "--summary", "Hotfix v2.1.5 shipped", "--expect-reply",
        ])
        self.assertEqual(rc_r, 0)
        self.assertFalse(out_r.get("callback_registered"))
        self.assertTrue(out_r.get("callback_fulfilled"))
        reg_after = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertEqual(reg_after["nodes"]["orch-cb"].get("pending_callbacks") or {}, {})
        self.assertIsNone(reg_after["nodes"]["orch-cb"].get("pending_callback"))
        self.assertEqual(reg_after["nodes"]["dir-cb"].get("pending_callbacks") or {}, {})

        # Also hop_count >= 1 NEVER registers a callback even on DIRECTIVE
        rc_h, out_h = self._run_gm_json([
            "bridge-send", "--from", "dir-cb", "--to", "orch-cb",
            "--kind", "DIRECTIVE", "--hop-count", "1", "--summary", "Forwarded notice",
        ])
        self.assertEqual(rc_h, 0)
        self.assertFalse(out_h.get("callback_registered"))
        reg_hop = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, {})
        self.assertEqual(reg_hop["nodes"]["orch-cb"].get("pending_callbacks") or {}, {})

    def test_20_zero_leak_wrong_director_suggests_own_entity_director(self) -> None:
        os.environ.pop("ANTIGRAVITY_PROJECT_ID", None)
        ws_alpha = self.base / "ws_alpha_client"
        ws_beta = self.base / "ws_beta_oss"
        ws_alpha.mkdir(parents=True, exist_ok=True)
        ws_beta.mkdir(parents=True, exist_ok=True)

        self._run_gm_json([
            "init", "--state-dir", str(self.base / "st_alpha"), "--project-title", "Alpha Suite",
            "--orchestrator-id", "orch-alpha", "--project-id", "proj-a", "--workspace", str(ws_alpha),
        ])
        self._run_gm_json([
            "init", "--state-dir", str(self.base / "st_beta"), "--project-title", "Beta Public",
            "--orchestrator-id", "orch-beta", "--project-id", "proj-b", "--workspace", str(ws_beta),
        ])
        self._run_gm_json([
            "director-init", "--entity-name", "Alpha Enterprise", "--entity-id", "ent-alpha",
            "--tier", "enterprise_client", "--director-chat-id", "dir-alpha-true", "--attach-roots", "orch-alpha",
        ])
        self._run_gm_json([
            "director-init", "--entity-name", "SecretForeignName", "--entity-id", "ent-secret-foreign",
            "--tier", "public_oss", "--director-chat-id", "dir-foreign-99", "--attach-roots", "orch-beta",
        ])

        # orch-alpha mistakenly tries to bridge-send to dir-foreign-99 -> blocked by Zero-Leak,
        # suggests dir-alpha-true + Alpha Director title, and NEVER leaks 'SecretForeignName' or 'ent-secret-foreign'!
        rc_err, out_err = self._run_gm_json([
            "bridge-send", "--from", "orch-alpha", "--to", "dir-foreign-99",
            "--kind", "REPORT", "--summary", "Misrouted report", "--json",
        ])
        self.assertEqual(rc_err, 1)
        err_msg = str(out_err.get("error") or "")
        self.assertIn("Zero-Leak", err_msg)
        self.assertIn("dir-alpha-true", err_msg)
        self.assertIn("Alpha Enterprise", err_msg)
        self.assertNotIn("SecretForeignName", err_msg)
        self.assertNotIn("ent-secret-foreign", err_msg)
        self.assertEqual(len(gm_bridge.peek_unread_bridge_messages("dir-foreign-99")), 0)

    def test_21_stalled_radar_detects_all_5_stall_classes_with_zero_leak_filter(self) -> None:
        os.environ.pop("ANTIGRAVITY_PROJECT_ID", None)
        ws_r = self.base / "ws_radar"
        ws_r.mkdir(parents=True, exist_ok=True)
        st_r = self.base / "st_radar"
        self._run_gm_json([
            "init", "--state-dir", str(st_r), "--project-title", "Radar App",
            "--orchestrator-id", "orch-rad-1", "--project-id", "proj-rad", "--workspace", str(ws_r),
        ])
        self._run_gm_json([
            "director-init", "--entity-name", "Radar Entity", "--entity-id", "ent-radar",
            "--tier", "public_oss", "--director-chat-id", "dir-rad-1", "--attach-roots", "orch-rad-1",
        ])

        # Add: (b) entity without director_chat_id, (c) orphan active tree without entity_id,
        # (d) active child archived in IDE + active child with updated HANDOVER ready,
        # (a) dormant chat with unread inbox, (e) overdue pending_callback > 15m
        handover_ready = st_r / "HANDOVER_2_api_ready.md"
        handover_ready.write_text("# Ready for rollover\n" + ("Completed milestone. " * 4), encoding="utf-8")
        now_t = os.path.getmtime(handover_ready)

        def _seed_stalls(cur: dict) -> dict:
            cur["entities"]["ent-nodir"] = {
                "entity_id": "ent-nodir",
                "entity_name": "NoDir Entity",
                "isolation_tier": "internal_platform",
                "director_chat_id": "",
                "regia_roots": [],
            }
            cur["trees"]["orch-orphan"] = {
                "root_chat_id": "orch-orphan",
                "active_regia_id": "orch-orphan",
                "project_title": "Orphan Project",
                "entity_id": None,
                "status": "ACTIVE",
            }
            cur["nodes"]["orch-orphan"] = {
                "chat_id": "orch-orphan",
                "root_chat_id": "orch-orphan",
                "role": "regia",
                "title": "REGIA | Orphan Project",
                "status": "ACTIVE",
            }
            cur["nodes"]["child-ide-arch"] = {
                "chat_id": "child-ide-arch",
                "root_chat_id": "orch-rad-1",
                "parent_chat_id": "orch-rad-1",
                "role": "cantiere",
                "title": "Reparto 1 | Radar App — Archived In IDE",
                "project_id": "proj-rad",
                "status": "ACTIVE",
            }
            cur["nodes"]["child-ho-ready"] = {
                "chat_id": "child-ho-ready",
                "root_chat_id": "orch-rad-1",
                "parent_chat_id": "orch-rad-1",
                "role": "cantiere",
                "title": "Reparto 2 | Radar App — Handover Ready",
                "project_id": "proj-rad",
                "handover_path": str(handover_ready),
                "created_at": "2026-12-01T00:00:00+0000",
                "status": "ACTIVE",
                "pending_callbacks": {
                    "dir-rad-1": {
                        "reply_to_chat_id": "dir-rad-1",
                        "reply_to_title": "DIRETTORE | Radar Entity",
                        "kind": "DIRECTIVE",
                        "summary": "Overdue task",
                        "created_at": "2026-12-01T00:00:00+0000",
                        "created_ts": now_t - 3600.0,
                    }
                },
            }
            return cur

        gm_storage.update_json_locked(reg_lib.REGISTRY_PATH, reg_lib.empty_registry(), _seed_stalls)
        os.utime(handover_ready, (now_t + 10.0, now_t + 10.0))

        # Queue unread message for orch-rad-1 and make its transcript idle
        gm_bridge.write_bridge_message(
            from_chat_id="dir-rad-1", from_project_id="proj-rad",
            to_chat_id="orch-rad-1", to_project_id="proj-rad",
            kind="DIRECTIVE", summary="Unread directive waiting in inbox",
        )
        tr_d = self.brain_dir / "orch-rad-1" / ".system_generated" / "logs"
        tr_d.mkdir(parents=True, exist_ok=True)
        tr_f = tr_d / "transcript.jsonl"
        tr_f.write_text('{"type":"USER_INPUT","content":"hi"}\n', encoding="utf-8")
        os.utime(tr_f, (now_t - 7200.0, now_t - 7200.0))

        def _fake_rpc_radar(method: str, payload: dict) -> dict:
            if method == "ListConversations":
                return {
                    "conversations": [
                        {"id": "child-ide-arch", "annotations": {"archived": True, "title": "Reparto 1"}, "state": {"runState": "RUN_STATE_IDLE"}},
                        {"id": "orch-rad-1", "annotations": {"archived": False, "title": "REGIA | Radar"}, "state": {"runState": "RUN_STATE_IDLE"}},
                    ]
                }
            if method == "GetConversation":
                cid = payload.get("conversationId")
                if cid == "child-ide-arch":
                    return {"conversation": {"annotations": {"archived": True}, "state": {"runState": "RUN_STATE_IDLE"}}}
                return {"conversation": {"annotations": {"archived": False}, "state": {"runState": "RUN_STATE_IDLE"}}}
            return {}

        with mock.patch.object(gm_adapters, "_conv_rpc", side_effect=_fake_rpc_radar):
            rc_all, rad_all = self._run_gm_json(["radar", "--stale-minutes", "15", "--json"])
            rc_scoped, rad_scoped = self._run_gm_json(["stalled-radar", "--entity-id", "ent-radar", "--stale-minutes", "15", "--json"])

        self.assertEqual(rc_all, 0)
        self.assertTrue(any(x["chat_id"] == "orch-rad-1" and x["unread_count"] == 1 for x in rad_all["idle_with_unread_inbox"]))
        self.assertTrue(any(x["entity_id"] == "ent-nodir" for x in rad_all["entities_missing_director"]))
        self.assertTrue(any(x["root_chat_id"] == "orch-orphan" for x in rad_all["orphan_active_trees_missing_entity"]))
        stale_ids = {x["chat_id"]: x["reason"] for x in rad_all["stale_active_workstreams"]}
        self.assertEqual(stale_ids.get("child-ide-arch"), "archived_in_ide_but_active_in_registry")
        self.assertEqual(stale_ids.get("child-ho-ready"), "handover_ready_unrotated")
        self.assertTrue(any(x["chat_id"] == "child-ho-ready" and x["reply_to_chat_id"] == "dir-rad-1" for x in rad_all["overdue_pending_callbacks"]))

        # Scoped --entity-id ent-radar MUST NOT leak ent-nodir or unrelated orch-orphan
        self.assertEqual(rc_scoped, 0)
        scoped_str = json.dumps(rad_scoped)
        self.assertNotIn("ent-nodir", scoped_str)
        self.assertNotIn("NoDir Entity", scoped_str)
        self.assertNotIn("orch-orphan", scoped_str)
        self.assertTrue(any(x["chat_id"] == "orch-rad-1" for x in rad_scoped["idle_with_unread_inbox"]))

    def test_22_cross_platform_hooks_windows_python_and_plugin_script_paths(self) -> None:
        # 1. hooks.json must include Windows-compatible py -3 / python fallbacks across all events
        hooks_data = json.loads((REPO_ROOT / "hooks.json").read_text(encoding="utf-8"))
        gm_hooks = hooks_data["god-mode-orchestrator"]
        cmds: list[str] = []
        for ev in ("SessionStart", "PreInvocation", "Stop"):
            for item in gm_hooks.get(ev, []):
                cmds.append(item["command"])
        for ev in ("PreToolUse", "PostToolUse"):
            for grp in gm_hooks.get(ev, []):
                for item in grp.get("hooks", []):
                    cmds.append(item["command"])
        self.assertEqual(len(cmds), 5)
        for cmd in cmds:
            self.assertIn("python3 -B scripts/god_mode_hook.py", cmd)
            self.assertIn("py -3 -B scripts/god_mode_hook.py", cmd)
            self.assertIn("python -B scripts/god_mode_hook.py", cmd)

        # 2. hook_shell & PreToolUse child guard must honor Windows py -3 / python.exe invocations
        from gm_core import hook_shell as hs

        gm_py = str(SCRIPTS_DIR / "god_mode.py")
        sb_py = str(SCRIPTS_DIR / "update_status_bar.py")
        self.assertTrue(hs._is_safe_internal_script_cmd(f'py -3 -B "{gm_py}" doctor --json'))
        self.assertTrue(hs._is_safe_internal_script_cmd(f'python.exe -B "{sb_py}" --out "{self.base / "bar.html"}"'))

        ws = self.base / "ws_win_child"
        (ws / "frontend").mkdir(parents=True, exist_ok=True)
        reg = reg_lib.empty_registry()
        reg["trees"]["orch-win"] = {
            "root_chat_id": "orch-win",
            "active_regia_id": "orch-win",
            "project_title": "Win App",
            "status": "ACTIVE",
            "workspace_path": str(ws),
        }
        reg["nodes"]["child-win"] = {
            "chat_id": "child-win",
            "root_chat_id": "orch-win",
            "parent_chat_id": "orch-win",
            "role": "figlio",
            "domain": "frontend",
            "status": "ACTIVE",
            "depth": 1,
            "workspace_path": str(ws),
            "owned_paths": ["frontend"],
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        res_py_ro = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-win",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": 'py -3 -c "print(42)"'}},
        })
        self.assertEqual(res_py_ro.get("decision", "allow"), "allow")

        res_py_mut = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-win",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "py -3 -c \"open('frontend/a.txt', 'w').write('x')\""}},
        })
        self.assertEqual(res_py_mut.get("decision"), "force_ask")

        res_py_gm = god_mode_hook.handle_pre_tool_use({
            "conversationId": "child-win",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": f'py -3 -B "{gm_py}" active-links --json'}},
        })
        self.assertEqual(res_py_gm.get("decision", "allow"), "allow")

        # 3. SKILL.md (<=80 lines) and cto-sesto-senso/SKILL.md document <GM_SCRIPTS> plugin + standalone path resolution
        gm_skill = (REPO_ROOT / "skills" / "god-mode" / "SKILL.md").read_text(encoding="utf-8")
        cto_skill = (REPO_ROOT / "skills" / "cto-sesto-senso" / "SKILL.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(gm_skill.splitlines()), 80)
        self.assertIn("<GM_SCRIPTS>", gm_skill)
        self.assertIn("../../scripts", gm_skill)
        self.assertIn("<GM_SCRIPTS>", cto_skill)

        # 4. Synced v2.1.7 plugin manifests
        root_manifest = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
        panel_manifest = json.loads((REPO_ROOT / "ui_plugin" / "god-mode-panel" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(root_manifest["version"], "2.1.7")
        self.assertEqual(panel_manifest["version"], "2.1.7")

    def test_23_regia_direct_code_write_blocked_and_release_regia_exempt(self) -> None:
        ws = self.base / "ws_regia_guard"
        (ws / "frontend" / "src").mkdir(parents=True, exist_ok=True)
        (ws / "backend" / "api").mkdir(parents=True, exist_ok=True)
        (ws / "package.json").write_text('{"name":"demo"}\n', encoding="utf-8")
        art_dir = self.base / "art_regia_guard"
        art_dir.mkdir(parents=True, exist_ok=True)

        reg = reg_lib.empty_registry()
        reg["trees"]["orch-code-0"] = {
            "root_chat_id": "orch-code-0",
            "active_regia_id": "orch-code-0",
            "project_title": "Code Monolith Test",
            "project_type": "software_product",
            "status": "ACTIVE",
            "workspace_path": str(ws),
        }
        reg["nodes"]["orch-code-0"] = {
            "chat_id": "orch-code-0",
            "root_chat_id": "orch-code-0",
            "role": "regia",
            "status": "ACTIVE",
            "depth": 0,
            "workspace_path": str(ws),
        }
        reg["trees"]["orch-rel-0"] = {
            "root_chat_id": "orch-rel-0",
            "active_regia_id": "orch-rel-0",
            "project_title": "Release Control Tower",
            "project_type": "software_product",
            "status": "ACTIVE",
            "workspace_path": str(ws),
        }
        reg["nodes"]["orch-rel-0"] = {
            "chat_id": "orch-rel-0",
            "root_chat_id": "orch-rel-0",
            "role": "regia",
            "status": "ACTIVE",
            "depth": 0,
            "workspace_path": str(ws),
        }
        reg["release_regias"][str(ws)] = {
            "platform_key": str(ws),
            "repo_key": str(ws),
            "workspace_path": str(ws),
            "root_chat_id": "orch-rel-0",
            "active_regia_id": "orch-rel-0",
            "regia_title": "RELEASE | Control Tower",
            "cloud_targets": [],
            "status": "ACTIVE",
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # 1. Non-Release *0 Orchestrator denied on write_file / edit_file to FE & BE app source
        for tname, rel_f in (("write_file", "frontend/src/App.tsx"), ("edit_file", "backend/api/routes.py")):
            res_blk = god_mode_hook.handle_pre_tool_use({
                "conversationId": "orch-code-0",
                "cwd": str(ws),
                "artifactDirectoryPath": str(art_dir),
                "toolCall": {"name": tname, "args": {"Path": str(ws / rel_f), "Content": "export const x = 1;"}},
            })
            self.assertEqual(res_blk.get("decision"), "deny", f"Expected deny on *0 {tname} {rel_f}: {res_blk}")
            self.assertIn("frontend", res_blk.get("reason", "").lower())
            self.assertIn("backend", res_blk.get("reason", "").lower())

        # 2. Non-Release *0 Orchestrator denied on shell source writes (redirect, python -c write, sed -i)
        for bad_cmd in (
            "cat << 'EOF' > frontend/src/Widget.tsx\nexport default 1;\nEOF",
            "python3 -c \"open('backend/api/routes.py', 'w').write('x=1')\"",
            "sed -i 's/a/b/g' frontend/src/App.tsx",
        ):
            res_sh = god_mode_hook.handle_pre_tool_use({
                "conversationId": "orch-code-0",
                "cwd": str(ws),
                "artifactDirectoryPath": str(art_dir),
                "toolCall": {"name": "run_command", "args": {"CommandLine": bad_cmd}},
            })
            self.assertEqual(res_sh.get("decision"), "deny", f"Expected deny on *0 shell write '{bad_cmd}': {res_sh}")

        # 2b. Non-Release *0 Orchestrator also denied on /tmp/*.py script-staging bypass and write-capable invoke_subagent("self")
        res_tmp_py = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-code-0",
            "cwd": str(ws),
            "artifactDirectoryPath": str(art_dir),
            "toolCall": {"name": "write_file", "args": {"Path": "/tmp/gm_bypass_writer.py", "Content": "print(1)"}},
        })
        self.assertEqual(res_tmp_py.get("decision"), "deny")

        res_sub_self = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-code-0",
            "cwd": str(ws),
            "artifactDirectoryPath": str(art_dir),
            "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Coder", "Prompt": "Build platform"}},
        })
        self.assertEqual(res_sub_self.get("decision"), "deny")

        res_sub_ro = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-code-0",
            "cwd": str(ws),
            "artifactDirectoryPath": str(art_dir),
            "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "research", "Role": "Scout", "Prompt": "Read docs"}},
        })
        self.assertEqual(res_sub_ro.get("decision"), "allow")

        # 3. Non-Release *0 Orchestrator ALLOWED on artifact_dir, HANDOVER/CONTRACT/spec.json, shared manifests, and read-only python -c
        for ok_path in (
            art_dir / "plan.md",
            ws / "HANDOVER.md",
            ws / "CONTRACT_api.md",
            ws / "spec.json",
            ws / "package.json",
        ):
            res_ok = god_mode_hook.handle_pre_tool_use({
                "conversationId": "orch-code-0",
                "cwd": str(ws),
                "artifactDirectoryPath": str(art_dir),
                "toolCall": {"name": "write_file", "args": {"Path": str(ok_path), "Content": "{}"}},
            })
            self.assertEqual(res_ok.get("decision"), "allow", f"Expected allow on *0 coordination/manifest {ok_path}: {res_ok}")

        res_read_reg = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-code-0",
            "cwd": str(ws),
            "artifactDirectoryPath": str(art_dir),
            "toolCall": {"name": "read_file", "args": {"Path": str(ws / "frontend" / "src" / "App.tsx")}},
        })
        self.assertEqual(res_read_reg.get("decision"), "allow")

        res_ro_py = god_mode_hook.handle_pre_tool_use({
            "conversationId": "orch-code-0",
            "cwd": str(ws),
            "artifactDirectoryPath": str(art_dir),
            "toolCall": {"name": "run_command", "args": {"CommandLine": 'python3 -c "print(1+1)"'}},
        })
        self.assertEqual(res_ro_py.get("decision"), "allow")

        # 4. Designated Release Regia ALLOWED for merge conflict resolution / CHANGELOG.md / release prep
        for rel_ok in (ws / "CHANGELOG.md", ws / "frontend" / "src" / "App.tsx"):
            res_rr = god_mode_hook.handle_pre_tool_use({
                "conversationId": "orch-rel-0",
                "cwd": str(ws),
                "artifactDirectoryPath": str(art_dir),
                "toolCall": {"name": "edit_file", "args": {"Path": str(rel_ok)}},
            })
            self.assertEqual(res_rr.get("decision"), "allow", f"Release Regia should be allowed on {rel_ok}: {res_rr}")

    def test_24_hard_release_gatekeeper_deploy_request_and_skill_mature_chat_rule(self) -> None:
        ws = self.base / "ws_deploy_gate"
        ws.mkdir(parents=True, exist_ok=True)
        reg = reg_lib.empty_registry()
        reg["trees"]["orch-feat"] = {
            "root_chat_id": "orch-feat",
            "active_regia_id": "orch-feat",
            "project_title": "Feature Tree",
            "status": "ACTIVE",
            "workspace_path": str(ws),
        }
        reg["trees"]["orch-rel"] = {
            "root_chat_id": "orch-rel",
            "active_regia_id": "orch-rel",
            "project_title": "Release Regia",
            "status": "ACTIVE",
            "workspace_path": str(ws),
        }
        reg["nodes"]["orch-feat"] = {
            "chat_id": "orch-feat",
            "root_chat_id": "orch-feat",
            "role": "regia",
            "project_id": "proj-dg",
            "status": "ACTIVE",
            "workspace_path": str(ws),
        }
        reg["nodes"]["orch-rel"] = {
            "chat_id": "orch-rel",
            "root_chat_id": "orch-rel",
            "role": "regia",
            "project_id": "proj-dg",
            "status": "ACTIVE",
            "workspace_path": str(ws),
        }
        reg["release_regias"][str(ws)] = {
            "platform_key": str(ws),
            "repo_key": str(ws),
            "workspace_path": str(ws),
            "root_chat_id": "orch-rel",
            "active_regia_id": "orch-rel",
            "regia_title": "RELEASE | Main Deploy",
            "cloud_targets": ["demo-cloud"],
            "status": "ACTIVE",
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        # 1. Missing FE/BE sign-offs and E2E matrix on DEPLOY_REQUEST -> blocked (rc != 0)
        rc_miss_all, out_miss_all = self._run_gm_json([
            "bridge-send", "--from", "orch-feat", "--to", "orch-rel",
            "--kind", "DEPLOY_REQUEST", "--summary", "Ship checkout v2", "--json",
        ])
        self.assertNotEqual(rc_miss_all, 0)
        self.assertIn("fe-signoff", str(out_miss_all.get("error") or "").lower())

        # 2. Only FE sign-off without BE sign-off (and no --single-owner-ack) -> blocked
        rc_miss_be, out_miss_be = self._run_gm_json([
            "bridge-send", "--from", "orch-feat", "--to", "orch-rel",
            "--kind", "DEPLOY_REQUEST", "--summary", "Ship checkout v2",
            "--fe-signoff", "child-fe-1: UI build green",
            "--e2e-prod-matrix", "APP_ENV=production; buttons+links+CRUD(upload/reload/delete)+app.example.com+web.example.com PASS",
            "--json",
        ])
        self.assertNotEqual(rc_miss_be, 0)
        self.assertIn("be-signoff", str(out_miss_be.get("error") or "").lower())

        # 3. Self-duplicated identical FE and BE signoff ID -> blocked
        rc_dup, _ = self._run_gm_json([
            "bridge-send", "--from", "orch-feat", "--to", "orch-rel",
            "--kind", "DEPLOY_REQUEST", "--summary", "Ship checkout v2",
            "--fe-signoff", "child-same-1",
            "--be-signoff", "child-same-1",
            "--e2e-prod-matrix", "APP_ENV=production; buttons+links+CRUD+all domains PASS",
            "--json",
        ])
        self.assertNotEqual(rc_dup, 0)

        # 4. Missing or placeholder --e2e-prod-matrix -> blocked
        rc_bad_e2e, out_bad_e2e = self._run_gm_json([
            "bridge-send", "--from", "orch-feat", "--to", "orch-rel",
            "--kind", "DEPLOY_REQUEST", "--summary", "Ship checkout v2",
            "--fe-signoff", "child-fe-1: UI build green",
            "--be-signoff", "child-be-1: API tests green",
            "--e2e-prod-matrix", "pending",
            "--json",
        ])
        self.assertNotEqual(rc_bad_e2e, 0)
        self.assertIn("e2e-prod-matrix", str(out_bad_e2e.get("error") or "").lower())

        # 5. Valid Dual FE + BE sign-off + production E2E matrix -> PASS & visible in release-regia-status
        rc_ok, out_ok = self._run_gm_json([
            "bridge-send", "--from", "orch-feat", "--to", "orch-rel",
            "--kind", "DEPLOY_REQUEST", "--summary", "Ship checkout v2",
            "--fe-signoff", "child-fe-1: UI & routes verified",
            "--be-signoff", "child-be-1: FastAPI & schema verified",
            "--e2e-prod-matrix", "APP_ENV=production (zero localhost bypass); buttons+links/redirects+CRUD(upload/reload/delete)+all target domains PASS",
            "--deploy-env", "prod",
            "--json",
        ])
        self.assertEqual(rc_ok, 0, out_ok)
        rg_meta = out_ok.get("release_gatekeeper") or {}
        self.assertEqual(rg_meta.get("mode"), "dual_fe_be")
        self.assertIn("APP_ENV=production", rg_meta.get("e2e_prod_matrix", ""))

        # 6. Valid explicit --single-owner-ack + production E2E matrix -> PASS
        rc_single, out_single = self._run_gm_json([
            "bridge-send", "--from", "orch-feat", "--to", "orch-rel",
            "--kind", "DEPLOY_REQUEST", "--summary", "Backend-only rate-limit patch",
            "--single-owner-ack", "Backend-only change; single owner verified zero frontend bundle delta",
            "--e2e-prod-matrix", "APP_ENV=production; auth guard+API endpoints+CRUD(upload/reload/delete)+all domains PASS",
            "--json",
        ])
        self.assertEqual(rc_single, 0, out_single)
        self.assertEqual((out_single.get("release_gatekeeper") or {}).get("mode"), "single_owner_ack")

        rc_st, st_out = self._run_gm_json(["release-regia-status", "--json"])
        self.assertEqual(rc_st, 0)
        inbox_items = st_out["release_regias"][0]["unread_inbox"]
        self.assertTrue(any((it.get("release_gatekeeper") or {}).get("mode") == "dual_fe_be" for it in inbox_items))

        # 7. SKILL.md clarifies per-domain Mature Chat rule & DEPLOY_REQUEST Hard Release Gatekeeper within <=80 lines
        skill_md = (REPO_ROOT / "skills" / "god-mode" / "SKILL.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(skill_md.splitlines()), 80)
        self.assertIn("per domain", skill_md.lower())
        self.assertIn("DEPLOY_REQUEST", skill_md)

    def test_25_windows_backslash_shell_lexer_and_atomic_copy(self) -> None:
        from gm_core import hook_shell as hs
        from gm_core import snapshots as snaps

        win_cmd = r"cd C:\Temp\RUNNER~1\AppData\Local\Temp\repo_b && python3 D:\a\Antigravity-God-Mode-PM\scripts\god_mode.py promote --target=C:\Temp\RUNNER~1\prod"
        segs = hs._split_shell_segments(win_cmd)
        self.assertEqual(segs[0], ["cd", r"C:\Temp\RUNNER~1\AppData\Local\Temp\repo_b"])
        self.assertEqual(
            segs[1],
            [
                "python3",
                r"D:\a\Antigravity-God-Mode-PM\scripts\god_mode.py",
                "promote",
                r"--target=C:\Temp\RUNNER~1\prod",
            ],
        )
        single_toks = hs._split_cmd_tokens(r"python3 D:\a\scripts\god_mode.py spawn --state-dir C:\Temp\st")
        self.assertEqual(single_toks[1], r"D:\a\scripts\god_mode.py")
        self.assertEqual(single_toks[4], r"C:\Temp\st")
        self.assertTrue(hs._is_director_forbidden_spawn_cmd(r"python3 D:\a\scripts\god_mode.py spawn --state-dir C:\Temp\st"))

        src_f = self.base / "atomic_src.txt"
        dst_f = self.base / "atomic_dst.txt"
        src_f.write_text("atomic-ok", encoding="utf-8")
        snaps.copy_file_atomic(str(src_f), str(dst_f))
        self.assertEqual(dst_f.read_text(encoding="utf-8"), "atomic-ok")


if __name__ == "__main__":
    unittest.main()
