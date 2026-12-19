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
        self.assertFalse(out_dr["archived_old"])
        self.assertFalse(any(m == "UpdateConversation" and p.get("conversationId") == "dir-aud-1" for m, p in rpc_calls))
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


if __name__ == "__main__":
    unittest.main()
