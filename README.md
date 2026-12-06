<p align="center"><img src="media/banner.png" alt="Python Tools" width="100%"></p>

# Python Tools

A complete Python workspace inside VS Code. Everything runs on your machine, using your interpreter. AI is optional and bring-your-own-key.

## What works in this release (Phase 1 + 2)

| Section | Tools |
|---|---|
| **Dashboard** | Project health, quality, security and performance scores; trend chart; warnings; recommendations; quick actions; recent activity |
| **Code Intelligence** | Code Health Report, Code Analyzer, Complexity, Unused Imports, Dead Code, Duplicates, Code Smells, Variable Inspector, Function and Class Analyzer, Dependency Analyzer, Import Mapper, Circular Imports, Type Checker (mypy) |
| **Security Center** | Security Audit, Secrets, API Keys, Passwords, Insecure Functions, Injection, Deserialization, Cryptography, TLS, Configuration, Sensitive Data, Permissions, Package Vulnerability Scanner (OSV), Report Generator |
| **Environments** | Inspector, Detect Versions, Switch Interpreter, Create (venv, uv, conda), Delete, Clone, Health Check, Compare, Export, Import, Backup, Recovery, Cleanup, Managers |
| **Packages** | Installed, Install, Uninstall, Outdated, Update, PyPI lookup, Inspector, Dependency Tree, Version Manager, Conflicts, Unused, Requirements Generator and Validator, Lock File Inspector, Sizes, Licenses |
| **Code Quality** | Auto Formatter and Import Organizer (Ruff, Black, isort; preview first), Ruff Lint, PEP 8 checker, Naming, Docstring Validator, Type Hint suggestions, Code Modernizer, Python Version Compatibility Checker, Docstring Generator and Unused Import Remover (undoable edits) |
| **Debugging** | Smart Error Diagnosis (paste or select a traceback), Run and Diagnose, Syntax Errors, Import Error Resolver, Undefined Names, Infinite Loops, Null Reference, Exceptions, Memory Leak patterns, Error History |
| **Testing** | Test Runner (pytest or unittest), Failed Test Analyzer, Test Explorer, Coverage (Coverage.py), Missing Test Detector, Test, Mock and Fixture generators, Markdown test report |
| **Performance Lab** | CPU Profiler (cProfile), Memory Profiler (tracemalloc), Execution Time Analyzer, before/after Benchmark, Optimization Suggestions, Async Performance Analyzer |
| **Git Manager** | Status Dashboard, Branch Inspector, Commit History, Change Analyzer, Repository Health, .gitignore Generator, Release Notes, Version Bump, Dependency Change Tracker |
| **Documentation** | README, API reference, Architecture, Mermaid class and import diagrams, Documentation Coverage |
| **AI Assistant (optional)** | Explain project, file or function; fix error; refactor; generate tests, docs and code; detect bugs; optimize; security review; project Q&A |

Sections marked **soon** in the sidebar (Web, Data Science, AI/ML, Automation, Database, Project Generator, Playground) are planned for Phase 3 and are intentionally disabled.

Tools that run your code (Run and Diagnose, profilers, benchmark) always ask first. Tools that rewrite files (formatter, import sorter) preview first; docstring and import edits are applied in the editor so Ctrl+Z undoes them.

## Honest notes

- Analysis is **static and heuristic**. Scores are for trends, not guarantees. Dead-code and security findings are leads to review.
- Package Vulnerability Scanner sends package names and versions to `api.osv.dev` only after you confirm.
- Cloud AI features send code only after a confirmation dialog (setting: `pythonTools.ai.confirmBeforeSending`). Ollama on localhost sends nothing off your machine.
- Keys are stored with the VS Code **SecretStorage** API. No developer key is bundled. No core feature needs a key.
- The logo is a stylized two-snake mark inspired by Python. The Python logo is a trademark of the Python Software Foundation; replace `media/icon.svg` if you need a different mark.

## Requirements

- VS Code 1.75 or newer (Windows, macOS, Linux).
- Python 3.8 or newer on the machine. `pip`, `mypy` and `uv`/`conda` are only needed by the tools that use them.
- Trusted workspace (tools run Python and pip).

## Build the .vsix

Locally:

```bash
npm install
npm run package        # creates python-tools-0.2.0.vsix
```

With GitHub Actions: push this folder to a repository. The workflow in `.github/workflows/build.yml` builds the `.vsix` and uploads it as the **python-tools-vsix** artifact (Actions tab, open the run, download the artifact). Tagging `v0.1.0` also attaches it to a release.

Install the result with `code --install-extension python-tools-0.2.0.vsix` or **Extensions: Install from VSIX**.

## Project layout

```
src/
  extension.ts          activation and commands
  runner.ts             runs tools, history, events
  overview.ts           dashboard metrics
  core/                 python resolver, http, state, logger, types
  modules/              analysis, environments, packages, ai, sections, registry
  ui/                   webview panel, HTML shell, tree view
python/                 stdlib-only helpers (analyzer, security, packages, quality, debug, testing, perf, docs)
media/                  icons (16-512 px), activity icon, banner, webview CSS and JS
scripts/gen-icons.py    regenerates PNG icons from icon.svg
```

## Settings

`pythonTools.pythonPath`, `pythonTools.theme`, `pythonTools.excludeDirs`, `pythonTools.ai.provider`, `pythonTools.ai.models`, `pythonTools.ai.ollamaUrl`, `pythonTools.ai.confirmBeforeSending`.

## License

MIT
