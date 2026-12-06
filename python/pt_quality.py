#!/usr/bin/env python3
"""Code quality helpers for Python Tools (standard library only, Python 3.8+)."""
import argparse
import ast
import io
import os
import re
import sys
import tokenize

import pt_common as C
import pt_analyzer as A

FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
SNAKE = re.compile(r"^_{0,2}[a-z][a-z0-9_]*_{0,2}$")
PASCAL = re.compile(r"^_{0,2}[A-Z][A-Za-z0-9]*$")
ALLOWED_CAMEL = {"setUp", "tearDown", "setUpClass", "tearDownClass", "setUpModule", "tearDownModule", "asyncSetUp", "asyncTearDown", "maxDiff", "longMessage"}


def to_snake(name):
    s = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s).lower()


def to_pascal(name):
    return "".join(p[:1].upper() + p[1:] for p in re.split(r"_+", name) if p)


def unparse(node):
    try:
        return ast.unparse(node)  # Python 3.9+
    except Exception:
        return None


# ---------------------------------------------------------------- PEP 8 subset
def cmd_pep8(ctx):
    rows, links = [], []
    maxlen = ctx["max_line"]
    for s in ctx["sources"]:
        def add(code, line, msg):
            rows.append([code, msg, s.rel, line])
            links.append(C.link(s.rel, line))
        text = s.text
        if text and not text.endswith("\n"):
            add("W292", len(s.lines), "No newline at end of file")
        if text.endswith("\n\n"):
            add("W391", len(s.lines), "Blank line at end of file")
        for i, ln in enumerate(s.lines, 1):
            if len(ln) > maxlen:
                add("E501", i, "Line is %d characters (limit %d)" % (len(ln), maxlen))
            if ln != ln.rstrip():
                add("W291", i, "Trailing whitespace")
            if re.match(r"^\s*\t", ln):
                add("W191", i, "Indentation contains a tab")
        try:
            for tok in tokenize.generate_tokens(io.StringIO(text).readline):
                if tok.type == tokenize.OP and tok.string == ";":
                    add("E702", tok.start[0], "Multiple statements on one line (semicolon)")
        except (tokenize.TokenError, IndentationError):
            pass
        for st in s.tree.body:
            if isinstance(st, FUNC + (ast.ClassDef,)):
                first = min([st.lineno] + [d.lineno for d in st.decorator_list])
                idx = first - 2
                while idx >= 0 and s.lines[idx].lstrip().startswith("#"):
                    idx -= 1
                blanks = 0
                while idx >= 0 and not s.lines[idx].strip():
                    blanks += 1
                    idx -= 1
                if idx >= 0 and blanks < 2:
                    add("E302", first, "Expected 2 blank lines before top-level definition, found %d" % blanks)
    rows.sort(key=lambda r: (r[2], r[3]))
    rows, links = rows[:ctx["limit"]], links[:ctx["limit"]]
    if not rows:
        return "PEP 8 Compliance Checker", "No issues found", [C.notice("ok", "No problems found by the built-in subset of PEP 8 checks.")]
    return "PEP 8 Compliance Checker", "%d issue(s)" % len(rows), [C.table(["Code", "Message", "File", "Line"], rows, links),
            C.notice("info", "Built-in subset (line length, whitespace, tabs, semicolons, blank lines, EOF). Use 'Ruff Lint' for the complete rule set.")]


# ---------------------------------------------------------------- naming
def cmd_naming(ctx):
    rows, links = [], []
    for s in ctx["sources"]:
        base = os.path.splitext(os.path.basename(s.rel))[0]
        if not SNAKE.match(base) and base != "__init__":
            rows.append(["module", base, to_snake(base), s.rel, 1]); links.append(C.link(s.rel, 1))
        for node in ast.walk(s.tree):
            if isinstance(node, FUNC):
                if not SNAKE.match(node.name) and node.name not in ALLOWED_CAMEL:
                    rows.append(["function", node.name, to_snake(node.name), s.rel, node.lineno]); links.append(C.link(s.rel, node.lineno))
                a = node.args
                for arg in list(getattr(a, "posonlyargs", [])) + a.args + a.kwonlyargs:
                    if arg.arg not in ("self", "cls") and not SNAKE.match(arg.arg):
                        rows.append(["argument", arg.arg, to_snake(arg.arg), s.rel, node.lineno]); links.append(C.link(s.rel, node.lineno))
            elif isinstance(node, ast.ClassDef) and not PASCAL.match(node.name):
                rows.append(["class", node.name, to_pascal(node.name), s.rel, node.lineno]); links.append(C.link(s.rel, node.lineno))
    if not rows:
        return "Naming Convention Checker", "All names follow PEP 8", [C.notice("ok", "Functions, arguments, classes and modules follow PEP 8 naming.")]
    return "Naming Convention Checker", "%d naming issue(s)" % len(rows), [C.table(["Kind", "Name", "Suggested", "File", "Line"], rows[:ctx["limit"]], links[:ctx["limit"]])]


