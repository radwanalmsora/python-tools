"""Shared helpers for the Python Tools helper scripts (standard library only, Python 3.8+)."""
import ast
import json
import os
import sys

DEFAULT_EXCLUDE = {
    ".git", ".hg", ".svn", ".venv", "venv", "env", ".env", "node_modules", "__pycache__",
    "build", "dist", "site-packages", ".tox", ".nox", ".mypy_cache", ".ruff_cache",
    ".pytest_cache", ".idea", ".vscode", ".eggs", ".python-tools",
}
MAX_FILE_BYTES = 2 * 1024 * 1024


def parse_exclude(value):
    names = set(DEFAULT_EXCLUDE)
    if value:
        names.update(x.strip() for x in value.split(",") if x.strip())
    return names


def is_venv_dir(path):
    return os.path.isfile(os.path.join(path, "pyvenv.cfg")) or os.path.isdir(os.path.join(path, "conda-meta"))


def walk_files(root, exclude, exts=None):
    """Yield absolute paths of files under root, pruning excluded and virtualenv directories."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in exclude and not d.endswith(".egg-info") and not is_venv_dir(os.path.join(dirpath, d))
        )
        for name in sorted(filenames):
            if exts is not None and os.path.splitext(name)[1].lower() not in exts and name not in exts:
                continue
            full = os.path.join(dirpath, name)
            try:
                if os.path.islink(full) or os.path.getsize(full) > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            yield full


class Source(object):
    def __init__(self, root, path, text, tree):
        self.path = path
        self.rel = os.path.relpath(path, root).replace(os.sep, "/")
        self.text = text
        self.lines = text.splitlines()
        self.tree = tree


def read_text(path):
    with open(path, "rb") as fh:
        data = fh.read()
    if b"\x00" in data[:4096]:
        return None
    return data.decode("utf-8", errors="replace")


def load_sources(root, exclude):
    sources, errors = [], []
    for path in walk_files(root, exclude, {".py"}):
        try:
            text = read_text(path)
            if text is None:
                continue
            tree = ast.parse(text, filename=path)
            sources.append(Source(root, path, text, tree))
        except SyntaxError as exc:
            errors.append((os.path.relpath(path, root).replace(os.sep, "/"), exc.lineno or 1, "SyntaxError: %s" % exc.msg))
        except (ValueError, RecursionError, MemoryError, OSError) as exc:
            errors.append((os.path.relpath(path, root).replace(os.sep, "/"), 1, "%s: %s" % (type(exc).__name__, exc)))
    return sources, errors


# ---- block builders (consumed by the webview renderer) ---------------------------------------

def link(file, line=None):
    return {"file": file, "line": line}


def table(columns, rows, links=None):
    block = {"t": "table", "columns": columns, "rows": rows}
    if links is not None:
        block["links"] = links
    return block


def stats(items):
    return {"t": "stats", "items": [{"label": a, "value": b, "tone": c} if c else {"label": a, "value": b} for a, b, c in items]}


def bars(title, items, unit=""):
    return {"t": "bars", "title": title, "unit": unit, "items": [{"label": str(a), "value": b} for a, b in items]}


def notice(tone, text):
    return {"t": "notice", "tone": tone, "text": text}


def text_block(text):
    return {"t": "text", "text": text}


def kv(items):
    return {"t": "kv", "items": [[str(a), str(b)] for a, b in items]}


def emit(title, summary, blocks, **extra):
    out = {"ok": True, "title": title, "summary": summary, "blocks": blocks}
    out.update(extra)
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    sys.stdout.flush()


def fail(message):
    sys.stdout.write(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    sys.stdout.flush()
    sys.exit(0)


def dotted(node):
    """Return a dotted name for Name/Attribute chains, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def stdlib_names():
    names = getattr(sys, "stdlib_module_names", None)
    if names:
        return set(names) | set(sys.builtin_module_names)
    try:
        import sysconfig
        std = sysconfig.get_paths()["stdlib"]
        found = set(sys.builtin_module_names)
        for entry in os.listdir(std):
            if entry.endswith(".py"):
                found.add(entry[:-3])
            elif os.path.isdir(os.path.join(std, entry)) and entry not in ("site-packages", "dist-packages"):
                found.add(entry)
        return found
    except Exception:
        return set(sys.builtin_module_names)


def module_name(rel):
    parts = rel[:-3].split("/") if rel.endswith(".py") else rel.split("/")
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)
