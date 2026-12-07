#!/usr/bin/env python3
"""Project generator for Python Tools (standard library only, Python 3.8+).

Usage: pt_generator.py create --spec spec.json
spec: {"dir": abs path, "name": "my-app", "template": "basic", "python": "3.10", "tests": "pytest|unittest|none",
       "formatter": "ruff|black|none", "git": true, "manager": "pip|poetry|uv"}
"""
import argparse
import json
import os
import re
import subprocess
import sys

import pt_common as C

GITIGNORE = """__pycache__/
*.py[cod]
.pytest_cache/
.mypy_cache/
.ruff_cache/
.venv/
venv/
.env
!.env.example
build/
dist/
*.egg-info/
.coverage
htmlcov/
.idea/
.DS_Store
"""

T = {}

T["basic"] = {
    "desc": "Plain Python script with tests",
    "deps": [],
    "files": {
        "main.py": '''"""{{name}}: entry point."""


def greet(name: str) -> str:
    """Return a greeting for ``name``."""
    return "Hello, %s!" % name


def main() -> None:
    print(greet("world"))


if __name__ == "__main__":
    main()
''',
        "tests/test_main.py": "T:main",
    },
    "test_import": "from main import greet",
    "test_body": 'assert greet("Ada") == "Hello, Ada!"',
    "run": "python main.py",
}

T["cli"] = {
    "desc": "Command-line application (argparse) with console script",
    "deps": [],
    "scripts": "\"{{name}}\" = \"{{pkg}}.cli:main\"",
    "files": {
        "{{pkg}}/__init__.py": '"""{{name}} command-line tool."""\n\n__version__ = "0.1.0"\n',
        "{{pkg}}/__main__.py": "from {{pkg}}.cli import main\n\nif __name__ == \"__main__\":\n    raise SystemExit(main())\n",
        "{{pkg}}/cli.py": '''"""Command-line interface."""
import argparse
from typing import List, Optional

from {{pkg}} import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="{{name}}", description="{{name}} command-line tool")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("name", nargs="?", default="world", help="who to greet")
    parser.add_argument("-n", "--times", type=int, default=1, help="how many times")
    return parser


def run(name: str, times: int) -> List[str]:
    return ["Hello, %s!" % name for _ in range(max(times, 0))]


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    for line in run(args.name, args.times):
        print(line)
    return 0
''',
        "tests/test_main.py": "T:cli",
    },
    "test_import": "from {{pkg}}.cli import run",
    "test_body": 'assert run("Ada", 2) == ["Hello, Ada!", "Hello, Ada!"]',
    "run": "python -m {{pkg}} --help",
}

T["package"] = {
    "desc": "Installable library (ready for PyPI)",
    "deps": [],
    "files": {
        "{{pkg}}/__init__.py": '"""{{name}}: a reusable library."""\n\nfrom {{pkg}}.core import add\n\n__all__ = ["add"]\n__version__ = "0.1.0"\n',
        "{{pkg}}/core.py": 'def add(a: float, b: float) -> float:\n    """Return the sum of ``a`` and ``b``."""\n    return a + b\n',
        "{{pkg}}/py.typed": "",
        "tests/test_core.py": "T:package",
    },
    "test_import": "from {{pkg}} import add",
    "test_body": "assert add(2, 3) == 5",
    "run": "pip install -e .",
}

T["flask"] = {
    "desc": "Flask web app with application factory and a test",
    "deps": ["flask>=3.0"],
    "files": {
        "app.py": '''"""Flask application factory."""
from flask import Flask, jsonify, render_template


def create_app() -> Flask:
    app = Flask(__name__)

    @app.get("/")
    def index():
        return render_template("index.html", title="{{name}}")

    @app.get("/api/health")
    def health():
        return jsonify(status="ok")

    return app


if __name__ == "__main__":
    create_app().run(debug=False)
''',
        "templates/index.html": '<!doctype html>\n<html lang="en">\n<head><meta charset="utf-8"><title>{{ title }}</title></head>\n<body><h1>{{ title }}</h1><p>It works.</p></body>\n</html>\n',
        "tests/test_app.py": "T:flask",
    },
    "run": "flask --app app run",
}

