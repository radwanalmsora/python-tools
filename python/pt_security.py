#!/usr/bin/env python3
"""Security scanner for Python Tools. Standard library only (Python 3.8+).

Usage: pt_security.py <audit|secrets|...> --root <dir> [--exclude a,b] [--only cat1,cat2] [--rule-prefix p]
"""
import argparse
import ast
import collections
import fnmatch
import os
import re
import sys

import pt_common as C

SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
TEXT_EXTS = {".py", ".env", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".txt", ".sh", ".conf", ".properties", ".ps1", ".bat"}
SKIP_NAMES = {"package-lock.json", "poetry.lock", "Pipfile.lock", "uv.lock", "yarn.lock", "pnpm-lock.yaml"}

FIX = {
    "private-key": "Remove the key from the repository, rotate it, and load it from a secret store.",
    "api-key": "Revoke and rotate the key, then read it from an environment variable or secret manager.",
    "password-literal": "Move the credential to an environment variable or secret manager.",
    "db-url-password": "Keep the password out of the URL. Build it from environment variables.",
    "jwt-token": "Remove the token. Never commit session or access tokens.",
    "eval-exec": "Avoid eval/exec. Use ast.literal_eval or an explicit parser.",
    "deserialization": "Do not unpickle untrusted data. Use JSON or a signed format.",
    "yaml-load": "Use yaml.safe_load.",
    "os-command": "Use subprocess.run with a list of arguments and shell=False.",
    "shell-true": "Pass a list of arguments and drop shell=True.",
    "command-injection": "Never build shell commands from variables. Use a list of arguments, or shlex.quote as a last resort.",
    "sql-injection": "Use parameterized queries: cursor.execute(sql, params).",
    "sql-string-building": "Build SQL with placeholders instead of string interpolation.",
    "weak-hash": "Use SHA-256 or stronger (hashlib.sha256). For passwords use bcrypt, scrypt or argon2.",
    "weak-cipher": "Use AES-GCM or ChaCha20-Poly1305 from the cryptography package.",
    "ecb-mode": "ECB leaks patterns. Use GCM or CBC with authentication.",
    "insecure-random": "Use the secrets module for tokens, keys and passwords.",
    "tls-verify-disabled": "Remove verify=False. Provide a CA bundle if you use a private CA.",
    "tls-weak-protocol": "Use ssl.PROTOCOL_TLS_CLIENT or ssl.create_default_context().",
    "debug-enabled": "Disable debug mode in production.",
    "bind-all": "Bind to 127.0.0.1 unless public exposure is intended and protected.",
    "allowed-hosts": "List the exact host names instead of '*'.",
    "cors-open": "Restrict allowed origins.",
    "insecure-cookie": "Enable Secure and HttpOnly cookie flags.",
    "chmod-permissive": "Grant the minimum permissions (for example 0o600 or 0o644).",
    "tempfile-mktemp": "Use tempfile.mkstemp or NamedTemporaryFile.",
    "xss-markup": "Do not mark untrusted input as safe. Escape it.",
    "autoescape-off": "Keep autoescape enabled.",
    "archive-extract": "Validate member paths before extracting, or pass filter='data' (Python 3.12+).",
    "card-number": "Remove payment card data from source. Use a payment provider's tokens.",
    "env-not-ignored": "Add this file to .gitignore and rotate any secrets it contains.",
    "sensitive-file": "Keep key and credential files out of the repository.",
    "world-writable": "Remove the world-writable bit (chmod o-w).",
}

SECRET_PATTERNS = [
    ("critical", "private-key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY"), "Private key material"),
    ("critical", "api-key-aws", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "AWS access key ID"),
    ("critical", "api-key-github", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})\b"), "GitHub token"),
    ("critical", "api-key-stripe", re.compile(r"\b(?:sk|rk)_live_[0-9a-zA-Z]{20,}\b"), "Stripe live key"),
    ("critical", "api-key-anthropic", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}"), "Anthropic API key"),
    ("critical", "api-key-openai", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{32,}"), "OpenAI-style API key"),
    ("high", "api-key-google", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), "Google API key"),
    ("high", "api-key-slack", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"), "Slack token"),
    ("high", "jwt-token", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), "JSON Web Token"),
]
GENERIC = re.compile(r"""(?ix)\b([A-Za-z0-9_.\-]*(?:password|passwd|pwd|secret|api_?key|apikey|auth_?token|access_?token|private_?key|client_?secret|token)[A-Za-z0-9_\-]*)["']?\s*[:=]\s*(['"])([^'"\n]{6,})\2""")
GENERIC_SKIP_SUFFIX = re.compile(r"(?i)(_url|_uri|_file|_path|_name|_type|_header|_field|_prefix|_endpoint|_env|_var|_label|_help|_regex|_pattern|_length|_expiry|_ttl|_timeout)$")
PLACEHOLDER = re.compile(r"(?i)(change.?me|your[_\- ]|<.*>|xxx|example|placeholder|dummy|sample|todo|none|null|test|\$\{|\{\{|%\(|\*{3,}|os\.environ|getenv|password|secret|token)")
DBURL = re.compile(r"\b[a-z][a-z0-9+.\-]*://[^:/\s'\"@]+:([^@\s'\"/]{4,})@[^\s'\"]+")
CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def mask(v):
    v = v.strip()
    return (v[:4] + "***") if len(v) > 6 else "***"


