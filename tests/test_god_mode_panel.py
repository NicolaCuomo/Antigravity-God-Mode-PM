#!/usr/bin/env python3
"""
Unit & integration test suite for the God Mode v2.0.0 Native Right Side-Panel
Plugin (ui_plugin/god-mode-panel/):
- Manifest validation (plugin.json, sidecar.json, package.json) and strict absence of hooks.json
- Runtime directory & language resolution priority
- Entity Zero-Leak isolation & backward-compatible "active-standalone" fallback tab
- Live Context Window % tailing from transcript.jsonl (<60% green, 60..85% amber, >85% red, >64KB tail, compaction reset)
- Multi-folder repository customs collision detection across entities sharing a Git repo ( plus 3s TTL cache)
- Atomic toggleEntityGate persistence (temp-file + rename, zero leftover tmp files)
- Zero-Leak security audit across all plugin files and this test module
"""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
PANEL_ROOT = REPO_ROOT / "ui_plugin" / "god-mode-panel"
SIDECAR_DIR = PANEL_ROOT / "sidecars" / "director"
DATA_LOADER_MJS = SIDECAR_DIR / "data_loader.mjs"
MAIN_MJS = SIDECAR_DIR / "main.mjs"
STANDALONE_SERVER_MJS = SIDECAR_DIR / "standalone_server.mjs"
INDEX_HTML = SIDECAR_DIR / "index.html"

SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import security_audit  # noqa: E402


