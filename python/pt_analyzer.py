#!/usr/bin/env python3
"""Static analysis engine for Python Tools. Standard library only (Python 3.8+).

Usage: pt_analyzer.py <command> --root <dir> [--exclude a,b] [--limit N] [--min-cc N]
Prints a single JSON document to stdout.
"""
import argparse
import ast
import builtins
import collections
import hashlib
import os
import re
import sys

import pt_common as C

FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
NEST = tuple(getattr(ast, n) for n in ("If", "For", "AsyncFor", "While", "Try", "TryStar", "With", "AsyncWith") if hasattr(ast, n))
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
BUILTIN_NAMES = set(dir(builtins)) - {"__name__", "__doc__", "__file__", "__builtins__", "__spec__", "__package__", "__loader__", "copyright", "credits", "license", "exit", "quit"}


# ------------------------------------------------------------------ AST helpers
def is_stmt_like(n):
    return isinstance(n, (ast.stmt, ast.ExceptHandler)) or n.__class__.__name__ == "match_case"


def iter_defs(tree):
    """Yield (node, qualname, enclosing_class) for every function and class."""
    def visit(node, prefix, cls):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, FUNC):
                q = prefix + child.name
                yield child, q, cls
                for x in visit(child, q + ".<locals>.", None):
                    yield x
            elif isinstance(child, ast.ClassDef):
                q = prefix + child.name
                yield child, q, cls
                for x in visit(child, q + ".", child):
                    yield x
            elif is_stmt_like(child):
                for x in visit(child, prefix, cls):
                    yield x
    return visit(tree, "", None)


def complexity(fn):
    total = 1
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        n = stack.pop()
        if isinstance(n, FUNC + (ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(n, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler)):
            total += 1
        elif isinstance(n, ast.BoolOp):
            total += len(n.values) - 1
        elif isinstance(n, ast.comprehension):
            total += 1 + len(n.ifs)
        elif n.__class__.__name__ == "match_case":
            total += 1
        stack.extend(ast.iter_child_nodes(n))
    return total


def grade(cc):
    for limit, letter in ((5, "A"), (10, "B"), (20, "C"), (30, "D"), (40, "E")):
        if cc <= limit:
            return letter
    return "F"


def max_depth(node, depth=0):
    best = depth
    for ch in ast.iter_child_nodes(node):
        if isinstance(ch, FUNC + (ast.ClassDef, ast.Lambda)):
            continue
        elif_chain = isinstance(node, ast.If) and isinstance(ch, ast.If) and len(node.orelse) == 1 and node.orelse[0] is ch
        nd = depth + 1 if (isinstance(ch, NEST) and not elif_chain) else depth
        best = max(best, max_depth(ch, nd))
    return best


def params_of(fn, is_method):
    a = fn.args
    names = [x.arg for x in getattr(a, "posonlyargs", [])] + [x.arg for x in a.args] + [x.arg for x in a.kwonlyargs]
    if a.vararg:
        names.append("*" + a.vararg.arg)
    if a.kwarg:
        names.append("**" + a.kwarg.arg)
    if is_method and names and names[0] in ("self", "cls"):
        names = names[1:]
    return names


def fn_lines(node):
    return (getattr(node, "end_lineno", node.lineno) or node.lineno) - node.lineno + 1


def collect_functions(sources):
    rows = []
    for s in sources:
        for node, q, cls in iter_defs(s.tree):
            if isinstance(node, FUNC):
                rows.append({
                    "file": s.rel, "line": node.lineno, "name": q, "params": params_of(node, cls is not None),
                    "lines": fn_lines(node), "cc": complexity(node), "doc": bool(ast.get_docstring(node)),
                    "async": isinstance(node, ast.AsyncFunctionDef), "decorators": len(node.decorator_list),
                    "depth": max_depth(node), "returns": sum(isinstance(x, ast.Return) for x in ast.walk(node)),
                    "node": node, "cls": cls, "src": s,
                })
    return rows


def count_lines(sources):
    code = blank = comment = 0
    for s in sources:
        for ln in s.lines:
            t = ln.strip()
            if not t:
                blank += 1
            elif t.startswith("#"):
                comment += 1
            else:
                code += 1
    return code + blank + comment, code, blank, comment


def cap(rows, links, limit):
    if len(rows) > limit:
        return rows[:limit], links[:limit], True
    return rows, links, False


# ------------------------------------------------------------------ unused imports
def annotation_words(tree):
    words = set()
    for n in ast.walk(tree):
        anns = []
        if isinstance(n, FUNC):
            anns.append(n.returns)
            a = n.args
            anns += [x.annotation for x in getattr(a, "posonlyargs", []) + a.args + a.kwonlyargs]
            anns += [a.vararg.annotation if a.vararg else None, a.kwarg.annotation if a.kwarg else None]
        elif isinstance(n, ast.AnnAssign):
            anns.append(n.annotation)
        for ann in anns:
            if ann is None:
                continue
            for c in ast.walk(ann):
                if isinstance(c, ast.Constant) and isinstance(c.value, str):
                    words.update(re.findall(r"[A-Za-z_][A-Za-z_0-9]*", c.value))
    return words


def collect_unused_imports(sources):
    found = []
    for s in sources:
        if os.path.basename(s.rel) == "__init__.py":
            continue
        used = set()
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Name):
                used.add(n.id)
        used |= annotation_words(s.tree)
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Assign):
                for t in n.targets:
                    if isinstance(t, ast.Name) and t.id == "__all__" and isinstance(n.value, (ast.List, ast.Tuple)):
                        used.update(e.value for e in n.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str))
        guarded = set()
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Try):
                for st in n.body:
                    for x in ast.walk(st):
                        if isinstance(x, (ast.Import, ast.ImportFrom)):
                            guarded.add(id(x))
        for n in ast.walk(s.tree):
            if not isinstance(n, (ast.Import, ast.ImportFrom)) or id(n) in guarded:
                continue
            if isinstance(n, ast.ImportFrom) and (n.module == "__future__" or any(a.name == "*" for a in n.names)):
                continue
            line = s.lines[n.lineno - 1] if n.lineno - 1 < len(s.lines) else ""
            if "noqa" in line:
                continue
            for a in n.names:
                bound = a.asname or a.name.split(".")[0]
                if bound not in used:
                    shown = ("from %s%s import %s" % ("." * getattr(n, "level", 0), n.module or "", a.name)) if isinstance(n, ast.ImportFrom) else "import " + a.name
                    if a.asname:
                        shown += " as " + a.asname
                    found.append({"file": s.rel, "line": n.lineno, "stmt": shown, "name": bound})
    return found


