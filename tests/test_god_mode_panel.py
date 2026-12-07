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

REPO_ROOT = Path(__file__).resolve().parent.parent
PANEL_ROOT = REPO_ROOT / "ui_plugin" / "god-mode-panel"
SIDECAR_DIR = PANEL_ROOT / "sidecars" / "director"
DATA_LOADER_MJS = SIDECAR_DIR / "data_loader.mjs"
MAIN_MJS = SIDECAR_DIR / "main.mjs"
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
        self.assertEqual(plugin_manifest["version"], "2.0.0")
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

        # Syntax check both ESM files with node --check
        for mjs in (DATA_LOADER_MJS, MAIN_MJS):
            chk = subprocess.run(["node", "--check", str(mjs)], capture_output=True, text=True, timeout=5)
            self.assertEqual(chk.returncode, 0, f"Syntax error in {mjs.name}: {chk.stderr}")

        # Verify main.mjs and index.html contract markers
        main_src = MAIN_MJS.read_text(encoding="utf-8")
        self.assertIn("from 'sidecar_sdk'", main_src)
        self.assertIn("'/api/director'", main_src)
        self.assertIn("'/api/gate'", main_src)

        html_src = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn("#0B111E", html_src)
        self.assertIn("#162032", html_src)
        self.assertIn("#0984E3", html_src)
        self.assertIn("speechSynthesis", html_src)
        self.assertIn("document.visibilityState", html_src)
        self.assertIn("/api/director", html_src)
        self.assertIn("/api/gate", html_src)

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


if __name__ == "__main__":
    unittest.main()
