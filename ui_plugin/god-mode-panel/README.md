# God Mode Company Director — Native Right Side-Panel

Native Antigravity auxiliary side-panel (`SIDECAR_UI_ENTRYPOINT_AUX_PANE`) for **Antigravity God Mode PM v2.0.0**.

## Features
- **Zero-Leak Entity Tabs:** Strict visual and data separation across independent companies, clients, or products.
- **Live Context Window Bars:** Tails `transcript.jsonl` (last 64 KB) per chat to display live token saturation (`<60%` Clean, `60..85%` Warning, `>85%` Full).
- **Tracked Convoys & Human Gates:** Visualizes cross-orchestrator handoffs and lets you lock or authorize `deploy`, `spend`, and `client_comm` gates atomically in `registry.json`.
- **Multi-Folder Repository Customs:** Detects active working-tree edits across all open projects sharing the same physical folder or Git repository.
- **Click-to-Speak Accessibility:** Built-in `window.speechSynthesis` (`it-IT` / `en-US`) with `Audio: ON/OFF` and visibility-gated 3-second polling (zero background load when hidden).

## Installation

Copy this standalone UI plugin into your Antigravity plugins directory:

```bash
cp -R ui_plugin/god-mode-panel ~/.gemini/config/plugins/god-mode-panel
```

> **Zero Duplicate Hooks:** `god-mode-panel` intentionally contains **no `hooks.json`**, so installing it alongside `antigravity-god-mode-pm` never triggers duplicate `PreToolUse` or `PostToolUse` hook execution.

## Opening the Right Side-Panel

Restart or reload Antigravity after copying the plugin, then open the panel from any chat message or markdown link:

```markdown
[Company Director](sidecar://god-mode-panel/director/)
```
