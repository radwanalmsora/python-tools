#!/usr/bin/env python3
"""Runtime performance tools for Python Tools: profile, memory, time. Standard library only.

The parent process launches this same file as a child ("_child") that runs the target script,
so a crashing or exiting script cannot take the helper down.
"""
import argparse
import cProfile
import json
import os
import pstats
import runpy
import statistics
import subprocess
import sys
import tempfile
import time

import pt_common as C


def child(mode, script, out, args):
    sys.argv = [script] + args
    sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
    err = None
    if mode == "profile":
        pr = cProfile.Profile()
        pr.enable()
        try:
            runpy.run_path(script, run_name="__main__")
        except SystemExit as e:
            err = None if e.code in (None, 0) else "Exited with status %s" % e.code
        except BaseException as e:  # noqa: BLE001
            err = "%s: %s" % (type(e).__name__, e)
        pr.disable()
        ps = pstats.Stats(pr)
        rows = []
        for (f, line, name), (cc, nc, tt, ct, _) in ps.stats.items():
            rows.append({"file": f, "line": line, "name": name, "calls": nc, "tt": tt, "ct": ct})
        with open(out, "w") as fh:
            json.dump({"total": ps.total_tt, "rows": rows, "error": err}, fh)
    else:
        import tracemalloc
        tracemalloc.start(15)
        try:
            runpy.run_path(script, run_name="__main__")
        except SystemExit as e:
            err = None if e.code in (None, 0) else "Exited with status %s" % e.code
        except BaseException as e:  # noqa: BLE001
            err = "%s: %s" % (type(e).__name__, e)
        cur, peak = tracemalloc.get_traced_memory()
        snap = tracemalloc.take_snapshot().filter_traces((tracemalloc.Filter(False, "<frozen*"), tracemalloc.Filter(False, tracemalloc.__file__)))
        top = [{"file": st.traceback[0].filename, "line": st.traceback[0].lineno, "size": st.size, "count": st.count} for st in snap.statistics("lineno")[:25]]
        with open(out, "w") as fh:
            json.dump({"current": cur, "peak": peak, "top": top, "error": err}, fh)