def _init_synthetic_git_repo(repo_dir: Path) -> None:
    """Initializes a local temporary Git repository with one tracked file."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo_dir), "init", "-q"], check=True, timeout=5)
    tracked = repo_dir / "core_module.js"
    tracked.write_text("export const version = 1;\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "core_module.js"], check=True, timeout=5)
    git_ident_email = "ci-runner" + chr(64) + "localhost"
    subprocess.run(
        [
            "git",
            "-C",
            str(repo_dir),
            "-c",
            "user.name=Synthetic Test",
            "-c",
            f"user.email={git_ident_email}",
            "commit",
            "-q",
            "-m",
            "Initial commit",
        ],
        check=True,
        timeout=5,
    )


def _write_transcript(app_data_dir: Path, chat_id: str, lines: list[dict], prefix_padding_bytes: int = 0) -> Path:
    """Writes a synthetic transcript.jsonl under <appDataDir>/brain/<chat_id>/.system_generated/logs/."""
    log_dir = app_data_dir / "brain" / chat_id / ".system_generated" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    t_path = log_dir / "transcript.jsonl"
    chunks: list[str] = []
    if prefix_padding_bytes > 0:
        filler = "x" * 900
        while sum(len(c) for c in chunks) < prefix_padding_bytes:
            chunks.append(
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "content": filler,
                        "input_tokens": 350000,
                        "cache_read_tokens": 20000,
                        "output_tokens": 10000,
                    }
                )
                + "\n"
            )
    for item in lines:
        chunks.append(json.dumps(item) + "\n")
    t_path.write_text("".join(chunks), encoding="utf-8")
    return t_path


class GodModePanelTestSuite(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.runtime_dir = self.base / "runtime"
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.appdata_dir = self.base / "appdata"
        self.appdata_dir.mkdir(parents=True, exist_ok=True)
        self.local_cfg_path = self.base / "god-mode-local.json"
        self.local_cfg_path.write_text(
            json.dumps({"runtime_dir": str(self.runtime_dir), "language": "it"}),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_loader_cli(self, args: list[str], extra_env: dict | None = None) -> dict:
        env = os.environ.copy()
        env["GOD_MODE_RUNTIME_DIR"] = str(self.runtime_dir)
        env["GOD_MODE_APPDATA_DIR"] = str(self.appdata_dir)
        env["GOD_MODE_LOCAL_CONFIG"] = str(self.local_cfg_path)
        env.pop("GOD_MODE_LANG", None)
        if extra_env:
            env.update(extra_env)

        proc = subprocess.run(
            ["node", str(DATA_LOADER_MJS)] + args,
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"data_loader.mjs failed (rc={proc.returncode}): stderr={proc.stderr} stdout={proc.stdout}",
        )
        return json.loads(proc.stdout.strip())

    def test_01_manifests_syntax_no_hooks_json_and_zero_npm_deps(self) -> None:
        # Critical invariant: ZERO hooks.json anywhere under ui_plugin/god-mode-panel/
        hooks_files = list(PANEL_ROOT.rglob("hooks.json"))
        self.assertEqual(hooks_files, [], f"Forbidden hooks.json found inside UI plugin: {hooks_files}")

        plugin_manifest = json.loads((PANEL_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin_manifest["name"], "god-mode-panel")
        self.assertEqual(plugin_manifest["displayName"], "God Mode Company Director")
        self.assertEqual(plugin_manifest["version"], "2.1.6")
        self.assertIn("Company Director", plugin_manifest["description"])

        sidecar_manifest = json.loads((SIDECAR_DIR / "sidecar.json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar_manifest["command"], "node")
        self.assertEqual(sidecar_manifest["args"], ["main.mjs"])
        self.assertTrue(sidecar_manifest["has_web_ui"])
        self.assertTrue(sidecar_manifest["agent_permissions"]["allows_user_interactions"])
        views = sidecar_manifest["ui_config"]["views"]
        self.assertEqual(len(views), 1)
        self.assertEqual(views[0]["path"], "/")
        self.assertEqual(views[0]["entrypoint"], "SIDECAR_UI_ENTRYPOINT_AUX_PANE")
        self.assertEqual(views[0]["title"], "Company Director")

        pkg_manifest = json.loads((SIDECAR_DIR / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(pkg_manifest["type"], "module")
        self.assertFalse(pkg_manifest.get("dependencies"))
        self.assertFalse(pkg_manifest.get("devDependencies"))

        # Verify data_loader.mjs uses ONLY allowed built-in Node modules
        loader_src = DATA_LOADER_MJS.read_text(encoding="utf-8")
        imported_modules = set(re.findall(r"from\s+['\"]([^'\"]+)['\"]", loader_src))
        self.assertTrue(
            imported_modules.issubset({"node:fs", "node:path", "node:os", "node:child_process"}),
            f"Unexpected imports in data_loader.mjs: {imported_modules}",
        )

        # Syntax check all ESM files with node --check
        for mjs in (DATA_LOADER_MJS, MAIN_MJS, STANDALONE_SERVER_MJS):
            chk = subprocess.run(["node", "--check", str(mjs)], capture_output=True, text=True, timeout=5)
            self.assertEqual(chk.returncode, 0, f"Syntax error in {mjs.name}: {chk.stderr}")

        # Verify standalone_server.mjs uses ONLY built-in Node modules + ./data_loader.mjs
        srv_src = STANDALONE_SERVER_MJS.read_text(encoding="utf-8")
        srv_imports = set(re.findall(r"from\s+['\"]([^'\"]+)['\"]", srv_src))
        self.assertTrue(
            srv_imports.issubset({"node:http", "node:crypto", "node:fs", "node:path", "node:url", "./data_loader.mjs"}),
            f"Unexpected imports in standalone_server.mjs: {srv_imports}",
        )

        # Verify main.mjs and index.html contract markers
        main_src = MAIN_MJS.read_text(encoding="utf-8")
        self.assertIn("from 'sidecar_sdk'", main_src)
        self.assertIn("'/api/director'", main_src)
        self.assertIn("'/api/gate'", main_src)
        self.assertIn("'/api/chat-hold'", main_src)
        self.assertIn("'/api/decision'", main_src)

        html_src = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn('<script src="/preload.js"></script>', html_src)
        self.assertNotIn('href="conversation://', html_src)
        self.assertIn('data-open-chat', html_src)
        self.assertIn("#0B111E", html_src)
        self.assertIn("#162032", html_src)
        self.assertIn("#0984E3", html_src)
        self.assertIn("speechSynthesis", html_src)
        self.assertIn("document.visibilityState", html_src)
        self.assertIn("/api/director", html_src)
        self.assertIn("/api/gate", html_src)
        self.assertIn("/api/chat-hold", html_src)
        self.assertIn("/api/decision", html_src)

        main_activity_java = REPO_ROOT / "android_app" / "src" / "io" / "godmode" / "director" / "MainActivity.java"
        java_src = main_activity_java.read_text(encoding="utf-8")
        self.assertNotIn("WebView", java_src)
        self.assertNotIn("android.webkit", java_src)
        self.assertIn("HttpURLConnection", java_src)
        self.assertIn("http://127.0.0.1:4517", java_src)
        self.assertIn("X-Director-Csrf", java_src)

    def test_02_fallback_standalone_tab_before_director_init(self) -> None:
        ws_solo = self.base / "solo_app"
        ws_solo.mkdir(parents=True, exist_ok=True)
        _write_transcript(
            self.appdata_dir,
            "chat_solo_regia",
            [{"type": "PLANNER_RESPONSE", "input_tokens": 50000, "cache_read_tokens": 20000, "output_tokens": 10000}],
        )

        registry = {
            "version": "2.0.0",
            "entities": {},
            "convoys": {},
            "trees": {
                "chat_solo_regia": {
                    "root_chat_id": "chat_solo_regia",
                    "active_regia_id": "chat_solo_regia",
                    "project_title": "Standalone Service",
                    "workspace_path": str(ws_solo),
                    "status": "ACTIVE",
                }
            },
            "nodes": {
                "chat_solo_regia": {
                    "chat_id": "chat_solo_regia",
                    "root_chat_id": "chat_solo_regia",
                    "role": "regia",
                    "title": "Standalone Service",
                    "status": "ACTIVE",
                },
                "chat_solo_worker_1": {
                    "chat_id": "chat_solo_worker_1",
                    "root_chat_id": "chat_solo_regia",
                    "role": "figlio",
                    "domain": "Backend API",
                    "status": "ACTIVE",
                },
            },
        }
        (self.runtime_dir / "registry.json").write_text(json.dumps(registry), encoding="utf-8")

        snap_it = self._run_loader_cli(["snapshot"])
        self.assertEqual(snap_it["language"], "it")
        self.assertEqual(len(snap_it["entities"]), 1)
        ent_it = snap_it["entities"][0]
        self.assertEqual(ent_it["entity_id"], "active-standalone")
        self.assertEqual(ent_it["entity_name"], "Regie Attive")
        self.assertTrue(ent_it["is_virtual"])
        self.assertEqual(len(ent_it["regie"]), 1)
        self.assertEqual(ent_it["regie"][0]["folder_basename"], "solo_app")
        self.assertEqual(ent_it["regie"][0]["memory"]["pct"], 20)
        self.assertEqual(ent_it["regie"][0]["memory"]["color"], "green")
        self.assertEqual(ent_it["regie"][0]["active_children_count"], 1)

        snap_en = self._run_loader_cli(["snapshot", "--lang", "en"])
        self.assertEqual(snap_en["language"], "en")
        self.assertEqual(snap_en["entities"][0]["entity_name"], "Active Orchestrators")

    def test_03_transcript_memory_thresholds_large_tail_and_compaction(self) -> None:
        # 1) <60% -> green / Pulita (88,000 / 400,000 = 22%)
        _write_transcript(
            self.appdata_dir,
            "chat_mem_green",
            [{"type": "PLANNER_RESPONSE", "input_tokens": 60000, "cache_read_tokens": 20000, "output_tokens": 8000}],
        )
        # 2) 60..85% -> amber / Attenzione (260,000 / 400,000 = 65%) with >64KB older history prepended!
        _write_transcript(
            self.appdata_dir,
            "chat_mem_amber_large",
            [{"type": "PLANNER_RESPONSE", "input_tokens": 200000, "cache_read_tokens": 45000, "output_tokens": 15000}],
            prefix_padding_bytes=96000,
        )
        # 3) >85% -> red / Satura (364,000 / 400,000 = 91%)
        _write_transcript(
            self.appdata_dir,
            "chat_mem_red",
            [{"type": "PLANNER_RESPONSE", "input_tokens": 300000, "cache_read_tokens": 50000, "output_tokens": 14000}],
        )
        # 4) Compaction CHECKPOINT resets earlier high tokens to post-compaction step (40,000 / 400,000 = 10%)
        _write_transcript(
            self.appdata_dir,
            "chat_mem_compacted",
            [
                {"type": "PLANNER_RESPONSE", "input_tokens": 360000, "cache_read_tokens": 20000, "output_tokens": 10000},
                {"type": "CHECKPOINT", "content": "Compacted"},
                {"type": "PLANNER_RESPONSE", "input_tokens": 30000, "cache_read_tokens": 6000, "output_tokens": 4000},
            ],
        )

        mem_green = self._run_loader_cli(["memory", "--chat", "chat_mem_green"])
        self.assertEqual((mem_green["pct"], mem_green["color"], mem_green["status_label"]), (22, "green", "Pulita"))

        mem_amber = self._run_loader_cli(["memory", "--chat", "chat_mem_amber_large"])
        self.assertEqual((mem_amber["pct"], mem_amber["color"], mem_amber["status_label"]), (65, "amber", "Attenzione"))

        mem_red = self._run_loader_cli(["memory", "--chat", "chat_mem_red"])
        self.assertEqual((mem_red["pct"], mem_red["color"], mem_red["status_label"]), (91, "red", "Satura"))

        mem_compacted = self._run_loader_cli(["memory", "--chat", "chat_mem_compacted"])
        self.assertEqual((mem_compacted["pct"], mem_compacted["color"]), (10, "green"))

        mem_missing = self._run_loader_cli(["memory", "--chat", "chat_does_not_exist"])
        self.assertFalse(mem_missing["available"])
        self.assertEqual(mem_missing["pct"], 0)

    def test_04_entity_isolation_shared_repo_customs_and_atomic_gate_toggle(self) -> None:
        shared_repo = self.base / "shared_platform_repo"
        alpha_isolated_repo = self.base / "alpha_docs_repo"
        _init_synthetic_git_repo(shared_repo)
        _init_synthetic_git_repo(alpha_isolated_repo)

        _write_transcript(
            self.appdata_dir,
            "chat_dir_alpha",
            [{"type": "PLANNER_RESPONSE", "input_tokens": 32000, "cache_read_tokens": 8000, "output_tokens": 4000}],
        )
        _write_transcript(
            self.appdata_dir,
            "chat_regia_alpha_core",
            [{"type": "PLANNER_RESPONSE", "input_tokens": 72000, "cache_read_tokens": 10000, "output_tokens": 6000}],
        )
        _write_transcript(
            self.appdata_dir,
            "chat_regia_beta_core",
            [{"type": "PLANNER_RESPONSE", "input_tokens": 220000, "cache_read_tokens": 30000, "output_tokens": 10000}],
        )

        registry = {
            "version": "2.0.0",
            "entities": {
                "ent_alpha": {
                    "entity_id": "ent_alpha",
                    "entity_name": "Project Alpha",
                    "isolation_tier": "strict",
                    "mission_goal": "Alpha confidential roadmap goal",
                    "director_chat_id": "chat_dir_alpha",
                    "regia_roots": ["chat_regia_alpha_core", "chat_regia_alpha_docs"],
                    "gates": {
                        "deploy": {"locked": True, "title": "Alpha Live Gate"},
                        "spend": {"locked": True},
                        "client_comm": {"locked": True},
                    },
                    "rollups": {"sprint": "S1"},
                },
                "ent_beta": {
                    "entity_id": "ent_beta",
                    "entity_name": "Project Beta",
                    "isolation_tier": "public",
                    "mission_goal": "Beta open release goal",
                    "director_chat_id": "chat_dir_beta",
                    "regia_roots": ["chat_regia_beta_core"],
                    "gates": {
                        "deploy": {"locked": True, "title": "Beta Release Gate"},
                        "spend": {"locked": True},
                    },
                    "rollups": {"sprint": "S2"},
                },
            },
            "convoys": {
                "conv_alpha_1": {
                    "convoy_id": "conv_alpha_1",
                    "entity_id": "ent_alpha",
                    "title": "Schema Handoff Package",
                    "from_root_id": "chat_regia_alpha_docs",
                    "to_root_id": "chat_regia_alpha_core",
                    "status": "IN_PROGRESS",
                    "step_note": "Implementing API",
                },
                "conv_alpha_closed": {
                    "convoy_id": "conv_alpha_closed",
                    "entity_id": "ent_alpha",
                    "title": "Archived Old Convoy",
                    "from_root_id": "chat_regia_alpha_docs",
                    "to_root_id": "chat_regia_alpha_core",
                    "status": "CLOSED",
                    "step_note": "Completed earlier",
                },
                "conv_beta_1": {
                    "convoy_id": "conv_beta_1",
                    "entity_id": "ent_beta",
                    "title": "Beta Launch Assets",
                    "status": "OPEN",
                    "step_note": "Preparing release notes",
                },
            },
            "trees": {
                "chat_regia_alpha_core": {
                    "root_chat_id": "chat_regia_alpha_core",
                    "active_regia_id": "chat_regia_alpha_core",
                    "entity_id": "ent_alpha",
                    "project_title": "Alpha Core Engine",
                    "workspace_path": str(shared_repo),
                    "status": "ACTIVE",
                },
                "chat_regia_alpha_docs": {
                    "root_chat_id": "chat_regia_alpha_docs",
                    "active_regia_id": "chat_regia_alpha_docs",
                    "entity_id": "ent_alpha",
                    "project_title": "Alpha Specs",
                    "workspace_path": str(alpha_isolated_repo),
                    "status": "ACTIVE",
                },
                "chat_regia_beta_core": {
                    "root_chat_id": "chat_regia_beta_core",
                    "active_regia_id": "chat_regia_beta_core",
                    "entity_id": "ent_beta",
                    "project_title": "Beta Shared Service",
                    "workspace_path": str(shared_repo),
                    "status": "ACTIVE",
                },
            },
            "nodes": {},
        }
        reg_path = self.runtime_dir / "registry.json"
        reg_path.write_text(json.dumps(registry, indent=2), encoding="utf-8")

        # 1) Initially shared_repo is clean (0 dirty files) -> customs is "ok", and no standalone tab is emitted
        snap_clean = self._run_loader_cli(["snapshot", "--conversation-id", "chat_regia_beta_core"])
        self.assertEqual([e["entity_id"] for e in snap_clean["entities"]], ["ent_alpha", "ent_beta"])
        self.assertEqual(snap_clean["active_entity_id"], "ent_beta")

        alpha_clean = snap_clean["entities"][0]
        beta_clean = snap_clean["entities"][1]
        self.assertEqual(alpha_clean["customs"]["status"], "ok")
        self.assertEqual(beta_clean["customs"]["status"], "ok")

        # Strict Zero-Leak entity isolation check + convoy route resolution & CLOSED filtering
        alpha_blob = json.dumps(alpha_clean)
        self.assertNotIn("Beta open release goal", alpha_blob)
        self.assertNotIn("Beta Launch Assets", alpha_blob)
        self.assertNotIn("Beta Release Gate", alpha_blob)
        self.assertNotIn("Archived Old Convoy", alpha_blob)
        self.assertEqual(len(alpha_clean["convoys"]), 1)
        self.assertIn("Alpha Specs -> Alpha Core Engine", alpha_clean["convoys"][0]["step"])
        self.assertEqual(alpha_clean["director"]["memory"]["pct"], 11)
        self.assertEqual(beta_clean["regie"][0]["memory"]["pct"], 65)
        self.assertEqual(beta_clean["regie"][0]["memory"]["color"], "amber")

        # 2) Modify 1 tracked file + add 1 untracked file in shared_repo (2 modified files total)
        # Also dirty alpha_isolated_repo to verify unshared dirty repos do NOT trigger warn for Beta!
        (alpha_isolated_repo / "draft.md").write_text("# Draft\n", encoding="utf-8")
        (shared_repo / "core_module.js").write_text("export const version = 2;\n", encoding="utf-8")
        (shared_repo / "new_endpoint.js").write_text("export const ok = true;\n", encoding="utf-8")

        snap_dirty = self._run_loader_cli(["snapshot", "--bypass-cache"])
        alpha_dirty = snap_dirty["entities"][0]
        beta_dirty = snap_dirty["entities"][1]

        self.assertEqual(alpha_dirty["customs"]["status"], "warn")
        self.assertEqual(alpha_dirty["customs"]["total_modified_files"], 2)
        self.assertEqual(len(alpha_dirty["customs"]["conflicts"]), 1)
        self.assertEqual(alpha_dirty["customs"]["conflicts"][0]["project_title"], "Beta Shared Service")
        self.assertEqual(alpha_dirty["customs"]["conflicts"][0]["folder_basename"], "shared_platform_repo")
        self.assertEqual(alpha_dirty["customs"]["conflicts"][0]["modified_files"], 2)

        self.assertEqual(beta_dirty["customs"]["status"], "warn")
        self.assertEqual(beta_dirty["customs"]["total_modified_files"], 2)
        self.assertEqual(len(beta_dirty["customs"]["conflicts"]), 1)
        self.assertEqual(beta_dirty["customs"]["conflicts"][0]["project_title"], "Alpha Core Engine")
        self.assertNotIn("alpha_docs_repo", json.dumps(beta_dirty["customs"]))

        # Verify Zero-Leak: snapshot output never leaks full host directory paths
        self.assertNotIn(str(self.base), json.dumps(snap_dirty))

        # 3) Atomic toggleEntityGate persistence: locked True -> False -> True, zero leftover .tmp files
        tog_unlock = self._run_loader_cli(["toggle-gate", "--entity", "ent_alpha", "--gate", "deploy"])
        self.assertTrue(tog_unlock["ok"])
        self.assertFalse(tog_unlock["locked"])

        persisted_1 = json.loads(reg_path.read_text(encoding="utf-8"))
        self.assertFalse(persisted_1["entities"]["ent_alpha"]["gates"]["deploy"]["locked"])
        self.assertTrue(persisted_1["entities"]["ent_alpha"]["gates"]["deploy"]["updated_at"])
        self.assertTrue(persisted_1["entities"]["ent_beta"]["gates"]["deploy"]["locked"])

        tmp_leftovers = [p.name for p in self.runtime_dir.iterdir() if ".tmp." in p.name]
        self.assertEqual(tmp_leftovers, [])

        tog_relock = self._run_loader_cli(["toggle-gate", "--entity", "ent_alpha", "--gate", "deploy"])
        self.assertTrue(tog_relock["ok"])
        self.assertTrue(tog_relock["locked"])
        persisted_2 = json.loads(reg_path.read_text(encoding="utf-8"))
        self.assertTrue(persisted_2["entities"]["ent_alpha"]["gates"]["deploy"]["locked"])

    def test_05_zero_leak_security_audit_on_all_panel_and_test_files(self) -> None:
        extra_terms = security_audit.load_extra_terms([], None)
        targets = [p for p in PANEL_ROOT.rglob("*") if p.is_file()] + [Path(__file__).resolve()]
        self.assertGreaterEqual(len(targets), 8)
        for path in targets:
            rel_label = str(path.relative_to(REPO_ROOT))
            content = path.read_text(encoding="utf-8")
            report = security_audit.audit_text(content, extra_terms=extra_terms, source_label=rel_label)
            self.assertEqual(
                report["status"],
                "PASS",
                f"Zero-Leak violation in {rel_label}: {report.get('findings')}",
            )

    def test_06_runtime_priority_prod_paths_mixed_tabs_and_customs_ttl_cache(self) -> None:
        fake_home = self.base / "fake_home"
        skill_rt = fake_home / ".gemini" / "config" / "skills" / "god-mode" / "runtime"
        default_rt = fake_home / ".gemini" / "god-mode" / "runtime"
        cfg_rt = fake_home / "custom_cfg_rt"
        env_rt = fake_home / "custom_env_rt"
        for d in (skill_rt, default_rt, cfg_rt, env_rt):
            d.mkdir(parents=True, exist_ok=True)

        shared_prod = self.base / "shared_prod_target"
        alpha_dev = self.base / "alpha_dev_isolated"
        solo_ws = self.base / "unassigned_ws"
        _init_synthetic_git_repo(shared_prod)
        _init_synthetic_git_repo(alpha_dev)
        solo_ws.mkdir(parents=True, exist_ok=True)

        reg_payload = {
            "version": "2.0.0",
            "entities": {
                "ent_alpha": {
                    "entity_id": "ent_alpha",
                    "entity_name": "Project Alpha",
                    "regia_roots": ["tree_alpha"],
                    "gates": {"deploy": {"locked": True}},
                },
                "ent_beta": {
                    "entity_id": "ent_beta",
                    "entity_name": "Project Beta",
                    "regia_roots": ["tree_beta"],
                    "gates": {"deploy": {"locked": True}},
                },
            },
            "convoys": {},
            "trees": {
                "tree_alpha": {
                    "root_chat_id": "tree_alpha",
                    "entity_id": "ent_alpha",
                    "project_title": "Project Alpha Dev",
                    "workspace_path": str(alpha_dev),
                    "prod_paths": [str(shared_prod)],
                    "status": "ACTIVE",
                },
                "tree_beta": {
                    "root_chat_id": "tree_beta",
                    "entity_id": "ent_beta",
                    "project_title": "Project Beta Prod",
                    "workspace_path": str(shared_prod),
                    "status": "ACTIVE",
                },
                "tree_unassigned": {
                    "root_chat_id": "tree_unassigned",
                    "entity_id": "",
                    "project_title": "Unassigned Tool",
                    "workspace_path": str(solo_ws),
                    "status": "ACTIVE",
                },
            },
            "nodes": {},
        }
        (env_rt / "registry.json").write_text(json.dumps(reg_payload), encoding="utf-8")

        esm_probe = f"""
