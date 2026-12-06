#!/usr/bin/env python3
"""Testing helpers for Python Tools (standard library only, Python 3.8+)."""
import argparse
import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

import pt_common as C
import pt_analyzer as A

FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)


def has_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def is_test_file(rel):
    b = os.path.basename(rel)
    return (b.startswith("test_") or b.endswith("_test.py") or b == "conftest.py") and b.endswith(".py")


def run_cmd(cmd, root, timeout, env=None):
    e = dict(os.environ)
    e.update(env or {})
    e["PYTHONIOENCODING"] = "utf-8"
    try:
        p = subprocess.run(cmd, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, env=e)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace"), False
    except subprocess.TimeoutExpired as exc:
        return -1, (exc.stdout or b"").decode("utf-8", "replace"), (exc.stderr or b"").decode("utf-8", "replace"), True


def classname_to_file(root, classname):
    parts = classname.split(".")
    for i in range(len(parts), 0, -1):
        p = os.path.join(root, *parts[:i]) + ".py"
        if os.path.isfile(p):
            return os.path.relpath(p, root).replace(os.sep, "/")
    return None


def short(text, n=14):
    lines = [ln for ln in (text or "").strip().splitlines() if ln.strip()]
    return "\n".join(lines[:n])


def cmd_run(a, root, exclude, failed_only=False):
    cases = []
    raw = ""
    if has_module("pytest"):
        fd, xml_path = tempfile.mkstemp(suffix=".xml")
        os.close(fd)
        code, out, err, timed = run_cmd([sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", "-o", "junit_family=xunit1", "--junitxml", xml_path], root, a.timeout)
        raw = out + ("\n" + err if err.strip() else "")
        try:
            tree = ET.parse(xml_path)
            for tc in tree.getroot().iter("testcase"):
                status, msg, detail = "passed", "", ""
                for tag in ("failure", "error", "skipped"):
                    el = tc.find(tag)
                    if el is not None:
                        status = {"failure": "failed", "error": "error", "skipped": "skipped"}[tag]
                        msg = el.get("message") or ""
                        detail = el.text or ""
                        break
                f = tc.get("file") or classname_to_file(root, tc.get("classname", ""))
                cases.append({"name": (tc.get("classname", "") + "::" if tc.get("classname") else "") + tc.get("name", ""), "status": status, "time": float(tc.get("time") or 0), "file": f.replace(os.sep, "/") if f else None, "line": int(tc.get("line")) + 1 if (tc.get("line") or "").isdigit() else None, "msg": msg, "detail": detail})
        except (ET.ParseError, OSError):
            pass
        finally:
            try:
                os.remove(xml_path)
            except OSError:
                pass
        runner = "pytest"
    else:
        code, out, err, timed = run_cmd([sys.executable, "-m", "unittest", "discover", "-v"], root, a.timeout)
        raw = err + ("\n" + out if out.strip() else "")
        for m in re.finditer(r"^(\w+) \(([\w.]+)\)(?:\n.*)? \.\.\. (ok|FAIL|ERROR|skipped.*)$", err, re.M):
            st = {"ok": "passed", "FAIL": "failed", "ERROR": "error"}.get(m.group(3), "skipped")
            cases.append({"name": m.group(2), "status": st, "time": 0.0, "file": classname_to_file(root, m.group(2).rsplit(".", 1)[0]), "line": None, "msg": "", "detail": ""})
        runner = "unittest"
    if timed:
        C.fail("The test run timed out after %d seconds." % a.timeout)
    if not cases:
        tail = short(raw, 25)
        C.emit("Test Runner", "No tests were collected", [C.notice("warn", "No tests were found or the runner failed before collecting them (runner: %s)." % runner), C.text_block(tail or "(no output)")], summary_counts={})
        return
    cnt = {k: sum(1 for c in cases if c["status"] == k) for k in ("passed", "failed", "error", "skipped")}
    total_time = sum(c["time"] for c in cases)
    title = "Failed Test Analyzer" if failed_only else "Test Runner"
    stats = C.stats([("Passed", cnt["passed"], "ok"), ("Failed", cnt["failed"], "bad" if cnt["failed"] else "ok"), ("Errors", cnt["error"], "bad" if cnt["error"] else "ok"), ("Skipped", cnt["skipped"], None), ("Duration", "%.2fs" % total_time, None)])
    shown = [c for c in cases if c["status"] in ("failed", "error")] if failed_only else sorted(cases, key=lambda c: {"failed": 0, "error": 0, "skipped": 1, "passed": 2}[c["status"]])
    if failed_only and not shown:
        C.emit(title, "All %d tests pass" % len(cases), [stats, C.notice("ok", "No failing tests.")], counts=cnt)
        return
    rows = [[c["status"], c["name"], "%.3fs" % c["time"], (c["msg"] or "")[:160], c["file"] or "", c["line"] or ""] for c in shown]
    links = [C.link(c["file"], c["line"]) if c["file"] else None for c in shown]
    blocks = [stats, C.table(["Status", "Test", "Time", "Message", "File", "Line"], rows[:1500], links[:1500])]
    for c in [x for x in cases if x["status"] in ("failed", "error")][:12]:
        if c["detail"]:
            blocks.append(C.text_block("%s\n\n%s" % (c["name"], short(c["detail"], 30))))
    C.emit(title, "%d passed, %d failed, %d errors, %d skipped (%s)" % (cnt["passed"], cnt["failed"], cnt["error"], cnt["skipped"], runner), blocks, counts=cnt)


def cmd_explorer(a, root, exclude):
    sources, _ = C.load_sources(root, exclude)
    rows, links = [], []
    for s in sources:
        if not is_test_file(s.rel):
            continue
        for node, q, cls in A.iter_defs(s.tree):
            if isinstance(node, ast.ClassDef):
                is_case = node.name.startswith("Test") or any("TestCase" in (C.dotted(b) or "") for b in node.bases)
                if is_case:
                    rows.append(["class", q, "", s.rel, node.lineno]); links.append(C.link(s.rel, node.lineno))
            elif node.name.startswith("test") and "<locals>" not in q:
                marks = []
                for d in node.decorator_list:
                    dn = C.dotted(d.func if isinstance(d, ast.Call) else d) or ""
                    if dn.startswith("pytest.mark."):
                        marks.append(dn.split(".")[-1])
                rows.append(["test", q, ", ".join(marks), s.rel, node.lineno]); links.append(C.link(s.rel, node.lineno))
    if not rows:
        C.emit("Test Explorer", "No tests found", [C.notice("info", "No test files (test_*.py or *_test.py) were found.")])
        return
    n = sum(1 for r in rows if r[0] == "test")
    C.emit("Test Explorer", "%d tests in %d files" % (n, len(set(r[3] for r in rows))), [C.table(["Kind", "Name", "Markers", "File", "Line"], rows, links)])


def ranges(nums):
    out, start, prev = [], None, None
    for n in sorted(nums):
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append((start, prev)); start = prev = n
    if start is not None:
        out.append((start, prev))
    return ",".join(str(x) if x == y else "%d-%d" % (x, y) for x, y in out[:12]) + (" ..." if len(out) > 12 else "")


def cmd_coverage(a, root, exclude):
    if not has_module("coverage"):
        C.emit("Coverage Analyzer", "coverage.py is not installed", [C.notice("warn", "Install coverage.py in the active environment to measure coverage.")], missing_tool="coverage")
        return
    tmp = tempfile.mkdtemp()
    data = os.path.join(tmp, ".coverage")
    out_json = os.path.join(tmp, "cov.json")
    omit = "*/tests/*,*/test_*.py,*_test.py,*/conftest.py,*/site-packages/*,*/.venv/*,*/venv/*,*/env/*,*/.python-tools/*"
    runner = ["-m", "pytest", "-q", "-p", "no:cacheprovider"] if has_module("pytest") else ["-m", "unittest", "discover"]
    code, out, err, timed = run_cmd([sys.executable, "-m", "coverage", "run", "--branch", "--source", root, "--omit", omit] + runner, root, a.timeout, {"COVERAGE_FILE": data})
    if timed:
        C.fail("Coverage run timed out after %d seconds." % a.timeout)
    code2, out2, err2, _ = run_cmd([sys.executable, "-m", "coverage", "json", "-o", out_json, "--omit", omit], root, 120, {"COVERAGE_FILE": data})
    try:
        with open(out_json, encoding="utf-8") as fh:
            j = json.load(fh)
    except (OSError, ValueError):
        C.emit("Coverage Analyzer", "No coverage data", [C.notice("warn", "No coverage data was produced. The tests may have failed to start."), C.text_block(short(err + "\n" + err2 + "\n" + out, 25))])
        return
    rows, links = [], []
    for f, d in sorted(j.get("files", {}).items(), key=lambda kv: kv[1]["summary"]["percent_covered"]):
        s = d["summary"]
        rel = os.path.relpath(f, root).replace(os.sep, "/") if os.path.isabs(f) else f.replace(os.sep, "/")
        rows.append([rel, s["num_statements"], s["missing_lines"], round(s["percent_covered"], 1), ranges(d.get("missing_lines", []))]); links.append(C.link(rel, (d.get("missing_lines") or [1])[0]))
    total = j.get("totals", {}).get("percent_covered", 0.0)
    C.emit("Coverage Analyzer", "%.1f%% line and branch coverage across %d files" % (total, len(rows)),
           [C.stats([("Total coverage", "%.1f%%" % total, "ok" if total >= 80 else ("warn" if total >= 50 else "bad")), ("Files", len(rows), None)]),
            C.table(["File", "Statements", "Missed", "Coverage %", "Missing lines"], rows, links)], total=total)


def cmd_missing(a, root, exclude):
    sources, _ = C.load_sources(root, exclude)
    tested = set()
    for s in sources:
        if is_test_file(s.rel):
            for n in ast.walk(s.tree):
                if isinstance(n, ast.Name):
                    tested.add(n.id)
                elif isinstance(n, ast.Attribute):
                    tested.add(n.attr)
                elif isinstance(n, (ast.Import, ast.ImportFrom)):
                    for al in n.names:
                        tested.add(al.name.split(".")[-1])
    rows, links, total = [], [], 0
    for s in sources:
        if is_test_file(s.rel) or os.path.basename(s.rel) == "__init__.py" or "test" in s.rel.lower().split("/")[:-1]:
            continue
        for node, q, cls in A.iter_defs(s.tree):
            if node.name.startswith("_") or "<locals>" in q or (isinstance(node, ast.ClassDef) is False and cls is not None):
                continue
            total += 1
            if node.name not in tested:
                rows.append(["class" if isinstance(node, ast.ClassDef) else "function", q, s.rel, node.lineno]); links.append(C.link(s.rel, node.lineno))
    pct = int(round(100.0 * (total - len(rows)) / total)) if total else 100
    C.emit("Missing Test Detector", "%d%% of public functions and classes are referenced by tests" % pct,
           [C.stats([("Referenced by tests", "%d%%" % pct, "ok" if pct >= 80 else ("warn" if pct >= 40 else "bad")), ("Never referenced", len(rows), None)]),
            C.table(["Kind", "Name", "File", "Line"], rows[:1500], links[:1500]) if rows else C.notice("ok", "Every public function and class is mentioned in a test."),
            C.notice("info", "Name-based: a name that appears in any test file counts as referenced, which does not prove it is well tested. Use the Coverage Analyzer for real coverage.")])


def module_path(root, path):
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    if rel.startswith("src/"):
        rel = rel[4:]
    return rel[:-3].replace("/", ".").replace(".__init__", "")


def parse_file(path):
    text = C.read_text(path)
    return ast.parse(text), text


def cmd_gen_tests(a, root, exclude):
    path = os.path.abspath(a.file)
    try:
        tree, _ = parse_file(path)
    except (SyntaxError, OSError, ValueError):
        C.fail("The file has syntax errors or cannot be read.")
    mod = module_path(root, path)
    out = ["import pytest", "", "from %s import *  # noqa: F401,F403  (replace with explicit imports)" % mod, "", ""]
    count = 0
    for st in tree.body:
        if isinstance(st, FUNC) and not st.name.startswith("_"):
            params = A.params_of(st, False)
            raises = any(isinstance(n, ast.Raise) for n in ast.walk(st))
            out.append("def test_%s():" % st.name)
            out.append('    pytest.skip("TODO: fill in this test")')
            out.append("    # Arrange")
            for p in params:
                out.append("    %s = ...  # TODO" % p.lstrip("*"))
            out.append("    # Act")
            out.append("    result = %s(%s)" % (st.name, ", ".join(p.lstrip("*") for p in params if not p.startswith("*"))))
            out.append("    # Assert")
            out.append("    assert result == ...  # TODO")
            out += ["", ""]
            if raises:
                out += ["def test_%s_raises():" % st.name, '    pytest.skip("TODO: fill in this test")', "    with pytest.raises(Exception):", "        %s(...)" % st.name, "", ""]
                count += 1
            count += 1
        elif isinstance(st, ast.ClassDef) and not st.name.startswith("_"):
            init = next((n for n in st.body if isinstance(n, FUNC) and n.name == "__init__"), None)
            args = A.params_of(init, True) if init else []
            out.append("@pytest.fixture")
            out.append("def %s():" % to_snake(st.name))
            out.append("    return %s(%s)  # TODO: real arguments" % (st.name, ", ".join("..." for _ in args if not _.startswith("*"))))
            out += ["", ""]
            for m in st.body:
                if isinstance(m, FUNC) and not m.name.startswith("_"):
                    ps = A.params_of(m, True)
                    out.append("def test_%s_%s(%s):" % (to_snake(st.name), m.name, to_snake(st.name)))
                    out.append('    pytest.skip("TODO: fill in this test")')
                    out.append("    result = %s.%s(%s)" % (to_snake(st.name), m.name, ", ".join("..." for p in ps if not p.startswith("*"))))
                    out.append("    assert result == ...  # TODO")
                    out += ["", ""]
                    count += 1
    if count == 0:
        C.emit("Unit Test Generator", "Nothing to generate", [C.notice("info", "No public top-level functions or classes found in this file.")], content="")
        return
    content = "\n".join(out).rstrip() + "\n"
    name = "test_" + os.path.splitext(os.path.basename(path))[0] + ".py"
    C.emit("Unit Test Generator", "%d test stub(s) for %s" % (count, os.path.basename(path)), [C.notice("info", "Stubs call pytest.skip so they show as skipped, never as false passes. Fill in each TODO."), C.text_block(content)], content=content, filename=name)


def to_snake(n):
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", n)).lower()


IO_CALLS = {"open": 'patch("builtins.open", mock_open(read_data=""))', "input": 'patch("builtins.input", return_value="")', "time.sleep": None, "time.time": None, "random.random": None, "datetime.now": None, "datetime.datetime.now": None,
            "os.environ.get": None, "os.getenv": None, "subprocess.run": None, "subprocess.check_output": None, "subprocess.Popen": None, "requests.get": None, "requests.post": None, "requests.put": None, "requests.delete": None,
            "urllib.request.urlopen": None, "shutil.copy": None, "os.remove": None, "os.makedirs": None, "socket.socket": None, "uuid.uuid4": None}


def cmd_mocks(a, root, exclude):
    path = os.path.abspath(a.file)
    try:
        tree, _ = parse_file(path)
    except (SyntaxError, OSError, ValueError):
        C.fail("The file has syntax errors or cannot be read.")
    mod = module_path(root, path)
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for al in n.names:
                imported.add((al.asname or al.name).split(".")[0])
        elif isinstance(n, ast.ImportFrom):
            for al in n.names:
                imported.add(al.asname or al.name)
    out = ["from unittest.mock import MagicMock, mock_open, patch", "", "import %s as module_under_test  # noqa: F401" % mod if False else "from %s import *  # noqa" % mod, "", ""]
    found = 0
    rows = []
    for node, q, cls in A.iter_defs(tree if False else ast.Module(body=tree.body, type_ignores=[])):
        if not isinstance(node, FUNC) or "<locals>" in q:
            continue
        targets = []
        for c in ast.walk(node):
            if isinstance(c, ast.Call):
                name = C.dotted(c.func) or ""
                head = name.split(".")[0]
                if name in IO_CALLS or (head in imported and "." in name and head not in ("self",) and name not in targets and head in ("requests", "subprocess", "socket", "urllib", "boto3", "redis", "sqlite3", "smtplib", "httpx", "psycopg2", "pymongo")):
                    if name not in targets:
                        targets.append(name)
        if not targets:
            continue
        found += 1
        out.append("def test_%s_with_mocks():" % node.name)
        out.append('    # Isolates: %s' % ", ".join(targets))
        for t in targets:
            if t in ("open", "input"):
                out.append("    with %s:" % IO_CALLS[t])
            else:
                out.append('    with patch("%s.%s") as mock_%s:' % (mod, t, t.replace(".", "_")))
        out.append("        ...  # call %s(...) and assert on the mocks" % node.name)
        out += ["", ""]
        rows.append([node.name, ", ".join(targets), a.file and os.path.relpath(path, root).replace(os.sep, "/"), node.lineno])
    if not found:
        C.emit("Mock Generator", "No external calls to mock", [C.notice("info", "No file, network, process, clock or random calls were found inside functions of this file.")], content="")
        return
    C.emit("Mock Generator", "%d function(s) with mockable calls" % found, [C.table(["Function", "Calls to isolate", "File", "Line"], rows, [C.link(r[2], r[3]) for r in rows]), C.text_block("\n".join(out).rstrip() + "\n")], content="\n".join(out).rstrip() + "\n")


PLACEHOLDER = {"int": "0", "str": '""', "float": "0.0", "bool": "False", "list": "[]", "dict": "{}", "bytes": 'b""'}


def cmd_fixtures(a, root, exclude):
    path = os.path.abspath(a.file)
    try:
        tree, _ = parse_file(path)
    except (SyntaxError, OSError, ValueError):
        C.fail("The file has syntax errors or cannot be read.")
    mod = module_path(root, path)
    out = ["import pytest", "", "from %s import *  # noqa  (replace with explicit imports)" % mod, "", ""]
    n = 0
    for st in tree.body:
        if isinstance(st, ast.ClassDef) and not st.name.startswith("_"):
            init = next((m for m in st.body if isinstance(m, FUNC) and m.name == "__init__"), None)
            args = []
            if init:
                ar = init.args
                pos = ar.args[1:]
                defaults = {x.arg for x in pos[len(pos) - len(ar.defaults):]} if ar.defaults else set()
                for x in pos:
                    if x.arg in defaults:
                        continue
                    ann = x.annotation.id if isinstance(x.annotation, ast.Name) else ""
                    args.append("%s=%s" % (x.arg, PLACEHOLDER.get(ann, "None")))
            out += ["@pytest.fixture", "def %s():" % to_snake(st.name), "    return %s(%s)" % (st.name, ", ".join(args)), "", ""]
            n += 1
    if not n:
        C.emit("Fixture Generator", "No classes found", [C.notice("info", "No public classes were found in this file to build fixtures for.")], content="")
        return
    content = "\n".join(out).rstrip() + "\n"
    C.emit("Fixture Generator", "%d fixture(s)" % n, [C.notice("info", "Placeholders (0, empty string, None) are used for required arguments. Replace them with realistic values."), C.text_block(content)], content=content, filename="conftest.py")


COMMANDS = {"run": cmd_run, "explorer": cmd_explorer, "coverage": cmd_coverage, "missing": cmd_missing, "gen-tests": cmd_gen_tests, "mocks": cmd_mocks, "fixtures": cmd_fixtures}


def main():
    sys.setrecursionlimit(10000)
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=sorted(COMMANDS))
    ap.add_argument("--root", required=True)
    ap.add_argument("--exclude", default="")
    ap.add_argument("--file", default="")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--failed-only", action="store_true")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    exclude = C.parse_exclude(a.exclude)
    if a.command == "run":
        cmd_run(a, root, exclude, a.failed_only)
    else:
        COMMANDS[a.command](a, root, exclude)


if __name__ == "__main__":
    main()
