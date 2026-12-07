#!/usr/bin/env python3
"""SQLite toolkit and ORM model inspector for Python Tools (standard library only, Python 3.8+)."""
import argparse
import ast
import csv
import hashlib
import os
import pathlib
import re
import shutil
import sqlite3
import sys
import time

import pt_common as C
import pt_analyzer as A


def q(name):
    return '"%s"' % name.replace('"', '""')


def connect(path, write=False):
    if not os.path.isfile(path):
        C.fail("Database file not found: %s" % path)
    if write:
        return sqlite3.connect(path)
    return sqlite3.connect(pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro", uri=True)


def friendly(e):
    return "%s: %s" % (type(e).__name__, e)


def tables_of(conn):
    return [r for r in conn.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY type, name")]


def cmd_tables(a):
    conn = connect(a.db)
    rows = []
    for name, typ in tables_of(conn):
        try:
            n = conn.execute("SELECT COUNT(*) FROM %s" % q(name)).fetchone()[0]
        except sqlite3.Error:
            n = None
        cols = len(conn.execute("PRAGMA table_info(%s)" % q(name)).fetchall())
        idx = len(conn.execute("PRAGMA index_list(%s)" % q(name)).fetchall()) if typ == "table" else 0
        rows.append([name, typ, n, cols, idx])
    size = os.path.getsize(a.db)
    ver = conn.execute("select sqlite_version()").fetchone()[0]
    C.emit("SQLite Browser", "%d table(s)/view(s) in %s" % (len(rows), os.path.basename(a.db)),
           [C.stats([("Tables and views", len(rows), None), ("Size", "%.1f KB" % (size / 1024.0), None), ("SQLite", ver, None)]),
            C.table(["Name", "Type", "Rows", "Columns", "Indexes"], rows) if rows else C.notice("info", "The database has no tables yet.")])


def cmd_table(a):
    conn = connect(a.db)
    t = a.table
    if t not in [r[0] for r in tables_of(conn)]:
        C.fail("Table not found: %s" % t)
    cols = conn.execute("PRAGMA table_info(%s)" % q(t)).fetchall()
    idx = conn.execute("PRAGMA index_list(%s)" % q(t)).fetchall()
    fks = conn.execute("PRAGMA foreign_key_list(%s)" % q(t)).fetchall()
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()[0]
    cur = conn.execute("SELECT * FROM %s LIMIT 50" % q(t))
    names = [d[0] for d in cur.description]
    sample = [[(v if isinstance(v, (int, float, type(None))) else (str(v)[:80] if not isinstance(v, bytes) else "<%d bytes>" % len(v))) for v in r] for r in cur.fetchall()]
    n = conn.execute("SELECT COUNT(*) FROM %s" % q(t)).fetchone()[0]
    blocks = [C.stats([("Rows", n, None), ("Columns", len(cols), None), ("Indexes", len(idx), None), ("Foreign keys", len(fks), None)]),
              C.table(["#", "Column", "Type", "Not null", "Default", "Primary key"], [[c[0], c[1], c[2], "yes" if c[3] else "", c[4] if c[4] is not None else "", c[5] or ""] for c in cols])]
    if idx:
        blocks.append(C.table(["Index", "Unique", "Columns"], [[i[1], "yes" if i[2] else "", ", ".join(x[2] for x in conn.execute("PRAGMA index_info(%s)" % q(i[1])))] for i in idx]))
    if fks:
        blocks.append(C.table(["Column", "References", "On delete"], [[f[3], "%s(%s)" % (f[2], f[4]), f[6]] for f in fks]))
    blocks.append(C.text_block(sql))
    blocks.append(C.table(names, sample) if sample else C.notice("info", "The table is empty."))
    C.emit("Table Inspector: %s" % t, "%d rows, %d columns" % (n, len(cols)), blocks)


def run_sql(conn, sql, limit):
    cur = conn.execute(sql)
    if cur.description:
        names = [d[0] for d in cur.description]
        data = cur.fetchmany(limit + 1)
        rows = [[(v if isinstance(v, (int, float, type(None))) else (str(v)[:200] if not isinstance(v, bytes) else "<%d bytes>" % len(v))) for v in r] for r in data[:limit]]
        return names, rows, len(data) > limit
    return None, [], False


def cmd_query(a):
    sql = open(a.sql_file, encoding="utf-8").read().strip()
    if not sql:
        C.fail("The query is empty.")
    conn = connect(a.db, a.write)
    t0 = time.perf_counter()
    try:
        if a.write and sql.count(";") > 1 and sqlite3.complete_statement(sql):
            before = conn.total_changes
            conn.executescript(sql)
            conn.commit()
            C.emit("SQL Query Runner", "Script executed, %d row change(s)" % (conn.total_changes - before), [C.notice("ok", "Script executed. %d row change(s)." % (conn.total_changes - before))])
            return
        names, rows, more = run_sql(conn, sql, a.limit)
        ms = (time.perf_counter() - t0) * 1000
        if names is None:
            conn.commit()
            C.emit("SQL Query Runner", "%d row(s) affected" % conn.total_changes, [C.notice("ok", "Statement executed in %.1f ms. %d row(s) affected." % (ms, conn.total_changes))])
            return
        blocks = [C.table(names, rows) if rows else C.notice("info", "The query returned no rows.")]
        if more:
            blocks.append(C.notice("warn", "Output limited to %d rows." % a.limit))
        C.emit("SQL Query Runner", "%d row(s) in %.1f ms" % (len(rows), ms), blocks)
    except sqlite3.Error as e:
        if "readonly" in str(e).lower():
            C.emit("SQL Query Runner", "Blocked: read-only", [C.notice("warn", "The database is opened read-only. Statements that change data need confirmation in the extension.")])
        else:
            C.emit("SQL Query Runner", "SQL error", [C.notice("bad", friendly(e))])
    finally:
        conn.close()


def cmd_plan(a):
    sql = open(a.sql_file, encoding="utf-8").read().strip().rstrip(";")
    if not re.match(r"(?is)^\s*(select|with)\b", sql):
        C.fail("Query analysis supports SELECT statements only (nothing is executed otherwise).")
    conn = connect(a.db)
    try:
        plan = conn.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
        t0 = time.perf_counter()
        n = len(conn.execute(sql).fetchmany(100000))
        ms = (time.perf_counter() - t0) * 1000
    except sqlite3.Error as e:
        C.emit("Query Performance Analyzer", "SQL error", [C.notice("bad", friendly(e))])
        return
    rows, tips = [], []
    for p in plan:
        d = p[3]
        scan = d.startswith("SCAN") and "USING" not in d
        rows.append([p[0], d, "full table scan" if scan else ""])
        if scan:
            m = re.match(r"SCAN (?:TABLE )?(\S+)", d)
            tips.append("'%s' is read row by row. If your WHERE or JOIN uses a column of it, an index on that column can help: CREATE INDEX idx_%s_col ON %s(col);" % (m.group(1) if m else "table", m.group(1) if m else "t", m.group(1) if m else "t"))
        if "TEMP B-TREE" in d:
            tips.append("A temporary sort structure is built (%s). An index matching ORDER BY / GROUP BY avoids it." % d.split("USE TEMP B-TREE FOR")[-1].strip())
    blocks = [C.stats([("Execution time", "%.1f ms" % ms, "ok" if ms < 100 else "warn"), ("Rows (up to 100000)", n, None)]), C.table(["Step", "Plan", "Flag"], rows)]
    if tips:
        blocks.append(C.table(["Suggestions"], [[t] for t in dict.fromkeys(tips)]))
    else:
        blocks.append(C.notice("ok", "The plan uses indexes and avoids full scans."))
    blocks.append(C.notice("info", "Timing is from this one run on this machine; the OS cache makes repeat runs faster."))
    C.emit("Query Performance Analyzer", "%.1f ms, %d row(s)" % (ms, n), blocks)


def cmd_schema(a):
    conn = connect(a.db)
    lines = ["erDiagram"]
    rels = []
    for name, typ in tables_of(conn):
        if typ != "table":
            continue
        lines.append("  %s {" % re.sub(r"\W", "_", name))
        fk_cols = {f[3] for f in conn.execute("PRAGMA foreign_key_list(%s)" % q(name))}
        for c in conn.execute("PRAGMA table_info(%s)" % q(name)):
            tag = " PK" if c[5] else (" FK" if c[1] in fk_cols else "")
            lines.append("    %s %s%s" % (re.sub(r"\W", "_", (c[2] or "TEXT").split("(")[0] or "TEXT"), re.sub(r"\W", "_", c[1]), tag))
        lines.append("  }")
        for f in conn.execute("PRAGMA foreign_key_list(%s)" % q(name)):
            rels.append("  %s ||--o{ %s : \"%s\"" % (re.sub(r"\W", "_", f[2]), re.sub(r"\W", "_", name), f[3]))
    content = "```mermaid\n" + "\n".join(lines + rels) + "\n```\n"
    if len(lines) == 1:
        C.emit("Schema Visualizer", "No tables", [C.notice("info", "The database has no tables.")], content="")
        return
    C.emit("Schema Visualizer", "%d table(s), %d relationship(s)" % (len(lines) and sum(1 for ln in lines if ln.endswith("{")), len(rels)),
           [C.notice("info", "Paste into a Markdown file with Mermaid support (GitHub, GitLab, VS Code Mermaid extensions) or mermaid.live."), C.text_block(content)], content=content, filename="docs/schema.md")


def schema_of(path):
    conn = connect(path)
    out = {}
    for name, typ in tables_of(conn):
        cols = {c[1]: (c[2], c[3], c[5]) for c in conn.execute("PRAGMA table_info(%s)" % q(name))}
        try:
            n = conn.execute("SELECT COUNT(*) FROM %s" % q(name)).fetchone()[0]
        except sqlite3.Error:
            n = None
        out[name] = (cols, n)
    return out


def cmd_compare(a):
    x, y = schema_of(a.db), schema_of(a.db2)
    rows = []
    for t in sorted(set(x) | set(y)):
        if t not in y:
            rows.append([t, "", "only in A"]); continue
        if t not in x:
            rows.append([t, "", "only in B"]); continue
        for c in sorted(set(x[t][0]) | set(y[t][0])):
            if c not in y[t][0]:
                rows.append([t, c, "column only in A"])
            elif c not in x[t][0]:
                rows.append([t, c, "column only in B"])
            elif x[t][0][c] != y[t][0][c]:
                rows.append([t, c, "definition differs: %s vs %s" % (x[t][0][c][0], y[t][0][c][0])])
    counts = [[t, x[t][1], y[t][1]] for t in sorted(set(x) & set(y)) if x[t][1] != y[t][1]]
    blocks = [C.kv([("A", a.db), ("B", a.db2)]), C.table(["Table", "Column", "Difference"], rows) if rows else C.notice("ok", "The schemas are identical.")]
    if counts:
        blocks.append(C.table(["Table", "Rows in A", "Rows in B"], counts))
    C.emit("Database Comparison", "%d schema difference(s), %d row-count difference(s)" % (len(rows), len(counts)), blocks)


def cmd_backup(a):
    src = connect(a.db)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    dst = sqlite3.connect(a.out)
    with dst:
        src.backup(dst)
    dst.close()
    C.emit("Database Backup", "Backup created (%.1f KB)" % (os.path.getsize(a.out) / 1024.0), [C.notice("ok", "Backup written to %s" % a.out)])


def cmd_restore(a):
    bk = sqlite3.connect(pathlib.Path(os.path.abspath(a.backup)).as_uri() + "?mode=ro", uri=True)
    ok = bk.execute("PRAGMA integrity_check").fetchone()[0]
    if ok != "ok":
        C.fail("The backup failed its integrity check: %s" % ok)
    safe = os.path.join(os.path.dirname(os.path.abspath(a.out)), "pre-restore-%s.db" % time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(os.path.dirname(safe), exist_ok=True)
    if os.path.isfile(a.db):
        cur = connect(a.db)
        d = sqlite3.connect(safe)
        with d:
            cur.backup(d)
        d.close(); cur.close()
    target = sqlite3.connect(a.db)
    with target:
        bk.backup(target)
    target.close(); bk.close()
    C.emit("Database Restore", "Restored", [C.notice("ok", "Database restored from the backup."), C.notice("info", "The previous state was saved as %s" % safe)])


def cmd_export_csv(a):
    conn = connect(a.db)
    cur = conn.execute("SELECT * FROM %s" % q(a.table))
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([d[0] for d in cur.description])
        n = 0
        for r in cur:
            w.writerow(["" if v is None else (v if not isinstance(v, bytes) else v.hex()) for v in r])
            n += 1
    C.emit("Database Exporter", "%d row(s) exported" % n, [C.notice("ok", "Saved %s" % a.out)])


def cmd_export_sql(a):
    conn = connect(a.db)
    with open(a.out, "w", encoding="utf-8") as fh:
        n = 0
        for line in conn.iterdump():
            fh.write(line + "\n")
            n += 1
    C.emit("Database Exporter", "SQL dump written (%d statements)" % n, [C.notice("ok", "Saved %s" % a.out)])


def clean(name, i):
    n = re.sub(r"\W+", "_", name.strip()).strip("_") or "col%d" % (i + 1)
    return ("c_" + n) if n[0].isdigit() else n


def cmd_import_csv(a):
    with open(a.csv, newline="", encoding="utf-8-sig") as fh:
        rd = csv.reader(fh)
        try:
            header = next(rd)
        except StopIteration:
            C.fail("The CSV file is empty.")
        cols = []
        for i, h in enumerate(header):
            c, k = clean(h, i), 2
            base = c
            while c in cols:
                c = "%s_%d" % (base, k); k += 1
            cols.append(c)
        rows = [r + [""] * (len(cols) - len(r)) if len(r) < len(cols) else r[:len(cols)] for r in rd]
    conn = connect(a.db, True)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS %s (%s)" % (q(a.table), ", ".join("%s TEXT" % q(c) for c in cols)))
        existing = [r[1] for r in conn.execute("PRAGMA table_info(%s)" % q(a.table))]
        if existing != cols:
            C.fail("Table '%s' exists with different columns (%s). Pick another table name." % (a.table, ", ".join(existing)))
        with conn:
            conn.executemany("INSERT INTO %s VALUES (%s)" % (q(a.table), ",".join("?" * len(cols))), rows)
    finally:
        conn.close()
    C.emit("Database Importer", "%d row(s) imported into %s" % (len(rows), a.table), [C.notice("ok", "Imported %d row(s). All columns are TEXT; convert types as needed." % len(rows)), C.table(["Columns"], [[c] for c in cols])])


# ---------------------------------------------------------------- migrations
def mig_files(d):
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d) if f.endswith(".sql") and re.match(r"^[\w.\-]+$", f))


def checksum(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]


def ensure_table(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL, checksum TEXT NOT NULL)")


def cmd_mig_status(a):
    files = mig_files(a.dir)
    applied = {}
    if os.path.isfile(a.db):
        conn = sqlite3.connect(a.db)
        ensure_table(conn)
        conn.commit()
        applied = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT version, applied_at, checksum FROM schema_migrations")}
        conn.close()
    rows, pending, changed = [], 0, 0
    for f in files:
        cs = checksum(os.path.join(a.dir, f))
        if f in applied:
            if applied[f][1] != cs:
                changed += 1
                rows.append([f, "applied, then edited", applied[f][0]])
            else:
                rows.append([f, "applied", applied[f][0]])
        else:
            pending += 1
            rows.append([f, "pending", ""])
    missing = [v for v in applied if v not in files]
    blocks = [C.stats([("Applied", len(applied) - len(missing), "ok"), ("Pending", pending, "warn" if pending else "ok"), ("Edited after applying", changed, "bad" if changed else "ok")])]
    blocks.append(C.table(["Migration", "Status", "Applied at"], rows) if rows else C.notice("info", "No .sql files in %s. Use 'New Migration' to create one." % a.dir))
    if changed:
        blocks.append(C.notice("warn", "A migration was edited after it was applied. Never edit applied migrations; add a new one instead."))
    if missing:
        blocks.append(C.notice("warn", "Applied but missing on disk: %s" % ", ".join(missing)))
    C.emit("Migration Manager", "%d pending" % pending, blocks, pending=pending)


def cmd_mig_apply(a):
    files = mig_files(a.dir)
    conn = sqlite3.connect(a.db)
    ensure_table(conn)
    conn.commit()
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    done = []
    for f in files:
        if f in applied:
            continue
        path = os.path.join(a.dir, f)
        sql = open(path, encoding="utf-8").read()
        script = "BEGIN;\n%s\n;INSERT INTO schema_migrations (version, applied_at, checksum) VALUES ('%s', '%s', '%s');\nCOMMIT;" % (sql, f.replace("'", ""), time.strftime("%Y-%m-%d %H:%M:%S"), checksum(path))
        try:
            conn.executescript(script)
            done.append(f)
        except sqlite3.Error as e:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            conn.close()
            C.emit("Migration Manager", "Failed at %s" % f, [C.notice("bad", "%s failed and was rolled back: %s" % (f, e)), C.notice("info", "Applied before the failure: %s" % (", ".join(done) or "none"))])
            return
    conn.close()
    C.emit("Migration Manager", "%d migration(s) applied" % len(done), [C.notice("ok" if done else "info", ("Applied: " + ", ".join(done)) if done else "Nothing to apply.")])


# ---------------------------------------------------------------- ORM model inspector
FIELD_RX = re.compile(r"(Column|mapped_column|Field|\w+Field|ForeignKey|relationship|ManyToManyField|OneToOneField)$")


def cmd_orm(a):
    sources, _ = C.load_sources(os.path.abspath(a.root), C.parse_exclude(a.exclude))
    rows, links, models = [], [], 0
    for s in sources:
        for st in ast.walk(s.tree):
            if not isinstance(st, ast.ClassDef):
                continue
            bases = [C.dotted(b) or "" for b in st.bases]
            fields = []
            for b in st.body:
                call, name = None, None
                if isinstance(b, ast.Assign) and isinstance(b.value, ast.Call) and isinstance(b.targets[0], ast.Name):
                    call, name = b.value, b.targets[0].id
                elif isinstance(b, ast.AnnAssign) and isinstance(b.target, ast.Name):
                    name = b.target.id
                    call = b.value if isinstance(b.value, ast.Call) else None
                    if call is None or not FIELD_RX.search(C.dotted(call.func) or ""):
                        if call is None and b.annotation is not None and "Mapped" in ast.dump(b.annotation):
                            fields.append((name, "Mapped", "", b.lineno))
                        continue
                if call is not None and FIELD_RX.search(C.dotted(call.func) or ""):
                    fn = C.dotted(call.func) or ""
                    typ = fn.split(".")[-1]
                    if typ in ("Column", "mapped_column") and call.args:
                        typ += " " + (A_unparse(call.args[0]))
                    opts = []
                    for k in call.keywords:
                        if k.arg in ("primary_key", "nullable", "unique", "index", "null", "blank", "max_length", "default", "related_name", "on_delete", "foreign_key"):
                            opts.append("%s=%s" % (k.arg, A_unparse(k.value)))
                    for arg in call.args:
                        if isinstance(arg, ast.Call) and (C.dotted(arg.func) or "").endswith("ForeignKey"):
                            opts.append("FK -> " + A_unparse(arg.args[0]) if arg.args else "FK")
                    fields.append((name, typ, ", ".join(opts), b.lineno))
            is_model = fields and (any(re.search(r"(Base|Model|DeclarativeBase|SQLModel)$", x) for x in bases) or any(f[1].startswith(("Column", "mapped_column")) for f in fields))
            if not is_model:
                continue
            models += 1
            fw = "Django" if any("models.Model" in x for x in bases) else ("SQLModel" if any("SQLModel" in x for x in bases) else "SQLAlchemy" if any(f[1].startswith(("Column", "mapped_column", "Mapped")) for f in fields) else "ORM")
            for name, typ, opts, line in fields:
                rows.append([st.name, fw, name, typ, opts, s.rel, line]); links.append(C.link(s.rel, line))
    if not rows:
        C.emit("ORM Inspector", "No models found", [C.notice("info", "No SQLAlchemy, SQLModel or Django model classes were detected.")])
        return
    C.emit("ORM Inspector", "%d model(s), %d field(s)" % (models, len(rows)), [C.table(["Model", "Framework", "Field", "Type", "Options", "File", "Line"], rows, links)])


def A_unparse(n):
    try:
        return ast.unparse(n)
    except Exception:
        return C.dotted(n) or "?"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["tables", "table", "query", "plan", "schema", "compare", "backup", "restore", "export-csv", "export-sql", "import-csv", "migrations-status", "migrations-apply", "orm"])
    ap.add_argument("--root", default=".")
    ap.add_argument("--exclude", default="")
    ap.add_argument("--db", default="")
    ap.add_argument("--db2", default="")
    ap.add_argument("--table", default="")
    ap.add_argument("--sql-file", default="")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--out", default="")
    ap.add_argument("--csv", default="")
    ap.add_argument("--backup", default="")
    ap.add_argument("--dir", default="migrations")
    a = ap.parse_args()
    fn = {"tables": cmd_tables, "table": cmd_table, "query": cmd_query, "plan": cmd_plan, "schema": cmd_schema, "compare": cmd_compare, "backup": cmd_backup, "restore": cmd_restore,
          "export-csv": cmd_export_csv, "export-sql": cmd_export_sql, "import-csv": cmd_import_csv, "migrations-status": cmd_mig_status, "migrations-apply": cmd_mig_apply, "orm": cmd_orm}[a.command]
    try:
        fn(a)
    except sqlite3.Error as e:
        C.fail(friendly(e))


if __name__ == "__main__":
    main()