# ---------------------------------------------------------------- docstrings
def doc_params(doc):
    m = re.search(r"(?im)^\s*(Args|Arguments|Parameters)\s*:?\s*\n((?:\s+.*\n?|\n)+)", doc + "\n")
    if not m:
        return None
    names = set()
    for ln in m.group(2).splitlines():
        mm = re.match(r"^\s{2,}\*{0,2}([A-Za-z_][A-Za-z0-9_]*)\s*(\(.*?\))?\s*:", ln) or re.match(r"^\s*\*{0,2}([A-Za-z_][A-Za-z0-9_]*)\s*:\s*\S*$", ln)
        if mm:
            names.add(mm.group(1))
    return names


def public_items(s):
    for node, q, cls in A.iter_defs(s.tree):
        if "<locals>" in q or node.name.startswith("_"):
            continue
        yield node, q, cls


def cmd_docstrings(ctx):
    rows, links = [], []
    total = documented = 0
    for s in ctx["sources"]:
        if os.path.basename(s.rel) != "__init__.py":
            total += 1
            if ast.get_docstring(s.tree):
                documented += 1
            else:
                rows.append(["Missing", "module", s.rel, "Module has no docstring", s.rel, 1]); links.append(C.link(s.rel, 1))
        for node, q, cls in public_items(s):
            total += 1
            doc = ast.get_docstring(node)
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            if not doc:
                rows.append(["Missing", kind, q, "No docstring", s.rel, node.lineno]); links.append(C.link(s.rel, node.lineno))
                continue
            documented += 1
            if isinstance(node, FUNC):
                documented_params = doc_params(doc)
                if documented_params is not None:
                    params = [p.lstrip("*") for p in A.params_of(node, cls is not None)]
                    missing = [p for p in params if p not in documented_params]
                    extra = [p for p in documented_params if p not in params]
                    if missing:
                        rows.append(["Invalid", kind, q, "Args section is missing: " + ", ".join(missing), s.rel, node.lineno]); links.append(C.link(s.rel, node.lineno))
                    if extra:
                        rows.append(["Invalid", kind, q, "Args section documents unknown: " + ", ".join(extra), s.rel, node.lineno]); links.append(C.link(s.rel, node.lineno))
    pct = int(round(100.0 * documented / total)) if total else 100
    blocks = [C.stats([("Documented", "%d/%d" % (documented, total), None), ("Coverage", "%d%%" % pct, "ok" if pct >= 80 else ("warn" if pct >= 50 else "bad")), ("Issues", len(rows), "ok" if not rows else "warn")])]
    blocks.append(C.table(["Status", "Kind", "Name", "Problem", "File", "Line"], rows[:ctx["limit"]], links[:ctx["limit"]]) if rows else C.notice("ok", "Every public item is documented and consistent."))
    return "Docstring Validator", "%d%% documented, %d issue(s)" % (pct, len(rows)), blocks


# ---------------------------------------------------------------- type hints
def infer_param(default):
    if isinstance(default, ast.Constant):
        v = default.value
        for t, n in ((bool, "bool"), (int, "int"), (float, "float"), (str, "str"), (bytes, "bytes")):
            if isinstance(v, t):
                return n
    if isinstance(default, ast.List):
        return "list"
    if isinstance(default, ast.Dict):
        return "dict"
    return None


def infer_return(node):
    values = [n for n in ast.walk(node) if isinstance(n, ast.Return)]
    if not any(r.value is not None and not (isinstance(r.value, ast.Constant) and r.value.value is None) for r in values):
        return "None"
    kinds = set()
    for r in values:
        v = r.value
        if isinstance(v, ast.Constant):
            kinds.add(type(v.value).__name__ if v.value is not None else "None")
        elif isinstance(v, ast.JoinedStr):
            kinds.add("str")
        elif isinstance(v, (ast.Compare, ast.BoolOp)) or (isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.Not)):
            kinds.add("bool")
        elif isinstance(v, ast.List):
            kinds.add("list")
        elif isinstance(v, ast.Dict):
            kinds.add("dict")
        else:
            return None
    kinds.discard("NoneType")
    return kinds.pop() if len(kinds) == 1 else None


