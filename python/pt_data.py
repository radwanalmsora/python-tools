#!/usr/bin/env python3
"""Data inspection tools for Python Tools: CSV, JSON, Excel (.xlsx), notebooks. Standard library only."""
import argparse
import collections
import csv
import datetime as dt
import hashlib
import json
import math
import os
import re
import statistics
import sys
import zipfile
import xml.etree.ElementTree as ET

import pt_common as C

MAX_ROWS = 500000
MISSING = {"", "na", "n/a", "nan", "null", "none", "-", "?"}
DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$")
csv.field_size_limit(10 ** 7)


def is_missing(v):
    return v is None or str(v).strip().lower() in MISSING


def parse_num(s):
    t = str(s).strip()
    try:
        return int(t)
    except ValueError:
        pass
    try:
        f = float(t)
        return f if math.isfinite(f) else None
    except ValueError:
        return None


def kind_of(v):
    t = str(v).strip()
    if t.lower() in ("true", "false"):
        return "bool"
    if re.match(r"^[+-]?\d+$", t):
        return "int"
    n = parse_num(t)
    if n is not None and re.match(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$", t):
        return "float"
    if DATE_RX.match(t):
        return "date"
    return "text"


def col_type(values):
    cnt = collections.Counter(kind_of(v) for v in values if not is_missing(v))
    total = sum(cnt.values())
    if not total:
        return "empty"
    if set(cnt) <= {"int", "float"}:
        return "float" if "float" in cnt else "int"
    top, n = cnt.most_common(1)[0]
    return top if n / float(total) >= 0.95 else "mixed"


# ---------------------------------------------------------------- loading
def read_xlsx(path, sheet=None):
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main", "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    z = zipfile.ZipFile(path)
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    sheets = [(s.get("name"), rels.get(s.get("{%s}id" % ns["r"]))) for s in wb.find("m:sheets", ns)]
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
    name, target = next(((n, t) for n, t in sheets if n == sheet), sheets[0])
    target = target.lstrip("/")
    root = ET.fromstring(z.read(target if target.startswith("xl/") else "xl/" + target))
    rows = []
    for row in root.iter("{%s}row" % ns["m"]):
        cells = {}
        for c in row.findall("m:c", ns):
            ref = c.get("r")
            col = 0
            for ch in re.match(r"[A-Z]+", ref).group(0):
                col = col * 26 + ord(ch) - 64
            t = c.get("t")
            v = c.find("m:v", ns)
            if t == "s" and v is not None:
                val = shared[int(v.text)]
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter("{%s}t" % ns["m"]))
            elif v is not None:
                val = ("TRUE" if v.text == "1" else "FALSE") if t == "b" else v.text
            else:
                val = None
            cells[col - 1] = val
        if cells:
            width = max(cells) + 1
            rows.append([cells.get(i) for i in range(width)])
        if len(rows) > MAX_ROWS:
            break
    return rows, [n for n, _ in sheets], name


def load_table(path, sheet=None):
    ext = os.path.splitext(path)[1].lower()
    info = {}
    if ext in (".csv", ".tsv", ".txt"):
        with open(path, newline="", encoding="utf-8-sig", errors="replace") as fh:
            head = fh.read(8192)
            fh.seek(0)
            try:
                dialect = csv.Sniffer().sniff(head, delimiters=",;\t|")
            except csv.Error:
                dialect = csv.excel_tab if ext == ".tsv" else csv.excel
            rows = []
            for r in csv.reader(fh, dialect):
                rows.append(r)
                if len(rows) > MAX_ROWS:
                    break
        info["delimiter"] = repr(dialect.delimiter)
    elif ext in (".json",):
        data = json.load(open(path, encoding="utf-8"))
        if isinstance(data, dict) and len(data) == 1 and isinstance(next(iter(data.values())), list):
            data = next(iter(data.values()))
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list) or not data or not all(isinstance(x, dict) for x in data):
            C.fail("The JSON must be a list of objects (records) to be shown as a table.")
        return records_to_rows(data[:MAX_ROWS]), info
    elif ext in (".jsonl", ".ndjson"):
        recs = []
        for ln in open(path, encoding="utf-8"):
            if ln.strip():
                recs.append(json.loads(ln))
            if len(recs) >= MAX_ROWS:
                break
        return records_to_rows(recs), info
    elif ext == ".xlsx":
        try:
            rows, sheets, name = read_xlsx(path, sheet)
        except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
            C.fail("Cannot read this Excel file: %s" % e)
        info["sheets"] = ", ".join(sheets)
        info["sheet"] = name
    else:
        C.fail("Unsupported file type '%s'. Use CSV, TSV, JSON, JSONL or XLSX." % ext)
    if not rows:
        C.fail("The file is empty.")
    header = [str(h).strip() if h is not None and str(h).strip() else "column_%d" % (i + 1) for i, h in enumerate(rows[0])]
    width = len(header)
    body = [(r + [None] * (width - len(r)))[:width] for r in rows[1:]]
    return (header, body), info