# ------------------------------------------------------------------ dead code
def collect_dead_code(sources):
    refs = set()
    for s in sources:
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                refs.add(n.id)
            elif isinstance(n, ast.Attribute):
                refs.add(n.attr)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    refs.update(a.name.split("."))
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) < 80 and re.match(r"^[A-Za-z_][A-Za-z_0-9.]*$", n.value):
                refs.update(n.value.split("."))
    dead = []
    for s in sources:
        is_test = "test" in os.path.basename(s.rel).lower()
        for node, q, cls in iter_defs(s.tree):
            name = node.name
            if name.startswith("__") or name in refs or name in ("main", "setup", "setUp", "tearDown", "run"):
                continue
            if node.decorator_list or is_test or name.startswith("test"):
                continue
            if cls is not None and (cls.bases or cls.decorator_list):
                continue
            if "<locals>" in q:
                continue
            dead.append({"file": s.rel, "line": node.lineno, "kind": "class" if isinstance(node, ast.ClassDef) else ("method" if cls else "function"), "name": q})
    return dead


def collect_unreachable(sources):
    out = []
    for s in sources:
        for n in ast.walk(s.tree):
            for field in ("body", "orelse", "finalbody"):
                lst = getattr(n, field, None)
                if not isinstance(lst, list):
                    continue
                for i, st in enumerate(lst[:-1]):
                    if isinstance(st, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
                        out.append({"file": s.rel, "line": lst[i + 1].lineno, "after": type(st).__name__.lower()})
                        break
    return out


# ------------------------------------------------------------------ duplicates
def collect_duplicates(sources):
    groups = collections.defaultdict(list)
    for s in sources:
        for node, q, cls in iter_defs(s.tree):
            if isinstance(node, FUNC):
                kinds = [type(x).__name__ for x in ast.walk(node)]
                if len(kinds) >= 45:
                    groups[hashlib.md5(" ".join(kinds).encode()).hexdigest()].append((s.rel, node.lineno, q, fn_lines(node)))
    funcs = [g for g in groups.values() if len(g) > 1]

    window = 6
    seqs = {}
    index = collections.defaultdict(list)
    for s in sources:
        kept = []
        for i, ln in enumerate(s.lines, 1):
            t = " ".join(ln.split())
            if not t or t.startswith("#") or t.startswith(("import ", "from ")) or t in ("(", ")", "[", "]", "{", "}", "else:", "try:", "pass", "return"):
                continue
            kept.append((i, t))
        seqs[s.rel] = kept
        for k in range(len(kept) - window + 1):
            chunk = "\n".join(t for _, t in kept[k:k + window])
            if len(chunk) >= 150:
                index[hashlib.md5(chunk.encode()).hexdigest()].append((s.rel, k))
    covered = collections.defaultdict(list)
    blocks = []
    for locs in sorted((v for v in index.values() if len(v) > 1), key=lambda v: (v[0][0], v[0][1])):
        f0, k0 = locs[0]
        if any(a <= k0 < b for a, b in covered[f0]):
            continue
        f1, k1 = locs[1]
        if f0 == f1 and abs(k0 - k1) < window:
            continue
        ext = window
        a, b = seqs[f0], seqs[f1]
        while k0 + ext < len(a) and k1 + ext < len(b) and a[k0 + ext][1] == b[k1 + ext][1] and not (f0 == f1 and k0 + ext >= k1):
            ext += 1
        for f, k in locs:
            covered[f].append((k, k + ext))
        blocks.append([(f, seqs[f][k][0], seqs[f][min(k + ext, len(seqs[f])) - 1][0]) for f, k in locs])
    return funcs, blocks


# ------------------------------------------------------------------ smells
def collect_smells(sources, functions=None):
    out = []
    functions = functions if functions is not None else collect_functions(sources)
    for f in functions:
        node, name = f["node"], f["name"]
        add = lambda sev, rule, msg: out.append({"sev": sev, "rule": rule, "file": f["file"], "line": f["line"], "msg": msg})
        if f["lines"] > 60:
            add("medium", "long-function", "%s is %d lines long (limit 60). Split it into smaller functions." % (name, f["lines"]))
        if len(f["params"]) > 6:
            add("medium", "too-many-parameters", "%s takes %d parameters (limit 6). Group them into an object." % (name, len(f["params"])))
        if f["depth"] > 4:
            add("medium", "deep-nesting", "%s nests control flow %d levels deep. Use early returns." % (name, f["depth"]))
        if f["cc"] > 15:
            add("high" if f["cc"] > 30 else "medium", "high-complexity", "%s has cyclomatic complexity %d (limit 15)." % (name, f["cc"]))
        if f["returns"] > 6:
            add("low", "too-many-returns", "%s has %d return statements." % (name, f["returns"]))
        a = node.args
        for d in list(a.defaults) + [x for x in a.kw_defaults if x is not None]:
            if isinstance(d, (ast.List, ast.Dict, ast.Set)) or (isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id in ("list", "dict", "set")):
                add("medium", "mutable-default", "%s uses a mutable default argument. Use None and create the value inside." % name)
                break
    for s in sources:
        def add(sev, rule, line, msg, s=s):
            out.append({"sev": sev, "rule": rule, "file": s.rel, "line": line, "msg": msg})
        for n in ast.walk(s.tree):
            if isinstance(n, ast.ExceptHandler):
                if n.type is None:
                    add("medium", "bare-except", n.lineno, "Bare 'except:' also catches KeyboardInterrupt and SystemExit. Catch specific exceptions.")
                if len(n.body) == 1 and (isinstance(n.body[0], ast.Pass) or (isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant) and n.body[0].value.value is Ellipsis)):
                    add("medium", "swallowed-exception", n.lineno, "Exception is silently ignored. Log it or handle it.")
            elif isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names):
                add("low", "star-import", n.lineno, "Star import from '%s' hides where names come from." % (n.module or "."))
            elif isinstance(n, ast.Global):
                add("low", "global-statement", n.lineno, "Avoid 'global'. Pass values explicitly.")
            elif isinstance(n, ast.Compare):
                for op, c in zip(n.ops, n.comparators):
                    if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(c, ast.Constant) and c.value is None:
                        add("low", "none-comparison", n.lineno, "Compare to None with 'is' or 'is not'.")
            elif isinstance(n, ast.ClassDef):
                methods = [b for b in n.body if isinstance(b, FUNC)]
                if len(methods) > 25 or fn_lines(n) > 600:
                    add("medium", "large-class", n.lineno, "Class %s has %d methods / %d lines. Consider splitting responsibilities." % (n.name, len(methods), fn_lines(n)))
    out.sort(key=lambda x: (SEV_ORDER[x["sev"]], x["file"], x["line"]))
    return out


