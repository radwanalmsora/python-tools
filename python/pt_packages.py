#!/usr/bin/env python3
"""Package and environment inspection for Python Tools. Runs inside the *target* interpreter.
Standard library only (Python 3.8+). Prints one JSON document to stdout.
"""
import argparse
import ast
import collections
import json
import os
import platform
import re
import subprocess
import sys

import pt_common as C

try:
    from importlib import metadata as md
except ImportError:  # Python 3.7 or older is not supported
    C.fail("Python 3.8 or newer is required (importlib.metadata not found).")

NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._\-]*)")


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def dists():
    seen = {}
    for d in md.distributions():
        try:
            n = d.metadata["Name"]
        except Exception:
            n = None
        if n and norm(n) not in seen:
            seen[norm(n)] = d
    return seen


def requires(d):
    out = []
    for r in d.requires or []:
        if "extra ==" in r or "extra==" in r:
            continue
        m = NAME_RE.match(r)
        if m:
            out.append((norm(m.group(1)), r.split(";")[0].strip()))
    return out


def top_levels(d):
    try:
        txt = d.read_text("top_level.txt")
    except Exception:
        txt = None
    if txt:
        return [x.strip() for x in txt.split() if x.strip()]
    tops = set()
    for f in d.files or []:
        parts = str(f).replace("\\", "/").split("/")
        if parts[0].endswith((".dist-info", ".egg-info", ".data")) or parts[0] in ("..", "__pycache__"):
            continue
        tops.add(parts[0][:-3] if parts[0].endswith(".py") else parts[0])
    return sorted(tops)


def pkg_license(d):
    m = d.metadata
    lic = (m.get("License-Expression") or m.get("License") or "").strip()
    if not lic or len(lic) > 80 or "\n" in lic:
        cl = [c.split("::")[-1].strip() for c in (m.get_all("Classifier") or []) if c.startswith("License ::")]
        lic = ", ".join(cl) if cl else (lic.splitlines()[0][:60] if lic else "")
    return lic or "Unknown"


def cmd_list(a):
    ds = dists()
    rows = [[d.metadata["Name"], d.version, (d.metadata.get("Summary") or "")[:90]] for d in sorted(ds.values(), key=lambda x: x.metadata["Name"].lower())]
    C.emit("Installed packages", "%d packages in %s" % (len(rows), sys.prefix), [C.table(["Package", "Version", "Summary"], rows)], count=len(rows))


def cmd_count(a):
    C.emit("count", "", [], count=len(dists()))


def cmd_tree(a):
    ds = dists()
    reverse = collections.defaultdict(set)
    for n, d in ds.items():
        for dep, _ in requires(d):
            reverse[dep].add(n)
    roots = sorted(n for n in ds if not reverse.get(n))
    lines = []

    def walk(name, prefix, path):
        d = ds.get(name)
        if not d:
            return
        deps = [(x, spec) for x, spec in requires(d) if x in ds]
        for i, (dep, spec) in enumerate(deps):
            last = i == len(deps) - 1
            tag = " (circular)" if dep in path else ""
            lines.append("%s%s%s==%s  [%s]%s" % (prefix, "`-- " if last else "|-- ", ds[dep].metadata["Name"], ds[dep].version, spec, tag))
            if dep not in path:
                walk(dep, prefix + ("    " if last else "|   "), path | {dep})
    for r in roots:
        lines.append("%s==%s" % (ds[r].metadata["Name"], ds[r].version))
        walk(r, "", {r})
    C.emit("Dependency Tree", "%d packages, %d top-level" % (len(ds), len(roots)), [C.text_block("\n".join(lines) or "No packages installed.")])


def cmd_info(a):
    ds = dists()
    d = ds.get(norm(a.name or ""))
    if not d:
        C.fail("Package not installed: %s" % a.name)
    m = d.metadata
    req = [spec for _, spec in requires(d)]
    used_by = sorted(ds[n].metadata["Name"] for n, x in ds.items() if any(dep == norm(a.name) for dep, _ in requires(x)))
    items = [("Name", m["Name"]), ("Version", d.version), ("Summary", m.get("Summary") or ""), ("Home page", m.get("Home-page") or ""), ("Author", m.get("Author") or m.get("Author-email") or ""),
             ("License", pkg_license(d)), ("Requires Python", m.get("Requires-Python") or ""), ("Requires", ", ".join(req) or "none"), ("Required by", ", ".join(used_by) or "none"),
             ("Top-level modules", ", ".join(top_levels(d)[:15])), ("Location", str(d.locate_file("")))]
    C.emit("Package Inspector: %s" % m["Name"], "%s %s" % (m["Name"], d.version), [C.kv(items)])


COPYLEFT = re.compile(r"(?i)\b(a?gpl|lgpl|mpl|eupl|cddl|epl)\b")