def cmd_typehints(ctx):
    rows, links = [], []
    total = annotated = 0
    for f in ctx["functions"]:
        node = f["node"]
        a = node.args
        args = list(getattr(a, "posonlyargs", [])) + a.args + a.kwonlyargs
        if f["cls"] is not None and args and args[0].arg in ("self", "cls"):
            args = args[1:]
        defaults = {}
        pos = list(getattr(a, "posonlyargs", [])) + a.args
        for arg, d in zip(pos[len(pos) - len(a.defaults):], a.defaults):
            defaults[arg.arg] = d
        for arg, d in zip(a.kwonlyargs, a.kw_defaults):
            if d is not None:
                defaults[arg.arg] = d
        missing = [x for x in args if x.annotation is None]
        total += len(args) + 1
        annotated += (len(args) - len(missing)) + (1 if node.returns is not None else 0)
        need_ret = node.returns is None and node.name != "__init__"
        if missing or need_ret:
            sug = []
            for x in missing:
                t = infer_param(defaults.get(x.arg))
                sug.append("%s: %s" % (x.arg, t or "?"))
            ret = infer_return(node) if need_ret else None
            rows.append([f["name"], ", ".join(sug) or "-", ("-> " + ret) if ret else ("-> ?" if need_ret else "-"), f["file"], f["line"]])
            links.append(C.link(f["file"], f["line"]))
    pct = int(round(100.0 * annotated / total)) if total else 100
    blocks = [C.stats([("Annotated", "%d%%" % pct, "ok" if pct >= 80 else ("warn" if pct >= 40 else "bad")), ("Functions needing hints", len(rows), None)])]
    blocks.append(C.table(["Function", "Parameters to annotate", "Return", "File", "Line"], rows[:ctx["limit"]], links[:ctx["limit"]]) if rows else C.notice("ok", "All functions are fully annotated."))
    blocks.append(C.notice("info", "Suggestions come from default values and return statements. '?' means it cannot be inferred safely. Nothing is changed automatically."))
    return "Type Hint Generator", "%d%% of parameters and returns annotated" % pct, blocks


# ---------------------------------------------------------------- modernizer
REMOVED = {"distutils": "3.12", "imp": "3.12", "asyncore": "3.12", "asynchat": "3.12", "smtpd": "3.12", "cgi": "3.13", "cgitb": "3.13", "crypt": "3.13", "telnetlib": "3.13",
           "pipes": "3.13", "imghdr": "3.13", "sndhdr": "3.13", "nntplib": "3.13", "audioop": "3.13", "aifc": "3.13", "chunk": "3.13", "msilib": "3.13", "xdrlib": "3.13", "uu": "3.13", "spwd": "3.13", "sunau": "3.13", "ossaudiodev": "3.13", "mailcap": "3.13", "nis": "3.13", "lib2to3": "3.13"}
TYPING_OLD = {"List": "list", "Dict": "dict", "Set": "set", "FrozenSet": "frozenset", "Tuple": "tuple", "Type": "type", "Deque": "collections.deque", "DefaultDict": "collections.defaultdict"}


