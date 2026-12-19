#!/usr/bin/env python3
"""
Unit and integration tests for CTO Sesto Senso (Part B):
- scripts/reality_census_local.py standalone & `god_mode.py reality-census` CLI
- Cloud-Twin & Port-Twin detection across sibling repositories sharing .firebaserc / ports (Zero-Leak: never reads .env secrets)
- Blast-Radius inbound references (graphify-out/graph.json + static import scan) & git log -n 5 historical guardrails
- Multi-Chat Active Bridge collisions (Release Regia, owned_paths claims, locks, recent bridge HANDOFF notices)
- Optional --ollama-premortem zero-token Gary Klein 3-bucket review + deterministic offline fallback
- skills/cto-sesto-senso/SKILL.md structure, triggers, 4 steps, Zero-Blue-Text rule & Zero-Leak audit
"""

from contextlib import redirect_stdout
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
import god_mode_registry as reg_lib  # noqa: E402
import reality_census_local as rcl  # noqa: E402
import security_audit as audit_lib  # noqa: E402


class CtoSestoSensoTestSuite(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.runtime_dir = self.base / "runtime"
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.brain_dir = self.base / "brain"
        self.brain_dir.mkdir(parents=True, exist_ok=True)
        self.scan_root = self.base / "workspaces"
        self.scan_root.mkdir(parents=True, exist_ok=True)

        self._orig_env = os.environ.copy()
        os.environ["GOD_MODE_RUNTIME_DIR"] = str(self.runtime_dir)
        os.environ["GOD_MODE_BRAIN_DIR"] = str(self.brain_dir)
        os.environ["GOD_MODE_LOCAL_CONFIG"] = str(self.base / "god-mode-local.json")
        os.environ["GOD_MODE_BRIDGE_FALLBACK_DIR"] = str(self.base / "spool_bridge")
        os.environ["GOD_MODE_ALERT_FALLBACK_DIR"] = str(self.base / "spool_alerts")
        os.environ["GOD_MODE_NOTIFY_BACKEND"] = "noop"
        reg_lib.reload_config()

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._orig_env)
        reg_lib.reload_config()
        self._tmp.cleanup()

    def _init_git_repo(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "-C", str(path), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(path), "config", "user.email", "dev" + "@" + "example.test"],
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "-C", str(path), "config", "user.name", "Dev Bot"], check=True, capture_output=True)

    def _run_gm_json(self, argv: list[str]) -> tuple[int, dict]:
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["god_mode.py"] + argv):
            with redirect_stdout(buf):
                rc = god_mode.main()
        raw = buf.getvalue().strip()
        return rc, (json.loads(raw) if raw else {})

    def test_01_cloud_twins_blast_radius_git_guardrails_and_bridge_collisions(self) -> None:
        repo_primary = self.scan_root / "platform_primary"
        repo_twin = self.scan_root / "platform_twin_legacy"
        self._init_git_repo(repo_primary)
        self._init_git_repo(repo_twin)

        # Both separate Git repos target the same cloud project + local port 8080
        (repo_primary / ".firebaserc").write_text(
            json.dumps({"projects": {"default": "shared-cloud-prod"}}),
            encoding="utf-8",
        )
        (repo_primary / "firebase.json").write_text(
            json.dumps({"hosting": {"site": "shared-web-site"}, "emulators": {"functions": {"port": 5001}}}),
            encoding="utf-8",
        )
        (repo_primary / ".env.example").write_text(
            "API_PORT=8080\nFIREBASE_PROJECT_ID=shared-cloud-prod\nAPI_SECRET=example_do_not_leak\n",
            encoding="utf-8",
        )
        # Real .env with sensitive secret that MUST NEVER be read or leaked in output
        (repo_primary / ".env").write_text(
            "SUPER_PRIVATE_TOKEN=NEVER_PRINT_THIS_VALUE_999\nPORT=9999\n",
            encoding="utf-8",
        )

        (repo_twin / ".firebaserc").write_text(
            json.dumps({"projects": {"default": "shared-cloud-prod"}}),
            encoding="utf-8",
        )
        (repo_twin / ".env.example").write_text("PORT=8080\n", encoding="utf-8")

        # Create modules importing core_auth.py + graphify-out/graph.json + git history with security guardrail
        src_dir = repo_primary / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "core_auth.py").write_text("def verify_token(tok):\n    return bool(tok)\n", encoding="utf-8")
        (src_dir / "main.py").write_text("from src.core_auth import verify_token\n", encoding="utf-8")
        (src_dir / "router_orders.py").write_text("from src import core_auth\n", encoding="utf-8")
        (src_dir / "router_billing.py").write_text("import src.core_auth as auth\n", encoding="utf-8")
        (repo_primary / "graphify-out").mkdir(parents=True, exist_ok=True)
        (repo_primary / "graphify-out" / "graph.json").write_text(
            json.dumps({
                "nodes": [
                    {"id": "n1", "file": "src/core_auth.py"},
                    {"id": "n2", "file": "src/worker_sync.py"},
                ],
                "links": [{"source": "n2", "target": "n1"}],
            }),
            encoding="utf-8",
        )

        subprocess.run(
            ["git", "-C", str(repo_primary), "add", ".firebaserc", "firebase.json", ".env.example", "src/"],
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "-C", str(repo_primary), "commit", "-m", "feat: initial auth module"], check=True, capture_output=True)
        (src_dir / "core_auth.py").write_text("def verify_token(tok):\n    return bool(tok and len(tok) > 8)\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo_primary), "add", "src/core_auth.py"], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(repo_primary), "commit", "-m", "fix(security): harden auth token guardrail against bypass"],
            check=True,
            capture_output=True,
        )

        # Register Release Regia, active child claiming src/core_auth.py, and bridge HANDOFF notice
        self._run_gm_json([
            "init",
            "--state-dir", str(self.base / "st_primary"),
            "--project-title", "Primary Platform",
            "--orchestrator-id", "orch-prim-1",
            "--project-id", "proj-p1",
            "--workspace", str(repo_primary),
        ])
        reg = reg_lib.read_json_safe(reg_lib.REGISTRY_PATH, reg_lib.empty_registry())
        reg["nodes"]["child-auth-1"] = {
            "chat_id": "child-auth-1",
            "root_chat_id": "orch-prim-1",
            "role": "cantiere",
            "domain": "backend",
            "title": "*1 Primary · Backend — Auth Hardening",
            "status": "ACTIVE",
            "workspace_path": str(repo_primary),
            "owned_paths": ["src/core_auth.py"],
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)
        self._run_gm_json(["release-regia-set", "--chat-id", "orch-prim-1", "--json"])
        self._run_gm_json([
            "bridge-send",
            "--from", "child-auth-1",
            "--to", "orch-prim-1",
            "--kind", "HANDOFF",
            "--summary", "Auth middleware updated",
            "--deploy-env", "staging",
            "--deploy-order", "functions->hosting",
            "--ports-manifest", "port=8080,reload=false,stale_after_commit=true",
        ])

        # Execute via `god_mode.py reality-census --json`
        rc, report = self._run_gm_json([
            "reality-census",
            "--repo", str(repo_primary),
            "--files", "src/core_auth.py", "src/main.py",
            "--idea", "Refactor token verifier",
            "--scan-root", str(self.scan_root),
            "--chat-id", "caller-other-chat",
            "--json",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(report["status"], "WARN")
        self.assertLess(report["elapsed_ms"], 2500.0)

        # Verify zero secret leak from .env
        dumped = json.dumps(report)
        self.assertNotIn("NEVER_PRINT_THIS_VALUE_999", dumped)
        self.assertNotIn("example_do_not_leak", dumped)
        self.assertNotIn("9999", str(report["target_repo"]["local_ports"]))
        self.assertIn(8080, report["target_repo"]["local_ports"])

        # 1. Cloud-Twin detected
        self.assertEqual(report["cloud_twins_count"], 1)
        twin = report["cloud_twins"][0]
        self.assertEqual(twin["repo_name"], "platform_twin_legacy")
        self.assertIn("shared-cloud-prod", twin["shared_cloud_targets"])
        self.assertIn(8080, twin["shared_ports"])

        # 2. Blast-Radius & Historical Guardrails
        files_by_name = {f["file"]: f for f in report["files"]}
        auth_f = files_by_name["src/core_auth.py"]
        self.assertGreaterEqual(auth_f["inbound_refs_count"], 4)  # main, router_orders, router_billing, worker_sync (graphify)
        self.assertEqual(auth_f["blast_radius_level"], "MEDIUM")
        self.assertTrue(auth_f["has_historical_guardrails"])
        self.assertTrue(any("fix(security)" in c for c in auth_f["historical_guardrails"]))

        main_f = files_by_name["src/main.py"]
        self.assertTrue(main_f["is_high_conflict_entrypoint"])
        self.assertEqual(main_f["blast_radius_level"], "HIGH")

        # 3. Multi-Chat Active Bridge collision & notices
        br = report["bridge"]
        self.assertEqual(br["active_release_regia"]["active_regia_id"], "orch-prim-1")
        self.assertGreaterEqual(br["active_chats_count"], 1)
        self.assertTrue(any(c["file"] == "src/core_auth.py" and c["holder_chat_id"] == "child-auth-1" for c in br["file_collisions"]))
        self.assertTrue(any(n.get("deploy_order") == "functions->hosting" for n in br["recent_bridge_notices"]))

        # Standalone script CLI execution also succeeds cleanly
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "reality_census_local.py"), "--repo", str(repo_primary), "--json"],
            capture_output=True,
            text=True,
            env=os.environ.copy(),
            timeout=5.0,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        standalone_out = json.loads(proc.stdout)
        self.assertEqual(standalone_out["cloud_twins_count"], 1)

    def test_02_ollama_premortem_offline_fallback_and_mocked_zero_token_json(self) -> None:
        repo = self.scan_root / "repo_pm"
        self._init_git_repo(repo)
        (repo / ".firebaserc").write_text(json.dumps({"projects": {"default": "pm-cloud-1"}}), encoding="utf-8")

        # 1. Offline / unreachable Ollama port -> deterministic fallback without ever failing
        rep_offline = rcl.run_reality_census(
            repo_path=str(repo),
            idea="Update payment webhook retry logic",
            ollama_premortem=True,
            ollama_url="http://127.0.0.1:1",
        )
        pm_off = rep_offline["premortem"]
        self.assertFalse(pm_off["ollama_available"])
        self.assertEqual(pm_off["mode"], "deterministic_fallback")
        self.assertGreaterEqual(len(pm_off["risks"]), 1)
        self.assertLessEqual(len(pm_off["risks"]), 3)
        for r in pm_off["risks"]:
            self.assertIn(r["category"], rcl.VALID_PREMORTEM_CATEGORIES)

        # 2. Mocked local Ollama HTTP responses (/api/ps + /api/generate) -> normalized max-3 3-bucket risks
        class _FakeHttpResp:
            def __init__(self, payload: dict) -> None:
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_urlopen(req, timeout=1.0):
            url = req.full_url
            if url.endswith("/api/ps"):
                return _FakeHttpResp({"models": [{"name": "llama3.2:latest"}]})
            if url.endswith("/api/generate"):
                inner = json.dumps({
                    "risks": [
                        {"category": "true_danger", "title": "Non-idempotent webhook replay", "mitigation": "Check event_id dedup key"},
                        {"category": "paper_tiger_covered", "title": "Direct prod deploy", "mitigation": "Covered by Release Gatekeeper"},
                        {"category": "cross_chat_or_cloud_collision", "title": "Shared staging port", "mitigation": "Pass --ports-manifest"},
                        {"category": "true_danger", "title": "4th item must be truncated", "mitigation": "Truncate"},
                    ]
                })
                return _FakeHttpResp({"response": inner})
            raise AssertionError(f"Unexpected URL: {url}")

        with mock.patch.object(rcl, "_check_mac_memory_ok_for_ollama", return_value=True):
            with mock.patch.object(rcl.urllib.request, "urlopen", side_effect=_fake_urlopen):
                rep_live = rcl.run_reality_census(
                    repo_path=str(repo),
                    idea="Update payment webhook retry logic",
                    ollama_premortem=True,
                )
        pm_live = rep_live["premortem"]
        self.assertTrue(pm_live["ollama_available"])
        self.assertEqual(pm_live["mode"], "ollama_local_zero_token")
        self.assertEqual(pm_live["model"], "llama3.2:latest")
        self.assertEqual(len(pm_live["risks"]), 3)
        self.assertEqual(
            [r["category"] for r in pm_live["risks"]],
            ["true_danger", "paper_tiger_covered", "cross_chat_or_cloud_collision"],
        )

    def test_03_cto_sesto_senso_skill_md_completeness_and_zero_leak(self) -> None:
        skill_path = REPO_ROOT / "skills" / "cto-sesto-senso" / "SKILL.md"
        self.assertTrue(skill_path.is_file())
        content = skill_path.read_text(encoding="utf-8")
        lines = content.splitlines()
        self.assertGreaterEqual(len(lines), 55)
        self.assertLessEqual(len(lines), 90)

        for expected_token in (
            "name: cto-sesto-senso",
            "reality-census",
            "--ollama-premortem",
            "true_danger",
            "paper_tiger_covered",
            "cross_chat_or_cloud_collision",
            "egm-design",
            "egm-zoom-out",
            "Zero-Blue-Text",
            "reload=false",
            "stale_after_commit=true",
        ):
            self.assertIn(expected_token, content)

        audit_res = audit_lib.audit_text(content, source_label="skills/cto-sesto-senso/SKILL.md")
        self.assertEqual(audit_res["status"], "PASS", audit_res)
        self.assertEqual(audit_res["findings_count"], 0)

    def test_04_ollama_premortem_strict_2_5s_budget_idle_no_cold_load_and_allow_cold_flag(self) -> None:
        repo = self.scan_root / "repo_budget"
        self._init_git_repo(repo)
        (repo / ".firebaserc").write_text(json.dumps({"projects": {"default": "budget-cloud-1"}}), encoding="utf-8")

        class _FakeResp:
            def __init__(self, payload: dict) -> None:
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        # 1. Idle Ollama daemon (/api/ps has 0 warm models) WITHOUT --allow-cold-ollama:
        #    MUST poll /api/ps (timeout=0.8), NEVER call /api/tags or /api/generate, and fall back at zero latency!
        idle_calls: list[tuple[str, float]] = []

        def _idle_urlopen(req, timeout=0.0):
            idle_calls.append((req.full_url, float(timeout)))
            if req.full_url.endswith("/api/ps"):
                return _FakeResp({"models": []})
            raise AssertionError(f"Cold-load call must NOT happen without --allow-cold-ollama: {req.full_url}")

        with mock.patch.object(rcl, "_check_mac_memory_ok_for_ollama", return_value=True):
            with mock.patch.object(rcl.urllib.request, "urlopen", side_effect=_idle_urlopen):
                rep_idle = rcl.run_reality_census(
                    repo_path=str(repo),
                    idea="Idle daemon latency test",
                    ollama_premortem=True,
                )
        self.assertLess(rep_idle["elapsed_ms"], 2500.0)
        self.assertEqual(len(idle_calls), 1)
        self.assertTrue(idle_calls[0][0].endswith("/api/ps"))
        self.assertAlmostEqual(idle_calls[0][1], 0.8)
        self.assertFalse(rep_idle["premortem"]["ollama_available"])
        self.assertEqual(rep_idle["premortem"]["mode"], "deterministic_fallback")
        self.assertEqual(rep_idle["premortem"]["reason"], "no_warm_ollama_model_in_vram")

        # 2. Unloaded preferred --ollama-model without --allow-cold-ollama ALSO skips cold load
        unloaded_calls: list[str] = []

        def _other_warm_urlopen(req, timeout=0.0):
            unloaded_calls.append(req.full_url)
            if req.full_url.endswith("/api/ps"):
                return _FakeResp({"models": [{"name": "llama3.2:1b"}]})
            raise AssertionError(f"Cold model load must NOT trigger /api/generate: {req.full_url}")

        with mock.patch.object(rcl, "_check_mac_memory_ok_for_ollama", return_value=True):
            with mock.patch.object(rcl.urllib.request, "urlopen", side_effect=_other_warm_urlopen):
                rep_unloaded = rcl.run_reality_census(
                    repo_path=str(repo),
                    idea="Requested heavy cold model",
                    ollama_premortem=True,
                    ollama_model="qwen2.5-coder:32b",
                )
        self.assertEqual(len(unloaded_calls), 1)
        self.assertFalse(rep_unloaded["premortem"]["ollama_available"])
        self.assertEqual(rep_unloaded["premortem"]["reason"], "no_warm_ollama_model_in_vram")

        # 3. Warm model in VRAM: /api/ps timeout=0.8s, /api/generate timeout<=2.2s; clean fallback on timeout
        warm_calls: list[tuple[str, float]] = []

        def _warm_urlopen(req, timeout=0.0):
            warm_calls.append((req.full_url, float(timeout)))
            if req.full_url.endswith("/api/ps"):
                return _FakeResp({"models": [{"name": "llama3.2:3b"}]})
            if req.full_url.endswith("/api/generate"):
                inner = json.dumps({
                    "risks": [
                        {"category": "true_danger", "title": "Warm VRAM check", "mitigation": "Fast path"},
                    ]
                })
                return _FakeResp({"response": inner})
            raise AssertionError(f"Unexpected URL: {req.full_url}")

        with mock.patch.object(rcl, "_check_mac_memory_ok_for_ollama", return_value=True):
            with mock.patch.object(rcl.urllib.request, "urlopen", side_effect=_warm_urlopen):
                rep_warm = rcl.run_reality_census(
                    repo_path=str(repo),
                    idea="Warm model fast check",
                    ollama_premortem=True,
                )
        self.assertEqual(len(warm_calls), 2)
        self.assertAlmostEqual(warm_calls[0][1], 0.8)
        self.assertLessEqual(warm_calls[1][1], 2.2)
        self.assertTrue(rep_warm["premortem"]["ollama_available"])
        self.assertEqual(rep_warm["premortem"]["model"], "llama3.2:3b")

        # 4. Explicit --allow-cold-ollama via CLI allows /api/tags + cold /api/generate opt-in
        cold_calls: list[tuple[str, float]] = []

        def _cold_optin_urlopen(req, timeout=0.0):
            cold_calls.append((req.full_url, float(timeout)))
            if req.full_url.endswith("/api/ps"):
                return _FakeResp({"models": []})
            if req.full_url.endswith("/api/tags"):
                return _FakeResp({"models": [{"name": "qwen2.5-coder:14b"}]})
            if req.full_url.endswith("/api/generate"):
                inner = json.dumps({
                    "risks": [
                        {"category": "paper_tiger_covered", "title": "Cold opt-in risk", "mitigation": "Guarded"},
                    ]
                })
                return _FakeResp({"response": inner})
            raise AssertionError(f"Unexpected URL: {req.full_url}")

        with mock.patch.object(rcl, "_check_mac_memory_ok_for_ollama", return_value=True):
            with mock.patch.object(rcl.urllib.request, "urlopen", side_effect=_cold_optin_urlopen):
                rc_cli, cli_rep = self._run_gm_json([
                    "reality-census",
                    "--repo", str(repo),
                    "--idea", "Explicit cold opt-in",
                    "--ollama-premortem",
                    "--allow-cold-ollama",
                    "--json",
                ])
        self.assertEqual(rc_cli, 0)
        self.assertEqual([u.rsplit("/", 1)[-1] for u, _ in cold_calls], ["ps", "tags", "generate"])
        self.assertAlmostEqual(cold_calls[2][1], 20.0)
        self.assertTrue(cli_rep["premortem"]["ollama_available"])
        self.assertEqual(cli_rep["premortem"]["model"], "qwen2.5-coder:14b")

    def test_04_reality_census_inspects_actual_git_worktree_instead_of_main_repo_root(self) -> None:
        repo_main = self.scan_root / "wt_app_main"
        repo_dev = self.scan_root / "wt_app_dev"
        self._init_git_repo(repo_main)

        (repo_main / ".env.example").write_text("PORT=3000\n", encoding="utf-8")
        (repo_main / "legacy.py").write_text("LEGACY = True\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo_main), "add", ".env.example", "legacy.py"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_main), "commit", "-m", "chore: initial main baseline"], check=True, capture_output=True)

        subprocess.run(
            ["git", "-C", str(repo_main), "worktree", "add", "-b", "dev/v2.1.4", str(repo_dev)],
            check=True,
            capture_output=True,
        )
        (repo_dev / ".env.example").write_text("PORT=8181\n", encoding="utf-8")
        (repo_dev / "src").mkdir(parents=True, exist_ok=True)
        (repo_dev / "src" / "new_worktree_feature.py").write_text("def run_wt():\n    return 42\n", encoding="utf-8")
        (repo_dev / "src" / "consumer.py").write_text("from src import new_worktree_feature\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(repo_dev), "add", ".env.example", "src/new_worktree_feature.py", "src/consumer.py"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(repo_dev), "commit", "-m", "fix(security): harden worktree feature guardrail"],
            check=True,
            capture_output=True,
        )

        # Register an active sibling chat claiming src/new_worktree_feature.py inside repo_dev worktree
        reg = reg_lib.empty_registry()
        reg["trees"]["orch-wt"] = {
            "root_chat_id": "orch-wt",
            "active_regia_id": "orch-wt",
            "workspace_path": str(repo_main),
            "status": "ACTIVE",
        }
        reg["nodes"]["child-wt"] = {
            "chat_id": "child-wt",
            "root_chat_id": "orch-wt",
            "parent_chat_id": "orch-wt",
            "role": "cantiere",
            "domain": "backend",
            "title": "Dept 1 | Worktree — Feature",
            "workspace_path": str(repo_dev),
            "owned_paths": [str(repo_dev / "src" / "new_worktree_feature.py")],
            "status": "ACTIVE",
        }
        reg_lib.write_json_atomic(reg_lib.REGISTRY_PATH, reg)

        rep = rcl.run_reality_census(
            repo_path=str(repo_dev),
            files=["src/new_worktree_feature.py"],
            scan_root=str(self.scan_root),
            caller_chat_id="orch-wt",
        )
        self.assertEqual(os.path.realpath(rep["target_repo"]["repo_path"]), os.path.realpath(str(repo_dev)))
        self.assertEqual(os.path.realpath(rep["target_repo"]["repo_key"]), os.path.realpath(str(repo_main)))
        self.assertIn(8181, rep["target_repo"]["local_ports"])
        self.assertTrue(
            any(os.path.realpath(sw["worktree_path"]) == os.path.realpath(str(repo_main)) for sw in rep["sibling_worktrees"]),
            rep["sibling_worktrees"],
        )

        self.assertEqual(len(rep["files"]), 1)
        f_info = rep["files"][0]
        self.assertTrue(f_info["exists"], f_info)
        self.assertIn("src/consumer.py", f_info["sample_referrers"])
        self.assertTrue(f_info["has_historical_guardrails"], f_info)
        self.assertIn("harden worktree feature guardrail", f_info["historical_guardrails"][0])
        self.assertEqual(len(rep["bridge"]["file_collisions"]), 1, rep["bridge"])


if __name__ == "__main__":
    unittest.main()