def cmd_licenses(a):
    rows, flagged = [], 0
    for d in sorted(dists().values(), key=lambda x: x.metadata["Name"].lower()):
        lic = pkg_license(d)
        risk = "review" if lic == "Unknown" else ("copyleft" if COPYLEFT.search(lic) else "permissive/other")
        flagged += risk != "permissive/other"
        rows.append([d.metadata["Name"], d.version, lic, risk])
    rows.sort(key=lambda r: (r[3] == "permissive/other", r[0].lower()))
    C.emit("License Checker", "%d packages, %d need review" % (len(rows), flagged), [C.table(["Package", "Version", "License", "Flag"], rows),
           C.notice("info", "License text comes from package metadata, which can be incomplete. Confirm with the project's own license file for legal decisions.")])


def cmd_sizes(a):
    rows, total = [], 0
    for d in dists().values():
        size = 0
        for f in d.files or []:
            try:
                p = d.locate_file(f)
                if os.path.isfile(str(p)):
                    size += os.path.getsize(str(p))
            except OSError:
                pass
        total += size
        rows.append([d.metadata["Name"], d.version, size])
    rows.sort(key=lambda r: -r[2])
    fmt = lambda b: ("%.1f MB" % (b / 1048576.0)) if b >= 1048576 else ("%.1f KB" % (b / 1024.0))
    C.emit("Package Size Analyzer", "%d packages, %s total" % (len(rows), fmt(total)), [C.table(["Package", "Version", "Size"], [[r[0], r[1], fmt(r[2])] for r in rows[:100]])])


def project_imports(root, exclude):
    sources, _ = C.load_sources(root, exclude)
    local = set()
    for s in sources:
        parts = s.rel.split("/")
        local.add(parts[0][:-3] if parts[0].endswith(".py") else parts[0])
        for p in parts[:-1]:
            local.add(p)
    std = C.stdlib_names()
    used = collections.defaultdict(set)
    for s in sources:
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Import):
                for al in n.names:
                    used[al.name.split(".")[0]].add(s.rel)
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                used[n.module.split(".")[0]].add(s.rel)
    return {k: v for k, v in used.items() if k not in std and k not in local and k != "__future__"}


def module_to_dist(ds):
    m = {}
    for n, d in ds.items():
        for t in top_levels(d):
            m.setdefault(t, n)
    return m


def cmd_unused(a):
    ds = dists()
    used = project_imports(a.root, C.parse_exclude(a.exclude))
    mapping = module_to_dist(ds)
    used_dists = {mapping[k] for k in used if k in mapping}
    needed = set()
    stack = list(used_dists)
    while stack:
        n = stack.pop()
        if n in needed:
            continue
        needed.add(n)
        stack.extend(dep for dep, _ in requires(ds[n]) if dep in ds)
    skip = {"pip", "setuptools", "wheel", "distribute", "pkg-resources"}
    rows = [[ds[n].metadata["Name"], ds[n].version] for n in sorted(ds) if n not in needed and n not in skip]
    C.emit("Unused Packages", "%d installed package(s) not imported by the project or required by one that is" % len(rows),
           [C.table(["Package", "Version"], rows) if rows else C.notice("ok", "Every installed package is used."),
            C.notice("info", "Packages used only through plugins, entry points, CLI tools or dev tooling (pytest, black...) can appear here. Check before uninstalling.")])


def cmd_requirements(a):
    ds = dists()
    used = project_imports(a.root, C.parse_exclude(a.exclude))
    mapping = module_to_dist(ds)
    lines, missing = [], []
    for mod in sorted(used):
        if mod in mapping:
            d = ds[mapping[mod]]
            lines.append("%s==%s" % (d.metadata["Name"], d.version))
        else:
            missing.append(mod)
    lines = sorted(set(lines), key=str.lower)
    blocks = [C.text_block("\n".join(lines) or "# no third-party imports found")]
    if missing:
        blocks.append(C.table(["Imported but not installed in this environment"], [[m] for m in missing]))
    C.emit("Requirements Generator", "%d pinned requirement(s), %d unresolved import(s)" % (len(lines), len(missing)), blocks, requirements="\n".join(lines) + ("\n" if lines else ""))


REQ_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._\-]*)(\[[^\]]*\])?\s*((?:(?:==|>=|<=|~=|!=|<|>|===)\s*[^,;\s]+\s*,?\s*)*)\s*(;.*)?$")


