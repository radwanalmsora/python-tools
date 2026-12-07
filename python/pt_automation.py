#!/usr/bin/env python3
"""Automation helpers for Python Tools: cron, file organizer, bulk rename, log analyzer (standard library only)."""
import argparse
import collections
import datetime as dt
import json
import os
import re
import shutil
import sys
import time

import pt_common as C

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
DAYS = {d: i for i, d in enumerate(["sun", "mon", "tue", "wed", "thu", "fri", "sat"])}
ALIASES = {"@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *", "@weekly": "0 0 * * 0", "@daily": "0 0 * * *", "@midnight": "0 0 * * *", "@hourly": "0 * * * *"}
DAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def parse_field(text, lo, hi, names=None, dow=False):
    out = set()
    for part in text.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            if not s.isdigit() or int(s) < 1:
                raise ValueError("Invalid step '/%s'" % s)
            step = int(s)
        if part in ("*", "?", ""):
            a, b = lo, hi
        elif "-" in part:
            x, y = part.split("-", 1)
            a, b = conv(x, names), conv(y, names)
        else:
            a = conv(part, names)
            b = hi if step > 1 else a
        if dow:
            a = 0 if a == 7 and b == 7 else a
            b = 7 if b == 0 and a > 0 else b
        if a < lo or b > (7 if dow else hi) or a > b:
            raise ValueError("Value out of range in '%s' (allowed %d-%d)" % (text, lo, hi))
        for v in range(a, b + 1, step):
            out.add(v % 7 if dow else v)
    return out


def conv(tok, names):
    t = tok.lower()
    if names and t in names:
        return names[t]
    if not t.isdigit():
        raise ValueError("Unknown value '%s'" % tok)
    return int(t)


def parse_cron(expr):
    expr = ALIASES.get(expr.strip().lower(), expr.strip())
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError("A cron expression needs 5 fields (minute hour day-of-month month day-of-week), got %d" % len(parts))
    return {"minute": parse_field(parts[0], 0, 59), "hour": parse_field(parts[1], 0, 23), "dom": parse_field(parts[2], 1, 31), "month": parse_field(parts[3], 1, 12, MONTHS),
            "dow": parse_field(parts[4], 0, 6, DAYS, True), "dom_star": parts[2] in ("*", "?"), "dow_star": parts[4] in ("*", "?"), "parts": parts}


def next_runs(c, start, n=8):
    out = []
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    for _ in range(366 * 6):
        if day.month in c["month"]:
            dom_ok, dow_ok = day.day in c["dom"], ((day.weekday() + 1) % 7) in c["dow"]
            ok = (dom_ok or dow_ok) if (not c["dom_star"] and not c["dow_star"]) else (dom_ok and dow_ok)
            if ok:
                for h in sorted(c["hour"]):
                    for m in sorted(c["minute"]):
                        t = day.replace(hour=h, minute=m)
                        if t > start:
                            out.append(t)
                            if len(out) >= n:
                                return out
        day += dt.timedelta(days=1)
    return out


def describe_set(vals, lo, hi, unit, names=None):
    if len(vals) == hi - lo + 1:
        return "every %s" % unit
    vs = sorted(vals)
    lab = (lambda v: names[v]) if names else str
    if len(vs) > 1 and vs == list(range(vs[0], vs[-1] + 1)):
        return "%s through %s" % (lab(vs[0]), lab(vs[-1]))
    step = vs[1] - vs[0] if len(vs) > 1 else 0
    if len(vs) > 2 and vs == list(range(vs[0], hi + 1, step)) and vs[0] == lo:
        return "every %d %ss" % (step, unit)
    return ", ".join(lab(v) for v in vs)


def explain(c):
    p = c["parts"]
    mi = "every minute" if p[0] == "*" else "at minute %s" % describe_set(c["minute"], 0, 59, "minute")
    if p[0] == "0":
        mi = "on the hour"
    if p[0].startswith("*/"):
        mi = "every %s minutes" % p[0][2:]
    hr = "" if p[1] == "*" else ("past hour %s" % describe_set(c["hour"], 0, 23, "hour") if p[0] != "0" or len(c["hour"]) != 1 else "")
    if len(c["hour"]) == 1 and len(c["minute"]) == 1:
        mi, hr = "at %02d:%02d" % (min(c["hour"]), min(c["minute"])), ""
    parts = [mi + (" " + hr if hr else "")]
    if not c["dom_star"]:
        parts.append("on day-of-month %s" % describe_set(c["dom"], 1, 31, "day"))
    if not c["dow_star"]:
        parts.append("on %s" % describe_set(c["dow"], 0, 6, "day", DAY_NAMES))
    if p[3] not in ("*", "?"):
        parts.append("in %s" % describe_set(c["month"], 1, 12, "month", {i: MONTH_NAMES[i - 1] for i in range(1, 13)}))
    if not c["dom_star"] and not c["dow_star"]:
        parts.append("(a day matches if EITHER day-of-month OR day-of-week matches)")
    s = ", ".join(parts)
    return s[:1].upper() + s[1:]