# ------------------------------------------------------------------ performance heuristics
def collect_perf(sources):
    out = []
    loops = (ast.For, ast.AsyncFor, ast.While)

    def visit(s, node, depth, in_loop):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, FUNC + (ast.ClassDef, ast.Lambda)):
                visit(s, ch, 0, False)
                continue
            is_loop = isinstance(ch, loops)
            nd = depth + 1 if is_loop else depth
            if is_loop and nd >= 3:
                out.append({"sev": "medium", "file": s.rel, "line": ch.lineno, "msg": "Loops nested %d levels deep: runtime grows quickly with input size." % nd})
            if isinstance(ch, ast.For) and isinstance(ch.iter, ast.Call) and C.dotted(ch.iter.func) == "range" and ch.iter.args and isinstance(ch.iter.args[0], ast.Call) and C.dotted(ch.iter.args[0].func) == "len":
                out.append({"sev": "low", "file": s.rel, "line": ch.lineno, "msg": "'for i in range(len(x))': prefer enumerate() or direct iteration."})
            if in_loop or is_loop:
                if isinstance(ch, ast.Call):
                    name = C.dotted(ch.func) or ""
                    tail = name.split(".")[-1]
                    if name.startswith("re.") and tail in ("match", "search", "sub", "findall", "split", "fullmatch", "finditer", "compile"):
                        out.append({"sev": "low", "file": s.rel, "line": ch.lineno, "msg": "Regex call inside a loop. Compile the pattern once outside the loop."})
                    elif tail in ("execute", "executemany") and name != tail:
                        out.append({"sev": "medium", "file": s.rel, "line": ch.lineno, "msg": "Database query inside a loop (possible N+1). Batch the query."})
                    elif name in ("requests.get", "requests.post", "urllib.request.urlopen"):
                        out.append({"sev": "medium", "file": s.rel, "line": ch.lineno, "msg": "Network request inside a loop. Reuse a session or run concurrently."})
                    elif name == "copy.deepcopy":
                        out.append({"sev": "low", "file": s.rel, "line": ch.lineno, "msg": "deepcopy inside a loop is expensive."})
                elif isinstance(ch, ast.AugAssign) and isinstance(ch.op, ast.Add) and (isinstance(ch.value, ast.JoinedStr) or (isinstance(ch.value, ast.Constant) and isinstance(ch.value.value, str))):
                    out.append({"sev": "low", "file": s.rel, "line": ch.lineno, "msg": "String built with += in a loop. Collect parts in a list and use ''.join()."})
            visit(s, ch, nd, in_loop or is_loop)

    for s in sources:
        visit(s, s.tree, 0, False)
    out.sort(key=lambda x: (SEV_ORDER[x["sev"]], x["file"], x["line"]))
    return out


# ------------------------------------------------------------------ import graph
def collect_imports(tree):
    out = []

    def visit(body, deferred):
        for st in body:
            if isinstance(st, ast.Import):
                for a in st.names:
                    out.append((0, a.name, [], st.lineno, deferred))
            elif isinstance(st, ast.ImportFrom):
                out.append((st.level or 0, st.module or "", [a.name for a in st.names], st.lineno, deferred))
            elif isinstance(st, FUNC):
                visit(st.body, True)
            elif isinstance(st, ast.ClassDef):
                visit(st.body, deferred)
            elif isinstance(st, ast.If):
                tc = "TYPE_CHECKING" in (C.dotted(st.test) or "")
                visit(st.body, deferred or tc)
                visit(st.orelse, deferred)
            else:
                for field in ("body", "orelse", "finalbody"):
                    sub = getattr(st, field, None)
                    if isinstance(sub, list):
                        visit(sub, deferred)
                for h in getattr(st, "handlers", None) or []:
                    visit(h.body, deferred)
                for c in getattr(st, "cases", None) or []:
                    visit(c.body, deferred)
    visit(tree.body, False)
    return out


