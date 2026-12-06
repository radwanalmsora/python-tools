#!/usr/bin/env python3
"""Debugging helpers for Python Tools (standard library only, Python 3.8+)."""
import argparse
import ast
import builtins
import collections
import importlib.util
import os
import re
import sys

import pt_common as C
import pt_analyzer as A

FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
PIP_NAMES = {"cv2": "opencv-python", "PIL": "Pillow", "yaml": "PyYAML", "sklearn": "scikit-learn", "bs4": "beautifulsoup4", "dotenv": "python-dotenv", "dateutil": "python-dateutil",
             "jwt": "PyJWT", "serial": "pyserial", "Crypto": "pycryptodome", "OpenSSL": "pyOpenSSL", "attr": "attrs", "git": "GitPython", "magic": "python-magic", "docx": "python-docx",
             "fitz": "PyMuPDF", "psycopg2": "psycopg2-binary", "MySQLdb": "mysqlclient", "skimage": "scikit-image", "google": "google-api-python-client", "telegram": "python-telegram-bot",
             "discord": "discord.py", "flask_cors": "Flask-Cors", "flask_sqlalchemy": "Flask-SQLAlchemy", "jose": "python-jose", "usb": "pyusb", "zmq": "pyzmq", "lxml": "lxml", "win32api": "pywin32"}


def code_line(path, line):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for i, ln in enumerate(fh, 1):
                if i == line:
                    return ln.strip()
    except OSError:
        pass
    return ""


