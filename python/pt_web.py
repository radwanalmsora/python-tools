#!/usr/bin/env python3
"""Web development helpers for Python Tools (standard library only, Python 3.8+)."""
import argparse
import ast
import base64
import collections
import datetime as dt
import json
import os
import re
import sys

import pt_common as C

FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
HTTP = {"get", "post", "put", "delete", "patch", "head", "options", "websocket", "api_route", "route"}


def imports_of(tree):
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            out.add(n.module.split(".")[0])
    return out


def const_str(n):
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None


def framework(imps):
    if "fastapi" in imps or "starlette" in imps:
        return "FastAPI"
    if "flask" in imps or "quart" in imps:
        return "Flask"
    if "django" in imps:
        return "Django"
    return "web"


def cmd_routes(ctx):
    rows, links = [], []
    for s in ctx["sources"]:
        imps = imports_of(s.tree)
        fw = framework(imps)
        prefixes = {}
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and (C.dotted(n.value.func) or "").split(".")[-1] in ("Blueprint", "APIRouter", "Router"):
                pre = ""
                for k in n.value.keywords:
                    if k.arg in ("url_prefix", "prefix") and const_str(k.value):
                        pre = const_str(k.value)
                for t in n.targets:
                    if isinstance(t, ast.Name):
                        prefixes[t.id] = pre
        for node in ast.walk(s.tree):
            if isinstance(node, FUNC):
                for d in node.decorator_list:
                    if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in HTTP and d.args and const_str(d.args[0]) is not None:
                        owner = d.func.value.id if isinstance(d.func.value, ast.Name) else ""
                        methods = [d.func.attr.upper()]
                        if d.func.attr in ("route", "api_route"):
                            methods = ["GET"]
                            for k in d.keywords:
                                if k.arg == "methods" and isinstance(k.value, (ast.List, ast.Tuple, ast.Set)):
                                    methods = [const_str(e).upper() for e in k.value.elts if const_str(e)]
                        path = (prefixes.get(owner, "") + const_str(d.args[0])) or "/"
                        for m in methods:
                            rows.append([m, path, node.name, fw, s.rel, node.lineno]); links.append(C.link(s.rel, node.lineno))
            elif isinstance(node, ast.Call) and (C.dotted(node.func) or "").split(".")[-1] in ("path", "re_path", "url") and node.args and const_str(node.args[0]) is not None and ("django" in imps or "urlpatterns" in s.text):
                view = ""
                if len(node.args) > 1:
                    a1 = node.args[1]
                    view = ("include(%s)" % (const_str(a1.args[0]) or C.dotted(a1.args[0]) or "...")) if isinstance(a1, ast.Call) and (C.dotted(a1.func) or "").endswith("include") and a1.args else (C.dotted(a1) or (C.dotted(a1.func) + "()" if isinstance(a1, ast.Call) and C.dotted(a1.func) else "?"))
                rows.append(["ANY", "/" + const_str(node.args[0]).lstrip("^"), view, "Django", s.rel, node.lineno]); links.append(C.link(s.rel, node.lineno))
    if not rows:
        return "Route Inspector", "No routes found", [C.notice("info", "No Flask, FastAPI or Django routes were detected.")]
    methods = collections.Counter(r[0] for r in rows)
    return "Route Inspector", "%d route(s)" % len(rows), [C.stats([(m, n, None) for m, n in methods.most_common()]), C.table(["Method", "Path", "Handler", "Framework", "File", "Line"], rows, links),
            C.notice("info", "Static analysis: Blueprint/APIRouter prefixes defined in the same file are applied; prefixes added by include_router/register_blueprint are not.")]