class Graph(object):
    def __init__(self, sources):
        self.mods = {}
        for s in sources:
            self.mods[C.module_name(s.rel)] = s
        self.is_pkg = {C.module_name(s.rel): os.path.basename(s.rel) == "__init__.py" for s in sources}
        suffix = collections.defaultdict(set)
        for m in self.mods:
            parts = m.split(".")
            for i in range(1, len(parts)):
                suffix[".".join(parts[i:])].add(m)
        self.suffix = {k: next(iter(v)) for k, v in suffix.items() if len(v) == 1 and k not in self.mods}
        self.std = C.stdlib_names()
        self.edges = {m: {} for m in self.mods}   # src -> {dst: (line, deferred)}
        self.third = collections.defaultdict(lambda: collections.defaultdict(set))  # top-level -> files
        for m, s in self.mods.items():
            for level, mod, names, line, deferred in collect_imports(s.tree):
                targets = self.resolve(m, level, mod, names)
                if targets:
                    for t in targets:
                        if t != m:
                            old = self.edges[m].get(t)
                            if old is None or (old[1] and not deferred):
                                self.edges[m][t] = (line, deferred)
                elif level == 0 and mod:
                    self.third[mod.split(".")[0]][s.rel].add(line)

    def lookup(self, name):
        if name in self.mods:
            return name
        return self.suffix.get(name)

    def resolve(self, cur, level, mod, names):
        if level:
            pkg = cur if self.is_pkg.get(cur) else cur.rpartition(".")[0]
            parts = pkg.split(".") if pkg else []
            if level - 1 > len(parts):
                return []
            base = ".".join(parts[:len(parts) - (level - 1)])
            full = (base + "." + mod).strip(".") if mod else base
        else:
            full = mod
        found = []
        for n in names:
            t = self.lookup((full + "." + n).strip("."))
            if t:
                found.append(t)
        if not found:
            cand = full
            while cand:
                t = self.lookup(cand)
                if t:
                    found.append(t)
                    break
                cand = cand.rpartition(".")[0]
                if level == 0 and not names and cand == "":
                    break
        return found

    def classify(self, top):
        if top in self.std:
            return "stdlib"
        return "third-party"

    def sccs(self, runtime_only=True):
        graph = {m: [d for d, (_, deferred) in e.items() if not (runtime_only and deferred)] for m, e in self.edges.items()}
        index, low, onstack, stack, result, counter = {}, {}, set(), [], [], [0]
        for root in graph:
            if root in index:
                continue
            work = [(root, iter(graph[root]))]
            index[root] = low[root] = counter[0]
            counter[0] += 1
            stack.append(root)
            onstack.add(root)
            while work:
                v, it = work[-1]
                advanced = False
                for w in it:
                    if w not in index:
                        index[w] = low[w] = counter[0]
                        counter[0] += 1
                        stack.append(w)
                        onstack.add(w)
                        work.append((w, iter(graph[w])))
                        advanced = True
                        break
                    elif w in onstack:
                        low[v] = min(low[v], index[w])
                if advanced:
                    continue
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    comp = []
                    while True:
                        w = stack.pop()
                        onstack.discard(w)
                        comp.append(w)
                        if w == v:
                            break
                    if len(comp) > 1:
                        result.append(sorted(comp))
        return result


# ------------------------------------------------------------------ commands
def cmd_analyze(ctx):
    srcs, fns = ctx["sources"], ctx["functions"]
    by_file = collections.defaultdict(list)
    for f in fns:
        by_file[f["file"]].append(f)
    classes = collections.Counter()
    for s in srcs:
        classes[s.rel] = sum(isinstance(n, ast.ClassDef) for n in ast.walk(s.tree))
    rows, links = [], []
    for s in srcs:
        fl = by_file.get(s.rel, [])
        code = sum(1 for ln in s.lines if ln.strip() and not ln.strip().startswith("#"))
        rows.append([s.rel, len(s.lines), code, len(fl), classes[s.rel], max([f["cc"] for f in fl] or [0]), sum(1 for f in fl if not f["doc"])])
        links.append(C.link(s.rel, 1))
    order = sorted(range(len(rows)), key=lambda i: -rows[i][1])
    rows, links = [rows[i] for i in order], [links[i] for i in order]
    total, code, blank, comment = count_lines(srcs)
    rows, links, trunc = cap(rows, links, ctx["limit"])
    blocks = [C.stats([("Python files", len(srcs), None), ("Total lines", total, None), ("Code lines", code, None), ("Comment lines", comment, None),
                       ("Functions", len(fns), None), ("Classes", sum(classes.values()), None)]),
              C.table(["File", "Lines", "Code", "Functions", "Classes", "Max complexity", "Undocumented functions"], rows, links)]
    if ctx["errors"]:
        blocks.insert(1, C.notice("bad", "%d file(s) could not be parsed: %s" % (len(ctx["errors"]), "; ".join("%s:%d" % (e[0], e[1]) for e in ctx["errors"][:5]))))
    return "Code Analyzer", "%d files, %d lines%s" % (len(srcs), total, " (table truncated)" if trunc else ""), blocks