def cmd_validate(a):
    path = a.file
    if not path or not os.path.isfile(path):
        C.fail("Requirements file not found.")
    ds = dists()
    rows, seen = [], {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        for i, raw in enumerate(fh, 1):
            line = raw.split(" #")[0].strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith(("-r", "-c", "--", "-e", "git+", "http://", "https://", "./", "../")):
                rows.append([i, line, "info", "Option, VCS or URL line (not validated)"])
                continue
            m = REQ_LINE.match(line)
            if not m:
                rows.append([i, line, "error", "Invalid requirement syntax"])
                continue
            name, spec = norm(m.group(1)), (m.group(3) or "").strip()
            if name in seen:
                rows.append([i, line, "warn", "Duplicate of line %d" % seen[name]])
            seen[name] = i
            if not spec:
                rows.append([i, line, "warn", "Unpinned: any version will be installed"])
            elif "==" not in spec:
                rows.append([i, line, "info", "Version range, not pinned exactly"])
            d = ds.get(name)
            if d is None:
                rows.append([i, line, "info", "Not installed in the active environment"])
            else:
                pin = re.search(r"(?<![=!<>~])==\s*([^,;\s]+)", spec)
                if pin and pin.group(1) != d.version:
                    rows.append([i, line, "warn", "Installed version is %s" % d.version])
    errs = sum(r[2] == "error" for r in rows)
    C.emit("Requirements Validator", "%s: %d error(s), %d warning(s)" % (os.path.basename(path), errs, sum(r[2] == "warn" for r in rows)),
           [C.table(["Line", "Requirement", "Level", "Message"], rows, [C.link(os.path.relpath(path, a.root).replace(os.sep, "/"), r[0]) for r in rows]) if rows else C.notice("ok", "No problems found in %s." % os.path.basename(path))])


def cmd_locks(a):
    root, rows, warn = a.root, [], []
    manifest = None
    for name in ("pyproject.toml", "Pipfile", "requirements.in"):
        p = os.path.join(root, name)
        if os.path.isfile(p):
            manifest = p
            break
    for name, kind in (("poetry.lock", "Poetry"), ("uv.lock", "uv"), ("Pipfile.lock", "Pipenv"), ("pdm.lock", "PDM"), ("conda-lock.yml", "conda-lock"), ("requirements.txt", "pip (pinned)")):
        p = os.path.join(root, name)
        if not os.path.isfile(p):
            continue
        txt = C.read_text(p) or ""
        if name == "Pipfile.lock":
            try:
                j = json.loads(txt)
                count = len(j.get("default", {})) + len(j.get("develop", {}))
            except ValueError:
                count = "invalid JSON"
        elif name == "requirements.txt":
            count = sum(1 for ln in txt.splitlines() if "==" in ln)
        else:
            count = txt.count("[[package]]") or txt.count("- name:")
        import time
        stale = bool(manifest and name != "requirements.txt" and os.path.getmtime(p) < os.path.getmtime(manifest))
        rows.append([name, kind, count, time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(p))), "older than %s" % os.path.basename(manifest) if stale else "up to date"])
        if stale:
            warn.append("%s is older than %s. Re-lock to refresh it." % (name, os.path.basename(manifest)))
    if not rows:
        C.emit("Lock File Inspector", "No lock files found", [C.notice("info", "No poetry.lock, uv.lock, Pipfile.lock, pdm.lock or pinned requirements.txt in the workspace root.")])
        return
    C.emit("Lock File Inspector", "%d lock file(s)" % len(rows), [C.table(["File", "Tool", "Entries", "Modified", "Status"], rows)] + [C.notice("warn", w) for w in warn])


def cmd_env_info(a):
    ds = dists()
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix) or hasattr(sys, "real_prefix")
    site = []
    try:
        import site as _site
        site = _site.getsitepackages()
    except Exception:
        pass
    try:
        import pip
        pipv = pip.__version__
    except Exception:
        pipv = "not installed"
    managed = os.path.isfile(os.path.join(os.path.dirname(os.__file__), "EXTERNALLY-MANAGED"))
    items = [("Python", platform.python_version()), ("Implementation", platform.python_implementation()), ("Executable", sys.executable), ("Prefix", sys.prefix),
             ("Base prefix", getattr(sys, "base_prefix", sys.prefix)), ("Virtual environment", "yes" if in_venv else "no (system or user interpreter)"),
             ("Externally managed (PEP 668)", "yes" if managed else "no"), ("Platform", platform.platform()), ("Architecture", platform.machine()),
             ("pip", pipv), ("Site-packages", "; ".join(site) or "unknown"), ("Installed packages", len(ds))]
    C.emit("Environment Inspector", "Python %s (%s)" % (platform.python_version(), "venv" if in_venv else "system"), [C.kv(items), C.text_block("sys.path:\n" + "\n".join(sys.path))],
           info={"version": platform.python_version(), "venv": in_venv, "pip": pipv, "managed": managed, "packages": len(ds)})


COMMANDS = {"list": cmd_list, "count": cmd_count, "tree": cmd_tree, "info": cmd_info, "licenses": cmd_licenses, "sizes": cmd_sizes, "unused": cmd_unused,
            "requirements": cmd_requirements, "validate": cmd_validate, "locks": cmd_locks, "env-info": cmd_env_info}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=sorted(COMMANDS))
    ap.add_argument("--root", default=".")
    ap.add_argument("--exclude", default="")
    ap.add_argument("--name", default="")
    ap.add_argument("--file", default="")
    a = ap.parse_args()
    a.root = os.path.abspath(a.root)
    COMMANDS[a.command](a)


if __name__ == "__main__":
    main()