def luhn(num):
    digits = [int(c) for c in num][::-1]
    total = sum(d if i % 2 == 0 else (d * 2 - 9 if d * 2 > 9 else d * 2) for i, d in enumerate(digits))
    return total % 10 == 0


def gitignored(root):
    pats = []
    try:
        with open(os.path.join(root, ".gitignore"), encoding="utf-8", errors="replace") as fh:
            for ln in fh:
                ln = ln.strip()
                if ln and not ln.startswith("#") and not ln.startswith("!"):
                    pats.append(ln.strip("/"))
    except OSError:
        pass

    def check(rel):
        base = os.path.basename(rel)
        return any(fnmatch.fnmatch(base, p) or fnmatch.fnmatch(rel, p) or rel.startswith(p + "/") for p in pats)
    return check


def scan_text_files(root, exclude, add):
    ignored = gitignored(root)
    for path in C.walk_files(root, exclude):
        name = os.path.basename(path)
        ext = os.path.splitext(name)[1].lower()
        is_envfile = name == ".env" or name.startswith(".env.") or ext == ".env"
        if name in SKIP_NAMES or not (ext in TEXT_EXTS or is_envfile):
            continue
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        try:
            text = C.read_text(path)
        except OSError:
            continue
        if text is None:
            continue
        if is_envfile and name not in (".env.example", ".env.sample", ".env.template") and not ignored(rel):
            add("high", "sensitive", "env-not-ignored", rel, 1, "Environment file is not covered by .gitignore.")
        for i, line in enumerate(text.splitlines(), 1):
            if len(line) > 2000 or "nosec" in line or "allowlist secret" in line:
                continue
            hit_secret = False
            for sev, rule, rx, label in SECRET_PATTERNS:
                m = rx.search(line)
                if m:
                    add(sev, "secrets", rule, rel, i, "%s found: %s" % (label, mask(m.group(0)) if rule != "private-key" else "BEGIN PRIVATE KEY block"))
                    hit_secret = True
                    break
            if hit_secret:
                continue
            m = DBURL.search(line)
            if m and not PLACEHOLDER.search(m.group(1)):
                add("high", "secrets", "db-url-password", rel, i, "Connection URL contains a password (%s)." % mask(m.group(1)))
                continue
            m = GENERIC.search(line)
            if m:
                name_, val = m.group(1), m.group(3)
                if GENERIC_SKIP_SUFFIX.search(name_) or PLACEHOLDER.search(val) or val.lower() == name_.lower() or " " in val.strip() or val.startswith(("http://", "https://", "/")):
                    pass
                else:
                    sev = "high" if re.search(r"(?i)password|passwd|pwd|secret|private", name_) else "medium"
                    add(sev, "secrets", "password-literal" if re.search(r"(?i)pass|pwd", name_) else "api-key-generic", rel, i, "Hardcoded value assigned to '%s' (%s)." % (name_, mask(val)))
            if ext == ".py" and "card" in line.lower() or ext in (".txt", ".json", ".yaml", ".yml"):
                for cm in CARD.finditer(line):
                    digits = re.sub(r"\D", "", cm.group(0))
                    if 13 <= len(digits) <= 19 and re.match(r"^(4|5[1-5]|3[47]|6011)", digits) and luhn(digits):
                        add("medium", "sensitive", "card-number", rel, i, "Possible payment card number ending %s (test numbers are common)." % digits[-4:])
        if os.name == "posix":
            try:
                if os.stat(path).st_mode & 0o002:
                    add("medium", "permissions", "world-writable", rel, 1, "File is writable by every user on this machine.")
            except OSError:
                pass
        if re.search(r"(?i)^(id_rsa|id_ed25519|id_dsa|credentials\.json|service[-_]?account.*\.json)$", name) or ext in (".pem", ".key", ".p12", ".pfx"):
            add("high" if not ignored(rel) else "low", "permissions", "sensitive-file", rel, 1, "Key or credential file is present in the workspace.")
    for path in C.walk_files(root, exclude):
        name = os.path.basename(path)
        ext = os.path.splitext(name)[1].lower()
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        if ext in (".pem", ".key", ".p12", ".pfx") or re.match(r"(?i)^(id_rsa|id_ed25519|id_dsa)$", name):
            if ext not in TEXT_EXTS:
                add("high" if not ignored(rel) else "low", "permissions", "sensitive-file", rel, 1, "Key or credential file is present in the workspace.")