def cmd_complexity(ctx):
    fns = sorted(ctx["functions"], key=lambda f: -f["cc"])
    fns = [f for f in fns if f["cc"] >= ctx["min_cc"]]
    avg = sum(f["cc"] for f in ctx["functions"]) / float(max(1, len(ctx["functions"])))
    rows = [[f["name"], f["cc"], grade(f["cc"]), f["lines"], f["file"], f["line"]] for f in fns]
    links = [C.link(f["file"], f["line"]) for f in fns]
    rows, links, trunc = cap(rows, links, ctx["limit"])
    hi = sum(1 for f in ctx["functions"] if f["cc"] > 10)
    return "Complexity Analyzer", "%d functions, average complexity %.1f, %d above 10" % (len(ctx["functions"]), avg, hi), [
        C.stats([("Functions", len(ctx["functions"]), None), ("Average", round(avg, 1), "ok" if avg <= 5 else "warn"),
                 ("Max", max([f["cc"] for f in ctx["functions"]] or [0]), None), ("Above 10", hi, "ok" if hi == 0 else "warn")]),
        C.table(["Function", "Complexity", "Grade", "Lines", "File", "Line"], rows, links)]


def cmd_unused_imports(ctx):
    found = collect_unused_imports(ctx["sources"])
    if not found:
        return "Unused Imports Detector", "No unused imports found", [C.notice("ok", "Every import is used.")]
    rows = [[x["file"], x["line"], x["stmt"]] for x in found]
    links = [C.link(x["file"], x["line"]) for x in found]
    rows, links, _ = cap(rows, links, ctx["limit"])
    return "Unused Imports Detector", "%d unused import(s) in %d file(s)" % (len(found), len(set(x["file"] for x in found))), [C.table(["File", "Line", "Import"], rows, links)]


def cmd_dead_code(ctx):
    dead = collect_dead_code(ctx["sources"])
    unreachable = collect_unreachable(ctx["sources"])
    blocks = [C.notice("info", "Heuristic: names never referenced anywhere in the project. Dynamic use (getattr, plugins, frameworks) cannot be detected, so review before deleting.")]
    rows = [[d["kind"], d["name"], d["file"], d["line"]] for d in dead]
    links = [C.link(d["file"], d["line"]) for d in dead]
    rows, links, _ = cap(rows, links, ctx["limit"])
    blocks.append(C.table(["Kind", "Name", "File", "Line"], rows, links) if rows else C.notice("ok", "No unreferenced functions or classes found."))
    if unreachable:
        blocks.append(C.table(["File", "Line", "Unreachable after"], [[u["file"], u["line"], u["after"]] for u in unreachable], [C.link(u["file"], u["line"]) for u in unreachable]))
    return "Dead Code Detector", "%d unreferenced definition(s), %d unreachable statement(s)" % (len(dead), len(unreachable)), blocks


def cmd_duplicates(ctx):
    funcs, blocks_ = collect_duplicates(ctx["sources"])
    blocks = []
    rows, links = [], []
    for i, g in enumerate(funcs, 1):
        for f, line, q, n in g:
            rows.append(["Function clone #%d" % i, q, "%d lines" % n, f, line])
            links.append(C.link(f, line))
    for i, g in enumerate(blocks_, 1):
        for f, a, b in g:
            rows.append(["Code block #%d" % i, "", "%d-%d" % (a, b), f, a])
            links.append(C.link(f, a))
    if not rows:
        return "Duplicate Code Finder", "No duplicates found", [C.notice("ok", "No duplicated functions or code blocks detected.")]
    rows, links, _ = cap(rows, links, ctx["limit"])
    blocks.append(C.table(["Group", "Function", "Size", "File", "Line"], rows, links))
    return "Duplicate Code Finder", "%d duplicate function group(s), %d duplicate block(s)" % (len(funcs), len(blocks_)), blocks


def cmd_smells(ctx):
    sm = ctx["smells"]
    if not sm:
        return "Code Smell Detector", "No code smells found", [C.notice("ok", "No code smells detected.")]
    rows = [[x["sev"], x["rule"], x["msg"], x["file"], x["line"]] for x in sm]
    links = [C.link(x["file"], x["line"]) for x in sm]
    rows, links, _ = cap(rows, links, ctx["limit"])
    cnt = collections.Counter(x["sev"] for x in sm)
    return "Code Smell Detector", "%d finding(s)" % len(sm), [C.stats([("Medium", cnt["medium"], "warn" if cnt["medium"] else "ok"), ("Low", cnt["low"], None), ("High", cnt["high"], "bad" if cnt["high"] else "ok")]),
                                                                  C.table(["Severity", "Rule", "Message", "File", "Line"], rows, links)]


def cmd_functions(ctx):
    fns = ctx["functions"]
    rows = [[f["name"], ", ".join(f["params"]), f["lines"], f["cc"], "yes" if f["doc"] else "no", "async" if f["async"] else "", f["file"], f["line"]] for f in fns]
    links = [C.link(f["file"], f["line"]) for f in fns]
    rows, links, trunc = cap(rows, links, ctx["limit"])
    return "Function Analyzer", "%d functions%s" % (len(fns), " (table truncated)" if trunc else ""), [C.table(["Function", "Parameters", "Lines", "Complexity", "Docstring", "Kind", "File", "Line"], rows, links)]


