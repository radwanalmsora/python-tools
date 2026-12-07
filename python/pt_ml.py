#!/usr/bin/env python3
"""AI / ML environment and file inspection tools for Python Tools (standard library only).

Model files are NEVER unpickled or executed: pickles are only scanned with pickletools.
"""
import argparse
import collections
import json
import math
import os
import pickletools
import platform
import re
import shutil
import statistics
import struct
import subprocess
import sys
import time
import zipfile
import ast

import pt_common as C
import pt_data as D

LIBS = ["numpy", "scipy", "pandas", "scikit-learn", "matplotlib", "seaborn", "torch", "torchvision", "torchaudio", "tensorflow", "keras", "jax", "transformers", "datasets", "accelerate",
        "onnx", "onnxruntime", "onnxruntime-gpu", "xgboost", "lightgbm", "catboost", "opencv-python", "pillow", "safetensors", "huggingface-hub"]


def version_of(name):
    try:
        from importlib import metadata as md
        return md.version(name)
    except Exception:
        return None


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v.split("+")[0])[:3]) or (0,)


def run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return p.returncode, p.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""


# ---------------------------------------------------------------- environment
def cmd_env(a):
    rows, notes = [], []
    vers = {n: version_of(n) for n in LIBS}
    for n in LIBS:
        v = vers[n]
        flag = ""
        if v and n == "torch":
            flag = "CUDA build" if "+cu" in v else ("CPU-only build" if "+cpu" in v else "")
        rows.append([n, v or "not installed", flag])
    if vers["numpy"] and vtuple(vers["numpy"])[0] >= 2:
        if vers["torch"] and vtuple(vers["torch"]) < (2, 3):
            notes.append("NumPy %s with PyTorch %s: PyTorch added NumPy 2 support in 2.3. Upgrade torch or pin numpy<2." % (vers["numpy"], vers["torch"]))
        if vers["tensorflow"] and vtuple(vers["tensorflow"]) < (2, 18):
            notes.append("NumPy %s with TensorFlow %s: TensorFlow added NumPy 2 support in 2.18. Upgrade TensorFlow or pin numpy<2." % (vers["numpy"], vers["tensorflow"]))
    if vers["onnxruntime"] and vers["onnxruntime-gpu"]:
        notes.append("Both onnxruntime and onnxruntime-gpu are installed. They conflict; keep only one.")
    if vers["torch"] and vers["tensorflow"]:
        notes.append("PyTorch and TensorFlow are both installed: fine, but they can pull different CUDA libraries. Use separate environments if you see GPU errors.")
    inst = sum(1 for n in LIBS if vers[n])
    blocks = [C.stats([("Python", platform.python_version(), None), ("ML libraries found", "%d/%d" % (inst, len(LIBS)), None)]), C.table(["Library", "Version", "Note"], rows)]
    blocks += [C.notice("warn", n) for n in notes] or [C.notice("ok", "No version conflicts detected among the installed libraries.")]
    C.emit("ML Environment Checker", "%d of %d common ML libraries installed" % (inst, len(LIBS)), blocks)