def records_to_rows(recs):
    cols = []
    for r in recs:
        for k in r:
            if k not in cols:
                cols.append(k)
    return cols, [[(json.dumps(r.get(c)) if isinstance(r.get(c), (dict, list)) else r.get(c)) for c in cols] for r in recs]


def columns_of(rows, header):
    return [[r[i] for r in rows] for i in range(len(header))]


def short(v, n=60):
    return "" if v is None else str(v)[:n]


def fmt(x):
    return ("%.4g" % x) if isinstance(x, float) else x


# ---------------------------------------------------------------- commands
def cmd_columns(a, header, rows, info):
    cols = columns_of(rows, header)
    C.emit("Columns", "%d columns" % len(header), [C.table(["Column", "Type"], [[h, col_type(c)] for h, c in zip(header, cols)])], columns=[{"name": h, "type": col_type(c)} for h, c in zip(header, cols)])


def cmd_view(a, header, rows, info):
    cols = columns_of(rows, header)
    size = os.path.getsize(a.file)
    blocks = [C.stats([("Rows", len(rows), None), ("Columns", len(header), None), ("Size", "%.1f KB" % (size / 1024.0), None)] + ([("Delimiter", info["delimiter"], None)] if "delimiter" in info else []))]
    if "sheets" in info:
        blocks.append(C.kv([("Sheets", info["sheets"]), ("Showing sheet", info["sheet"]), ("Note", "Dates in Excel appear as serial numbers")]))
    blocks.append(C.table(["Column", "Type", "Missing", "Example"], [[h, col_type(c), sum(is_missing(v) for v in c), short(next((v for v in c if not is_missing(v)), ""), 40)] for h, c in zip(header, cols)]))
    blocks.append(C.table(header, [[short(v, 80) for v in r] for r in rows[:200]]))
    if len(rows) > 200:
        blocks.append(C.notice("info", "Showing the first 200 of %d rows." % len(rows)))
    if len(rows) >= MAX_ROWS:
        blocks.append(C.notice("warn", "Only the first %d rows were loaded." % MAX_ROWS))
    C.emit("Data Viewer: %s" % os.path.basename(a.file), "%d rows x %d columns" % (len(rows), len(header)), blocks)


def numeric_values(c):
    return [n for n in (parse_num(v) for v in c if not is_missing(v)) if n is not None]


def cmd_stats(a, header, rows, info):
    out = []
    for h, c in zip(header, columns_of(rows, header)):
        t = col_type(c)
        vals = [v for v in c if not is_missing(v)]
        row = [h, t, len(vals), len(c) - len(vals), len(set(map(str, vals)))]
        if t in ("int", "float"):
            nums = numeric_values(c)
            row += [fmt(min(nums)), fmt(max(nums)), fmt(statistics.mean(nums)), fmt(statistics.median(nums)), fmt(statistics.pstdev(nums)) if len(nums) > 1 else "", ""]
        else:
            top = collections.Counter(map(str, vals)).most_common(1)
            lens = [len(str(v)) for v in vals]
            row += ["", "", "", "", "", ("%s (%d)" % (short(top[0][0], 30), top[0][1])) if top else ""]
            if lens:
                row[5:6] = ["len %d" % min(lens)]
                row[6:7] = ["len %d" % max(lens)]
        out.append(row)
    C.emit("Data Statistics", "%d rows, %d columns" % (len(rows), len(header)), [C.table(["Column", "Type", "Values", "Missing", "Unique", "Min", "Max", "Mean", "Median", "Std dev", "Most common"], out)])