def cmd_modernize(ctx):
    rows, links = [], []
    for s in ctx["sources"]:
        def add(level, what, hint, line):
            rows.append([level, what, hint, s.rel, line]); links.append(C.link(s.rel, line))
        ospath = 0
        for n in ast.walk(s.tree):
            if isinstance(n, ast.ClassDef) and any(isinstance(b, ast.Name) and b.id == "object" for b in n.bases):
                add("low", "class %s(object)" % n.name, "Drop the explicit 'object' base (Python 3).", n.lineno)
            elif isinstance(n, ast.Call):
                name = C.dotted(n.func) or ""
                if name == "super" and len(n.args) == 2:
                    add("low", "super(Class, self)", "Use super() without arguments.", n.lineno)
                elif isinstance(n.func, ast.Attribute) and n.func.attr == "format" and isinstance(n.func.value, ast.Constant) and isinstance(n.func.value.value, str):
                    add("low", "str.format()", "Consider an f-string.", n.lineno)
                elif name in ("datetime.utcnow", "datetime.datetime.utcnow", "datetime.utcfromtimestamp", "datetime.datetime.utcfromtimestamp"):
                    add("medium", name + "()", "Deprecated in Python 3.12. Use datetime.now(timezone.utc).", n.lineno)
                elif name.startswith("os.path."):
                    ospath += 1
                elif name == "open" and n.args and not any(k.arg == "encoding" for k in n.keywords):
                    mode = n.args[1].value if len(n.args) > 1 and isinstance(n.args[1], ast.Constant) else next((k.value.value for k in n.keywords if k.arg == "mode" and isinstance(k.value, ast.Constant)), "r")
                    if isinstance(mode, str) and "b" not in mode:
                        add("low", "open() without encoding", "Pass encoding='utf-8' to avoid platform-dependent behaviour.", n.lineno)
            elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod) and isinstance(n.left, ast.Constant) and isinstance(n.left.value, str) and "%" in n.left.value:
                add("low", "'%' string formatting", "Consider an f-string.", n.lineno)
            elif isinstance(n, ast.ImportFrom) and n.module == "typing":
                for al in n.names:
                    if al.name in TYPING_OLD:
                        add("low", "typing.%s" % al.name, "Use built-in '%s' (Python 3.9+)." % TYPING_OLD[al.name], n.lineno)
                    elif al.name in ("Optional", "Union"):
                        add("low", "typing.%s" % al.name, "Use 'X | Y' syntax (Python 3.10+).", n.lineno)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""]
                for m in mods:
                    top = m.split(".")[0]
                    if top in REMOVED:
                        add("high", "import %s" % top, "Module removed in Python %s. Find a replacement." % REMOVED[top], n.lineno)
        if ospath >= 5:
            add("info", "os.path (%d calls)" % ospath, "pathlib.Path is usually clearer.", 1)
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    idx = sorted(range(len(rows)), key=lambda i: (order[rows[i][0]], rows[i][3], rows[i][4]))
    rows, links = [rows[i] for i in idx], [links[i] for i in idx]
    if not rows:
        return "Code Modernizer", "Nothing to modernize", [C.notice("ok", "No legacy patterns found.")]
    return "Code Modernizer", "%d suggestion(s)" % len(rows), [C.table(["Level", "Pattern", "Suggestion", "File", "Line"], rows[:ctx["limit"]], links[:ctx["limit"]])]


def cmd_minversion(ctx):
    feats = []  # (version tuple, text, rel, line)
    for s in ctx["sources"]:
        annots = set()
        for n in ast.walk(s.tree):
            if isinstance(n, FUNC):
                for a in list(getattr(n.args, "posonlyargs", [])) + n.args.args + n.args.kwonlyargs + [n.args.vararg, n.args.kwarg]:
                    if a is not None and a.annotation is not None:
                        annots.add(id(a.annotation))
                if n.returns is not None:
                    annots.add(id(n.returns))
                if getattr(n, "type_params", None):
                    feats.append(((3, 12), "Generic function syntax def f[T]", s.rel, n.lineno))
                if getattr(n.args, "posonlyargs", None):
                    feats.append(((3, 8), "Positional-only parameters (/)", s.rel, n.lineno))
            elif isinstance(n, ast.AnnAssign):
                annots.add(id(n.annotation))
        future_ann = any(isinstance(n, ast.ImportFrom) and n.module == "__future__" and any(a.name == "annotations" for a in n.names) for n in s.tree.body)
        for n in ast.walk(s.tree):
            if isinstance(n, ast.NamedExpr):
                feats.append(((3, 8), "Walrus operator :=", s.rel, n.lineno))
            elif n.__class__.__name__ == "Match":
                feats.append(((3, 10), "match statement", s.rel, n.lineno))
            elif n.__class__.__name__ == "TryStar":
                feats.append(((3, 11), "except* (exception groups)", s.rel, n.lineno))
            elif n.__class__.__name__ == "TypeAlias":
                feats.append(((3, 12), "type statement", s.rel, n.lineno))
            elif isinstance(n, ast.JoinedStr):
                feats.append(((3, 6), "f-strings", s.rel, n.lineno))
            elif isinstance(n, ast.Attribute) and n.attr in ("removeprefix", "removesuffix"):
                feats.append(((3, 9), "str.%s()" % n.attr, s.rel, n.lineno))
            elif isinstance(n, ast.Call):
                name = C.dotted(n.func) or ""
                if name in ("itertools.pairwise", "pairwise"):
                    feats.append(((3, 10), "itertools.pairwise", s.rel, n.lineno))
                elif name == "zip" and any(k.arg == "strict" for k in n.keywords):
                    feats.append(((3, 10), "zip(strict=...)", s.rel, n.lineno))
                elif name in ("functools.cache", "cache"):
                    feats.append(((3, 9), "functools.cache", s.rel, n.lineno))
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""]
                for m in mods:
                    top = m.split(".")[0]
                    for mod, ver in (("zoneinfo", (3, 9)), ("tomllib", (3, 11)), ("dataclasses", (3, 7)), ("graphlib", (3, 9))):
                        if top == mod:
                            feats.append((ver, "import %s" % mod, s.rel, n.lineno))
        for n in ast.walk(s.tree):
            if id(n) in annots and not future_ann:
                for c in ast.walk(n):
                    if isinstance(c, ast.BinOp) and isinstance(c.op, ast.BitOr):
                        feats.append(((3, 10), "X | Y in annotations", s.rel, c.lineno)); break
                    if isinstance(c, ast.Subscript) and isinstance(c.value, ast.Name) and c.value.id in ("list", "dict", "set", "tuple", "frozenset", "type"):
                        feats.append(((3, 9), "Built-in generics (list[int])", s.rel, c.lineno)); break
    if not feats:
        return "Python Version Compatibility Checker", "No version-specific features detected", [C.notice("info", "No syntax needing newer than Python 3.5 was detected. Your code probably runs on any 3.x.")]
    minv = max(f[0] for f in feats)
    agg = {}
    for v, text, rel, line in feats:
        key = (v, text)
        agg.setdefault(key, [0, rel, line])
        agg[key][0] += 1
    rows = [["%d.%d" % k[0], k[1], v[0], v[1], v[2]] for k, v in sorted(agg.items(), key=lambda kv: (-kv[0][0][0], -kv[0][0][1], kv[0][1]))]
    links = [C.link(r[3], r[4]) for r in rows]
    return "Python Version Compatibility Checker", "Code needs Python %d.%d or newer" % minv, [
        C.stats([("Minimum Python", "%d.%d" % minv, "info")]), C.table(["Needs", "Feature", "Uses", "First seen in", "Line"], rows, links),
        C.notice("info", "Estimated from syntax and a list of well-known APIs. Third-party packages may require newer versions.")]