# ---------------------------------------------------------------- traceback diagnosis
DIAG = [
    (r"ModuleNotFoundError: No module named '([\w.]+)'", lambda m: ("The module '%s' is not installed in the active environment, or it is a local module that is not on sys.path." % m.group(1),
        "Install it with: pip install %s. If it is your own module, run from the project root or fix the import path." % PIP_NAMES.get(m.group(1).split(".")[0], m.group(1).split(".")[0]))),
    (r"ImportError: cannot import name '(\w+)' from partially initialized module", lambda m: ("Circular import: the module is still loading when '%s' is requested." % m.group(1),
        "Move the import inside the function that uses it, or extract shared code into a third module. Run 'Circular Import Detector'.")),
    (r"ImportError: cannot import name '(\w+)' from '([\w.]+)'", lambda m: ("'%s' does not exist in '%s' in the installed version." % (m.group(1), m.group(2)),
        "Check for a typo, or a version mismatch: upgrade or downgrade the package with the Version Manager.")),
    (r"AttributeError: 'NoneType' object has no attribute '(\w+)'", lambda m: ("A value is None where an object was expected, then '.%s' was accessed on it." % m.group(1),
        "Find which variable is None on that line. A function may be returning None on some path. Check with 'Null Reference Analyzer' and add a guard.")),
    (r"AttributeError: '([\w.]+)' object has no attribute '(\w+)'", lambda m: ("The object is a '%s' and has no attribute '%s'." % (m.group(1), m.group(2)),
        "Check for a typo or that the variable holds the type you expect. Print type(x) and dir(x).")),
    (r"AttributeError: module '([\w.]+)' has no attribute '(\w+)'", lambda m: ("Module '%s' has no '%s'. A local file may be shadowing the real module, or the API changed." % (m.group(1), m.group(2)),
        "Rename any local file called %s.py and delete its __pycache__. Otherwise check the package version." % m.group(1).split(".")[0])),
    (r"KeyError: (.+)", lambda m: ("The key %s is not in the dictionary." % m.group(1), "Use dict.get(key, default) or check 'if key in d'. Print the dictionary keys to see what is there.")),
    (r"IndexError: (.+)", lambda m: ("A list or tuple was indexed outside its range (%s)." % m.group(1), "Check len() before indexing, or iterate instead of indexing.")),
    (r"TypeError: (\w+)\(\) missing (\d+) required positional argument", lambda m: ("The call to %s() did not pass all required arguments." % m.group(1), "Compare the call with the function signature. For methods, check that you called it on an instance.")),
    (r"TypeError: (\w+)\(\) takes (\d+) positional arguments? but (\d+) (?:was|were) given", lambda m: ("%s() was called with the wrong number of arguments." % m.group(1), "If it is a method, you may be missing 'self', or you passed an extra argument.")),
    (r"TypeError: '(\w+)' object is not subscriptable", lambda m: ("A '%s' value was indexed with []." % m.group(1), "If it is NoneType, an earlier call returned None. Otherwise call the function first, or convert the value.")),
    (r"TypeError: '(\w+)' object is not callable", lambda m: ("A '%s' value was called like a function." % m.group(1), "A variable may be shadowing a function name, or a missing comma/operator turned an expression into a call.")),
    (r"TypeError: unsupported operand type\(s\) for ([^:]+): (.+)", lambda m: ("The operator '%s' does not work between types %s." % (m.group(1), m.group(2)), "Convert one side (int(), str()) or check which value is None.")),
    (r"TypeError: can only concatenate (\w+) \(not \"(\w+)\"\) to (\w+)", lambda m: ("A %s and a %s were joined with +." % (m.group(3), m.group(2)), "Convert with str() or use an f-string.")),
    (r"ValueError: invalid literal for int\(\) with base \d+: (.+)", lambda m: ("The text %s is not a valid integer." % m.group(1), "Validate or strip the input before int(), and handle ValueError.")),
    (r"ValueError: not enough values to unpack \(expected (\d+), got (\d+)\)", lambda m: ("Unpacking expected %s values but got %s." % (m.group(1), m.group(2)), "Check the length of the sequence you unpack.")),
    (r"ValueError: too many values to unpack", lambda m: ("More values than variables when unpacking.", "Use star unpacking (a, *rest = x) or fix the variable count.")),
    (r"FileNotFoundError: .*'(.+)'", lambda m: ("The file or folder '%s' does not exist relative to the current working directory." % m.group(1), "Use an absolute path or Path(__file__).parent / 'name'. Check the working directory.")),
    (r"PermissionError", lambda m: ("The process has no permission for that path.", "Check file permissions, whether the file is open in another program, or choose a writable location.")),
    (r"ZeroDivisionError", lambda m: ("A number was divided by zero.", "Guard the divisor with an if check.")),
    (r"RecursionError", lambda m: ("A function called itself too many times.", "Add or fix the base case, or convert the recursion to a loop.")),
    (r"UnboundLocalError: .*'(\w+)'", lambda m: ("The local variable '%s' is used before it gets a value in this function." % m.group(1), "Assign it before use on every path, or declare 'global'/'nonlocal' if you meant the outer one.")),
    (r"NameError: name '(\w+)' is not defined", lambda m: ("'%s' is used but never defined or imported in this scope." % m.group(1), "Check for a typo, a missing import, or a definition that runs later.")),
    (r"IndentationError|TabError", lambda m: ("The indentation is inconsistent.", "Use 4 spaces everywhere and do not mix tabs and spaces.")),
    (r"SyntaxError: (.+)", lambda m: ("Invalid syntax: %s" % m.group(1), "Look at the reported line and the line before it for a missing bracket, colon or quote.")),
    (r"UnicodeDecodeError", lambda m: ("The bytes are not valid in the chosen text encoding.", "Open with encoding='utf-8' (or the file's real encoding), or errors='replace'.")),
    (r"UnicodeEncodeError", lambda m: ("The text contains characters the target encoding cannot represent.", "Write with encoding='utf-8' and set PYTHONUTF8=1 on Windows consoles.")),
    (r"json\.decoder\.JSONDecodeError|JSONDecodeError", lambda m: ("The text is not valid JSON.", "Print the raw text. It may be empty, HTML from an error page, or use single quotes.")),
    (r"ConnectionError|ConnectionRefusedError|TimeoutError|socket\.timeout", lambda m: ("The network request could not connect or timed out.", "Check the URL, network, firewall and that the server is running. Add timeouts and retries.")),
    (r"AssertionError", lambda m: ("An assert failed.", "Read the failing expression and print its operands.")),
    (r"StopIteration", lambda m: ("next() was called on an exhausted iterator.", "Pass a default: next(it, None).")),
    (r"MemoryError", lambda m: ("The process ran out of memory.", "Process data in chunks or streams. Run 'Memory Profiler'.")),
    (r"KeyboardInterrupt", lambda m: ("The program was interrupted by the user.", "No fix needed unless it was not you.")),
    (r"OSError: \[Errno 98\]|Address already in use", lambda m: ("The port is already in use.", "Stop the other process or choose another port.")),
]