def cmd_missing(a, header, rows, info):
    cols = columns_of(rows, header)
    miss = [(h, sum(is_missing(v) for v in c)) for h, c in zip(header, cols)]
    n = max(1, len(rows))
    any_rows = sum(1 for r in rows if any(is_missing(v) for v in r))
    empty_rows = sum(1 for r in rows if all(is_missing(v) for v in r))
    total = sum(m for _, m in miss)
    blocks = [C.stats([("Missing cells", total, "ok" if not total else "warn"), ("Rows with a gap", any_rows, None), ("Completely empty rows", empty_rows, "bad" if empty_rows else "ok")])]
    worst = sorted(((h, round(100.0 * m / n, 1)) for h, m in miss if m), key=lambda x: -x[1])
    if worst:
        blocks.append(C.bars("Missing values by column", worst[:20], "%"))
        blocks.append(C.table(["Column", "Missing", "Missing %"], [[h, m, round(100.0 * m / n, 1)] for h, m in sorted(miss, key=lambda x: -x[1]) if m]))
        blocks.append(C.notice("info", "Counted as missing: empty cells and the tokens NA, N/A, NaN, null, none, - and ?."))
    else:
        blocks.append(C.notice("ok", "No missing values."))
    C.emit("Missing Values Detector", "%d missing cell(s) in %d column(s)" % (total, len(worst)), blocks)


def cmd_dups(a, header, rows, info):
    keys = [k for k in a.keys.split(",") if k] if a.keys else header
    idx = []
    for k in keys:
        if k not in header:
            C.fail("Unknown column: %s" % k)
        idx.append(header.index(k))
    groups = collections.defaultdict(list)
    for i, r in enumerate(rows, 2):
        groups[tuple("" if v is None else str(v).strip() for v in (r[j] for j in idx))].append(i)
    dups = [(k, v) for k, v in groups.items() if len(v) > 1]
    extra = sum(len(v) - 1 for _, v in dups)
    blocks = [C.stats([("Duplicate groups", len(dups), "bad" if dups else "ok"), ("Removable rows", extra, "warn" if extra else "ok"), ("Compared on", "all columns" if not a.keys else ", ".join(keys), None)])]
    if dups:
        dups.sort(key=lambda kv: -len(kv[1]))
        blocks.append(C.table(["Repeats", "Values (" + ", ".join(keys[:4]) + ")", "Line numbers in the file"], [[len(v), " | ".join(short(x, 25) for x in k[:4]), ", ".join(map(str, v[:8])) + (" ..." if len(v) > 8 else "")] for k, v in dups[:100]]))
    else:
        blocks.append(C.notice("ok", "No duplicates found."))
    C.emit("Duplicate Rows Detector", "%d duplicate group(s), %d extra row(s)" % (len(dups), extra), blocks)