def cmd_middleware(ctx):
    rows, links = [], []
    for s in ctx["sources"]:
        fw = framework(imports_of(s.tree))
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "MIDDLEWARE" for t in n.targets) and isinstance(n.value, (ast.List, ast.Tuple)):
                for i, e in enumerate(n.value.elts, 1):
                    if const_str(e):
                        rows.append(["Django", "settings (order %d)" % i, const_str(e), s.rel, e.lineno]); links.append(C.link(s.rel, e.lineno))
            elif isinstance(n, ast.Call):
                name = (C.dotted(n.func) or "")
                tail = name.split(".")[-1]
                if tail == "add_middleware" and n.args:
                    rows.append([fw, "add_middleware", C.dotted(n.args[0]) or "?", s.rel, n.lineno]); links.append(C.link(s.rel, n.lineno))
                elif tail == "Middleware" and n.args:
                    rows.append([fw, "Middleware(...)", C.dotted(n.args[0]) or "?", s.rel, n.lineno]); links.append(C.link(s.rel, n.lineno))
            elif isinstance(n, FUNC):
                for d in n.decorator_list:
                    dn = C.dotted(d.func if isinstance(d, ast.Call) else d) or ""
                    t = dn.split(".")[-1]
                    if t in ("before_request", "after_request", "teardown_request", "before_first_request", "errorhandler", "middleware", "on_event"):
                        rows.append([fw, "@" + t, n.name, s.rel, n.lineno]); links.append(C.link(s.rel, n.lineno))
    if not rows:
        return "Middleware Analyzer", "No middleware found", [C.notice("info", "No Django MIDDLEWARE, add_middleware or request hooks were detected.")]
    return "Middleware Analyzer", "%d middleware/hook(s)" % len(rows), [C.table(["Framework", "Kind", "Name", "File", "Line"], rows, links)]


def truthy(n):
    return isinstance(n, ast.Constant) and n.value is True


def has_star(n):
    if const_str(n) == "*":
        return True
    return isinstance(n, (ast.List, ast.Tuple, ast.Set)) and any(const_str(e) == "*" for e in n.elts)


def cmd_cors(ctx):
    rows, links = [], []
    seen_cfg = False

    def add(sev, what, fix, s, line):
        rows.append([sev, what, fix, s.rel, line]); links.append(C.link(s.rel, line))
    for s in ctx["sources"]:
        for n in ast.walk(s.tree):
            if isinstance(n, ast.Call):
                name = C.dotted(n.func) or ""
                tail = name.split(".")[-1]
                kw = {k.arg: k.value for k in n.keywords if k.arg}
                cm = (tail in ("add_middleware", "Middleware") and n.args and (C.dotted(n.args[0]) or "").endswith("CORSMiddleware"))
                if cm or tail == "CORS":
                    seen_cfg = True
                    star = has_star(kw.get("allow_origins") or kw.get("origins")) or (tail == "CORS" and "origins" not in kw and "resources" not in kw) or (const_str(kw.get("allow_origin_regex") or ast.Constant(value=None)) in (".*", ".+"))
                    cred = truthy(kw.get("allow_credentials")) or truthy(kw.get("supports_credentials"))
                    if star and cred:
                        add("high", "Any origin allowed together with credentials", "List the exact trusted origins. Credentialed requests must never be open to every site.", s, n.lineno)
                    elif star:
                        add("medium", "Any origin is allowed", "Restrict allow_origins to the sites that really need access.", s, n.lineno)
                    if has_star(kw.get("allow_methods")) and not star:
                        add("low", "All HTTP methods allowed", "Allow only the methods your API uses.", s, n.lineno)
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    if isinstance(t, ast.Name) and t.id.startswith(("CORS_", "CSRF_TRUSTED")):
                        seen_cfg = True
                        if t.id in ("CORS_ALLOW_ALL_ORIGINS", "CORS_ORIGIN_ALLOW_ALL") and truthy(n.value):
                            add("medium", "%s = True" % t.id, "Use CORS_ALLOWED_ORIGINS with explicit origins.", s, n.lineno)
                        elif t.id == "CORS_ALLOW_CREDENTIALS" and truthy(n.value):
                            add("low", "CORS_ALLOW_CREDENTIALS = True", "Make sure origins are explicit; never combine with allow-all.", s, n.lineno)
                        elif t.id in ("CORS_ALLOWED_ORIGINS", "CSRF_TRUSTED_ORIGINS") and has_star(n.value):
                            add("high", "%s contains '*'" % t.id, "List exact origins.", s, n.lineno)
            elif isinstance(n, ast.Constant) and n.value == "Access-Control-Allow-Origin":
                seen_cfg = True
    for s in ctx["sources"]:
        for i, ln in enumerate(s.lines, 1):
            if re.search(r"Access-Control-Allow-Origin['\"]\s*[\],:=]+\s*['\"]\*['\"]", ln):
                add("medium", "Access-Control-Allow-Origin set to *", "Echo back only allow-listed origins.", s, i)
    if not rows:
        return "CORS Configuration Checker", "No risky CORS settings", [C.notice("ok" if seen_cfg else "info", "CORS configuration found and no risky patterns detected." if seen_cfg else "No CORS configuration was found in the code.")]
    order = {"high": 0, "medium": 1, "low": 2}
    idx = sorted(range(len(rows)), key=lambda i: (order[rows[i][0]], rows[i][3], rows[i][4]))
    return "CORS Configuration Checker", "%d finding(s)" % len(rows), [C.table(["Severity", "Finding", "Recommendation", "File", "Line"], [rows[i] for i in idx], [links[i] for i in idx])]