def cmd_classes(ctx):
    rows, links = [], []
    for s in ctx["sources"]:
        for node, q, _ in iter_defs(s.tree):
            if isinstance(node, ast.ClassDef):
                methods = [b for b in node.body if isinstance(b, FUNC)]
                attrs = sum(isinstance(b, (ast.Assign, ast.AnnAssign)) for b in node.body)
                deco = ",".join(C.dotted(d.func if isinstance(d, ast.Call) else d) or "?" for d in node.decorator_list)
                rows.append([q, ", ".join(C.dotted(b) or "?" for b in node.bases), len(methods), attrs, fn_lines(node), "yes" if ast.get_docstring(node) else "no", deco, s.rel, node.lineno])
                links.append(C.link(s.rel, node.lineno))
    rows, links, trunc = cap(rows, links, ctx["limit"])
    return "Class Analyzer", "%d classes" % len(rows), [C.table(["Class", "Bases", "Methods", "Class attributes", "Lines", "Docstring", "Decorators", "File", "Line"], rows, links)]


def cmd_variables(ctx):
    rows, links = [], []
    for f in ctx["functions"]:
        node = f["node"]
        declared = set()
        stores = {}
        loads = set()
        for n in ast.walk(node):
            if isinstance(n, (ast.Global, ast.Nonlocal)):
                declared.update(n.names)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                loads.add(n.id)
        for n in ast.walk(node):
            targets = []
            if isinstance(n, ast.Assign):
                targets = [t for t in n.targets if isinstance(t, ast.Name)]
            elif isinstance(n, ast.AnnAssign) and n.value is not None and isinstance(n.target, ast.Name):
                targets = [n.target]
            elif isinstance(n, ast.NamedExpr):
                targets = [n.target]
            for t in targets:
                stores.setdefault(t.id, t.lineno)
        for name, line in stores.items():
            if name not in loads and name not in declared and not name.startswith("_"):
                rows.append(["Unused variable", name, f["name"], f["file"], line])
                links.append(C.link(f["file"], line))
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id in BUILTIN_NAMES:
                rows.append(["Shadows builtin", n.id, f["name"], f["file"], n.lineno])
                links.append(C.link(f["file"], n.lineno))
    rows, links, _ = cap(rows, links, ctx["limit"])
    if not rows:
        return "Variable Inspector", "No variable issues found", [C.notice("ok", "No unused variables or shadowed builtins found.")]
    return "Variable Inspector", "%d variable issue(s)" % len(rows), [C.table(["Issue", "Variable", "Function", "File", "Line"], rows, links)]


def cmd_import_map(ctx):
    g = ctx["graph"]
    rev = collections.Counter()
    for m, e in g.edges.items():
        for d in e:
            rev[d] += 1
    rows, links = [], []
    for m in sorted(g.mods):
        s = g.mods[m]
        stdl = sorted({top for lvl, mod, _, _, _ in collect_imports(s.tree) if lvl == 0 and mod and (top := mod.split(".")[0]) in g.std})
        third = sorted(t for t, files in g.third.items() if s.rel in files)
        rows.append([m or "(root)", ", ".join(sorted(g.edges[m])) or "-", rev[m], ", ".join(third) or "-", ", ".join(stdl) or "-"])
        links.append(C.link(s.rel, 1))
    rows, links, _ = cap(rows, links, ctx["limit"])
    edges = [(a, b) for a, e in g.edges.items() for b in e]
    ids = {m: "n%d" % i for i, m in enumerate(sorted(g.mods))}
    mer = ["graph LR"] + ["  %s[\"%s\"] --> %s[\"%s\"]" % (ids[a], a or "root", ids[b], b or "root") for a, b in edges[:200]]
    blocks = [C.table(["Module", "Imports (local)", "Imported by", "Third-party", "Standard library"], rows, links)]
    if edges:
        blocks.append(C.text_block("Mermaid diagram (paste into a Markdown preview or mermaid.live):\n\n" + "\n".join(mer)))
    return "Import Mapper", "%d modules, %d local import links" % (len(g.mods), len(edges)), blocks


def cmd_circular(ctx):
    g = ctx["graph"]
    cycles = g.sccs(True)
    deferred = [c for c in g.sccs(False) if c not in cycles]
    rows, links = [], []
    for kind, lst in (("Runtime (module level)", cycles), ("Deferred (inside functions / TYPE_CHECKING)", deferred)):
        for comp in lst:
            rows.append([kind, len(comp), " -> ".join(comp)])
            links.append(C.link(g.mods[comp[0]].rel, 1))
    if not rows:
        return "Circular Import Detector", "No circular imports found", [C.notice("ok", "No import cycles among %d local modules." % len(g.mods))]
    return "Circular Import Detector", "%d import cycle(s)" % len(rows), [C.table(["Type", "Modules", "Cycle members"], rows, links)]


def cmd_dependencies(ctx):
    g = ctx["graph"]
    std_count = collections.Counter()
    for m, s in g.mods.items():
        for lvl, mod, _, _, _ in collect_imports(s.tree):
            if lvl == 0 and mod and mod.split(".")[0] in g.std and not g.lookup(mod):
                std_count[mod.split(".")[0]] += 1
    rows = [[t, "third-party", len(files), ", ".join(sorted(files)[:3]) + (" ..." if len(files) > 3 else "")] for t, files in sorted(g.third.items(), key=lambda kv: -len(kv[1]))]
    rows += [[t, "stdlib", n, ""] for t, n in std_count.most_common()]
    return "Dependency Analyzer", "%d third-party and %d standard-library modules imported" % (len(g.third), len(std_count)), [C.table(["Module", "Type", "Files", "Used in"], rows)]


def severity_counts(findings):
    c = collections.Counter(f["sev"] for f in findings)
    return {k: c.get(k, 0) for k in ("critical", "high", "medium", "low")}