def cmd_types(a, header, rows, info):
    out = []
    n = max(1, len(rows))
    for h, c in zip(header, columns_of(rows, header)):
        t = col_type(c)
        vals = [str(v).strip() for v in c if not is_missing(v)]
        uniq = len(set(vals))
        tips = []
        if t == "text" and vals and sum(1 for v in vals if re.match(r"^[\$€£]?\s?-?[\d,]+(\.\d+)?\s?%?$", v) and re.search(r"\d", v)) / float(len(vals)) > 0.9:
            tips.append("looks numeric but has symbols or commas: strip them and convert")
        if t == "mixed":
            tips.append("mixed types: clean the odd values")
        if t == "text" and vals and sum(1 for v in vals if re.match(r"^\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}$", v)) / float(len(vals)) > 0.9:
            tips.append("date in a non-ISO format: parse it to a real date")
        if t == "text" and vals and uniq <= max(10, 0.05 * n) and len(vals) > 20:
            tips.append("few distinct values: use a categorical type")
        if uniq == len(vals) and len(vals) > 20 and t in ("int", "text"):
            tips.append("all values unique: probably an identifier")
        if uniq == 1 and len(vals) > 1:
            tips.append("constant column: carries no information")
        out.append([h, t, uniq, "; ".join(tips) or "ok"])
    C.emit("Data Type Analyzer", "%d column(s) analyzed" % len(header), [C.table(["Column", "Detected type", "Unique", "Suggestion"], out)])


def cmd_clean(a, header, rows, info):
    if not a.out:
        C.fail("No output file given.")
    if os.path.abspath(a.out) == os.path.abspath(a.file):
        C.fail("Refusing to overwrite the input file.")
    cleaned, seen = [], set()
    empty = dups = trimmed = 0
    for r in rows:
        nr = []
        for v in r:
            if isinstance(v, str) and v != v.strip():
                trimmed += 1
                v = v.strip()
            nr.append("" if v is None else v)
        if all(is_missing(v) for v in nr):
            empty += 1
            continue
        key = tuple(nr)
        if key in seen:
            dups += 1
            continue
        seen.add(key)
        cleaned.append(nr)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(cleaned)
    C.emit("Data Cleaner", "%d -> %d rows" % (len(rows), len(cleaned)), [C.stats([("Rows before", len(rows), None), ("Rows after", len(cleaned), "ok"), ("Empty rows removed", empty, None), ("Duplicates removed", dups, None), ("Cells trimmed", trimmed, None)]),
           C.notice("ok", "Cleaned copy saved to %s. The original was not changed." % a.out)])


def cmd_compare(a, header, rows, info):
    (h2, r2), _ = load_table(a.file2)
    blocks = [C.kv([("A", "%s (%d rows)" % (a.file, len(rows))), ("B", "%s (%d rows)" % (a.file2, len(r2)))])]
    only_a, only_b = [h for h in header if h not in h2], [h for h in h2 if h not in header]
    t1 = {h: col_type(c) for h, c in zip(header, columns_of(rows, header))}
    t2 = {h: col_type(c) for h, c in zip(h2, columns_of(r2, h2))}
    diffs = [[h, "only in A", t1[h]] for h in only_a] + [[h, "only in B", t2[h]] for h in only_b] + [[h, "type differs", "%s vs %s" % (t1[h], t2[h])] for h in header if h in t2 and t1[h] != t2[h]]
    blocks.append(C.table(["Column", "Difference", "Detail"], diffs) if diffs else C.notice("ok", "Same columns and types."))
    common = [h for h in header if h in h2]
    keys = [k for k in a.keys.split(",") if k] if a.keys else []
    if keys and all(k in common for k in keys):
        ia, ib = [header.index(k) for k in keys], [h2.index(k) for k in keys]
        da = {tuple(str(r[i]) for i in ia): r for r in rows}
        db = {tuple(str(r[i]) for i in ib): r for r in r2}
        changed = []
        for k in da.keys() & db.keys():
            for h in common:
                x, y = da[k][header.index(h)], db[k][h2.index(h)]
                if str(x) != str(y) and h not in keys:
                    changed.append([" | ".join(k), h, short(x, 40), short(y, 40)])
        blocks.append(C.stats([("Only in A", len(da.keys() - db.keys()), None), ("Only in B", len(db.keys() - da.keys()), None), ("Changed cells", len(changed), "warn" if changed else "ok")]))
        if changed:
            blocks.append(C.table(["Key", "Column", "A", "B"], changed[:200]))
    else:
        ca = collections.Counter(tuple(str(r[header.index(h)]) for h in common) for r in rows)
        cb = collections.Counter(tuple(str(r[h2.index(h)]) for h in common) for r in r2)
        blocks.append(C.stats([("Rows only in A", sum((ca - cb).values()), None), ("Rows only in B", sum((cb - ca).values()), None), ("Identical rows", sum((ca & cb).values()), "ok")]))
        if not keys:
            blocks.append(C.notice("info", "Pass key columns to see which cells changed; without keys whole rows are compared."))
    C.emit("Dataset Comparison", "%d column difference(s)" % len(diffs), blocks)