# ------------------------------------------------------------------ AST rules
SQL_WORDS = re.compile(r"(?is)\b(select\s.+\sfrom|insert\s+into|update\s+\w+\s+set|delete\s+from|drop\s+table)\b")
SECRET_VARS = re.compile(r"(?i)(token|secret|password|passwd|salt|nonce|otp|session|api_?key|csrf)")
SUBPROC = {"subprocess.call", "subprocess.run", "subprocess.Popen", "subprocess.check_output", "subprocess.check_call", "subprocess.getoutput", "subprocess.getstatusoutput"}
PICKLE = {"pickle.load", "pickle.loads", "cPickle.load", "cPickle.loads", "_pickle.load", "_pickle.loads", "dill.load", "dill.loads", "marshal.load", "marshal.loads", "jsonpickle.decode", "pandas.read_pickle", "pd.read_pickle", "shelve.open"}


def is_const_str(n):
    return isinstance(n, ast.Constant) and isinstance(n.value, str)


def literal_parts(n):
    out = []
    for c in ast.walk(n):
        if is_const_str(c):
            out.append(c.value)
    return " ".join(out)


def dynamic_string(n):
    if isinstance(n, ast.JoinedStr):
        return any(isinstance(v, ast.FormattedValue) for v in n.values)
    if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Mod)):
        return not (is_const_str(n.left) and is_const_str(n.right)) and (is_const_str(n.left) or is_const_str(n.right) or isinstance(n.left, ast.BinOp))
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "format" and is_const_str(n.func.value):
        return True
    return False


def not_const(n):
    return not isinstance(n, ast.Constant)


def mode_value(n):
    if isinstance(n, ast.Constant) and isinstance(n.value, int):
        return n.value
    return None