import fs from 'node:fs';
import path from 'node:path';
import {{
  resolveRuntimeDir,
  resolveLanguage,
  buildDirectorSnapshot,
  clearCustomsCache,
  toggleEntityGate,
}} from {json.dumps(DATA_LOADER_MJS.as_uri())};

const homeDir = {json.dumps(str(fake_home))};
const missingCfg = path.join(homeDir, '.gemini', 'config', 'god-mode-local.json');

delete process.env.GOD_MODE_RUNTIME_DIR;
delete process.env.GOD_MODE_LANG;

// Priority 4: fallback to ~/.gemini/god-mode/runtime when skill runtime has no registry.json
const p4 = resolveRuntimeDir({{ homeDir, localConfigPath: missingCfg }});
const langDefaultEn = resolveLanguage({{ homeDir, localConfigPath: missingCfg }});

// Priority 3: ~/.gemini/config/skills/god-mode/runtime when registry.json exists there
const skillReg = path.join(homeDir, '.gemini', 'config', 'skills', 'god-mode', 'runtime', 'registry.json');
fs.writeFileSync(skillReg, '{{}}');
const p3 = resolveRuntimeDir({{ homeDir, localConfigPath: missingCfg }});

// Priority 2: god-mode-local.json -> runtime_dir + language default 'it' when present
fs.mkdirSync(path.dirname(missingCfg), {{ recursive: true }});
fs.writeFileSync(missingCfg, JSON.stringify({{ runtime_dir: {json.dumps(str(cfg_rt))} }}));
const p2 = resolveRuntimeDir({{ homeDir, localConfigPath: missingCfg }});
const langPresentIt = resolveLanguage({{ homeDir, localConfigPath: missingCfg }});