T["fastapi"] = {
    "desc": "FastAPI REST API with in-memory CRUD and tests",
    "deps": ["fastapi>=0.110", "uvicorn[standard]>=0.29"],
    "dev": ["httpx>=0.27"],
    "files": {
        "app/__init__.py": "",
        "app/main.py": '''"""REST API with in-memory storage."""
from typing import Dict, List

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="{{name}}")


class Item(BaseModel):
    name: str
    price: float = 0.0


_items: Dict[int, Item] = {}


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/items", response_model=List[Item])
def list_items() -> List[Item]:
    return list(_items.values())


@app.post("/items/{item_id}", response_model=Item, status_code=201)
def create_item(item_id: int, item: Item) -> Item:
    if item_id in _items:
        raise HTTPException(status_code=409, detail="Item already exists")
    _items[item_id] = item
    return item


@app.get("/items/{item_id}", response_model=Item)
def read_item(item_id: int) -> Item:
    if item_id not in _items:
        raise HTTPException(status_code=404, detail="Item not found")
    return _items[item_id]


@app.delete("/items/{item_id}", status_code=204)
def delete_item(item_id: int) -> None:
    _items.pop(item_id, None)
''',
        "tests/test_api.py": "T:fastapi",
    },
    "run": "uvicorn app.main:app --reload",
}

T["django"] = {"desc": "Django project (created with django-admin)", "deps": ["django>=4.2"], "files": {}, "run": "python manage.py runserver", "django": True}

T["telegram"] = {
    "desc": "Telegram bot (python-telegram-bot 20+)",
    "deps": ["python-telegram-bot>=20.0"],
    "files": {
        "bot.py": '''"""Telegram bot. Set TELEGRAM_BOT_TOKEN in your environment (never commit it)."""
import logging
import os

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("Hi! Send me a message and I will echo it.")


async def echo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(update.message.text)


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Set the TELEGRAM_BOT_TOKEN environment variable.")
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, echo))
    app.run_polling()


if __name__ == "__main__":
    main()
''',
        ".env.example": "TELEGRAM_BOT_TOKEN=put-your-token-here\n",
    },
    "run": "python bot.py",
}

T["discord"] = {
    "desc": "Discord bot (discord.py 2+)",
    "deps": ["discord.py>=2.3"],
    "files": {
        "bot.py": '''"""Discord bot. Set DISCORD_TOKEN in your environment (never commit it)."""
import os

import discord
from discord.ext import commands

intents = discord.Intents.default()
intents.message_content = True  # also enable "Message Content Intent" in the developer portal
bot = commands.Bot(command_prefix="!", intents=intents)


@bot.event
async def on_ready() -> None:
    print("Logged in as %s" % bot.user)


@bot.command()
async def ping(ctx: commands.Context) -> None:
    await ctx.send("pong")


if __name__ == "__main__":
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Set the DISCORD_TOKEN environment variable.")
    bot.run(token)
''',
        ".env.example": "DISCORD_TOKEN=put-your-token-here\n",
    },
    "run": "python bot.py",
}

T["scraper"] = {
    "desc": "Polite web scraper (requests + BeautifulSoup) that writes CSV",
    "deps": ["requests>=2.31", "beautifulsoup4>=4.12"],
    "files": {
        "scraper.py": '''"""Fetch a page and save its links to CSV. Respect robots.txt and the site's terms."""
import csv
import sys
import time
from typing import List, Tuple
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "{{name}}/0.1 (+contact: you@example.com)"}


def fetch_links(url: str) -> List[Tuple[str, str]]:
    response = requests.get(url, headers=HEADERS, timeout=15)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    return [(a.get_text(strip=True), urljoin(url, a["href"])) for a in soup.find_all("a", href=True)]


def main() -> None:
    url = sys.argv[1] if len(sys.argv) > 1 else "https://example.com"
    rows = fetch_links(url)
    with open("links.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["text", "url"])
        writer.writerows(rows)
    print("Saved %d links to links.csv" % len(rows))
    time.sleep(1)  # be polite when looping over many pages


if __name__ == "__main__":
    main()
''',
    },
    "run": "python scraper.py https://example.com",
}

T["desktop"] = {
    "desc": "Desktop app with tkinter (no extra dependencies)",
    "deps": [],
    "files": {
        "app.py": '''"""Simple desktop application built with tkinter."""
import tkinter as tk
from tkinter import ttk


class App(ttk.Frame):
    def __init__(self, master: tk.Tk) -> None:
        super().__init__(master, padding=16)
        self.pack(fill="both", expand=True)
        self.name = tk.StringVar()
        self.message = tk.StringVar(value="Type your name")
        ttk.Entry(self, textvariable=self.name).pack(fill="x")
        ttk.Button(self, text="Greet", command=self.greet).pack(pady=8)
        ttk.Label(self, textvariable=self.message).pack()

    def greet(self) -> None:
        self.message.set("Hello, %s!" % (self.name.get().strip() or "world"))


def main() -> None:
    root = tk.Tk()
    root.title("{{name}}")
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
''',
    },
    "run": "python app.py",
}

