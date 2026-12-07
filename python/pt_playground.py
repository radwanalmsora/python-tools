#!/usr/bin/env python3
"""Playground helpers for Python Tools: regex tester, JSON playground, text diff (standard library only)."""
import argparse
import difflib
import json
import re
import sys

import pt_common as C

MAX_TEXT = 500000


def read(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def cmd_regex(a):
    flags = 0
    for ch in a.flags:
        flags |= {"i": re.I, "m": re.M, "s": re.S, "x": re.X, "a": re.A}.get(ch, 0)
    text = read(a.text_file)[:MAX_TEXT]
    try:
        rx = re.compile(a.pattern, flags)
    except re.error as e:
        C.emit("Regex Tester", "Invalid pattern", [C.notice("bad", "Invalid regular expression: %s%s" % (e.msg, (" at position %d" % e.pos) if e.pos is not None else "")),
               C.text_block(a.pattern + ("\n" + " " * e.pos + "^" if e.pos is not None and e.pos < 200 else ""))])
        return
    rows = []
    n = 0
    for m in rx.finditer(text):
        n += 1
        if len(rows) < 300:
            line = text.count("\n", 0, m.start()) + 1
            groups = ", ".join("%d=%r" % (i, g) for i, g in enumerate(m.groups(), 1)) if m.groups() else ""
            named = ", ".join("%s=%r" % (k, v) for k, v in m.groupdict().items())
            rows.append([n, m.group(0)[:120], "%d-%d" % (m.start(), m.end()), line, groups[:160], named[:160]])
        if n >= 100000:
            break
    blocks = [C.stats([("Matches", n if n < 100000 else "100000+", "ok" if n else "warn"), ("Capture groups", rx.groups, None), ("Text length", len(text), None)])]
    if rows:
        blocks.append(C.table(["#", "Match", "Span", "Line", "Groups", "Named"], rows))
    else:
        blocks.append(C.notice("warn", "No match. Check anchors, escaping and flags (i, m, s, x)."))
    extra = {}
    if a.repl is not None and n:
        try:
            out = rx.sub(a.repl, text)
            blocks.append(C.text_block("Result of re.sub with replacement %r (first 3000 characters):\n\n%s" % (a.repl, out[:3000])))
        except (re.error, IndexError) as e:
            blocks.append(C.notice("bad", "Replacement error: %s" % e))
    blocks.append(C.notice("info", "Uses Python's re module, so behaviour matches your code (not JavaScript regex)."))
    C.emit("Regex Tester", "%d match(es)" % n, blocks, matches=n)


def depth(o):
    if isinstance(o, dict):
        return 1 + max([depth(v) for v in o.values()] or [0])
    if isinstance(o, list):
        return 1 + max([depth(v) for v in o] or [0])
    return 0


def count_keys(o):
    if isinstance(o, dict):
        return len(o) + sum(count_keys(v) for v in o.values())
    if isinstance(o, list):
        return sum(count_keys(v) for v in o)
    return 0


def cmd_json(a):
    text = read(a.text_file)
    sys.setrecursionlimit(5000)
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as e:
        ln = text.splitlines()[e.lineno - 1] if 0 < e.lineno <= len(text.splitlines()) else ""
        C.emit("JSON Playground", "Invalid JSON", [C.notice("bad", "%s (line %d, column %d)" % (e.msg, e.lineno, e.colno)), C.text_block("%s\n%s^" % (ln[:200], " " * max(0, min(e.colno - 1, 200))))], valid=False)
        return
    except RecursionError:
        C.fail("The JSON is nested too deeply.")
    pretty = json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=a.sort)
    kind = type(obj).__name__
    C.emit("JSON Playground", "Valid JSON (%s)" % kind, [C.stats([("Type", kind, None), ("Nesting depth", depth(obj), None), ("Keys (all levels)", count_keys(obj), None), ("Size", "%d B" % len(text.encode("utf-8")), None)]),
           C.text_block(pretty[:100000])], valid=True, formatted=pretty)


def cmd_diff(a):
    x, y = read(a.a_file).splitlines(), read(a.b_file).splitlines()
    d = list(difflib.unified_diff(x, y, a.a_label, a.b_label, lineterm=""))
    if not d:
        C.emit("Output Comparison", "Identical", [C.notice("ok", "The two outputs are identical.")], identical=True)
        return
    add = sum(1 for ln in d if ln.startswith("+") and not ln.startswith("+++"))
    rem = sum(1 for ln in d if ln.startswith("-") and not ln.startswith("---"))
    C.emit("Output Comparison", "%d line(s) added, %d removed" % (add, rem), [C.stats([("Added", add, "ok"), ("Removed", rem, "warn")]), C.text_block("\n".join(d)[:100000])], identical=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["regex", "json", "diff"])
    ap.add_argument("--root", default=".")
    ap.add_argument("--exclude", default="")
    ap.add_argument("--pattern", default="")
    ap.add_argument("--flags", default="")
    ap.add_argument("--repl", default=None)
    ap.add_argument("--text-file", default="")
    ap.add_argument("--sort", action="store_true")
    ap.add_argument("--a-file", default="")
    ap.add_argument("--b-file", default="")
    ap.add_argument("--a-label", default="previous")
    ap.add_argument("--b-label", default="current")
    a = ap.parse_args()
    {"regex": cmd_regex, "json": cmd_json, "diff": cmd_diff}[a.command](a)


if __name__ == "__main__":
    main()