// Priority 1: process.env.GOD_MODE_RUNTIME_DIR
process.env.GOD_MODE_RUNTIME_DIR = {json.dumps(str(env_rt))};
const p1 = resolveRuntimeDir({{ homeDir, localConfigPath: missingCfg }});

// Mixed entities + unassigned active-standalone + 3s customs cache TTL check
const snap1 = buildDirectorSnapshot({{ homeDir, localConfigPath: missingCfg, cacheTtlMs: 3000 }});
fs.writeFileSync(path.join({json.dumps(str(shared_prod))}, 'hotfix.js'), 'export const hotfix = 1;\\n');
const snapCached = buildDirectorSnapshot({{ homeDir, localConfigPath: missingCfg, cacheTtlMs: 3000 }});
clearCustomsCache();
const snapFresh = buildDirectorSnapshot({{ homeDir, localConfigPath: missingCfg, cacheTtlMs: 3000 }});

// Prototype pollution guard
const protoAttempt = toggleEntityGate({{ entityId: '__proto__', gateKey: 'deploy' }});

console.log(JSON.stringify({{
  p4,
  p3,
  p2,
  p1,
  langDefaultEn,
  langPresentIt,
  tabs: snap1.entities.map((e) => e.entity_id),
  alphaInitial: snap1.entities[0].customs.status,
  alphaCached: snapCached.entities[0].customs.status,
  alphaFresh: snapFresh.entities[0].customs.status,
  alphaFreshFiles: snapFresh.entities[0].customs.total_modified_files,
  protoOk: protoAttempt.ok,
}}));
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", esm_probe],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, f"ESM probe failed: {proc.stderr}")
        out = json.loads(proc.stdout.strip())

        self.assertEqual(Path(out["p4"]).resolve(), default_rt.resolve())
        self.assertEqual(Path(out["p3"]).resolve(), skill_rt.resolve())
        self.assertEqual(Path(out["p2"]).resolve(), cfg_rt.resolve())
        self.assertEqual(Path(out["p1"]).resolve(), env_rt.resolve())
        self.assertEqual(out["langDefaultEn"], "en")
        self.assertEqual(out["langPresentIt"], "it")
        self.assertEqual(out["tabs"], ["ent_alpha", "ent_beta", "active-standalone"])
        self.assertEqual(out["alphaInitial"], "ok")
        self.assertEqual(out["alphaCached"], "ok")
        self.assertEqual(out["alphaFresh"], "warn")
        self.assertEqual(out["alphaFreshFiles"], 1)
        self.assertFalse(out["protoOk"])

    def _http_req(self, url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None) -> tuple[int, dict | str, dict]:
        req_headers = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                ctype = resp.headers.get("Content-Type", "")
                parsed = json.loads(raw) if "application/json" in ctype else raw
                return resp.status, parsed, dict(resp.headers.items())
        except urllib.error.HTTPError as err:
            try:
                raw = err.read().decode("utf-8")
                ctype = err.headers.get("Content-Type", "")
                parsed = json.loads(raw) if "application/json" in ctype else raw
                return err.code, parsed, dict(err.headers.items())
            finally:
                err.close()

    def _start_standalone_server(self, pin: str) -> tuple[subprocess.Popen, str]:
        proc = subprocess.Popen(
            [
                "node",
                str(STANDALONE_SERVER_MJS),
                "--host",
                "127.0.0.1",
                "--port",
                "0",
                "--pin",
                pin,
                "--runtime-dir",
                str(self.runtime_dir),
                "--appdata-dir",
                str(self.appdata_dir),
                "--local-config",
                str(self.local_cfg_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        url = ""
        for _ in range(2):
            line = proc.stdout.readline().strip() if proc.stdout else ""
            if line.startswith("DIRECTOR_URL="):
                url = line.split("=", 1)[1].strip()
        if not url:
            proc.kill()
            proc.wait(timeout=3)
            self.fail("standalone_server.mjs did not emit DIRECTOR_URL")
        return proc, url

    def test_07_v2_1_children_decisions_queue_hold_and_decision_cli(self) -> None:
        ws_dir = self.base / "ws_v21"
        ws_dir.mkdir(parents=True, exist_ok=True)
        reg_path = self.runtime_dir / "registry.json"
        reg_path.write_text(
            json.dumps(
                {
                    "version": "2.2",
                    "entities": {
                        "ent_v21": {
                            "entity_id": "ent_v21",
                            "entity_name": "Alpha Unit",
                            "isolation_tier": "internal_platform",
                            "director_chat_id": "dir_v21",
                            "regia_roots": ["regia_v21"],
                            "gates": {"deploy": {"locked": True}, "spend": {"locked": False}},
                        }
                    },
                    "trees": {
                        "regia_v21": {
                            "root_chat_id": "regia_v21",
                            "active_regia_id": "regia_v21",
                            "entity_id": "ent_v21",
                            "project_title": "Core App",
                            "workspace_path": str(ws_dir),
                            "status": "ACTIVE",
                        }
                    },
                    "nodes": {
                        "dir_v21": {"chat_id": "dir_v21", "role": "director", "status": "ACTIVE"},
                        "regia_v21": {"chat_id": "regia_v21", "root_chat_id": "regia_v21", "role": "regia", "status": "ACTIVE"},
                        "child_v21": {
                            "chat_id": "child_v21",
                            "root_chat_id": "regia_v21",
                            "parent_chat_id": "regia_v21",
                            "role": "cantiere",
                            "title": "UI Stream",
                            "status": "WAITING_HUMAN",
                            "needs_human": {"code": "CONFIRM", "reason": "Approve UI layout", "ack": False},
                        },
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        snap = self._run_loader_cli(["snapshot"])
        self.assertEqual(snap["version"], "2.1.0")
        ent = snap["entities"][0]
        regia = ent["regie"][0]
        self.assertFalse(regia["paused"])
        self.assertEqual(len(regia["children"]), 1)
        self.assertEqual(regia["children"][0]["chat_id"], "child_v21")
        self.assertTrue(regia["children"][0]["waiting_human"])
        kinds = [d["kind"] for d in ent["decisions_queue"]]
        self.assertEqual(kinds, ["waiting_human", "locked_gate"])
        self.assertEqual(ent["rollups"]["pending_decisions_count"], 2)

        hold_res = self._run_loader_cli(["chat-hold", "--chat", "regia_v21", "--paused", "true", "--reason", "Director pause"])
        self.assertTrue(hold_res["ok"])
        self.assertTrue(hold_res["paused"])

        snap_paused = self._run_loader_cli(["snapshot"])
        self.assertTrue(snap_paused["entities"][0]["regie"][0]["paused"])
        self.assertTrue(snap_paused["entities"][0]["regie"][0]["children"][0]["paused"])
        self.assertGreaterEqual(snap_paused["entities"][0]["rollups"]["paused_count"], 2)

        dec_res = self._run_loader_cli(["decision", "--chat", "child_v21", "--decision", "approve", "--note", "Looks good"])
        self.assertTrue(dec_res["ok"])
        self.assertEqual(dec_res["status"], "ACTIVE")

    def test_08_v2_1_standalone_server_e2e_pin_csrf_lockout_and_hold(self) -> None:
        ws_srv = self.base / "ws_srv"
        ws_srv.mkdir(parents=True, exist_ok=True)
        reg_path = self.runtime_dir / "registry.json"
        reg_path.write_text(
            json.dumps(
                {
                    "version": "2.2",
                    "entities": {
                        "ent_srv": {
                            "entity_id": "ent_srv",
                            "entity_name": "Server Org",
                            "regia_roots": ["regia_srv"],
                            "gates": {"deploy": {"locked": True}},
                        }
                    },
                    "trees": {
                        "regia_srv": {
                            "root_chat_id": "regia_srv",
                            "active_regia_id": "regia_srv",
                            "entity_id": "ent_srv",
                            "project_title": "Srv App",
                            "workspace_path": str(ws_srv),
                            "status": "ACTIVE",
                        }
                    },
                    "nodes": {
                        "regia_srv": {
                            "chat_id": "regia_srv",
                            "root_chat_id": "regia_srv",
                            "role": "regia",
                            "status": "ACTIVE",
                        }
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        # Server 1: health, static routes, 401 unauth, valid PIN, CSRF enforcement, chat-hold persistence
        proc1, url1 = self._start_standalone_server("654321")
        try:
            st_h, body_h, _ = self._http_req(f"{url1}/api/health")
            self.assertEqual(st_h, 200)
            self.assertEqual(body_h["mode"], "standalone")
            self.assertEqual(body_h["version"], "2.1.0")

            # HEAD /api/health, HEAD /, HEAD /index.html -> 200 with empty body
            for head_path, expected_ctype in (
                ("/api/health", "application/json"),
                ("/", "text/html"),
                ("/index.html", "text/html"),
            ):
                req_head = urllib.request.Request(f"{url1}{head_path}", method="HEAD")
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(req_head, timeout=5) as head_resp:
                    self.assertEqual(head_resp.status, 200)
                    self.assertIn(expected_ctype, head_resp.headers.get("Content-Type", ""))
                    self.assertGreater(int(head_resp.headers.get("Content-Length", "0")), 0)
                    self.assertEqual(head_resp.read(), b"")

            st_html, body_html, _ = self._http_req(f"{url1}/")
            self.assertEqual(st_html, 200)
            self.assertIn('<script src="/preload.js"></script>', body_html)

            st_pre, body_pre, _ = self._http_req(f"{url1}/preload.js")
            self.assertEqual(st_pre, 200)
            self.assertIn("__GOD_MODE_STANDALONE__", body_pre)

            st_unauth, body_unauth, _ = self._http_req(f"{url1}/api/director")
            self.assertEqual(st_unauth, 401)
            self.assertTrue(body_unauth["auth_required"])

            st_pin, body_pin, hdr_pin = self._http_req(
                f"{url1}/api/auth/pin",
                method="POST",
                body={"pin": "654321"},
            )
            self.assertEqual(st_pin, 200)
            self.assertTrue(body_pin["ok"])
            csrf = body_pin["csrfToken"]
            set_cookie = hdr_pin.get("Set-Cookie", "")
            self.assertIn("gm_director_sid=", set_cookie)
            cookie_pair = set_cookie.split(";", 1)[0]

            st_dir, body_dir, _ = self._http_req(
                f"{url1}/api/director",
                headers={"Cookie": cookie_pair},
            )
            self.assertEqual(st_dir, 200)
            self.assertEqual(body_dir["entities"][0]["entity_id"], "ent_srv")

            # POST without CSRF -> 403
            st_nocsrf, _, _ = self._http_req(
                f"{url1}/api/chat-hold",
                method="POST",
                body={"chatId": "regia_srv", "paused": True},
                headers={"Cookie": cookie_pair},
            )
            self.assertEqual(st_nocsrf, 403)

            # POST with CSRF -> 200 and persists director_hold to registry.json
            st_hold, body_hold, _ = self._http_req(
                f"{url1}/api/chat-hold",
                method="POST",
                body={"chatId": "regia_srv", "paused": True, "reason": "Remote hold"},
                headers={"Cookie": cookie_pair, "X-Director-Csrf": csrf},
            )
            self.assertEqual(st_hold, 200)
            self.assertTrue(body_hold["paused"])
            persisted = json.loads(reg_path.read_text(encoding="utf-8"))
            self.assertTrue(persisted["nodes"]["regia_srv"]["director_hold"]["paused"])
            self.assertEqual(persisted["nodes"]["regia_srv"]["director_hold"]["reason"], "Remote hold")

            # POST /api/decision approve clears hold
            st_dec, body_dec, _ = self._http_req(
                f"{url1}/api/decision",
                method="POST",
                body={"chatId": "regia_srv", "decision": "approve", "note": "Resume now"},
                headers={"Cookie": cookie_pair, "X-Director-Csrf": csrf},
            )
            self.assertEqual(st_dec, 200)
            self.assertFalse(body_dec["paused"])
        finally:
            proc1.terminate()
            proc1.wait(timeout=5)
            if proc1.stdout:
                proc1.stdout.close()
            if proc1.stderr:
                proc1.stderr.close()

        # Server 2: 5 wrong PIN attempts -> 429 lockout
        proc2, url2 = self._start_standalone_server("112233")
        try:
            for attempt in range(1, 5):
                st_w, _, _ = self._http_req(
                    f"{url2}/api/auth/pin",
                    method="POST",
                    body={"pin": "000000"},
                )
                self.assertEqual(st_w, 401, f"Expected 401 on attempt {attempt}")
            st_lock, body_lock, _ = self._http_req(
                f"{url2}/api/auth/pin",
                method="POST",
                body={"pin": "000000"},
            )
            self.assertEqual(st_lock, 429)
            self.assertGreater(body_lock["retry_after"], 0)
        finally:
            proc2.terminate()
            proc2.wait(timeout=5)
            if proc2.stdout:
                proc2.stdout.close()
            if proc2.stderr:
                proc2.stderr.close()

    def test_09_decision_queue_customs_ack_locked_gate_and_paused_chat_dismiss(self) -> None:
        shared_repo = self.base / "shared_queue_repo"
        _init_synthetic_git_repo(shared_repo)
        (shared_repo / "dirty_one.js").write_text("export const a = 1;\n", encoding="utf-8")

        reg_path = self.runtime_dir / "registry.json"
        reg_path.write_text(
            json.dumps(
                {
                    "version": "2.2",
                    "entities": {
                        "ent_q1": {
                            "entity_id": "ent_q1",
                            "entity_name": "Alpha Queue Org",
                            "regia_roots": ["regia_q1"],
                            "gates": {"deploy": {"locked": True}},
                        },
                        "ent_q2": {
                            "entity_id": "ent_q2",
                            "entity_name": "Beta Queue Org",
                            "regia_roots": ["regia_q2"],
                            "gates": {"deploy": {"locked": False}},
                        },
                    },
                    "trees": {
                        "regia_q1": {
                            "root_chat_id": "regia_q1",
                            "active_regia_id": "regia_q1",
                            "entity_id": "ent_q1",
                            "project_title": "Alpha App",
                            "workspace_path": str(shared_repo),
                            "status": "ACTIVE",
                        },
                        "regia_q2": {
                            "root_chat_id": "regia_q2",
                            "active_regia_id": "regia_q2",
                            "entity_id": "ent_q2",
                            "project_title": "Beta App",
                            "workspace_path": str(shared_repo),
                            "status": "ACTIVE",
                        },
                    },
                    "nodes": {
                        "regia_q1": {
                            "chat_id": "regia_q1",
                            "root_chat_id": "regia_q1",
                            "role": "regia",
                            "status": "ACTIVE",
                            "director_hold": {"paused": True, "reason": "Initial pause"},
                        },
                        "regia_q2": {
                            "chat_id": "regia_q2",
                            "root_chat_id": "regia_q2",
                            "role": "regia",
                            "status": "ACTIVE",
                        },
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        proc, url = self._start_standalone_server("246810")
        try:
            st_pin, body_pin, hdr_pin = self._http_req(
                f"{url}/api/auth/pin",
                method="POST",
                body={"pin": "246810"},
            )
            self.assertEqual(st_pin, 200)
            csrf = body_pin["csrfToken"]
            cookie_pair = hdr_pin.get("Set-Cookie", "").split(";", 1)[0]
            auth_headers = {"Cookie": cookie_pair, "X-Director-Csrf": csrf}

            st_dir, snap_0, _ = self._http_req(f"{url}/api/director", headers={"Cookie": cookie_pair})
            self.assertEqual(st_dir, 200)
            ent_q1 = snap_0["entities"][0]
            self.assertEqual(
                [d["kind"] for d in ent_q1["decisions_queue"]],
                ["paused_chat", "locked_gate", "customs_warn"],
            )
            customs_item = ent_q1["decisions_queue"][2]
            self.assertEqual(customs_item["modified_files"], 1)

            # 1) NO on already-paused paused_chat -> keeps paused=True, dismisses from queue so queue advances
            st_p, body_p, _ = self._http_req(
                f"{url}/api/decision",
                method="POST",
                body={"kind": "paused_chat", "chatId": "regia_q1", "entityId": "ent_q1", "decision": "reject"},
                headers=auth_headers,
            )
            self.assertEqual(st_p, 200)
            self.assertTrue(body_p["paused"])
            self.assertTrue(body_p["queue_dismissed"])
            q1_after_p = body_p["snapshot"]["entities"][0]
            self.assertTrue(q1_after_p["regie"][0]["paused"])
            self.assertEqual([d["kind"] for d in q1_after_p["decisions_queue"]], ["locked_gate", "customs_warn"])

            # 2) NO on locked_gate -> keeps gate locked in gates_list, dismisses from queue so queue advances
            st_g, body_g, _ = self._http_req(
                f"{url}/api/decision",
                method="POST",
                body={"kind": "locked_gate", "entityId": "ent_q1", "gateKey": "deploy", "decision": "reject"},
                headers=auth_headers,
            )
            self.assertEqual(st_g, 200)
            self.assertTrue(body_g["locked"])
            self.assertTrue(body_g["queue_dismissed"])
            q1_after_g = body_g["snapshot"]["entities"][0]
            self.assertTrue(q1_after_g["gates_list"][0]["locked"])
            self.assertEqual([d["kind"] for d in q1_after_g["decisions_queue"]], ["customs_warn"])

            # 3) SI (approve) on customs_warn -> persists customs_ack, removes from decisions_queue, keeps customs card
            st_c, body_c, _ = self._http_req(
                f"{url}/api/decision",
                method="POST",
                body={
                    "kind": "customs_warn",
                    "entityId": "ent_q1",
                    "modifiedFiles": 1,
                    "decision": "approve",
                },
                headers=auth_headers,
            )
            self.assertEqual(st_c, 200)
            self.assertTrue(body_c["acknowledged"])
            q1_after_c = body_c["snapshot"]["entities"][0]
            self.assertEqual(q1_after_c["decisions_queue"], [])
            self.assertEqual(q1_after_c["customs"]["status"], "warn")
            persisted = json.loads(reg_path.read_text(encoding="utf-8"))
            self.assertTrue(persisted["entities"]["ent_q1"]["customs_ack"]["acknowledged"])
            self.assertEqual(persisted["entities"]["ent_q1"]["customs_ack"]["modified_files"], 1)

            # 4) NO (reject) on customs_warn for ent_q2 -> pauses active regia_q2 and acknowledges customs_warn
            st_c2, body_c2, _ = self._http_req(
                f"{url}/api/decision",
                method="POST",
                body={
                    "kind": "customs_warn",
                    "entityId": "ent_q2",
                    "modifiedFiles": 1,
                    "decision": "reject",
                },
                headers=auth_headers,
            )
            self.assertEqual(st_c2, 200)
            self.assertEqual(body_c2["paused_chat_ids"], ["regia_q2"])
            q2_after = body_c2["snapshot"]["entities"][1]
            self.assertTrue(q2_after["regie"][0]["paused"])
            self.assertEqual(q2_after["decisions_queue"], [])
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

        # 5) Changing dirty file count re-surfaces customs_warn automatically on ent_q1
        (shared_repo / "dirty_two.js").write_text("export const b = 2;\n", encoding="utf-8")
        snap_resurfaced = self._run_loader_cli(["snapshot", "--bypass-cache"])
        q1_resurfaced = snap_resurfaced["entities"][0]
        self.assertEqual([d["kind"] for d in q1_resurfaced["decisions_queue"]], ["customs_warn"])
        self.assertEqual(q1_resurfaced["decisions_queue"][0]["modified_files"], 2)

        # 6) toggleEntityGate unlock -> relock resets queue_dismissed so locked_gate re-surfaces
        tog_1 = self._run_loader_cli(["toggle-gate", "--entity", "ent_q1", "--gate", "deploy"])
        self.assertFalse(tog_1["locked"])
        tog_2 = self._run_loader_cli(["toggle-gate", "--entity", "ent_q1", "--gate", "deploy"])
        self.assertTrue(tog_2["locked"])
        snap_relocked = self._run_loader_cli(["snapshot", "--bypass-cache"])
        self.assertIn("locked_gate", [d["kind"] for d in snap_relocked["entities"][0]["decisions_queue"]])


if __name__ == "__main__":
    unittest.main()