T["datascience"] = {
    "desc": "Data analysis project (pandas, matplotlib) with data/ and reports/",
    "deps": ["pandas>=2.0", "matplotlib>=3.7"],
    "files": {
        "analysis.py": '''"""Load data/sample.csv, summarize it and save a chart to reports/."""
from pathlib import Path

import matplotlib
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).parent


def main() -> None:
    df = pd.read_csv(ROOT / "data" / "sample.csv")
    print(df.describe(include="all"))
    (ROOT / "reports").mkdir(exist_ok=True)
    ax = df.plot(x="month", y="sales", kind="bar", legend=False, title="Sales by month")
    ax.figure.tight_layout()
    ax.figure.savefig(ROOT / "reports" / "sales.png")


if __name__ == "__main__":
    main()
''',
        "data/sample.csv": "month,sales\nJan,120\nFeb,135\nMar,160\nApr,150\n",
        "reports/.gitkeep": "",
    },
    "run": "python analysis.py",
}

T["automation"] = {
    "desc": "Automation script with logging, arguments and a dry-run mode",
    "deps": [],
    "files": {
        "main.py": '''"""Automation script skeleton: arguments, logging, dry-run."""
import argparse
import logging
from pathlib import Path

log = logging.getLogger("{{pkg}}")


def process(folder: Path, dry_run: bool) -> int:
    count = 0
    for path in sorted(folder.glob("*")):
        if path.is_file():
            log.info("%s %s", "would process" if dry_run else "processing", path.name)
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="{{name}}")
    parser.add_argument("folder", nargs="?", default=".", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log.info("done: %d file(s)", process(args.folder, args.dry_run))


if __name__ == "__main__":
    main()
''',
    },
    "run": "python main.py --dry-run",
}

T["ml"] = {
    "desc": "Machine learning starter (scikit-learn) with train and predict scripts",
    "deps": ["scikit-learn>=1.3", "joblib>=1.3"],
    "files": {
        "train.py": '''"""Train a classifier on the iris dataset and save it to model.joblib."""
import joblib
from sklearn.datasets import load_iris
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split


def main() -> None:
    X, y = load_iris(return_X_y=True)
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42, stratify=y)
    model = RandomForestClassifier(n_estimators=100, random_state=42).fit(X_train, y_train)
    print("accuracy: %.3f" % model.score(X_test, y_test))
    joblib.dump(model, "model.joblib")


if __name__ == "__main__":
    main()
''',
        "predict.py": '''"""Load model.joblib and predict one sample."""
import joblib

model = joblib.load("model.joblib")
print(model.predict([[5.1, 3.5, 1.4, 0.2]]))
''',
    },
    "run": "python train.py",
}

TEST_TEMPLATES = {
    "main": ("pytest", "{{import}}\n\n\ndef test_greet():\n    {{body}}\n"),
}


def render(text, ctx):
    for k, v in ctx.items():
        text = text.replace("{{%s}}" % k, v)
    return text


def test_file(kind, tpl, ctx, framework):
    if framework == "none":
        return None
    imp = render(tpl.get("test_import", ""), ctx)
    body = render(tpl.get("test_body", "assert True"), ctx)
    if kind == "flask":
        pytest_body = "from app import create_app\n\n\ndef test_health():\n    client = create_app().test_client()\n    assert client.get(\"/api/health\").get_json() == {\"status\": \"ok\"}\n"
        unit = "import unittest\n\nfrom app import create_app\n\n\nclass AppTest(unittest.TestCase):\n    def test_health(self):\n        client = create_app().test_client()\n        self.assertEqual(client.get(\"/api/health\").get_json(), {\"status\": \"ok\"})\n"
        return unit if framework == "unittest" else pytest_body
    if kind == "fastapi":
        pytest_body = "from fastapi.testclient import TestClient\n\nfrom app.main import app\n\nclient = TestClient(app)\n\n\ndef test_health():\n    assert client.get(\"/health\").json() == {\"status\": \"ok\"}\n\n\ndef test_item_roundtrip():\n    assert client.post(\"/items/1\", json={\"name\": \"pen\", \"price\": 1.5}).status_code == 201\n    assert client.get(\"/items/1\").json()[\"name\"] == \"pen\"\n"
        unit = "import unittest\n\nfrom fastapi.testclient import TestClient\n\nfrom app.main import app\n\n\nclass ApiTest(unittest.TestCase):\n    def test_health(self):\n        self.assertEqual(TestClient(app).get(\"/health\").json(), {\"status\": \"ok\"})\n"
        return unit if framework == "unittest" else pytest_body
    if framework == "unittest":
        return "import unittest\n\n%s\n\n\nclass SmokeTest(unittest.TestCase):\n    def test_basic(self):\n        %s\n" % (imp, body.replace("assert ", "self.assertTrue(", 1) + ")" if body.startswith("assert ") and "==" not in body else body.replace("assert ", "self.assertTrue(", 1) + ")")
    return "%s\n\n\ndef test_basic():\n    %s\n" % (imp, body)