# ---------------------------------------------------------------- auto-fix edits (applied by the extension)
def guess_summary(name):
    words = [w for w in name.strip("_").split("_") if w]
    if not words:
        return "Describe this."
    first = words[0]
    verb = {"get": "Get", "set": "Set", "is": "Check whether", "has": "Check whether it has", "make": "Make", "build": "Build", "load": "Load", "save": "Save", "read": "Read", "write": "Write", "parse": "Parse", "run": "Run", "create": "Create", "update": "Update", "delete": "Delete", "find": "Find", "add": "Add", "remove": "Remove", "check": "Check", "init": "Initialize", "to": "Convert to", "from": "Create from"}.get(first)
    rest = " ".join(words[1:])
    text = ("%s %s" % (verb, rest) if verb else " ".join(words)).strip()
    return text[:1].upper() + text[1:] + "."


def cmd_docstring_edits(ctx):
    path = os.path.abspath(ctx["file"])
    src = next((s for s in ctx["all_sources"] if os.path.abspath(s.path) == path), None)
    if src is None:
        C.fail("Could not parse the file (it may contain syntax errors).")
    edits = []
    for node, q, cls in A.iter_defs(src.tree):
        if isinstance(node, ast.ClassDef):
            if node.name.startswith("_") or ast.get_docstring(node) or not node.body:
                continue
            first = node.body[0]
            text = '"""%s"""\n' % ("Describe %s." % node.name)
        else:
            if node.name.startswith("_") or ast.get_docstring(node) or not node.body:
                continue
            first = node.body[0]
            params = A.params_of(node, cls is not None)
            has_ret = any(isinstance(r, ast.Return) and r.value is not None for r in ast.walk(node))
            lines = [guess_summary(node.name), ""]
            if params:
                lines.append("Args:")
                lines += ["    %s: Describe %s." % (p.lstrip("*"), p.lstrip("*")) for p in params]
                lines.append("")
            if has_ret:
                lines += ["Returns:", "    Describe the return value.", ""]
            while lines and lines[-1] == "":
                lines.pop()
            text = '"""' + lines[0] + ("\n" + "\n".join(lines[1:]) + "\n" if len(lines) > 1 else "") + '"""\n'
        if src.lines[first.lineno - 1][:first.col_offset].strip():
            continue
        indent = " " * first.col_offset
        body = "\n".join((indent + ln) if ln.strip() else "" for ln in text.rstrip("\n").split("\n")) + "\n"
        edits.append({"line": first.lineno - 1, "text": body})
    if not edits:
        C.emit("Docstring Generator", "Nothing to add", [C.notice("ok", "Every public function and class in this file already has a docstring.")], edits=[])
        return
    C.emit("Docstring Generator", "%d docstring(s) ready" % len(edits), [C.notice("info", "Stubs use Google style. Replace each 'Describe ...' with real text.")], edits=edits)


