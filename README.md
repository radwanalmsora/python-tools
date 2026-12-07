<p align="center"><img src="media/banner.png" alt="Python Tools" width="100%"></p>

# Python Tools

A complete Python workspace inside VS Code. Everything runs on your machine, using your interpreter. AI is optional and bring-your-own-key.

## What works in this release (all phases (1 to 3b))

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
| **Project Generator** | 13 runnable templates (basic, CLI, package, Flask, FastAPI, Django, Telegram bot, Discord bot, scraper, tkinter desktop app, data science, automation, ML) with Python version, tests, formatter, Git and dependency manager options |
| **Playground** | Regex Tester (Python syntax), JSON Playground, Quick Python Runner with history and output diff, Saved Snippets, REPL terminal |
| **Automation** | Cron Builder and explainer, schedule command generator, Task Runner, Batch Script Runner, Folder Watcher, File Organizer and Bulk Renamer (preview first, undoable), Log File Analyzer |
| **Database (SQLite)** | Browser, Table Inspector, SQL Runner (read-only unless confirmed), Query Analyzer, Schema diagram, Backup and Restore, CSV and SQL export, CSV import, Comparison, Migrations, ORM Inspector |
| **Web Toolkit** | Flask/FastAPI/Django project creators, Route Inspector, Middleware Analyzer, CORS Checker, Environment Variables Manager (+ .env.example), API Request Tester, JWT Decoder, HTTP Header Analyzer, URL Parser, OpenAPI Viewer, Swagger Generator |
| **Data Science** | CSV, JSON and Excel viewers (no pandas needed), statistics, missing values, duplicates, type analyzer, Data Cleaner, dataset comparison, bar-chart visualization, converter, Notebook Utilities |
| **AI and ML** | ML Environment Checker, GPU and CUDA Checker, Dataset Inspector (class balance), Model File Analyzer (safetensors, npz, pickle safety scan), Model Size and Tensor Shape inspectors, ONNX Inspector and Benchmark, Training Log Analyzer, Notebook Assistant (optional AI) |
| **AI Assistant (optional)** | Explain project, file or function; fix error; refactor; generate tests, docs and code; detect bugs; optimize; security review; project Q&A |

Every section is now implemented. The Database tools support SQLite only; PostgreSQL, MySQL and MongoDB need drivers and are not included.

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
npm run package        # creates python-tools-0.4.0.vsix
```

With GitHub Actions: push this folder to a repository. The workflow in `.github/workflows/build.yml` builds the `.vsix` and uploads it as the **python-tools-vsix** artifact (Actions tab, open the run, download the artifact). Tagging `v0.1.0` also attaches it to a release.

Install the result with `code --install-extension python-tools-0.4.0.vsix` or **Extensions: Install from VSIX**.

## Project layout

```
src/
  extension.ts          activation and commands
  runner.ts             runs tools, history, events
  overview.ts           dashboard metrics
  core/                 python resolver, http, state, logger, types
  modules/              analysis, environments, packages, ai, sections, registry
  ui/                   webview panel, HTML shell, tree view
python/                 stdlib-only helpers (analyzer, security, packages, quality, debug, testing, perf, docs, generator, playground, automation, database, web, data, ml)
media/                  icons (16-512 px), activity icon, banner, webview CSS and JS
scripts/gen-icons.py    regenerates PNG icons from icon.svg
```

## Settings

`pythonTools.pythonPath`, `pythonTools.theme`, `pythonTools.excludeDirs`, `pythonTools.ai.provider`, `pythonTools.ai.models`, `pythonTools.ai.ollamaUrl`, `pythonTools.ai.confirmBeforeSending`.

## License

MIT