def pyproject(ctx, spec, tpl):
    deps = tpl.get("deps", [])
    dev = list(tpl.get("dev", []))
    if spec["tests"] == "pytest":
        dev.append("pytest>=7.4")
    if spec["formatter"] == "ruff":
        dev.append("ruff>=0.4")
    elif spec["formatter"] == "black":
        dev.append("black>=24.0")
    q = lambda xs: ", ".join('"%s"' % x for x in xs)
    lines = []
    if spec["manager"] == "poetry":
        lines += ["[tool.poetry]", 'name = "%s"' % ctx["name"], 'version = "0.1.0"', 'description = "%s"' % tpl["desc"], 'authors = ["Your Name <you@example.com>"]', 'readme = "README.md"', "",
                  "[tool.poetry.dependencies]", 'python = ">=%s"' % spec["python"]]
        for d in deps:
            m = re.match(r"^([A-Za-z0-9_.\-\[\]]+)\s*(.*)$", d)
            lines.append('%s = "%s"' % (m.group(1).replace("[standard]", ""), (m.group(2) or "*").replace(">=", ">=") if m.group(2) else "*"))
        lines += ["", "[tool.poetry.group.dev.dependencies]"]
        for d in dev:
            m = re.match(r"^([A-Za-z0-9_.\-]+)\s*(.*)$", d)
            lines.append('%s = "%s"' % (m.group(1), m.group(2) or "*"))
        lines += ["", "[build-system]", 'requires = ["poetry-core"]', 'build-backend = "poetry.core.masonry.api"']
        if tpl.get("scripts"):
            lines += ["", "[tool.poetry.scripts]", render(tpl["scripts"], ctx)]
    else:
        lines += ["[project]", 'name = "%s"' % ctx["name"], 'version = "0.1.0"', 'description = "%s"' % tpl["desc"], 'readme = "README.md"', 'requires-python = ">=%s"' % spec["python"], "dependencies = [%s]" % q(deps)]
        if dev:
            lines += ["", "[project.optional-dependencies]", "dev = [%s]" % q(dev)]
        if tpl.get("scripts"):
            lines += ["", "[project.scripts]", render(tpl["scripts"], ctx)]
        lines += ["", "[build-system]", 'requires = ["setuptools>=68"]', 'build-backend = "setuptools.build_meta"', "", "[tool.setuptools.packages.find]", 'include = ["%s*"]' % ctx["pkg"]] if tpl["files"] and any(k.startswith("{{pkg}}/") for k in tpl["files"]) else []
    if spec["tests"] == "pytest":
        lines += ["", "[tool.pytest.ini_options]", 'pythonpath = ["."]', 'testpaths = ["tests"]']
    if spec["formatter"] == "ruff":
        lines += ["", "[tool.ruff]", "line-length = 100", "", "[tool.ruff.lint]", 'select = ["E", "F", "I", "B"]']
    elif spec["formatter"] == "black":
        lines += ["", "[tool.black]", "line-length = 100"]
    return "\n".join(lines) + "\n"