def parse_traceback(text):
    blocks = re.split(r"\n(?=Traceback \(most recent call last\):)", text)
    tb = [b for b in blocks if "Traceback (most recent call last)" in b]
    chunk = tb[-1] if tb else text
    frames = [(m.group(1), int(m.group(2)), m.group(3)) for m in re.finditer(r'File "(.+?)", line (\d+)(?:, in ([^\n]+))?', chunk)]
    lines = [ln for ln in chunk.strip().splitlines() if ln.strip()]
    exc = ""
    for ln in reversed(lines):
        if re.match(r"^[A-Za-z_][\w.]*(Error|Exception|Interrupt|Exit|Warning|Iteration)\b", ln) or re.match(r"^[A-Za-z_][\w.]*:\s", ln):
            exc = ln.strip()
            break
    if not exc and lines:
        exc = lines[-1].strip()
    return frames, exc, chunk


def cmd_traceback(a, root):
    with open(a.text_file, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    frames, exc, chunk = parse_traceback(text)
    if not frames and not exc:
        C.fail("No traceback found in the text.")
    etype = exc.split(":")[0].strip().split(".")[-1] if exc else "Error"
    msg = exc.split(":", 1)[1].strip() if ":" in exc else ""
    cause, fix = "No built-in explanation for this error type.", "Read the message and the innermost frame in your own code. Search for the exact message."
    for rx, fn in DIAG:
        m = re.search(rx, exc if rx.startswith(("ModuleNotFound", "Import", "Attribute", "Key", "Index", "Type", "Value", "FileNotFound", "Unbound", "Name", "Syntax", "OSError")) or "\\(" in rx else exc)
        if not m:
            m = re.search(rx, exc)
        if m:
            cause, fix = fn(m)
            break
    rows, links, resp = [], [], None
    for i, (f, ln, fn) in enumerate(frames, 1):
        full = os.path.abspath(f) if not os.path.isabs(f) else f
        rel = None
        try:
            if os.path.commonpath([root, full]) == root and "site-packages" not in full and os.path.isfile(full):
                rel = os.path.relpath(full, root).replace(os.sep, "/")
        except ValueError:
            pass
        rows.append([i, rel or f, ln, fn or "", code_line(full, ln) if os.path.isfile(full) else "", "your code" if rel else "library"])
        links.append(C.link(rel, ln) if rel else None)
        if rel:
            resp = (rel, ln, fn)
    items = [("Error", etype), ("Message", msg or "(none)"), ("Cause", cause), ("Suggested fix", fix),
             ("Responsible location", ("%s:%d in %s" % resp) if resp else "No frame inside the workspace; the error originates in a library or an external script.")]
    blocks = [C.kv(items)]
    if rows:
        blocks.append(C.table(["#", "File", "Line", "Function", "Code", "Origin"], rows, links))
    blocks.append(C.notice("info", "Rule-based diagnosis. It explains common Python errors; for unusual ones read the innermost frame carefully."))
    C.emit("Smart Error Diagnosis", "%s%s" % (etype, (": " + msg[:80]) if msg else ""), blocks, exc_type=etype, message=msg, file=resp[0] if resp else None, line=resp[1] if resp else None)


# ---------------------------------------------------------------- static checks
def cmd_syntax(ctx):
    errs = ctx["errors"]
    if not errs:
        return "Syntax Error Checker", "All %d files parse" % len(ctx["sources"]), [C.notice("ok", "Every Python file compiled to an AST without syntax errors.")]
    return "Syntax Error Checker", "%d file(s) with errors" % len(errs), [C.table(["File", "Line", "Error"], [[e[0], e[1], e[2]] for e in errs], [C.link(e[0], e[1]) for e in errs])]


def cmd_imports(ctx):
    import pt_packages as P
    used = P.project_imports(ctx["root"], ctx["exclude"])
    rows, missing = [], []
    for mod in sorted(used):
        try:
            spec = importlib.util.find_spec(mod)
        except (ImportError, ValueError, AttributeError):
            spec = None
        if spec is None:
            pip = PIP_NAMES.get(mod, mod)
            rows.append([mod, pip, len(used[mod]), ", ".join(sorted(used[mod])[:3])])
            missing.append(pip)
    if not rows:
        return "Import Error Resolver", "All imports resolve", [C.notice("ok", "Every third-party import resolves in the active environment.")], {"missing": []}
    return "Import Error Resolver", "%d unresolved import(s)" % len(rows), [C.table(["Import", "Likely pip package", "Files", "Used in"], rows),
            C.notice("info", "Package names are guesses from the import name plus a built-in alias list. Verify before installing.")], {"missing": sorted(set(missing))}


def cmd_undefined(ctx):
    builtin_names = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__path__", "__spec__", "__package__", "__builtins__", "__loader__", "__debug__", "__class__", "WindowsError", "reveal_type"}
    rows, links = [], []
    for s in ctx["sources"]:
        if any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in ast.walk(s.tree)):
            continue
        bound = set(builtin_names)
        for n in ast.walk(s.tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                bound.add(n.name)
            if isinstance(n, FUNC + (ast.Lambda,)):
                a = n.args
                for x in list(getattr(a, "posonlyargs", [])) + a.args + a.kwonlyargs + [a.vararg, a.kwarg]:
                    if x is not None:
                        bound.add(x.arg)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                bound.add(n.id)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for al in n.names:
                    bound.add((al.asname or al.name).split(".")[0])
            elif isinstance(n, ast.ExceptHandler) and n.name:
                bound.add(n.name)
            elif isinstance(n, (ast.Global, ast.Nonlocal)):
                bound.update(n.names)
            elif n.__class__.__name__ in ("MatchAs", "MatchStar") and getattr(n, "name", None):
                bound.add(n.name)
            elif n.__class__.__name__ == "MatchMapping" and getattr(n, "rest", None):
                bound.add(n.rest)
        seen = set()
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in bound and n.id not in seen:
                seen.add(n.id)
                rows.append([n.id, s.rel, n.lineno]); links.append(C.link(s.rel, n.lineno))
    if not rows:
        return "Undefined Name Detector", "No undefined names", [C.notice("ok", "Every name that is read is defined, imported or built in somewhere in its file.")]
    return "Undefined Name Detector", "%d possible NameError(s)" % len(rows), [C.table(["Name", "File", "Line"], rows[:ctx["limit"]], links[:ctx["limit"]]),
            C.notice("info", "File-level check: a name defined in any scope counts as defined, so some real errors are missed. Files with 'import *' are skipped.")]


def own_nodes(node):
    stack = list(ast.iter_child_nodes(node))
    while stack:
        n = stack.pop()
        yield n
        if not isinstance(n, FUNC + (ast.ClassDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(n))


def cmd_loops(ctx):
    rows, links = [], []
    for s in ctx["sources"]:
        for n in ast.walk(s.tree):
            if not isinstance(n, ast.While):
                continue
            const_true = isinstance(n.test, ast.Constant) and bool(n.test.value)
            exits = False
            stack = list(n.body)
            while stack:
                x = stack.pop()
                if isinstance(x, (ast.Return, ast.Raise)):
                    exits = True; break
                if isinstance(x, ast.Break):
                    exits = True; break
                if isinstance(x, (ast.While, ast.For, ast.AsyncFor)):
                    stack.extend(y for y in ast.walk(x) if isinstance(y, (ast.Return, ast.Raise)))
                    continue
                if isinstance(x, (ast.Expr,)) and isinstance(x.value, ast.Call) and C.dotted(x.value.func) in ("sys.exit", "exit", "quit", "os._exit"):
                    exits = True; break
                if not isinstance(x, FUNC + (ast.ClassDef, ast.Lambda)):
                    stack.extend(ast.iter_child_nodes(x))
            if const_true and not exits:
                rows.append(["while True without break/return/raise", "Server and event loops are intentional; otherwise add an exit condition.", s.rel, n.lineno]); links.append(C.link(s.rel, n.lineno))
            elif not const_true:
                names = {x.id for x in ast.walk(n.test) if isinstance(x, ast.Name)}
                if names and not any(isinstance(x, ast.Call) for x in ast.walk(n.test)):
                    changed = set()
                    for x in ast.walk(ast.Module(body=n.body, type_ignores=[])):
                        if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                            changed.add(x.id)
                        elif isinstance(x, ast.AugAssign) and isinstance(x.target, ast.Name):
                            changed.add(x.target.id)
                    if not (names & changed) and not exits:
                        rows.append(["Loop condition never changes", "None of %s is assigned inside the loop." % ", ".join(sorted(names)), s.rel, n.lineno]); links.append(C.link(s.rel, n.lineno))
    if not rows:
        return "Infinite Loop Detector", "No suspicious loops", [C.notice("ok", "No loops that look unable to end were found.")]
    return "Infinite Loop Detector", "%d suspicious loop(s)" % len(rows), [C.table(["Pattern", "Note", "File", "Line"], rows, links)]


def cmd_nullref(ctx):
    mixed = {}
    for f in ctx["functions"]:
        node = f["node"]
        if node.name.startswith("__"):
            continue
        rets = [r for r in own_nodes(node) if isinstance(r, ast.Return)]
        has_value = any(r.value is not None and not (isinstance(r.value, ast.Constant) and r.value.value is None) for r in rets)
        has_none = any(r.value is None or (isinstance(r.value, ast.Constant) and r.value.value is None) for r in rets)
        last = node.body[-1] if node.body else None
        falls = not isinstance(last, (ast.Return, ast.Raise)) and not (isinstance(last, ast.While))
        if has_value and (has_none or falls):
            mixed[node.name] = f
    rows, links = [], []
    for name, f in sorted(mixed.items()):
        rows.append(["Function may return None", name, "Some paths return a value and others return None", f["file"], f["line"]]); links.append(C.link(f["file"], f["line"]))
    sites = 0
    for s in ctx["sources"]:
        for n in ast.walk(s.tree):
            if isinstance(n, (ast.Attribute, ast.Subscript)) and isinstance(n.value, ast.Call):
                fn = n.value.func
                nm = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else None)
                if nm in mixed:
                    sites += 1
                    rows.append(["Unchecked use of result", nm + "()", "Result is used directly and may be None", s.rel, n.lineno]); links.append(C.link(s.rel, n.lineno))
    if not rows:
        return "Null Reference Analyzer", "No risky patterns", [C.notice("ok", "No function with mixed return values was found.")]
    return "Null Reference Analyzer", "%d function(s) may return None, %d unchecked use(s)" % (len(mixed), sites), [C.table(["Finding", "Name", "Detail", "File", "Line"], rows[:ctx["limit"]], links[:ctx["limit"]]),
            C.notice("info", "Matches by function name only; two functions with the same name are treated as one.")]


def cmd_exceptions(ctx):
    raised, caught = collections.Counter(), collections.Counter()
    flags, links = [], []
    for s in ctx["sources"]:
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Raise) and n.exc is not None:
                e = n.exc.func if isinstance(n.exc, ast.Call) else n.exc
                raised[C.dotted(e) or "?"] += 1
            elif isinstance(n, ast.ExceptHandler):
                types = []
                if n.type is None:
                    types = ["(bare)"]
                elif isinstance(n.type, ast.Tuple):
                    types = [C.dotted(x) or "?" for x in n.type.elts]
                else:
                    types = [C.dotted(n.type) or "?"]
                for t in types:
                    caught[t] += 1
                if any(t in ("(bare)", "Exception", "BaseException") for t in types):
                    flags.append(["Broad handler", ", ".join(types), s.rel, n.lineno]); links.append(C.link(s.rel, n.lineno))
                for x in ast.walk(ast.Module(body=n.body, type_ignores=[])):
                    if isinstance(x, ast.Raise) and x.exc is not None and x.cause is None and not isinstance(x.exc, ast.Name):
                        flags.append(["Raise inside except without 'from'", "Use 'raise NewError(...) from err' to keep the cause", s.rel, x.lineno]); links.append(C.link(s.rel, x.lineno)); break
    rows = [[t, raised.get(t, 0), caught.get(t, 0)] for t in sorted(set(raised) | set(caught), key=lambda k: -(raised.get(k, 0) + caught.get(k, 0)))]
    blocks = [C.table(["Exception", "Raised", "Caught"], rows)] if rows else [C.notice("info", "No raise or except statements found.")]
    if flags:
        blocks.append(C.table(["Pattern", "Detail", "File", "Line"], flags[:ctx["limit"]], links[:ctx["limit"]]))
    return "Exception Analyzer", "%d exception types, %d pattern(s) to review" % (len(rows), len(flags)), blocks