def cmd_unused_edits(ctx):
    path = os.path.abspath(ctx["file"])
    src = next((s for s in ctx["all_sources"] if os.path.abspath(s.path) == path), None)
    if src is None:
        C.fail("Could not parse the file (it may contain syntax errors).")
    unused = A.collect_unused_imports([src])
    names_by_line = {}
    for u in unused:
        names_by_line.setdefault(u["line"], set()).add(u["name"])
    edits, manual = [], []
    for n in ast.walk(src.tree):
        if isinstance(n, (ast.Import, ast.ImportFrom)) and n.lineno in names_by_line:
            dead = names_by_line[n.lineno]
            bound = [(a.asname or a.name.split(".")[0], a) for a in n.names]
            keep = [a for b, a in bound if b not in dead]
            start, end = n.lineno - 1, (getattr(n, "end_lineno", n.lineno))
            if ";" in src.lines[start]:
                manual.append(n.lineno); continue
            if not keep:
                edits.append({"startLine": start, "endLine": end, "text": ""})
            elif n.lineno == getattr(n, "end_lineno", n.lineno):
                indent = src.lines[start][:n.col_offset]
                parts = [a.name + (" as " + a.asname if a.asname else "") for a in keep]
                stmt = ("from %s%s import %s" % ("." * n.level, n.module or "", ", ".join(parts))) if isinstance(n, ast.ImportFrom) else "import " + ", ".join(parts)
                edits.append({"startLine": start, "endLine": end, "text": indent + stmt + "\n"})
            else:
                manual.append(n.lineno)
    if edits:
        lines = src.text.splitlines(True)
        for e in sorted(edits, key=lambda x: -x["startLine"]):
            lines[e["startLine"]:e["endLine"]] = [e["text"]] if e["text"] else []
        try:
            ast.parse("".join(lines))
        except SyntaxError:
            C.emit("Unused Code Remover", "Not applied", [C.notice("warn", "Removing these imports would leave an empty block. Remove them manually.")], edits=[])
            return
    blocks = [C.notice("ok" if edits else "info", "%d import statement(s) will be edited." % len(edits))]
    if manual:
        blocks.append(C.notice("warn", "Edit manually (multi-line or combined statements) at line(s): " + ", ".join(str(m) for m in manual)))
    C.emit("Unused Code Remover", "%d import statement(s) to clean" % len(edits), blocks, edits=edits)


COMMANDS = {"pep8": cmd_pep8, "naming": cmd_naming, "docstrings": cmd_docstrings, "typehints": cmd_typehints, "modernize": cmd_modernize, "minversion": cmd_minversion}


def main():
    sys.setrecursionlimit(10000)
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=sorted(list(COMMANDS) + ["docstring-edits", "unused-edits"]))
    ap.add_argument("--root", required=True)
    ap.add_argument("--exclude", default="")
    ap.add_argument("--limit", type=int, default=1500)
    ap.add_argument("--max-line", type=int, default=100)
    ap.add_argument("--file", default="")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    sources, errors = C.load_sources(root, C.parse_exclude(a.exclude))
    if a.file and a.command.endswith("-edits"):
        text_src = None
        try:
            text = C.read_text(a.file)
            text_src = C.Source(root, os.path.abspath(a.file), text, ast.parse(text))
        except (SyntaxError, OSError, ValueError):
            C.fail("The file has syntax errors or cannot be read.")
        ctx = {"all_sources": [text_src], "file": a.file}
        (cmd_docstring_edits if a.command == "docstring-edits" else cmd_unused_edits)(ctx)
        return
    if not sources:
        C.emit("No Python files", "No .py files found", [C.notice("warn", "No Python files were found in the workspace.")])
        return
    ctx = {"sources": sources, "functions": A.collect_functions(sources), "limit": a.limit, "max_line": a.max_line}
    res = COMMANDS[a.command](ctx)
    C.emit(res[0], res[1], res[2])


if __name__ == "__main__":
    main()
