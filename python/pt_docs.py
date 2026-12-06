#!/usr/bin/env python3
"""Documentation generators for Python Tools (standard library only, Python 3.8+)."""
import argparse
import ast
import os
import re
import sys

import pt_common as C
import pt_analyzer as A

FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)


def read(root, name):
    try:
        return C.read_text(os.path.join(root, name)) or ""
    except OSError:
        return ""


def toml_value(text, key):
    m = re.search(r'(?m)^\s*%s\s*=\s*["\']([^"\']+)["\']' % re.escape(key), text)
    return m.group(1) if m else None


def unparse(n):
    try:
        return ast.unparse(n)
    except Exception:
        return None


def signature(node):
    a = node.args
    parts = []
    pos = list(getattr(a, "posonlyargs", [])) + a.args
    defaults = [None] * (len(pos) - len(a.defaults)) + list(a.defaults)
    for arg, d in zip(pos, defaults):
        t = arg.arg + (": " + unparse(arg.annotation) if arg.annotation is not None and unparse(arg.annotation) else "")
        if d is not None:
            t += (" = " if arg.annotation is not None else "=") + (unparse(d) or "...")
        parts.append(t)
    if a.vararg:
        parts.append("*" + a.vararg.arg)
    elif a.kwonlyargs:
        parts.append("*")
    for arg, d in zip(a.kwonlyargs, a.kw_defaults):
        parts.append(arg.arg + (": " + unparse(arg.annotation) if arg.annotation is not None and unparse(arg.annotation) else "") + ((" = " if arg.annotation is not None else "=") + (unparse(d) or "...") if d is not None else ""))
    if a.kwarg:
        parts.append("**" + a.kwarg.arg)
    ret = (" -> " + unparse(node.returns)) if node.returns is not None and unparse(node.returns) else ""
    return "%s%s(%s)%s" % ("async " if isinstance(node, ast.AsyncFunctionDef) else "", node.name, ", ".join(parts), ret)


def first_para(doc):
    return (doc or "").strip().split("\n\n")[0].replace("\n", " ")


def pyproject_scripts(text):
    m = re.search(r"(?ms)^\[project\.scripts\]\s*\n(.*?)(?=^\[|\Z)", text)
    if not m:
        return []
    return [ln.split("=")[0].strip() + " -> " + ln.split("=", 1)[1].strip().strip('"\'') for ln in m.group(1).splitlines() if "=" in ln and not ln.strip().startswith("#")]


def cmd_readme(ctx):
    root, srcs = ctx["root"], ctx["sources"]
    py = read(root, "pyproject.toml")
    name = toml_value(py, "name") or os.path.basename(root)
    desc = toml_value(py, "description") or "TODO: describe what this project does."
    requires = toml_value(py, "requires-python")
    mains = [s.rel for s in srcs if any(isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and isinstance(n.test.left, ast.Name) and n.test.left.id == "__name__" for n in s.tree.body)]
    flags = []
    for s in srcs:
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "add_argument":
                flags += [a.value for a in n.args if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith("-")]
    lines = ["# %s" % name, "", desc, ""]
    lines += ["## Installation", ""]
    if requires:
        lines += ["Requires Python %s." % requires, ""]
    if os.path.isfile(os.path.join(root, "requirements.txt")):
        lines += ["```bash", "pip install -r requirements.txt", "```", ""]
    elif py:
        lines += ["```bash", "pip install .", "```", ""]
    else:
        lines += ["No requirements file was found. TODO: list the dependencies.", ""]
    lines += ["## Usage", ""]
    scripts = pyproject_scripts(py)
    if scripts:
        lines += ["Command-line entry points:", ""] + ["- `%s`" % x for x in scripts] + [""]
    if mains:
        lines += ["Run a script directly:", "", "```bash"] + ["python %s" % m for m in mains[:5]] + ["```", ""]
    if flags:
        lines += ["Detected command-line options: " + ", ".join("`%s`" % f for f in sorted(set(flags))[:20]), ""]
    if not scripts and not mains:
        lines += ["TODO: show how to use the project.", ""]
    tops = {}
    for s in srcs:
        parts = s.rel.split("/")
        key = parts[0] if len(parts) > 1 else s.rel
        tops.setdefault(key, []).append(s)
    lines += ["## Project structure", "", "| Path | Description |", "|---|---|"]
    for k in sorted(tops):
        first = next((ast.get_docstring(s.tree) for s in tops[k] if ast.get_docstring(s.tree)), None)
        lines.append("| `%s` | %s |" % (k, first_para(first)[:100] if first else "%d file(s)" % len(tops[k])))
    lines.append("")
    has_tests = any("test" in s.rel.lower() for s in srcs)
    if has_tests:
        lines += ["## Tests", "", "```bash", "python -m pytest", "```", ""]
    lic = read(root, "LICENSE").strip().splitlines()
    lines += ["## License", "", (lic[0] if lic else "TODO: add a license."), ""]
    content = "\n".join(lines)
    return "README Generator", "README for %s" % name, [C.notice("info", "Built only from facts found in your project. Lines starting with TODO need your input."), C.text_block(content)], {"content": content, "filename": "README.md"}