def cmd_memory(ctx):
    rows, links = [], []
    for s in ctx["sources"]:
        containers = set()
        for st in s.tree.body:
            if isinstance(st, ast.Assign) and isinstance(st.value, (ast.List, ast.Dict, ast.Set)) or (isinstance(st, ast.Assign) and isinstance(st.value, ast.Call) and C.dotted(st.value.func) in ("list", "dict", "set", "defaultdict", "collections.defaultdict", "deque", "collections.deque", "OrderedDict")):
                for t in st.targets:
                    if isinstance(t, ast.Name):
                        containers.add(t.id)
        for n in ast.walk(s.tree):
            if isinstance(n, FUNC):
                local = {x.id for x in ast.walk(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)} | {a.arg for a in n.args.args}
                for x in ast.walk(n):
                    if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr in ("append", "add", "extend", "update", "setdefault", "insert") and isinstance(x.func.value, ast.Name) and x.func.value.id in containers and x.func.value.id not in local:
                        rows.append(["Module-level container grows", "%s.%s() inside %s(): it is never cleared by this code" % (x.func.value.id, x.func.attr, n.name), s.rel, x.lineno]); links.append(C.link(s.rel, x.lineno)); break
                for d in n.decorator_list:
                    dn = C.dotted(d.func if isinstance(d, ast.Call) else d) or ""
                    if dn.endswith("cache") and not dn.endswith("lru_cache") or (dn.endswith("lru_cache") and isinstance(d, ast.Call) and any(k.arg == "maxsize" and isinstance(k.value, ast.Constant) and k.value.value is None for k in d.keywords)):
                        rows.append(["Unbounded cache", "@%s on %s() keeps every result alive" % (dn, n.name), s.rel, n.lineno]); links.append(C.link(s.rel, n.lineno))
            elif isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and C.dotted(n.value.func) == "open":
                rows.append(["File opened without 'with'", "Use 'with open(...)' so it is always closed", s.rel, n.lineno]); links.append(C.link(s.rel, n.lineno))
    if not rows:
        return "Memory Leak Detector", "No static leak patterns", [C.notice("ok", "No growing global containers, unbounded caches or leaked file handles found. Use 'Memory Profiler' to measure real usage.")]
    return "Memory Leak Detector", "%d pattern(s) to review" % len(rows), [C.table(["Pattern", "Detail", "File", "Line"], rows[:ctx["limit"]], links[:ctx["limit"]]),
            C.notice("info", "Static heuristics only. Confirm with the Memory Profiler.")]


COMMANDS = {"syntax": cmd_syntax, "imports": cmd_imports, "undefined": cmd_undefined, "loops": cmd_loops, "nullref": cmd_nullref, "exceptions": cmd_exceptions, "memory": cmd_memory}


def main():
    sys.setrecursionlimit(10000)
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=sorted(list(COMMANDS) + ["traceback"]))
    ap.add_argument("--root", required=True)
    ap.add_argument("--exclude", default="")
    ap.add_argument("--limit", type=int, default=1500)
    ap.add_argument("--text-file", default="")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    if a.command == "traceback":
        cmd_traceback(a, root)
        return
    exclude = C.parse_exclude(a.exclude)
    sources, errors = C.load_sources(root, exclude)
    if not sources and not errors:
        C.emit("No Python files", "No .py files found", [C.notice("warn", "No Python files were found in the workspace.")])
        return
    ctx = {"root": root, "exclude": exclude, "sources": sources, "errors": errors, "functions": A.collect_functions(sources), "limit": a.limit}
    res = COMMANDS[a.command](ctx)
    C.emit(res[0], res[1], res[2], **(res[3] if len(res) > 3 else {}))


if __name__ == "__main__":
    main()