SECRETISH = re.compile(r"(?i)(secret|token|password|passwd|pwd|key|credential|private|dsn)")


def mask(k, v):
    if v == "":
        return "(empty)"
    if SECRETISH.search(k):
        return v[:2] + "***" if len(v) > 4 else "***"
    return v[:40]


def cmd_env(ctx):
    root = ctx["root"]
    defined = collections.defaultdict(list)
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in ctx["exclude"] and not C.is_venv_dir(os.path.join(dirpath, d))]
        for f in files:
            if f == ".env" or f.startswith(".env.") or f.endswith(".env"):
                full = os.path.join(dirpath, f)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                try:
                    for i, ln in enumerate(open(full, encoding="utf-8", errors="replace"), 1):
                        ln = ln.strip()
                        if not ln or ln.startswith("#"):
                            continue
                        ln = re.sub(r"^export\s+", "", ln)
                        if "=" in ln:
                            k, v = ln.split("=", 1)
                            defined[k.strip()].append((rel, i, mask(k, v.strip().strip("'\""))))
                except OSError:
                    pass
    used = collections.defaultdict(list)
    for s in ctx["sources"]:
        for n in ast.walk(s.tree):
            key = default = None
            if isinstance(n, ast.Subscript) and (C.dotted(n.value) or "").endswith("environ"):
                key = const_str(n.slice) if not hasattr(ast, "Index") or not isinstance(n.slice, getattr(ast, "Index")) else const_str(n.slice.value)
            elif isinstance(n, ast.Call):
                nm = C.dotted(n.func) or ""
                if nm.endswith(("environ.get", "getenv", "environ.setdefault")) and n.args:
                    key = const_str(n.args[0])
                    default = len(n.args) > 1 or any(k.arg == "default" for k in n.keywords)
            if key:
                used[key].append((s.rel, n.lineno, bool(default)))
    names = sorted(set(defined) | set(used))
    rows, links = [], []
    miss = unused = 0
    for k in names:
        u, d = used.get(k, []), defined.get(k, [])
        if u and not d:
            status = "has default in code" if all(x[2] for x in u) else "MISSING from .env files"
            miss += status.startswith("MISSING")
        elif d and not u:
            status = "defined but unused"
            unused += 1
        else:
            status = "ok"
        first = (u or d)[0]
        rows.append([k, status, ", ".join("%s" % x[0] for x in d[:2]) or "-", "%d place(s)" % len(u) if u else "-", d[0][2] if d else "-", first[0], first[1]]); links.append(C.link(first[0], first[1]))
    if not rows:
        return "Environment Variables Manager", "No environment variables found", [C.notice("info", "No .env files or os.environ / os.getenv usage found.")]
    example = "\n".join("%s=%s" % (k, "") for k in sorted(used)) + ("\n" if used else "")
    return "Environment Variables Manager", "%d variable(s), %d missing, %d unused" % (len(rows), miss, unused), [
        C.stats([("Variables", len(rows), None), ("Missing from .env", miss, "bad" if miss else "ok"), ("Defined but unused", unused, "warn" if unused else "ok")]),
        C.table(["Variable", "Status", "Defined in", "Used in code", "Value (masked)", "File", "Line"], rows, links),
        C.notice("info", "Secret-looking values are masked. Click 'Save .env.example' content below to share the variable names without values."), C.text_block(example)], {"content": example, "filename": ".env.example"}