def public(s):
    allv = None
    for st in s.tree.body:
        if isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in st.targets) and isinstance(st.value, (ast.List, ast.Tuple)):
            allv = {e.value for e in st.value.elts if isinstance(e, ast.Constant)}
    for st in s.tree.body:
        if isinstance(st, FUNC + (ast.ClassDef,)) and (st.name in allv if allv is not None else not st.name.startswith("_")):
            yield st


def cmd_api(ctx):
    out = ["# API Reference", ""]
    n = 0
    for s in ctx["sources"]:
        items = list(public(s))
        mod = C.module_name(s.rel) or s.rel
        if not items and not ast.get_docstring(s.tree):
            continue
        out += ["## `%s`" % mod, ""]
        d = ast.get_docstring(s.tree)
        if d:
            out += [d.strip(), ""]
        for st in items:
            n += 1
            if isinstance(st, ast.ClassDef):
                bases = ", ".join(unparse(b) or "?" for b in st.bases)
                out += ["### class `%s%s`" % (st.name, "(%s)" % bases if bases else ""), ""]
                if ast.get_docstring(st):
                    out += [ast.get_docstring(st).strip(), ""]
                for m in st.body:
                    if isinstance(m, FUNC) and (not m.name.startswith("_") or m.name == "__init__"):
                        out += ["#### `%s`" % signature(m), ""]
                        if ast.get_docstring(m):
                            out += [ast.get_docstring(m).strip(), ""]
            else:
                out += ["### `%s`" % signature(st), ""]
                if ast.get_docstring(st):
                    out += [ast.get_docstring(st).strip(), ""]
    content = "\n".join(out)
    return "API Documentation Generator", "%d public item(s) documented" % n, [C.text_block(content[:200000])], {"content": content, "filename": "docs/API.md"}


def class_diagram(sources):
    classes = {}
    for s in sources:
        for st in s.tree.body:
            if isinstance(st, ast.ClassDef):
                classes[st.name] = st
    lines = ["classDiagram"]
    for name, st in sorted(classes.items()):
        lines.append("  class %s {" % name)
        for m in [b for b in st.body if isinstance(b, FUNC) and not b.name.startswith("_")][:8]:
            lines.append("    +%s()" % m.name)
        lines.append("  }")
    for name, st in sorted(classes.items()):
        for b in st.bases:
            bn = C.dotted(b)
            if bn and bn.split(".")[-1] in classes:
                lines.append("  %s <|-- %s" % (bn.split(".")[-1], name))
    return lines, len(classes)


def import_diagram(sources):
    g = A.Graph(sources)
    ids = {m: "n%d" % i for i, m in enumerate(sorted(g.mods))}
    edges = [(a, b) for a, e in g.edges.items() for b in e]
    return ["graph LR"] + ['  %s["%s"] --> %s["%s"]' % (ids[a], a or "root", ids[b], b or "root") for a, b in edges[:150]], len(edges)