def compute_metrics(ctx):
    import pt_security
    srcs = ctx["sources"]
    total, code, blank, comment = count_lines(srcs)
    fns = ctx["functions"]
    unused = collect_unused_imports(srcs)
    dead = collect_dead_code(srcs)
    smells = ctx["smells"]
    dupf, dupb = collect_duplicates(srcs)
    sec = pt_security.scan(ctx["root"], ctx["exclude"], srcs)
    perf = collect_perf(srcs)
    sc = severity_counts(sec)
    classes = sum(isinstance(n, ast.ClassDef) for s in srcs for n in ast.walk(s.tree))
    avg_cc = sum(f["cc"] for f in fns) / float(max(1, len(fns)))
    weight = len(unused) * 0.5 + len(dead) * 1.0 + sum(1.5 if x["sev"] in ("medium", "high") else 0.5 for x in smells) + (len(dupf) + len(dupb)) * 2.0 + sum(2 for f in fns if f["cc"] > 15) + len(ctx["errors"]) * 10
    kloc = max(1.0, code / 1000.0)
    quality = 100 - min(70, weight / kloc) - min(20, max(0.0, avg_cc - 8) * 2)
    security = 100 - min(100, sc["critical"] * 25 + sc["high"] * 10 + sc["medium"] * 3 + sc["low"] * 1)
    pw = sum(4 if x["sev"] == "medium" else 1 for x in perf)
    performance = 100 - min(80, pw / kloc * 2)
    if not srcs:
        quality = security = performance = 0
    clamp = lambda v: int(max(0, min(100, round(v))))
    quality, security, performance = clamp(quality), clamp(security), clamp(performance)
    health = clamp(quality * 0.4 + security * 0.4 + performance * 0.2)
    warnings, recs = [], []
    for e in ctx["errors"][:5]:
        warnings.append("Syntax problem in %s:%d" % (e[0], e[1]))
    if sc["critical"]:
        warnings.append("%d critical security finding(s). Review immediately." % sc["critical"])
    if sc["high"]:
        warnings.append("%d high-risk security finding(s)." % sc["high"])
    if any(f["cc"] > 30 for f in fns):
        warnings.append("%d function(s) have complexity above 30." % sum(1 for f in fns if f["cc"] > 30))
    if unused:
        recs.append("Remove %d unused import(s) with the Unused Imports Detector." % len(unused))
    if dead:
        recs.append("Review %d unreferenced function/class definition(s)." % len(dead))
    if dupf or dupb:
        recs.append("Refactor %d duplicated function/code block group(s)." % (len(dupf) + len(dupb)))
    undoc = sum(1 for f in fns if not f["doc"])
    if fns and undoc / float(len(fns)) > 0.5:
        recs.append("%d of %d functions have no docstring." % (undoc, len(fns)))
    if sc["critical"] + sc["high"]:
        recs.append("Run Security Audit and move secrets into environment variables.")
    if perf:
        recs.append("Review %d performance hint(s) (nested loops, work inside loops)." % len(perf))
    if any(x["rule"] in ("bare-except", "swallowed-exception") for x in smells):
        recs.append("Replace bare or silent 'except' blocks with specific handling.")
    if not recs:
        recs.append("Nothing urgent. Keep tests and type checking in your workflow.")
    return {"files": len(srcs), "lines": total, "code_lines": code, "functions": len(fns), "classes": classes,
            "avg_cc": round(avg_cc, 2), "max_cc": max([f["cc"] for f in fns] or [0]), "unused_imports": len(unused), "dead_code": len(dead),
            "smells": len(smells), "duplicates": len(dupf) + len(dupb), "security": sc, "perf_findings": len(perf), "syntax_errors": len(ctx["errors"]),
            "scores": {"health": health, "quality": quality, "security": security, "performance": performance}, "warnings": warnings, "recommendations": recs}


def cmd_health(ctx):
    m = compute_metrics(ctx)
    sc = m["scores"]
    tone = lambda v: "ok" if v >= 80 else ("warn" if v >= 60 else "bad")
    blocks = [C.stats([("Project health", "%d/100" % sc["health"], tone(sc["health"])), ("Code quality", "%d/100" % sc["quality"], tone(sc["quality"])),
                       ("Security", "%d/100" % sc["security"], tone(sc["security"])), ("Performance (static estimate)", "%d/100" % sc["performance"], tone(sc["performance"]))]),
              C.table(["Metric", "Value"], [["Python files", m["files"]], ["Lines (code)", "%d (%d)" % (m["lines"], m["code_lines"])], ["Functions / classes", "%d / %d" % (m["functions"], m["classes"])],
                                           ["Average / max complexity", "%s / %s" % (m["avg_cc"], m["max_cc"])], ["Unused imports", m["unused_imports"]], ["Unreferenced definitions", m["dead_code"]],
                                           ["Code smells", m["smells"]], ["Duplicate groups", m["duplicates"]], ["Security findings (critical/high/medium/low)", "%(critical)d / %(high)d / %(medium)d / %(low)d" % m["security"]],
                                           ["Performance hints", m["perf_findings"]]])]
    if m["warnings"]:
        blocks.append(C.table(["Warnings"], [[w] for w in m["warnings"]]))
    blocks.append(C.table(["Recommended fixes"], [[r] for r in m["recommendations"]]))
    blocks.append(C.notice("info", "Scores are heuristics computed from static analysis. They are useful for trends, not a guarantee of correctness."))
    return "Code Health Report", "Health %d/100" % sc["health"], blocks, {"metrics": m}