def b64(seg):
    return base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4))


def cmd_jwt(ctx):
    tok = open(ctx["text_file"], encoding="utf-8").read().strip()
    tok = re.sub(r"^(?i:bearer)\s+", "", tok).strip().strip("'\"")
    parts = tok.split(".")
    if len(parts) != 3:
        C.emit("JWT Decoder", "Not a JWT", [C.notice("bad", "A JWT has three dot-separated parts (header.payload.signature). Found %d." % len(parts))])
        return
    try:
        header = json.loads(b64(parts[0]))
        payload = json.loads(b64(parts[1]))
    except (ValueError, UnicodeDecodeError) as e:
        C.emit("JWT Decoder", "Cannot decode", [C.notice("bad", "Header or payload is not valid base64url JSON: %s" % e)])
        return
    now = dt.datetime.now(dt.timezone.utc)
    rows, flags = [], []
    for k, v in payload.items():
        shown = v if not isinstance(v, (dict, list)) else json.dumps(v)
        note = ""
        if k in ("exp", "iat", "nbf", "auth_time") and isinstance(v, (int, float)):
            t = dt.datetime.fromtimestamp(v, dt.timezone.utc)
            note = t.strftime("%Y-%m-%d %H:%M:%S UTC")
            if k == "exp":
                note += "  (EXPIRED %s ago)" % str(now - t).split(".")[0] if t < now else "  (valid for %s)" % str(t - now).split(".")[0]
                if t < now:
                    flags.append("The token has expired.")
            if k == "nbf" and t > now:
                flags.append("The token is not valid yet (nbf is in the future).")
        rows.append([k, str(shown)[:200], note])
    alg = str(header.get("alg", ""))
    if alg.lower() == "none":
        flags.append("alg is 'none': the token is unsigned. Servers must reject it.")
    if "exp" not in payload:
        flags.append("No 'exp' claim: the token never expires.")
    blocks = [C.notice("warn", "The signature is NOT verified here (no key is used). Decoding only shows what the token claims."),
              C.kv([("Algorithm", alg or "?"), ("Type", str(header.get("typ", ""))), ("Key id (kid)", str(header.get("kid", "")) or "-"), ("Signature length", "%d bytes" % len(b64(parts[2])) if parts[2] else "none")]),
              C.table(["Claim", "Value", "Decoded"], rows)]
    for f in flags:
        blocks.append(C.notice("warn", f))
    C.emit("JWT Decoder", "%s token with %d claim(s)" % (alg or "unknown", len(payload)), blocks)


def load_spec(path):
    text = open(path, encoding="utf-8").read()
    if path.lower().endswith((".yaml", ".yml")):
        try:
            import yaml  # optional
        except ImportError:
            C.fail("Reading YAML needs PyYAML in the active environment. Install it or export the spec as JSON.")
        return yaml.safe_load(text)
    return json.loads(text)