def cmd_mermaid(ctx):
    kind = ctx["kind"]
    if kind == "classes":
        lines, n = class_diagram(ctx["sources"])
        title, count = "Class diagram", n
    else:
        lines, n = import_diagram(ctx["sources"])
        title, count = "Import diagram", n
    if count == 0:
        return "Mermaid Diagram Generator", "Nothing to draw", [C.notice("info", "No %s found." % ("classes" if kind == "classes" else "local imports"))]
    content = "```mermaid\n" + "\n".join(lines) + "\n```\n"
    return "Mermaid Diagram Generator", "%s: %d element(s)" % (title, count), [C.notice("info", "Paste into a Markdown file (VS Code preview with a Mermaid extension, GitHub, GitLab) or mermaid.live."), C.text_block(content)], {"content": content, "filename": "docs/%s.md" % ("classes" if kind == "classes" else "imports")}


def cmd_architecture(ctx):
    srcs = ctx["sources"]
    g = A.Graph(srcs)
    rev = {}
    for m, e in g.edges.items():
        for d in e:
            rev[d] = rev.get(d, 0) + 1
    fns = ctx["functions"]
    byfile = {}
    for f in fns:
        byfile.setdefault(f["file"], []).append(f)
    out = ["# Architecture", "", "## Modules", "", "| Module | Lines | Functions | Imports (local) | Imported by | Purpose |", "|---|---|---|---|---|---|"]
    for m in sorted(g.mods):
        s = g.mods[m]
        out.append("| `%s` | %d | %d | %d | %d | %s |" % (m or "(root)", len(s.lines), len(byfile.get(s.rel, [])), len(g.edges[m]), rev.get(m, 0), first_para(ast.get_docstring(s.tree))[:80]))
    mains = [s.rel for s in srcs if any(isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and isinstance(n.test.left, ast.Name) and n.test.left.id == "__name__" for n in s.tree.body)]
    out += ["", "## Entry points", ""] + (["- `%s`" % m for m in mains] or ["None found."])
    third = sorted(g.third)
    out += ["", "## External dependencies", ""] + (["- `%s`" % t for t in third if t not in g.std] or ["None."])
    lines, n = import_diagram(srcs)
    if n:
        out += ["", "## Import graph", "", "```mermaid"] + lines + ["```"]
    content = "\n".join(out) + "\n"
    return "Project Documentation Generator", "%d modules, %d local import links" % (len(g.mods), n), [C.text_block(content)], {"content": content, "filename": "docs/ARCHITECTURE.md"}


def cmd_doccoverage(ctx):
    rows, links = [], []
    tot = doc = 0
    for s in ctx["sources"]:
        t = d = 0
        for node, q, cls in A.iter_defs(s.tree):
            if node.name.startswith("_") or "<locals>" in q:
                continue
            t += 1
            d += 1 if ast.get_docstring(node) else 0
        t += 1
        d += 1 if ast.get_docstring(s.tree) else 0
        tot += t; doc += d
        rows.append([s.rel, t, d, int(round(100.0 * d / t))]); links.append(C.link(s.rel, 1))
    idx = sorted(range(len(rows)), key=lambda i: rows[i][3])
    rows, links = [rows[i] for i in idx], [links[i] for i in idx]
    pct = int(round(100.0 * doc / tot)) if tot else 100
    return "Documentation Coverage", "%d%% of public items documented" % pct, [C.stats([("Coverage", "%d%%" % pct, "ok" if pct >= 80 else ("warn" if pct >= 50 else "bad")), ("Documented", "%d/%d" % (doc, tot), None)]),
            C.table(["File", "Public items", "Documented", "Coverage %"], rows[:ctx["limit"]], links[:ctx["limit"]])]


COMMANDS = {"readme": cmd_readme, "api": cmd_api, "mermaid": cmd_mermaid, "architecture": cmd_architecture, "coverage": cmd_doccoverage}


def main():
    sys.setrecursionlimit(10000)
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=sorted(COMMANDS))
    ap.add_argument("--root", required=True)
    ap.add_argument("--exclude", default="")
    ap.add_argument("--kind", default="classes")
    ap.add_argument("--limit", type=int, default=1500)
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    sources, errors = C.load_sources(root, C.parse_exclude(a.exclude))
    if not sources:
        C.emit("No Python files", "No .py files found", [C.notice("warn", "No Python files were found in the workspace.")])
        return
    ctx = {"root": root, "sources": sources, "functions": A.collect_functions(sources), "kind": a.kind, "limit": a.limit}
    res = COMMANDS[a.command](ctx)
    C.emit(res[0], res[1], res[2], **(res[3] if len(res) > 3 else {}))


if __name__ == "__main__":
    main()