def cmd_gpu(a):
    rows, tips = [], []
    smi = shutil.which("nvidia-smi")
    has_driver = False
    if smi:
        code, out = run([smi, "--query-gpu=name,driver_version,memory.total,memory.used,utilization.gpu,temperature.gpu", "--format=csv,noheader"])
        if code == 0 and out:
            has_driver = True
            for i, ln in enumerate(out.splitlines()):
                p = [x.strip() for x in ln.split(",")]
                rows.append(["NVIDIA GPU %d" % i, "ok", "%s | driver %s | memory %s (used %s) | load %s | %s C" % tuple(p[:6]) if len(p) >= 6 else ln])
    if not has_driver:
        rows.append(["NVIDIA driver", "none", "nvidia-smi not found or reported no GPU"])
    nvcc = shutil.which("nvcc")
    if nvcc:
        code, out = run([nvcc, "--version"])
        m = re.search(r"release ([\d.]+)", out)
        rows.append(["CUDA toolkit (nvcc)", "ok", "release %s" % (m.group(1) if m else "?")])
    torch_cuda = None
    if version_of("torch"):
        try:
            import torch
            torch_cuda = torch.cuda.is_available()
            det = "torch %s | built for CUDA %s | cuDNN %s" % (torch.__version__, torch.version.cuda, torch.backends.cudnn.version() if torch.backends.cudnn.is_available() else "n/a")
            rows.append(["PyTorch CUDA", "ok" if torch_cuda else "unavailable", det])
            if torch_cuda:
                for i in range(torch.cuda.device_count()):
                    cap = torch.cuda.get_device_capability(i)
                    rows.append(["  device %d" % i, "ok", "%s | compute capability %d.%d | %.1f GB" % (torch.cuda.get_device_name(i), cap[0], cap[1], torch.cuda.get_device_properties(i).total_memory / 1e9)])
                x = torch.randn(2048, 2048, device="cuda")
                torch.cuda.synchronize()
                t0 = time.perf_counter()
                for _ in range(10):
                    x @ x
                torch.cuda.synchronize()
                rows.append(["  matmul benchmark", "info", "10 x (2048x2048) in %.1f ms" % ((time.perf_counter() - t0) * 1000)])
            mps = getattr(torch.backends, "mps", None)
            if mps is not None and mps.is_available():
                rows.append(["PyTorch Apple MPS", "ok", "Metal backend available"])
            if has_driver and not torch_cuda:
                tips.append("A GPU driver exists but PyTorch cannot use CUDA. Common causes: a CPU-only torch build (reinstall from pytorch.org with a CUDA option) or a driver older than the CUDA runtime torch was built for.")
        except Exception as e:  # noqa: BLE001
            rows.append(["PyTorch", "error", "%s: %s" % (type(e).__name__, str(e)[:120])])
    else:
        rows.append(["PyTorch", "not installed", ""])
    if version_of("tensorflow"):
        try:
            import tensorflow as tf
            gpus = tf.config.list_physical_devices("GPU")
            rows.append(["TensorFlow GPU", "ok" if gpus else "unavailable", "tensorflow %s | %d GPU(s) visible" % (tf.__version__, len(gpus))])
            if has_driver and not gpus:
                tips.append("TensorFlow sees no GPU. Native Windows builds after 2.10 are CPU-only; use WSL2 or the tensorflow[and-cuda] package on Linux.")
        except Exception as e:  # noqa: BLE001
            rows.append(["TensorFlow", "error", "%s: %s" % (type(e).__name__, str(e)[:120])])
    else:
        rows.append(["TensorFlow", "not installed", ""])
    if version_of("onnxruntime") or version_of("onnxruntime-gpu"):
        try:
            import onnxruntime as ort
            rows.append(["ONNX Runtime providers", "info", ", ".join(ort.get_available_providers())])
        except Exception as e:  # noqa: BLE001
            rows.append(["ONNX Runtime", "error", str(e)[:120]])
    blocks = [C.table(["Component", "Status", "Details"], rows)] + [C.notice("warn", t) for t in tips]
    ok = has_driver or bool(torch_cuda)
    C.emit("GPU and CUDA Checker", "GPU acceleration looks available" if ok else "No usable GPU detected", blocks)