def spec_blocks(spec):
    paths = spec.get("paths", {}) or {}
    rows, cnt = [], collections.Counter()
    for p, item in paths.items():
        for m, op in (item or {}).items():
            if m.lower() not in ("get", "post", "put", "delete", "patch", "head", "options", "trace") or not isinstance(op, dict):
                continue
            cnt[m.upper()] += 1
            params = ", ".join("%s%s" % (x.get("name", "?"), "*" if x.get("required") else "") for x in (op.get("parameters") or []) if isinstance(x, dict))
            rows.append([m.upper(), p, op.get("summary") or op.get("operationId") or "", ", ".join(op.get("tags") or []), params, ", ".join(sorted((op.get("responses") or {}).keys())), "yes" if op.get("security") else ""])
    comps = (spec.get("components", {}) or {}).get("schemas", {}) or spec.get("definitions", {}) or {}
    srows = [[n, (d or {}).get("type", "object" if (d or {}).get("properties") else ""), len((d or {}).get("properties", {}) or {}), len((d or {}).get("required", []) or [])] for n, d in comps.items()]
    info = spec.get("info", {}) or {}
    blocks = [C.kv([("Title", info.get("title", "")), ("Version", info.get("version", "")), ("OpenAPI", spec.get("openapi") or spec.get("swagger") or ""), ("Servers", ", ".join(s.get("url", "") for s in spec.get("servers", []) or []) or "-")]),
              C.stats([(m, n, None) for m, n in cnt.most_common()] or [("Endpoints", 0, None)])]
    blocks.append(C.table(["Method", "Path", "Summary", "Tags", "Parameters (*=required)", "Responses", "Secured"], rows) if rows else C.notice("info", "No operations in this spec."))
    if srows:
        blocks.append(C.table(["Schema", "Type", "Properties", "Required"], srows))
    return blocks, len(rows)


def cmd_openapi(ctx):
    try:
        spec = load_spec(ctx["file"])
    except (OSError, ValueError) as e:
        C.fail("Cannot read the spec: %s" % e)
    if not isinstance(spec, dict) or not ("paths" in spec or "openapi" in spec or "swagger" in spec):
        C.fail("This file does not look like an OpenAPI/Swagger document.")
    blocks, n = spec_blocks(spec)
    return "OpenAPI Schema Viewer", "%d endpoint(s)" % n, blocks


def cmd_fastapi_targets(ctx):
    found = []
    for s in ctx["sources"]:
        for n in s.tree.body:
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and (C.dotted(n.value.func) or "").split(".")[-1] == "FastAPI":
                for t in n.targets:
                    if isinstance(t, ast.Name):
                        found.append("%s:%s" % (C.module_name(s.rel), t.id))
    return "FastAPI apps", "%d app(s)" % len(found), [C.table(["Target"], [[f] for f in found])], {"targets": found}


def cmd_openapi_fastapi(ctx):
    target = ctx["target"]
    if not re.match(r"^[\w.]+:\w+$", target):
        C.fail("Target must look like module.path:app_name")
    mod, attr = target.split(":")
    sys.path.insert(0, ctx["root"])
    os.chdir(ctx["root"])
    real_out = sys.stdout
    sys.stdout = sys.stderr  # keep the JSON channel clean while user code imports
    try:
        import importlib
        app = getattr(importlib.import_module(mod), attr)
        spec = app.openapi()
    except BaseException as e:  # noqa: BLE001
        sys.stdout = real_out
        C.fail("Could not build the OpenAPI document from %s: %s: %s" % (target, type(e).__name__, e))
    sys.stdout = real_out
    content = json.dumps(spec, indent=2, ensure_ascii=False)
    blocks, n = spec_blocks(spec)
    return "Swagger Documentation Generator", "%d endpoint(s) documented" % n, blocks, {"content": content + "\n", "filename": "docs/openapi.json"}


COMMANDS = {"routes": cmd_routes, "middleware": cmd_middleware, "cors": cmd_cors, "env": cmd_env, "jwt": cmd_jwt, "openapi": cmd_openapi, "fastapi-targets": cmd_fastapi_targets, "openapi-fastapi": cmd_openapi_fastapi}


def main():
    sys.setrecursionlimit(10000)
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=sorted(COMMANDS))
    ap.add_argument("--root", required=True)
    ap.add_argument("--exclude", default="")
    ap.add_argument("--text-file", default="")
    ap.add_argument("--file", default="")
    ap.add_argument("--target", default="")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    exclude = C.parse_exclude(a.exclude)
    sources = C.load_sources(root, exclude)[0] if a.command not in ("jwt", "openapi") else []
    ctx = {"root": root, "exclude": exclude, "sources": sources, "text_file": a.text_file, "file": a.file, "target": a.target}
    res = COMMANDS[a.command](ctx)
    if res is None:
        return
    C.emit(res[0], res[1], res[2], **(res[3] if len(res) > 3 else {}))


if __name__ == "__main__":
    main()