def run_child(mode, a, root):
    fd, out = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    cmd = [sys.executable, os.path.abspath(__file__), "_child", mode, "--script", a.script, "--out", out, "--"] + a.args
    try:
        p = subprocess.run(cmd, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=a.timeout)
    except subprocess.TimeoutExpired:
        C.fail("The script did not finish within %d seconds." % a.timeout)
    try:
        with open(out, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        C.fail("The script crashed before results were produced.\n" + p.stderr.decode("utf-8", "replace")[-800:])
    finally:
        try:
            os.remove(out)
        except OSError:
            pass
    return data, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def rel(root, f):
    try:
        full = os.path.abspath(f)
        if os.path.commonpath([root, full]) == root and "site-packages" not in full and os.path.isfile(full):
            return os.path.relpath(full, root).replace(os.sep, "/")
    except ValueError:
        pass
    return None


def fmt_bytes(n):
    return ("%.1f MB" % (n / 1048576.0)) if n >= 1048576 else ("%.1f KB" % (n / 1024.0))


def cmd_profile(a, root):
    data, out, err = run_child("profile", a, root)
    total = data["total"] or 1e-9
    rows, links = [], []
    for r in sorted(data["rows"], key=lambda r: -r["tt"])[:30]:
        share = 100.0 * r["tt"] / total
        rf = rel(root, r["file"])
        rows.append(["%s" % r["name"], "%s:%s" % (os.path.basename(r["file"]), r["line"]), r["calls"], round(r["tt"], 4), round(r["ct"], 4), round(share, 1), "bottleneck" if share >= 20 else ""])
        links.append(C.link(rf, r["line"]) if rf else None)
    blocks = [C.stats([("Total CPU time", "%.3fs" % total, None), ("Functions measured", len(data["rows"]), None)])]
    if data.get("error"):
        blocks.append(C.notice("warn", "The script ended with: %s. Results cover the part that ran." % data["error"]))
    blocks.append(C.table(["Function", "Location", "Calls", "Own time (s)", "Cumulative (s)", "Own time %", "Flag"], rows, links))
    blocks.append(C.notice("info", "Own time excludes sub-calls; a function above 20% of total own time is flagged as a bottleneck. cProfile adds overhead, so absolute times are inflated."))
    if out.strip():
        blocks.append(C.text_block("Script output (last lines):\n" + "\n".join(out.strip().splitlines()[-15:])))
    C.emit("CPU Profiler", "%.3fs total, top: %s" % (total, rows[0][0] if rows else "-"), blocks)


def cmd_memory(a, root):
    data, out, err = run_child("memory", a, root)
    rows, links = [], []
    for t in data["top"]:
        rf = rel(root, t["file"])
        rows.append([fmt_bytes(t["size"]), t["count"], "%s:%s" % (os.path.basename(t["file"]), t["line"])])
        links.append(C.link(rf, t["line"]) if rf else None)
    blocks = [C.stats([("Peak memory", fmt_bytes(data["peak"]), None), ("Still allocated at exit", fmt_bytes(data["current"]), None)])]
    if data.get("error"):
        blocks.append(C.notice("warn", "The script ended with: %s." % data["error"]))
    blocks.append(C.table(["Allocated", "Blocks", "Line"], rows, links))
    blocks.append(C.notice("info", "Measured with tracemalloc (Python allocations only; native extension memory is not included)."))
    C.emit("Memory Profiler", "Peak %s" % fmt_bytes(data["peak"]), blocks)


def cmd_time(a, root):
    samples = []
    last_err = ""
    for _ in range(a.runs):
        t0 = time.perf_counter()
        try:
            p = subprocess.run([sys.executable, a.script] + a.args, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=a.timeout)
        except subprocess.TimeoutExpired:
            C.fail("A run did not finish within %d seconds." % a.timeout)
        samples.append(time.perf_counter() - t0)
        if p.returncode != 0:
            last_err = p.stderr.decode("utf-8", "replace")[-400:]
    mean = statistics.mean(samples)
    sd = statistics.stdev(samples) if len(samples) > 1 else 0.0
    blocks = [C.stats([("Runs", len(samples), None), ("Mean", "%.3fs" % mean, None), ("Fastest", "%.3fs" % min(samples), "ok"), ("Slowest", "%.3fs" % max(samples), None), ("Std dev", "%.3fs" % sd, None)]),
              C.table(["Run", "Wall time (s)"], [[i + 1, round(s, 4)] for i, s in enumerate(samples)])]
    if last_err:
        blocks.insert(0, C.notice("warn", "At least one run exited with an error:\n" + last_err))
    C.emit("Execution Time Analyzer", "mean %.3fs over %d runs" % (mean, len(samples)), blocks, samples=samples, mean=mean, stdev=sd)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["profile", "memory", "time", "_child"])
    ap.add_argument("mode", nargs="?")
    ap.add_argument("--root", default=".")
    ap.add_argument("--exclude", default="")
    ap.add_argument("--script", required=False)
    ap.add_argument("--out", default="")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--timeout", type=int, default=300)
    argv = sys.argv[1:]
    script_args = []
    if "--" in argv:
        i = argv.index("--")
        argv, script_args = argv[:i], argv[i + 1:]
    a = ap.parse_args(argv)
    a.args = script_args
    if a.command == "_child":
        child(a.mode, a.script, a.out, a.args)
        return
    root = os.path.abspath(a.root)
    if not a.script or not os.path.isfile(a.script):
        C.fail("Script not found: %s" % a.script)
    a.script = os.path.abspath(a.script)
    {"profile": cmd_profile, "memory": cmd_memory, "time": cmd_time}[a.command](a, root)


if __name__ == "__main__":
    main()