def cmd_summary(ctx):
    """Structure-only project summary (names, no source code) used for AI project questions."""
    lines = []
    for s in ctx["sources"]:
        items = []
        for node, q, cls in iter_defs(s.tree):
            if "<locals>" in q:
                continue
            items.append(("class " if isinstance(node, ast.ClassDef) else "def ") + q)
        lines.append("%s (%d lines)%s" % (s.rel, len(s.lines), (": " + "; ".join(items[:40])) if items else ""))
    return "Project structure", "%d files" % len(lines), [C.text_block("\n".join(lines[:400]))]


def cmd_perf(ctx):
    found = collect_perf(ctx["sources"])
    if not found:
        return "Optimization Suggestions", "No performance hints", [C.notice("ok", "No nested-loop, work-in-loop or string-concatenation patterns found.")]
    rows = [[x["sev"], x["msg"], x["file"], x["line"]] for x in found]
    links = [C.link(x["file"], x["line"]) for x in found]
    rows, links, _ = cap(rows, links, ctx["limit"])
    return "Optimization Suggestions", "%d hint(s)" % len(found), [C.table(["Severity", "Hint", "File", "Line"], rows, links),
            C.notice("info", "Static hints. Confirm with the CPU Profiler before optimizing.")]


BLOCKING = {"time.sleep": "blocks the whole event loop; use await asyncio.sleep()", "requests.get": "blocking HTTP call; use httpx.AsyncClient or aiohttp", "requests.post": "blocking HTTP call; use httpx.AsyncClient or aiohttp",
            "requests.put": "blocking HTTP call", "requests.delete": "blocking HTTP call", "urllib.request.urlopen": "blocking network call", "subprocess.run": "blocking; use asyncio.create_subprocess_exec",
            "subprocess.check_output": "blocking; use asyncio.create_subprocess_exec", "subprocess.call": "blocking; use asyncio.create_subprocess_exec", "os.system": "blocking; use asyncio.create_subprocess_shell",
            "input": "blocks waiting for the user"}


def cmd_async(ctx):
    rows, links = [], []
    n_async = 0
    for s in ctx["sources"]:
        for node, q, cls in iter_defs(s.tree):
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            n_async += 1
            stack = list(ast.iter_child_nodes(node))
            while stack:
                x = stack.pop()
                if isinstance(x, FUNC + (ast.ClassDef, ast.Lambda)):
                    continue
                if isinstance(x, ast.Call):
                    name = C.dotted(x.func) or ""
                    if name in BLOCKING:
                        rows.append(["high", "Blocking call in async function", "%s() in %s: %s" % (name, q, BLOCKING[name]), s.rel, x.lineno]); links.append(C.link(s.rel, x.lineno))
                    elif name == "open":
                        rows.append(["low", "Synchronous file I/O in async function", "open() in %s blocks briefly; use aiofiles or run_in_executor for large files" % q, s.rel, x.lineno]); links.append(C.link(s.rel, x.lineno))
                if isinstance(x, (ast.For, ast.AsyncFor, ast.While)):
                    awaits = [y for y in ast.walk(x) if isinstance(y, ast.Await)]
                    if awaits and isinstance(x, ast.For):
                        rows.append(["medium", "Sequential awaits in a loop", "%s awaits %d time(s) per iteration one after another; consider asyncio.gather()" % (q, len(awaits)), s.rel, x.lineno]); links.append(C.link(s.rel, x.lineno))
                stack.extend(ast.iter_child_nodes(x))
    if not n_async:
        return "Async Performance Analyzer", "No async functions", [C.notice("info", "The project defines no async functions.")]
    if not rows:
        return "Async Performance Analyzer", "%d async function(s), no issues" % n_async, [C.notice("ok", "No blocking calls or sequential-await loops found in %d async function(s)." % n_async)]
    return "Async Performance Analyzer", "%d issue(s) in %d async function(s)" % (len(rows), n_async), [C.table(["Severity", "Issue", "Detail", "File", "Line"], rows, links)]


COMMANDS = {
    "perf": cmd_perf, "async": cmd_async, "analyze": cmd_analyze, "complexity": cmd_complexity, "unused-imports": cmd_unused_imports, "dead-code": cmd_dead_code,
    "duplicates": cmd_duplicates, "smells": cmd_smells, "functions": cmd_functions, "classes": cmd_classes, "variables": cmd_variables,
    "import-map": cmd_import_map, "circular": cmd_circular, "dependencies": cmd_dependencies, "health": cmd_health, "summary": cmd_summary,
}


def main():
    sys.setrecursionlimit(10000)
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=sorted(COMMANDS))
    ap.add_argument("--root", required=True)
    ap.add_argument("--exclude", default="")
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--min-cc", type=int, default=1)
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    if not os.path.isdir(root):
        C.fail("Folder not found: " + root)
    exclude = C.parse_exclude(a.exclude)
    sources, errors = C.load_sources(root, exclude)
    functions = collect_functions(sources)
    ctx = {"root": root, "exclude": exclude, "sources": sources, "errors": errors, "functions": functions, "limit": a.limit, "min_cc": a.min_cc}
    if a.command in ("smells", "health"):
        ctx["smells"] = collect_smells(sources, functions)
    if a.command in ("import-map", "circular", "dependencies"):
        ctx["graph"] = Graph(sources)
    if not sources and a.command != "summary":
        C.emit("No Python files", "No .py files found in the workspace", [C.notice("warn", "No Python files were found. Open a folder that contains Python code.")], metrics=None)
        return
    res = COMMANDS[a.command](ctx)
    extra = res[3] if len(res) > 3 else {}
    C.emit(res[0], res[1], res[2], **extra)


if __name__ == "__main__":
    main()