def scan_ast(s, add):
    rel = s.rel
    seen = set()

    def a(sev, cat, rule, line, msg):
        key = (rule, line)
        if key not in seen:
            seen.add(key)
            add(sev, cat, rule, rel, line, msg)

    for st in s.tree.body:
        if isinstance(st, ast.Assign):
            for t in st.targets:
                if isinstance(t, ast.Name):
                    v = st.value
                    if t.id == "DEBUG" and isinstance(v, ast.Constant) and v.value is True:
                        a("medium", "config", "debug-enabled", st.lineno, "DEBUG = True at module level.")
                    elif t.id == "ALLOWED_HOSTS" and isinstance(v, (ast.List, ast.Tuple)) and any(is_const_str(e) and e.value == "*" for e in v.elts):
                        a("medium", "config", "allowed-hosts", st.lineno, "ALLOWED_HOSTS allows every host.")
                    elif t.id in ("CORS_ALLOW_ALL_ORIGINS", "CORS_ORIGIN_ALLOW_ALL") and isinstance(v, ast.Constant) and v.value is True:
                        a("medium", "config", "cors-open", st.lineno, "CORS allows all origins.")
                    elif t.id in ("SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "SESSION_COOKIE_HTTPONLY") and isinstance(v, ast.Constant) and v.value is False:
                        a("medium", "config", "insecure-cookie", st.lineno, "%s is False." % t.id)

    for n in ast.walk(s.tree):
        if isinstance(n, ast.Call):
            name = C.dotted(n.func) or ""
            tail = name.split(".")[-1]
            kw = {k.arg: k.value for k in n.keywords if k.arg}
            first = n.args[0] if n.args else None
            line = n.lineno
            if name in ("eval", "exec"):
                a("high" if first is not None and not_const(first) else "medium", "insecure", "eval-exec", line, "%s() executes arbitrary code." % name)
            elif name in PICKLE:
                a("high" if name != "shelve.open" else "medium", "deserialization", "deserialization", line, "%s can execute code when loading untrusted data." % name)
            elif tail in ("load", "full_load", "unsafe_load") and name.startswith("yaml"):
                loader = kw.get("Loader") or (n.args[1] if len(n.args) > 1 else None)
                if tail == "unsafe_load" or (tail == "load" and not (loader is not None and "Safe" in (C.dotted(loader) or ""))) or tail == "full_load":
                    a("high", "deserialization", "yaml-load", line, "yaml.%s without a safe loader can construct arbitrary objects." % tail)
            elif name in ("numpy.load", "np.load") and isinstance(kw.get("allow_pickle"), ast.Constant) and kw["allow_pickle"].value is True:
                a("high", "deserialization", "deserialization", line, "numpy.load(allow_pickle=True) can execute code.")
            elif name == "torch.load" and not (isinstance(kw.get("weights_only"), ast.Constant) and kw["weights_only"].value is True):
                a("medium", "deserialization", "deserialization", line, "torch.load without weights_only=True unpickles arbitrary objects.")
            if name in ("os.system", "os.popen", "commands.getoutput"):
                if first is not None and not_const(first):
                    a("high", "injection", "command-injection", line, "%s runs a command built from a variable or expression." % name)
                else:
                    a("low", "insecure", "os-command", line, "%s runs a shell command. Prefer subprocess with a list." % name)
            if name in SUBPROC and isinstance(kw.get("shell"), ast.Constant) and kw["shell"].value is True:
                if first is not None and not_const(first):
                    a("high", "injection", "command-injection", line, "%s(shell=True) with a non-constant command." % name)
                else:
                    a("medium", "insecure", "shell-true", line, "%s uses shell=True." % name)
            if tail in ("execute", "executemany", "executescript", "raw", "read_sql", "read_sql_query") and first is not None and dynamic_string(first):
                a("high", "injection", "sql-injection", line, "SQL passed to %s() is built with string interpolation." % tail)
            elif tail == "text" and first is not None and dynamic_string(first) and SQL_WORDS.search(literal_parts(first)):
                a("high", "injection", "sql-injection", line, "SQL passed to text() is built with string interpolation.")
            if name == "tempfile.mktemp":
                a("medium", "insecure", "tempfile-mktemp", line, "tempfile.mktemp is vulnerable to race conditions.")
            if name in ("hashlib.md5", "hashlib.sha1", "md5", "sha1") or (name == "hashlib.new" and first is not None and is_const_str(first) and first.value.lower() in ("md5", "sha1")):
                if not (isinstance(kw.get("usedforsecurity"), ast.Constant) and kw["usedforsecurity"].value is False):
                    a("medium", "crypto", "weak-hash", line, "MD5/SHA-1 are broken for security purposes.")
            if re.search(r"(^|\.)(DES|DES3|ARC4|ARC2|Blowfish)\.new$", name):
                a("high", "crypto", "weak-cipher", line, "%s uses an obsolete cipher." % name)
            if isinstance(kw.get("verify"), ast.Constant) and kw["verify"].value is False:
                a("high", "tls", "tls-verify-disabled", line, "Certificate verification is disabled (verify=False).")
            if name == "ssl._create_unverified_context":
                a("high", "tls", "tls-verify-disabled", line, "ssl._create_unverified_context disables certificate checks.")
            if tail == "run" and isinstance(kw.get("debug"), ast.Constant) and kw["debug"].value is True:
                a("high", "config", "debug-enabled", line, "Server started with debug=True (Werkzeug debugger allows code execution).")
            if tail in ("run", "bind", "listen") and isinstance(kw.get("host"), ast.Constant) and kw["host"].value == "0.0.0.0":
                a("medium", "config", "bind-all", line, "Server binds to 0.0.0.0 (all interfaces).")
            if name == "os.chmod" and len(n.args) > 1:
                mv = mode_value(n.args[1])
                if mv is not None and mv & 0o002:
                    a("medium", "config", "chmod-permissive", line, "chmod %s makes the file world-writable." % oct(mv))
            if tail == "Environment" and isinstance(kw.get("autoescape"), ast.Constant) and kw["autoescape"].value is False:
                a("medium", "config", "autoescape-off", line, "Jinja2 autoescape is disabled (XSS risk).")
            if tail in ("mark_safe", "Markup") and first is not None and not_const(first):
                a("medium", "insecure", "xss-markup", line, "%s() on a non-constant value can introduce XSS." % tail)
            if tail == "extractall" and "filter" not in kw:
                a("medium", "insecure", "archive-extract", line, "extractall() can write outside the target directory with crafted archives.")
        elif isinstance(n, ast.Attribute):
            d = C.dotted(n) or ""
            if d == "ssl.CERT_NONE":
                a("high", "tls", "tls-verify-disabled", n.lineno, "ssl.CERT_NONE disables certificate validation.")
            elif re.match(r"^ssl\.PROTOCOL_(SSLv2|SSLv3|SSLv23|TLSv1|TLSv1_1)$", d):
                a("high", "tls", "tls-weak-protocol", n.lineno, "%s is deprecated or insecure." % d)
            elif n.attr == "MODE_ECB":
                a("high", "crypto", "ecb-mode", n.lineno, "ECB mode does not hide data patterns.")
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Attribute) and t.attr == "check_hostname" and isinstance(n.value, ast.Constant) and n.value.value is False:
                    a("high", "tls", "tls-verify-disabled", n.lineno, "check_hostname is disabled.")
                tname = t.id if isinstance(t, ast.Name) else (t.attr if isinstance(t, ast.Attribute) else "")
                if tname and SECRET_VARS.search(tname):
                    for c in ast.walk(n.value):
                        if isinstance(c, ast.Call) and (C.dotted(c.func) or "").startswith("random."):
                            a("medium", "crypto", "insecure-random", n.lineno, "'%s' is generated with the random module, which is predictable." % tname)
                            break
            if dynamic_string(n.value) and SQL_WORDS.search(literal_parts(n.value)):
                a("medium", "injection", "sql-string-building", n.lineno, "SQL statement built with string interpolation.")