def cmd_chart(a, header, rows, info):
    if a.column not in header:
        C.fail("Unknown column: %s" % a.column)
    c = [r[header.index(a.column)] for r in rows]
    t = col_type(c)
    if t in ("int", "float"):
        nums = numeric_values(c)
        lo, hi = min(nums), max(nums)
        bins = 10
        width = (hi - lo) / bins or 1
        cnt = [0] * bins
        for x in nums:
            cnt[min(bins - 1, int((x - lo) / width))] += 1
        items = [("%s to %s" % (fmt(round(lo + i * width, 4)), fmt(round(lo + (i + 1) * width, 4))), n) for i, n in enumerate(cnt)]
        C.emit("Data Visualization", "Histogram of %s" % a.column, [C.bars("Histogram of %s (%d values)" % (a.column, len(nums)), items), C.kv([("Mean", fmt(statistics.mean(nums))), ("Median", fmt(statistics.median(nums))), ("Min / Max", "%s / %s" % (fmt(lo), fmt(hi)))])])
    else:
        top = collections.Counter(str(v) for v in c if not is_missing(v)).most_common(15)
        C.emit("Data Visualization", "Top values of %s" % a.column, [C.bars("Most frequent values of %s" % a.column, top)])


def cmd_convert(a, header, rows, info):
    if not a.out:
        C.fail("No output file given.")
    out = a.out
    if os.path.abspath(out) == os.path.abspath(a.file):
        C.fail("Refusing to overwrite the input file.")
    ext = os.path.splitext(out)[1].lower()
    types = [col_type(c) for c in columns_of(rows, header)]

    def conv(v, t):
        if is_missing(v):
            return None
        if t == "int":
            return int(str(v).strip())
        if t == "float":
            return parse_num(v)
        if t == "bool":
            return str(v).strip().lower() == "true"
        return v
    if ext in (".json", ".jsonl"):
        recs = [{h: conv(v, t) for h, v, t in zip(header, r, types)} for r in rows]
        with open(out, "w", encoding="utf-8") as fh:
            if ext == ".json":
                json.dump(recs, fh, indent=2, ensure_ascii=False)
            else:
                for r in recs:
                    fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    elif ext == ".csv":
        with open(out, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows([["" if v is None else v for v in r] for r in rows])
    else:
        C.fail("Choose an output ending in .csv, .json or .jsonl")
    C.emit("Data Converter", "%d rows written" % len(rows), [C.notice("ok", "Saved %s" % out)])


def cmd_notebook(a):
    nb = json.load(open(a.file, encoding="utf-8"))
    cells = nb.get("cells", [])
    src = lambda c: "".join(c.get("source", [])) if isinstance(c.get("source"), list) else c.get("source", "")
    if a.action == "script":
        parts = ["# Exported from %s by Python Tools" % os.path.basename(a.file), ""]
        for i, c in enumerate(cells, 1):
            s = src(c)
            if c.get("cell_type") == "code":
                parts += ["# %%%% [cell %d]" % i] + [("# " + ln) if ln.lstrip().startswith(("%", "!")) else ln for ln in s.splitlines()] + [""]
            elif c.get("cell_type") == "markdown":
                parts += ["# %%%% [markdown %d]" % i] + ["# " + ln for ln in s.splitlines()] + [""]
        content = "\n".join(parts)
        C.emit("Notebook Utilities", "Exported %d cell(s) to a script" % len(cells), [C.notice("info", "Magics (%, !) are commented out. Review before running."), C.text_block(content[:100000])], content=content, filename=os.path.splitext(os.path.basename(a.file))[0] + ".py")
        return
    if a.action == "strip":
        if not a.out or os.path.abspath(a.out) == os.path.abspath(a.file):
            C.fail("Choose a different output file.")
        removed = 0
        for c in cells:
            if c.get("cell_type") == "code":
                removed += len(c.get("outputs", []))
                c["outputs"] = []
                c["execution_count"] = None
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(nb, fh, indent=1, ensure_ascii=False)
            fh.write("\n")
        C.emit("Notebook Utilities", "%d output(s) removed" % removed, [C.notice("ok", "Clean copy saved to %s. The original is unchanged." % a.out)])
        return
    code = [c for c in cells if c.get("cell_type") == "code"]
    md = [c for c in cells if c.get("cell_type") == "markdown"]
    imports = collections.Counter()
    for c in code:
        for m in re.finditer(r"(?m)^\s*(?:import|from)\s+([A-Za-z_][\w]*)", src(c)):
            imports[m.group(1)] += 1
    counts = [c.get("execution_count") for c in code if c.get("execution_count")]
    out_size = sum(len(json.dumps(c.get("outputs", []))) for c in code)
    warns = []
    if counts and counts != sorted(counts):
        warns.append("Cells were executed out of order: the notebook may not reproduce top to bottom.")
    if any(c.get("execution_count") is None and src(c).strip() for c in code) and counts:
        warns.append("Some code cells were never executed.")
    if out_size > 1024 * 1024:
        warns.append("Stored outputs take %.1f MB: strip them before committing." % (out_size / 1048576.0))
    errs = sum(1 for c in code for o in c.get("outputs", []) if o.get("output_type") == "error")
    if errs:
        warns.append("%d cell(s) contain error output." % errs)
    kernel = (nb.get("metadata", {}).get("kernelspec", {}) or {}).get("display_name", "unknown")
    blocks = [C.stats([("Code cells", len(code), None), ("Markdown cells", len(md), None), ("Code lines", sum(len(src(c).splitlines()) for c in code), None), ("Outputs size", "%.1f KB" % (out_size / 1024.0), None)]),
              C.kv([("Kernel", kernel), ("nbformat", "%s.%s" % (nb.get("nbformat", "?"), nb.get("nbformat_minor", "?")))])]
    if imports:
        blocks.append(C.table(["Imported module", "Cells"], [[k, v] for k, v in imports.most_common()]))
    blocks += [C.notice("warn", w) for w in warns] or [C.notice("ok", "No problems found.")]
    C.emit("Notebook Utilities", "%d code cell(s), %d markdown cell(s)" % (len(code), len(md)), blocks)


TABLE_COMMANDS = {"columns": cmd_columns, "view": cmd_view, "stats": cmd_stats, "missing": cmd_missing, "dups": cmd_dups, "types": cmd_types, "clean": cmd_clean, "compare": cmd_compare, "chart": cmd_chart, "convert": cmd_convert}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=sorted(list(TABLE_COMMANDS) + ["notebook"]))
    ap.add_argument("--root", default=".")
    ap.add_argument("--exclude", default="")
    ap.add_argument("--file", required=True)
    ap.add_argument("--file2", default="")
    ap.add_argument("--keys", default="")
    ap.add_argument("--column", default="")
    ap.add_argument("--sheet", default=None)
    ap.add_argument("--out", default="")
    ap.add_argument("--action", default="summary")
    a = ap.parse_args()
    if not os.path.isfile(a.file):
        C.fail("File not found: %s" % a.file)
    if a.command == "notebook":
        try:
            cmd_notebook(a)
        except (ValueError, OSError) as e:
            C.fail("Cannot read the notebook: %s" % e)
        return
    try:
        (header, rows), info = load_table(a.file, a.sheet)
    except (OSError, ValueError, UnicodeDecodeError) as e:
        C.fail("Cannot read the file: %s" % e)
    TABLE_COMMANDS[a.command](a, header, rows, info)


if __name__ == "__main__":
    main()