# ---------------------------------------------------------------- dataset inspector
def cmd_dataset(a):
    (header, rows), info = D.load_table(a.file)
    cols = D.columns_of(rows, header)
    n = max(1, len(rows))
    types = [D.col_type(c) for c in cols]
    num = sum(t in ("int", "float") for t in types)
    cat = sum(t in ("text", "bool", "mixed") for t in types)
    warns, table = [], []
    for h, c, t in zip(header, cols, types):
        miss = sum(D.is_missing(v) for v in c)
        uniq = len(set(str(v) for v in c if not D.is_missing(v)))
        note = []
        if miss / float(n) > 0.4:
            note.append("%.0f%% missing: consider dropping" % (100.0 * miss / n))
        if uniq <= 1:
            note.append("constant")
        if t == "text" and uniq > 0.5 * n and n > 50:
            note.append("high cardinality text/ID")
        if t == "int" and uniq == len(c) - miss and n > 50 and re.search(r"(?i)(^id$|_id$|index)", h):
            note.append("looks like an ID: exclude from features")
        table.append([h, t, miss, uniq, "; ".join(note) or "ok"])
    dup = len(rows) - len(set(tuple("" if v is None else str(v) for v in r) for r in rows))
    blocks = [C.stats([("Rows", len(rows), None), ("Columns", len(header), None), ("Numeric", num, None), ("Categorical/text", cat, None), ("Duplicate rows", dup, "warn" if dup else "ok")])]
    if len(rows) < 100:
        warns.append("Only %d rows: too few for reliable training and validation." % len(rows))
    if dup:
        warns.append("%d duplicate rows can leak between train and test splits." % dup)
    if a.target:
        if a.target not in header:
            C.fail("Target column not found: %s" % a.target)
        tv = [str(v) for v in cols[header.index(a.target)] if not D.is_missing(v)]
        tt = types[header.index(a.target)]
        if tt in ("int", "float") and len(set(tv)) > 20:
            nums = D.numeric_values(cols[header.index(a.target)])
            blocks.append(C.kv([("Target", "%s (regression: numeric)" % a.target), ("Mean / median", "%s / %s" % (D.fmt(statistics.mean(nums)), D.fmt(statistics.median(nums)))), ("Min / Max", "%s / %s" % (D.fmt(min(nums)), D.fmt(max(nums))))]))
        else:
            cnt = collections.Counter(tv).most_common(15)
            blocks.append(C.bars("Class balance of %s (%d classes)" % (a.target, len(set(tv))), cnt))
            if len(cnt) > 1 and cnt[0][1] / float(max(1, cnt[-1][1])) > 10:
                warns.append("Imbalanced target: the largest class is %.0f times the smallest. Use stratified splits and class weights or resampling." % (cnt[0][1] / float(cnt[-1][1])))
        if sum(D.is_missing(v) for v in cols[header.index(a.target)]):
            warns.append("The target column has missing values. Rows without a label cannot be used for supervised training.")
    blocks.append(C.table(["Column", "Type", "Missing", "Unique", "Note"], table))
    blocks += [C.notice("warn", w) for w in warns] or [C.notice("ok", "No structural problems found.")]
    C.emit("Dataset Inspector", "%d rows, %d columns%s" % (len(rows), len(header), (", target: " + a.target) if a.target else ""), blocks)


# ---------------------------------------------------------------- model files
DTYPE_BYTES = {"F64": 8, "F32": 4, "F16": 2, "BF16": 2, "I64": 8, "I32": 4, "I16": 2, "I8": 1, "U8": 1, "U16": 2, "U32": 4, "U64": 8, "BOOL": 1, "F8_E4M3": 1, "F8_E5M2": 1}
SUSPICIOUS = {"os", "posix", "nt", "subprocess", "sys", "socket", "shutil", "runpy", "importlib", "webbrowser", "ctypes", "pty", "commands", "pickle", "marshal", "builtins", "__builtin__", "urllib", "requests", "httplib", "http", "ftplib", "telnetlib", "asyncio", "multiprocessing", "code", "codeop"}
RISKY_BUILTINS = {"eval", "exec", "compile", "open", "getattr", "setattr", "__import__", "input", "breakpoint", "globals", "locals"}


def scan_pickle(data):
    globs, strings = collections.OrderedDict(), []
    try:
        for op, arg, pos in pickletools.genops(data):
            if op.name in ("SHORT_BINUNICODE", "BINUNICODE", "UNICODE", "BINUNICODE8"):
                strings.append(arg)
            elif op.name == "GLOBAL" and arg:
                m, n = arg.split(" ", 1) if " " in arg else (arg, "")
                globs[(m, n)] = globs.get((m, n), 0) + 1
            elif op.name == "STACK_GLOBAL" and len(strings) >= 2:
                globs[(strings[-2], strings[-1])] = globs.get((strings[-2], strings[-1]), 0) + 1
    except Exception as e:  # noqa: BLE001
        return globs, "scan stopped: %s" % e
    return globs, ""