def cmd_cron(a):
    try:
        c = parse_cron(a.expr)
    except ValueError as e:
        C.emit("Cron Expression Builder", "Invalid expression", [C.notice("bad", str(e)), C.text_block("Format:  minute hour day-of-month month day-of-week\nExample: 30 9 * * 1-5   (09:30 on weekdays)")])
        return
    now = dt.datetime.now().replace(second=0, microsecond=0)
    runs = next_runs(c, now)
    rows = [[i + 1, r.strftime("%Y-%m-%d %H:%M"), DAY_NAMES[(r.weekday() + 1) % 7], ("in %s" % str(r - now))] for i, r in enumerate(runs)]
    C.emit("Cron Expression Builder", explain(c), [C.kv([("Expression", " ".join(c["parts"])), ("Meaning", explain(c))]),
           C.table(["#", "Next run (local time)", "Weekday", "From now"], rows) if rows else C.notice("warn", "This expression never runs (for example Feb 30)."),
           C.notice("info", "Standard 5-field cron. Times shown in this machine's local time zone.")], expression=" ".join(c["parts"]))


# ---------------------------------------------------------------- file organizer / renamer
CATS = {"Images": ".jpg .jpeg .png .gif .bmp .webp .svg .tiff .heic .ico", "Documents": ".pdf .doc .docx .txt .md .rtf .odt .xls .xlsx .ppt .pptx .csv .epub", "Code": ".py .js .ts .java .c .cpp .h .cs .go .rs .rb .php .sh .html .css .json .yaml .yml .toml .ipynb .sql",
        "Archives": ".zip .tar .gz .tgz .bz2 .7z .rar .xz", "Audio": ".mp3 .wav .flac .aac .ogg .m4a", "Video": ".mp4 .mkv .avi .mov .wmv .webm", "Installers": ".exe .msi .dmg .pkg .deb .rpm .apk"}
EXT_CAT = {e: c for c, es in CATS.items() for e in es.split()}
UNDO_NAME = ".python-tools-undo-%s.json"


def free_name(path):
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    i = 1
    while os.path.exists("%s (%d)%s" % (base, i, ext)):
        i += 1
    return "%s (%d)%s" % (base, i, ext)


def top_files(folder, glob=None):
    import fnmatch
    for name in sorted(os.listdir(folder)):
        full = os.path.join(folder, name)
        if name.startswith(".") or not os.path.isfile(full) or os.path.islink(full):
            continue
        if glob and not fnmatch.fnmatch(name, glob):
            continue
        yield name, full


def save_manifest(root, moves, kind):
    d = os.path.join(root, ".python-tools", "undo")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "%s-%s.json" % (kind, time.strftime("%Y%m%d-%H%M%S")))
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"kind": kind, "moves": moves, "created": time.time()}, fh, indent=1)
    return p


def do_moves(moves):
    done, failed = [], []
    for src, dst in moves:
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            final = free_name(dst)
            shutil.move(src, final)
            done.append([src, final])
        except OSError as e:
            failed.append([src, str(e)])
    return done, failed


def cmd_organize(a):
    folder = os.path.abspath(a.dir)
    if not os.path.isdir(folder):
        C.fail("Folder not found: %s" % folder)
    plan = []
    for name, full in top_files(folder, a.glob or None):
        cat = EXT_CAT.get(os.path.splitext(name)[1].lower(), "Other")
        plan.append((full, os.path.join(folder, cat, name), cat, name))
    if not plan:
        C.emit("File Organizer", "Nothing to organize", [C.notice("info", "No loose files found in %s." % folder)])
        return
    counts = collections.Counter(p[2] for p in plan)
    rows = [[p[3], p[2], os.path.relpath(p[1], folder)] for p in plan]
    if not a.apply:
        C.emit("File Organizer", "Preview: %d file(s) into %d folder(s)" % (len(plan), len(counts)), [C.stats([(k, v, None) for k, v in counts.most_common()]), C.table(["File", "Category", "Will move to"], rows),
               C.notice("info", "Preview only. Nothing has moved. An undo file is written when you apply.")], count=len(plan))
        return
    done, failed = do_moves([(p[0], p[1]) for p in plan])
    manifest = save_manifest(a.root, done, "organize") if done else None
    blocks = [C.notice("ok" if not failed else "warn", "%d file(s) moved%s." % (len(done), ", %d failed" % len(failed) if failed else ""))]
    if manifest:
        blocks.append(C.notice("info", "Undo file: %s (use 'Undo File Operation')." % os.path.relpath(manifest, a.root)))
    if failed:
        blocks.append(C.table(["File", "Error"], failed))
    C.emit("File Organizer", "%d moved" % len(done), blocks, manifest=manifest)


