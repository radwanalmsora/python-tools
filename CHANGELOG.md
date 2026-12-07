# Changelog

## 0.4.0 - Phase 3b (all sections implemented)
- Web Toolkit (13 tools), Data Science (12), AI and ML (10). 207 tools in total.
- New `bars` result block (bar charts) in the dashboard; HTTP client returns headers and timing.
- New helpers: pt_web, pt_data, pt_ml. Model files are only scanned, never loaded or unpickled.

## 0.3.0 - Phase 3a
- Project Generator (14 tools), Playground (7), Automation (9), Database (16, SQLite).
- New helpers: pt_generator, pt_playground, pt_automation, pt_database.
- File moves and renames are previewed and undoable; SQL that changes data needs confirmation.

## 0.2.1
- Fix build error: duplicated declarations in `src/core/util.ts` and `src/core/state.ts`.

## 0.2.0 - Phase 2
- Code Quality (11 tools), Debugging (10), Testing (9), Performance Lab (6), Git Manager (9), Documentation (6).
- New helpers: pt_quality, pt_debug, pt_testing, pt_perf, pt_docs; analyzer gained `perf` and `async`.
- Edits to your files are previewed or undoable; scripts only run after confirmation.

## 0.1.0 - Phase 1
- Dashboard (webview) with dark/light/auto themes, score rings, trend chart, favorites, history, global search.
- Code Intelligence: 14 tools powered by Python's `ast` (complexity, unused imports, dead code, duplicates, smells, import map, circular imports, health report, mypy integration).
- Security Center: 14 tools (secrets, injection, deserialization, crypto, TLS, config, permissions, OSV dependency scan, Markdown report).
- Environments: 15 tools (detect, switch, create venv/uv/conda, delete, clone, compare, export/import, backup/recovery, cleanup, health).
- Packages: 17 tools (install, uninstall, update, outdated, PyPI lookup, dependency tree, conflicts, unused, requirements, licenses, sizes, lock files).
- Optional BYOK AI assistant (OpenAI, Claude, Gemini, Ollama) with SecretStorage and consent prompts.
- Planned sections are visible in the sidebar but disabled until their phase ships.