def create(spec):
    name = spec["name"]
    if not re.match(r"^[A-Za-z][A-Za-z0-9_\-]*$", name):
        C.fail("Project name must start with a letter and use letters, digits, - or _.")
    kind = spec["template"]
    if kind not in T:
        C.fail("Unknown template: %s" % kind)
    tpl = T[kind]
    base = os.path.abspath(os.path.join(spec["dir"], name))
    if os.path.exists(base) and os.listdir(base):
        C.fail("The folder already exists and is not empty: %s" % base)
    os.makedirs(base, exist_ok=True)
    ctx = {"name": name, "pkg": name.replace("-", "_").lower()}
    written = []

    def write(rel, content):
        full = os.path.join(base, *rel.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        written.append(rel)

    if tpl.get("django"):
        r = subprocess.run([sys.executable, "-m", "django", "startproject", ctx["pkg"], "."], cwd=base, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            C.fail("django-admin failed. Install Django in the active environment first.\n" + r.stderr.decode("utf-8", "replace")[-300:])
        for root, _, files in os.walk(base):
            for f in files:
                written.append(os.path.relpath(os.path.join(root, f), base).replace(os.sep, "/"))
    for rel, content in tpl["files"].items():
        rel = render(rel, ctx)
        if content.startswith("T:"):
            tf = test_file(kind, tpl, ctx, spec["tests"])
            if tf is None:
                continue
            write(rel, tf)
            continue
        write(rel, render(content, ctx))
    if spec["tests"] == "none":
        pass
    if spec["tests"] != "none":
        write("tests/__init__.py", "")
    if kind == "django" and spec["tests"] != "none":
        pass
    write("pyproject.toml", pyproject(ctx, spec, tpl))
    reqs = list(tpl.get("deps", []))
    if spec["manager"] == "pip":
        dev = list(tpl.get("dev", []))
        if spec["tests"] == "pytest":
            dev.append("pytest>=7.4")
        if spec["formatter"] == "ruff":
            dev.append("ruff>=0.4")
        elif spec["formatter"] == "black":
            dev.append("black>=24.0")
        write("requirements.txt", "\n".join(reqs) + ("\n" if reqs else "# no third-party dependencies\n"))
        if dev:
            write("requirements-dev.txt", "-r requirements.txt\n" + "\n".join(dev) + "\n")
    write(".gitignore", GITIGNORE)
    test_cmd = {"pytest": "python -m pytest", "unittest": "python -m unittest discover -s tests -t .", "none": ""}[spec["tests"]]
    readme = ["# %s" % name, "", tpl["desc"] + ".", "", "## Setup", "", "```bash", "python -m venv .venv", "# Windows: .venv\\Scripts\\activate    macOS/Linux: source .venv/bin/activate"]
    readme += {"pip": ["pip install -r requirements-dev.txt" if (spec["tests"] == "pytest" or spec["formatter"] != "none" or tpl.get("dev")) else "pip install -r requirements.txt"], "poetry": ["poetry install"], "uv": ["uv sync --all-extras"]}[spec["manager"]]
    readme += ["```", "", "## Run", "", "```bash", render(tpl["run"], ctx), "```", ""]
    if test_cmd:
        readme += ["## Test", "", "```bash", test_cmd, "```", ""]
    if "bot" in kind or kind in ("telegram", "discord"):
        readme += ["## Secrets", "", "Copy `.env.example` to `.env`, fill in the token and export it. `.env` is git-ignored.", ""]
    write("README.md", "\n".join(readme))
    git_state = "not requested"
    if spec.get("git"):
        try:
            r = subprocess.run(["git", "init", "-q"], cwd=base, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            git_state = "initialized" if r.returncode == 0 else "git init failed"
        except OSError:
            git_state = "git not installed"
    rows = [[w] for w in sorted(set(written))]
    C.emit("Project Generator", "%s project '%s' created (%d files)" % (kind, name, len(rows)),
           [C.notice("ok", "Created %s" % base), C.kv([("Template", "%s: %s" % (kind, tpl["desc"])), ("Run", render(tpl["run"], ctx)), ("Tests", test_cmd or "none"), ("Git", git_state), ("Folder", base)]),
            C.table(["Files"], rows)], path=base, requirements=reqs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["create", "templates"])
    ap.add_argument("--spec", default="")
    ap.add_argument("--root", default=".")
    ap.add_argument("--exclude", default="")
    a = ap.parse_args()
    if a.command == "templates":
        C.emit("Templates", "%d templates" % len(T), [C.table(["Template", "Description"], [[k, v["desc"]] for k, v in T.items()])], templates=[{"id": k, "desc": v["desc"], "deps": v.get("deps", [])} for k, v in T.items()])
        return
    with open(a.spec, encoding="utf-8") as fh:
        create(json.load(fh))


if __name__ == "__main__":
    main()