def cmd_rename(a):
    folder = os.path.abspath(a.dir)
    if not os.path.isdir(folder):
        C.fail("Folder not found: %s" % folder)
    plan, seen, n = [], set(), a.start
    existing = {x for x in os.listdir(folder)}
    for name, full in top_files(folder, a.glob or None):
        stem, ext = os.path.splitext(name)
        if a.mode == "regex":
            try:
                new = re.sub(a.pattern, a.repl, name)
            except (re.error, IndexError) as e:
                C.fail("Invalid pattern or replacement: %s" % e)
        elif a.mode == "lower":
            new = stem.lower() + ext.lower()
        elif a.mode == "upper":
            new = stem.upper() + ext.lower()
        elif a.mode == "title":
            new = stem.title() + ext.lower()
        elif a.mode == "snake":
            new = re.sub(r"[^A-Za-z0-9]+", "_", stem).strip("_").lower() + ext.lower()
        else:
            new = "%s%0*d%s" % (a.prefix, a.pad, n, ext)
            n += 1
        status = "ok"
        if new == name:
            status = "unchanged"
        elif not new or "/" in new or "\\" in new:
            status = "invalid name"
        elif new in seen or (new in existing and new != name):
            status = "conflict"
        else:
            seen.add(new)
        plan.append((name, new, status, full))
    todo = [p for p in plan if p[2] == "ok"]
    rows = [[p[0], p[1], p[2]] for p in plan if p[2] != "unchanged"]
    if not a.apply:
        C.emit("Bulk File Renamer", "Preview: %d rename(s)" % len(todo), [C.stats([("Will rename", len(todo), "ok"), ("Conflicts or invalid", sum(1 for p in plan if p[2] in ("conflict", "invalid name")), "warn"), ("Unchanged", sum(1 for p in plan if p[2] == "unchanged"), None)]),
               C.table(["Current name", "New name", "Status"], rows) if rows else C.notice("info", "No file would change."), C.notice("info", "Preview only. Nothing has been renamed.")], count=len(todo))
        return
    moves = [(p[3], os.path.join(folder, p[1])) for p in todo]
    done = []
    for src, dst in moves:
        os.rename(src, dst)
        done.append([src, dst])
    manifest = save_manifest(a.root, done, "rename") if done else None
    C.emit("Bulk File Renamer", "%d renamed" % len(done), [C.notice("ok", "%d file(s) renamed." % len(done))] + ([C.notice("info", "Undo file: %s" % os.path.relpath(manifest, a.root))] if manifest else []), manifest=manifest)


def cmd_undo(a):
    with open(a.manifest, encoding="utf-8") as fh:
        data = json.load(fh)
    ok, bad = 0, []
    for src, dst in reversed(data["moves"]):
        try:
            if not os.path.exists(dst):
                bad.append([dst, "no longer exists"])
            elif os.path.exists(src):
                bad.append([dst, "original name is occupied"])
            else:
                os.makedirs(os.path.dirname(src), exist_ok=True)
                shutil.move(dst, src)
                ok += 1
        except OSError as e:
            bad.append([dst, str(e)])
    for src, dst in data["moves"]:
        d = os.path.dirname(dst)
        try:
            if d != os.path.dirname(src) and not os.listdir(d):
                os.rmdir(d)
        except OSError:
            pass
    if not bad:
        os.rename(a.manifest, a.manifest + ".done")
    C.emit("Undo File Operation", "%d restored" % ok, [C.notice("ok" if not bad else "warn", "%d file(s) restored%s." % (ok, ", %d could not be restored" % len(bad) if bad else ""))] + ([C.table(["File", "Reason"], bad)] if bad else []))