def risk_of(m, n):
    top = m.split(".")[0]
    if top in SUSPICIOUS and not (top == "builtins" and n not in RISKY_BUILTINS) and not (top == "sys" and n == "modules") and not (top == "pickle"):
        return "DANGEROUS"
    if top == "builtins" and n in RISKY_BUILTINS:
        return "DANGEROUS"
    return ""


def npy_header(buf):
    if buf[:6] != b"\x93NUMPY":
        return None
    major = buf[6]
    hl = struct.unpack("<H", buf[8:10])[0] if major == 1 else struct.unpack("<I", buf[8:12])[0]
    off = 10 if major == 1 else 12
    try:
        d = ast.literal_eval(buf[off:off + hl].decode("latin1").strip())
    except (ValueError, SyntaxError):
        return None
    return d


def fmt_bytes(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%.0f %s" if unit == "B" else "%.1f %s") % (n, unit)
        n /= 1024.0


def prod(shape):
    p = 1
    for x in shape:
        p *= x
    return p


def cmd_model(a):
    path = a.file
    ext = os.path.splitext(path)[1].lower()
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(16)
    tensors = []  # (name, dtype, shape, bytes)
    kv = [("File", os.path.basename(path)), ("Size", fmt_bytes(size))]
    blocks, warns = [], []
    fmt_name = "unknown"
    if ext == ".safetensors":
        fmt_name = "safetensors (safe, no code execution)"
        with open(path, "rb") as fh:
            n = struct.unpack("<Q", fh.read(8))[0]
            if n > 100 * 1024 * 1024:
                C.fail("The safetensors header is implausibly large; the file may be corrupt.")
            hdr = json.loads(fh.read(n).decode("utf-8"))
        meta = hdr.pop("__metadata__", {})
        for name, t in hdr.items():
            tensors.append((name, t["dtype"], t["shape"], t["data_offsets"][1] - t["data_offsets"][0]))
        for k, v in list(meta.items())[:8]:
            kv.append(("metadata: " + k, str(v)[:120]))
    elif ext == ".npy":
        fmt_name = "NumPy array"
        h = npy_header(open(path, "rb").read(4096))
        if not h:
            C.fail("Not a valid .npy file.")
        if h.get("descr") and "O" in str(h["descr"]):
            warns.append("Object arrays are stored with pickle; np.load needs allow_pickle=True, which can execute code. Avoid loading untrusted ones.")
        tensors.append((os.path.basename(path), str(h.get("descr")), list(h.get("shape", ())), size))
    elif ext == ".npz" or (zipfile.is_zipfile(path) and ext not in (".pt", ".pth", ".ckpt", ".bin", ".keras", ".xlsx", ".zip")):
        fmt_name = "NumPy archive (.npz)"
        z = zipfile.ZipFile(path)
        for info in z.infolist():
            if info.filename.endswith(".npy"):
                h = npy_header(z.open(info).read(4096)) or {}
                if "O" in str(h.get("descr", "")):
                    warns.append("%s is an object array (pickled)." % info.filename)
                tensors.append((info.filename[:-4], str(h.get("descr")), list(h.get("shape", ())), info.file_size))
    elif ext == ".keras":
        fmt_name = "Keras 3 archive"
        z = zipfile.ZipFile(path)
        names = z.namelist()
        kv.append(("Entries", ", ".join(names[:6])))
        if "config.json" in names:
            cfg = json.loads(z.read("config.json").decode("utf-8"))
            layers = (cfg.get("config", {}) or {}).get("layers", [])
            kv.append(("Model class", str(cfg.get("class_name", ""))))
            blocks.append(C.table(["#", "Layer class", "Name"], [[i + 1, l.get("class_name", ""), (l.get("config", {}) or {}).get("name", "")] for i, l in enumerate(layers)]))
    elif ext in (".pt", ".pth", ".ckpt", ".bin") and zipfile.is_zipfile(path):
        fmt_name = "PyTorch zip checkpoint (contains a pickle!)"
        z = zipfile.ZipFile(path)
        pk = [i for i in z.infolist() if i.filename.endswith("data.pkl")]
        for info in z.infolist():
            if "/data/" in info.filename or info.filename.endswith(".storage"):
                tensors.append((info.filename.split("/")[-1], "raw storage", [], info.file_size))
        if pk:
            globs, err = scan_pickle(z.read(pk[0]))
            dang = [(m, n) for (m, n) in globs if risk_of(m, n)]
            blocks.append(C.table(["Class/function referenced by the pickle", "Count", "Risk"], [["%s.%s" % k, v, risk_of(*k)] for k, v in sorted(globs.items(), key=lambda kv: (not risk_of(*kv[0]), -kv[1]))[:60]]))
            if dang:
                warns.append("DANGEROUS: this checkpoint's pickle references %s. Do NOT load it with torch.load / pickle." % ", ".join("%s.%s" % d for d in dang[:5]))
            else:
                warns.append("No dangerous imports were found, but pickles can still hide tricks. Prefer torch.load(..., weights_only=True) or safetensors for untrusted files.")
            if err:
                warns.append(err)
    elif ext in (".pkl", ".pickle", ".joblib", ".sav", ".pt", ".pth", ".bin"):
        fmt_name = "pickle / joblib (executes code when loaded!)"
        data = open(path, "rb").read(200 * 1024 * 1024)
        if data[:2] in (b"x\x9c", b"x\x01", b"x\xda"):
            import zlib
            try:
                data = zlib.decompress(data)
            except zlib.error:
                pass
        globs, err = scan_pickle(data)
        if not globs and err:
            warns.append("Could not scan this file as a pickle (%s)." % err)
        dang = [(m, n) for (m, n) in globs if risk_of(m, n)]
        models = [(m, n) for (m, n) in globs if m.split(".")[0] in ("sklearn", "xgboost", "lightgbm", "catboost", "torch", "keras", "tensorflow", "statsmodels", "transformers")]
        if models:
            kv.append(("Model classes", ", ".join("%s.%s" % k for k in models[:6])))
        blocks.append(C.table(["Class/function referenced by the pickle", "Count", "Risk"], [["%s.%s" % k, v, risk_of(*k)] for k, v in sorted(globs.items(), key=lambda kv: (not risk_of(*kv[0]), -kv[1]))[:80]]))
        if dang:
            warns.append("DANGEROUS: this pickle references %s. Do NOT load it." % ", ".join("%s.%s" % d for d in dang[:5]))
        else:
            warns.append("Only load pickles you created or fully trust. Loading runs arbitrary code by design.")
    elif head[:4] == b"GGUF":
        fmt_name = "GGUF (llama.cpp)"
        ver, tc, kc = struct.unpack("<IQQ", head[4:4] + open(path, "rb").read(24)[4:24])
        kv += [("GGUF version", str(ver)), ("Tensors", str(tc)), ("Metadata entries", str(kc))]
    elif head[:4] == b"\x89HDF" or ext in (".h5", ".hdf5"):
        fmt_name = "HDF5 (legacy Keras)"
        kv.append(("Note", "Install h5py for layer details; this tool only identifies the container."))
    elif ext == ".onnx":
        fmt_name = "ONNX (use 'ONNX Model Inspector' for the graph)"
    elif ext in (".tflite", ".mlmodel", ".pb", ".engine", ".trt"):
        fmt_name = "%s model (size only)" % ext[1:]
    else:
        C.fail("Unsupported file type '%s'. Supported: safetensors, npy, npz, pt/pth/ckpt/bin, pkl/joblib, keras, gguf, h5." % ext)
    kv.insert(1, ("Format", fmt_name))
    params = sum(prod(t[2]) for t in tensors if t[2] != [] or t[1] != "raw storage") if tensors and tensors[0][1] != "raw storage" else 0
    if tensors and tensors[0][1] != "raw storage":
        kv.append(("Tensors", str(len(tensors))))
        kv.append(("Parameters", "{:,}".format(params)))
    out = [C.kv(kv)]
    if tensors:
        if a.view == "size":
            top = sorted(tensors, key=lambda t: -t[3])
            out.append(C.bars("Largest tensors", [(t[0][:50], round(t[3] / 1048576.0, 2)) for t in top[:12]], " MB"))
            out.append(C.table(["Tensor", "Dtype", "Shape", "Size", "% of file"], [[t[0], t[1], "x".join(map(str, t[2])), fmt_bytes(t[3]), round(100.0 * t[3] / max(1, size), 1)] for t in top[:200]]))
        else:
            out.append(C.table(["Tensor", "Dtype", "Shape", "Parameters", "Size"] if a.view != "shapes" else ["Tensor", "Dtype", "Shape"],
                               [[t[0], t[1], "x".join(map(str, t[2])) or "scalar", "{:,}".format(prod(t[2])), fmt_bytes(t[3])] if a.view != "shapes" else [t[0], t[1], "x".join(map(str, t[2])) or "scalar"] for t in tensors[:300]]))
            if len(tensors) > 300:
                out.append(C.notice("info", "Showing 300 of %d tensors." % len(tensors)))
    out += blocks
    out += [C.notice("warn" if "DANGEROUS" in w else "info", w) for w in warns]
    title = {"shapes": "Tensor Shape Inspector", "size": "Model Size Analyzer"}.get(a.view, "Model File Analyzer")
    C.emit(title, "%s, %s" % (fmt_name.split(" (")[0], fmt_bytes(size)), out)


# ---------------------------------------------------------------- ONNX
def cmd_onnx(a):
    try:
        import onnx
        from onnx import numpy_helper, TensorProto
    except ImportError:
        C.emit("ONNX Model Inspector", "onnx is not installed", [C.notice("warn", "Install the 'onnx' package in the active environment to inspect graphs.")], missing_tool="onnx")
        return
    m = onnx.load(a.file, load_external_data=False)
    g = m.graph

    def shape_of(v):
        t = v.type.tensor_type
        return "x".join(str(d.dim_value) if d.dim_value else (d.dim_param or "?") for d in t.shape.dim) or "scalar", TensorProto.DataType.Name(t.elem_type)
    ops = collections.Counter(n.op_type for n in g.node)
    params = 0
    for init in g.initializer:
        params += prod(list(init.dims))
    ins = [[v.name] + list(shape_of(v)) for v in g.input if v.name not in {i.name for i in g.initializer}]
    outs = [[v.name] + list(shape_of(v)) for v in g.output]
    C.emit("ONNX Model Inspector", "%d nodes, %s parameters" % (len(g.node), "{:,}".format(params)), [
        C.kv([("Producer", "%s %s" % (m.producer_name, m.producer_version)), ("IR version", str(m.ir_version)), ("Opset", ", ".join("%s:%d" % (o.domain or "ai.onnx", o.version) for o in m.opset_import)), ("Graph", g.name), ("Nodes", str(len(g.node))), ("Parameters", "{:,}".format(params))]),
        C.table(["Input", "Shape", "Type"], ins), C.table(["Output", "Shape", "Type"], outs), C.bars("Most used operators", ops.most_common(12))])


def cmd_onnx_bench(a):
    for mod in ("onnxruntime", "numpy"):
        if not version_of(mod) and not (mod == "onnxruntime" and version_of("onnxruntime-gpu")):
            C.emit("Model Benchmark", "%s is not installed" % mod, [C.notice("warn", "Install %s in the active environment to benchmark ONNX models." % mod)], missing_tool=mod)
            return
    import numpy as np
    import onnxruntime as ort
    sess = ort.InferenceSession(a.file, providers=ort.get_available_providers())
    tmap = {"tensor(float)": np.float32, "tensor(double)": np.float64, "tensor(float16)": np.float16, "tensor(int64)": np.int64, "tensor(int32)": np.int32, "tensor(int8)": np.int8, "tensor(uint8)": np.uint8, "tensor(bool)": np.bool_}
    feeds = {}
    for i in sess.get_inputs():
        shape = [d if isinstance(d, int) and d > 0 else 1 for d in i.shape]
        dt = tmap.get(i.type)
        if dt is None:
            C.fail("Unsupported input type %s for input %s" % (i.type, i.name))
        feeds[i.name] = (np.random.rand(*shape) * 10).astype(dt) if dt != np.bool_ else np.ones(shape, dtype=np.bool_)
    for _ in range(3):
        sess.run(None, feeds)
    times = []
    for _ in range(a.runs):
        t0 = time.perf_counter()
        sess.run(None, feeds)
        times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    p95 = times[min(len(times) - 1, int(0.95 * len(times)))]
    C.emit("Model Benchmark", "median %.2f ms over %d runs" % (statistics.median(times), len(times)), [
        C.stats([("Median", "%.2f ms" % statistics.median(times), None), ("Mean", "%.2f ms" % statistics.mean(times), None), ("p95", "%.2f ms" % p95, None), ("Min", "%.2f ms" % times[0], "ok"), ("Max", "%.2f ms" % times[-1], None), ("Throughput", "%.1f runs/s" % (1000.0 / statistics.mean(times)), None)]),
        C.kv([("Provider", ", ".join(sess.get_providers())), ("Inputs", ", ".join("%s %s" % (k, list(v.shape)) for k, v in feeds.items())), ("Note", "Random inputs; dynamic dimensions set to 1. Real data and batch sizes change latency.")])])


# ---------------------------------------------------------------- training logs
SPARK = "▁▂▃▄▅▆▇█"
METRIC_RX = re.compile(r"\b((?:[A-Za-z_][\w./-]*?)?(?:loss|acc|accuracy|mae|mse|rmse|f1|auc|lr|precision|recall|perplexity))\s*[:=]\s*(nan|inf|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", re.I)
EPOCH_RX = re.compile(r"\b[Ee]poch\s*[:=]?\s*(\d+)")


def spark(vals):
    vs = [v for v in vals if v is not None and math.isfinite(v)]
    if len(vs) < 2:
        return ""
    lo, hi = min(vs), max(vs)
    return "".join(SPARK[0 if hi == lo else min(7, int((v - lo) / (hi - lo) * 7.999))] if v is not None and math.isfinite(v) else "?" for v in vals)


def read_series(path):
    series = collections.OrderedDict()
    nan_hit = []
    ext = os.path.splitext(path)[1].lower()
    text = open(path, encoding="utf-8", errors="replace").read()
    recs = None
    if ext == ".json":
        j = json.loads(text)
        recs = j.get("log_history") if isinstance(j, dict) else j
    elif ext == ".jsonl":
        recs = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
    elif ext == ".csv":
        import csv
        recs = list(csv.DictReader(text.splitlines()))
    if recs is not None:
        for i, r in enumerate(recs):
            if not isinstance(r, dict):
                continue
            ep = r.get("epoch", r.get("step", i))
            try:
                ep = int(float(ep)) if float(ep) == int(float(ep)) else float(ep)
            except (TypeError, ValueError):
                ep = i
            for k, v in r.items():
                if k in ("epoch", "step") or isinstance(v, (dict, list)):
                    continue
                try:
                    f = float(v)
                except (TypeError, ValueError):
                    continue
                series.setdefault(k, collections.OrderedDict())[ep] = f
        return series, nan_hit
    epoch, seq = 0, 0
    for ln in text.splitlines():
        me = EPOCH_RX.search(ln)
        if me:
            epoch = int(me.group(1))
        found = METRIC_RX.findall(ln)
        if found and not me:
            seq += 1
        for k, v in found:
            f = float(v)
            if not math.isfinite(f):
                nan_hit.append((k, ln.strip()[:100]))
            series.setdefault(k.lower(), collections.OrderedDict())[epoch if me or epoch else seq] = f
    return series, nan_hit


def cmd_logs(a):
    series, nan_hit = read_series(a.file)
    if not series:
        C.emit("Training Log Analyzer", "No metrics found", [C.notice("info", "No loss/accuracy-style metrics were recognized. Supported: Keras CSVLogger, Hugging Face trainer_state.json, JSON lines, and text logs with 'loss: 0.35'.")])
        return
    keys = list(series)[:10]
    steps = sorted(set(s for k in keys for s in series[k]))
    rows = [[s] + [("%.4g" % series[k][s]) if s in series[k] else "" for k in keys] for s in steps[:400]]
    summ, warns = [], []
    for k in keys:
        vals = list(series[k].values())
        lowers = bool(re.search(r"loss|mae|mse|rmse|perplexity|error", k))
        best_i = min(range(len(vals)), key=lambda i: vals[i]) if lowers else max(range(len(vals)), key=lambda i: vals[i])
        ep = list(series[k].keys())[best_i]
        summ.append([k, "%.4g" % vals[0], "%.4g" % vals[-1], "%.4g (epoch %s)" % (vals[best_i], ep), spark(vals[-40:])])
        fin = [v for v in vals if math.isfinite(v)]
        if lowers and len(fin) >= 6 and k.startswith(("val", "eval", "test")):
            tl = next((x for x in keys if x in ("loss", "train_loss") or (x.endswith("loss") and not x.startswith(("val", "eval", "test")))), None)
            if tl and best_i < len(vals) - 3 and vals[-1] > vals[best_i] * 1.05:
                tvals = list(series[tl].values())
                if len(tvals) > 3 and tvals[-1] < tvals[best_i if best_i < len(tvals) else 0]:
                    warns.append("Likely overfitting: %s is lowest at epoch %s then rises (%.4g -> %.4g) while %s keeps falling. Use early stopping, more data, regularization or a lower learning rate." % (k, ep, vals[best_i], vals[-1], tl))
        if lowers and len(fin) >= 8:
            recent, before = fin[-4:], fin[-8:-4]
            if abs(statistics.mean(before) - statistics.mean(recent)) / (abs(statistics.mean(before)) + 1e-12) < 0.005 and not k.startswith(("val", "eval")):
                warns.append("%s has plateaued over the last 8 steps (change below 0.5%%). Consider a learning-rate schedule or stopping." % k)
        if lowers and len(fin) >= 3 and fin[-1] > 2 * min(fin) and min(fin) > 0:
            warns.append("%s ended at more than twice its best value (%.4g vs %.4g): training may have diverged." % (k, fin[-1], min(fin)))
        if len(fin) < len(vals):
            warns.append("%s contains NaN/inf values: the run likely diverged (check learning rate, input scaling, log of zero)." % k)
    for k, ln in nan_hit[:3]:
        warns.append("NaN/inf logged: %s" % ln)
    blocks = [C.table(["Metric", "First", "Last", "Best", "Trend (last 40)"], summ), C.table(["Epoch/step"] + keys, rows)]
    blocks += [C.notice("warn", w) for w in dict.fromkeys(warns)] or [C.notice("ok", "No overfitting, plateau or divergence patterns detected.")]
    C.emit("Training Log Analyzer", "%d metric(s) over %d step(s)" % (len(series), len(steps)), blocks)


COMMANDS = {"env": cmd_env, "gpu": cmd_gpu, "dataset": cmd_dataset, "model": cmd_model, "onnx": cmd_onnx, "onnx-bench": cmd_onnx_bench, "logs": cmd_logs}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=sorted(COMMANDS))
    ap.add_argument("--root", default=".")
    ap.add_argument("--exclude", default="")
    ap.add_argument("--file", default="")
    ap.add_argument("--target", default="")
    ap.add_argument("--view", default="all")
    ap.add_argument("--runs", type=int, default=50)
    a = ap.parse_args()
    if a.command not in ("env", "gpu") and not os.path.isfile(a.file):
        C.fail("File not found: %s" % a.file)
    try:
        COMMANDS[a.command](a)
    except (OSError, ValueError, KeyError, struct.error, zipfile.BadZipFile) as e:
        C.fail("%s: %s" % (type(e).__name__, e))


if __name__ == "__main__":
    main()