def scan(root, exclude, sources=None):
    if sources is None:
        sources, _ = C.load_sources(root, exclude)
    findings = []

    def add(sev, cat, rule, file, line, msg):
        findings.append({"sev": sev, "cat": cat, "rule": rule, "file": file, "line": line, "msg": msg, "fix": FIX.get(rule, FIX.get(rule.split("-generic")[0], "Review and remediate."))})
    for s in sources:
        scan_ast(s, add)
    scan_text_files(root, exclude, add)
    for f in findings:
        if f["rule"].startswith("api-key"):
            f["fix"] = FIX["api-key"]
    uniq = {}
    for f in findings:
        uniq.setdefault((f["file"], f["line"], f["rule"]), f)
    out = sorted(uniq.values(), key=lambda f: (SEV_ORDER[f["sev"]], f["file"], f["line"]))
    return out


TITLES = {"audit": "Security Audit", "secrets": "Hardcoded Secrets Detector", "insecure": "Insecure Function Detector", "injection": "Injection Pattern Detector",
          "deserialization": "Unsafe Deserialization Detector", "crypto": "Insecure Cryptography Checker", "tls": "SSL/TLS Configuration Checker",
          "config": "Security Configuration Checker", "sensitive": "Sensitive Data Detector", "permissions": "Permission Analyzer"}


def main():
    sys.setrecursionlimit(10000)
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=sorted(TITLES))
    ap.add_argument("--root", required=True)
    ap.add_argument("--exclude", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--rule-prefix", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--limit", type=int, default=1500)
    args = ap.parse_args()
    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        C.fail("Folder not found: " + root)
    findings = scan(root, C.parse_exclude(args.exclude))
    cats = set(x for x in args.only.split(",") if x)
    if args.command != "audit":
        cats = cats or {args.command}
    if cats:
        findings = [f for f in findings if f["cat"] in cats]
    if args.rule_prefix:
        findings = [f for f in findings if f["rule"].startswith(args.rule_prefix)]
    counts = collections.Counter(f["sev"] for f in findings)
    title = args.title or TITLES[args.command]
    if not findings:
        C.emit(title, "No issues found", [C.notice("ok", "No findings. Static checks cannot prove code is secure, but nothing suspicious was detected.")], counts=dict(counts))
        return
    score = max(0, 100 - min(100, counts["critical"] * 25 + counts["high"] * 10 + counts["medium"] * 3 + counts["low"]))
    shown = findings[:args.limit]
    rows = [[f["sev"], f["rule"], f["msg"], f["fix"], f["file"], f["line"]] for f in shown]
    links = [C.link(f["file"], f["line"]) for f in shown]
    blocks = [C.stats([("Critical", counts["critical"], "bad" if counts["critical"] else "ok"), ("High", counts["high"], "bad" if counts["high"] else "ok"),
                       ("Medium", counts["medium"], "warn" if counts["medium"] else "ok"), ("Low", counts["low"], None), ("Score", "%d/100" % score, "ok" if score >= 80 else ("warn" if score >= 60 else "bad"))]),
              C.table(["Severity", "Rule", "Finding", "Recommendation", "File", "Line"], rows, links),
              C.notice("info", "Pattern-based static analysis. Findings are leads to review, not proof of vulnerability, and absence of findings is not proof of safety.")]
    C.emit(title, "%d finding(s): %d critical, %d high, %d medium, %d low" % (len(findings), counts["critical"], counts["high"], counts["medium"], counts["low"]), blocks, counts=dict(counts), score=score)


if __name__ == "__main__":
    main()