# ---------------------------------------------------------------- logs
LEVEL = re.compile(r"\b(CRITICAL|FATAL|ERROR|WARN(?:ING)?|INFO|DEBUG|TRACE)\b")
TS = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}):(\d{2}):(\d{2})")


def normalize(msg):
    msg = TS.sub("", msg)
    msg = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "<uuid>", msg, flags=re.I)
    msg = re.sub(r"0x[0-9a-fA-F]+", "<hex>", msg)
    msg = re.sub(r"\d+(\.\d+)?", "#", msg)
    return " ".join(msg.split())[:140]


def cmd_logs(a):
    path = a.file
    if not os.path.isfile(path):
        C.fail("File not found: %s" % path)
    levels = collections.Counter()
    msgs = {"ERROR": collections.Counter(), "WARNING": collections.Counter()}
    hours = collections.Counter()
    first = last = None
    n = tb = 0
    examples = {}
    tb_end = collections.Counter()
    prev_tb = False
    size = os.path.getsize(path)
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            n += 1
            if n > 3000000:
                break
            m = LEVEL.search(line)
            t = TS.search(line)
            if t:
                stamp = "%s %s:%s:%s" % (t.group(1), t.group(2), t.group(3), t.group(4))
                first = first or stamp
                last = stamp
            if m:
                lv = m.group(1)
                lv = {"FATAL": "CRITICAL", "WARN": "WARNING"}.get(lv, lv)
                levels[lv] += 1
                if lv in ("ERROR", "CRITICAL", "WARNING"):
                    key = "ERROR" if lv != "WARNING" else "WARNING"
                    nm = normalize(line[m.end():])
                    msgs[key][nm] += 1
                    examples.setdefault(nm, n)
                    if t and key == "ERROR":
                        hours[t.group(1) + " " + t.group(2) + ":00"] += 1
            if "Traceback (most recent call last)" in line:
                tb += 1
                prev_tb = True
            elif prev_tb and line.strip() and not line.startswith((" ", "\t", "Traceback")):
                tb_end[line.strip()[:110]] += 1
                prev_tb = False
    blocks = [C.stats([("Lines", n, None), ("Errors", levels["ERROR"] + levels["CRITICAL"], "bad" if levels["ERROR"] + levels["CRITICAL"] else "ok"), ("Warnings", levels["WARNING"], "warn" if levels["WARNING"] else "ok"),
                       ("Python tracebacks", tb, "bad" if tb else "ok"), ("Size", "%.1f MB" % (size / 1048576.0) if size > 1048576 else "%.1f KB" % (size / 1024.0), None)])]
    if first:
        blocks.append(C.kv([("First timestamp", first), ("Last timestamp", last)]))
    if levels:
        blocks.append(C.table(["Level", "Count"], [[k, v] for k, v in levels.most_common()]))
    for key, label in (("ERROR", "Most frequent errors"), ("WARNING", "Most frequent warnings")):
        if msgs[key]:
            blocks.append(C.table([label, "Times", "First at line"], [[m_, c, examples[m_]] for m_, c in msgs[key].most_common(15)]))
    if tb_end:
        blocks.append(C.table(["Exception ending a traceback", "Times"], [[k, v] for k, v in tb_end.most_common(10)]))
    if hours:
        blocks.append(C.table(["Busiest error hours", "Errors"], [[k, v] for k, v in hours.most_common(8)]))
    if not levels and not tb:
        blocks.append(C.notice("info", "No log levels (ERROR, WARNING, INFO...) were recognized. The file may use another format."))
    C.emit("Log File Analyzer", "%d lines, %d errors, %d warnings" % (n, levels["ERROR"] + levels["CRITICAL"], levels["WARNING"]), blocks)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["cron", "organize", "rename", "undo", "logs"])
    ap.add_argument("--root", default=".")
    ap.add_argument("--exclude", default="")
    ap.add_argument("--expr", default="")
    ap.add_argument("--dir", default=".")
    ap.add_argument("--glob", default="")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--mode", default="regex")
    ap.add_argument("--pattern", default="")
    ap.add_argument("--repl", default="")
    ap.add_argument("--prefix", default="file_")
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--pad", type=int, default=3)
    ap.add_argument("--manifest", default="")
    ap.add_argument("--file", default="")
    a = ap.parse_args()
    a.root = os.path.abspath(a.root)
    {"cron": cmd_cron, "organize": cmd_organize, "rename": cmd_rename, "undo": cmd_undo, "logs": cmd_logs}[a.command](a)


if __name__ == "__main__":
    main()
