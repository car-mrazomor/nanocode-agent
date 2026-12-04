"""Python notebooks in nanocode's web app, on real Jupyter: each notebook is a standard .ipynb file (nbformat 4) in
<project>/.nanocode/notebooks, so Jupyter and editors open them too. Its code runs in a Jupyter kernel (ipykernel)
started with the project's own Python, so the project's packages are there; nanocode talks to it with jupyter_client.

Both are installed the first time you set up a notebook (POST /v1/notebooks/setup): jupyter_client into nanocode's
own Python, ipykernel into the Python you picked for the project. The model reads, edits and runs notebooks with its
`notebook` tool."""
from __future__ import annotations

import asyncio
import contextlib
import html
import json
import os
import re
import subprocess
import sys
import time
import uuid
from html.parser import HTMLParser
from pathlib import Path

import nanocode as nc

NAME_RE = re.compile(r"^[^\\/:*?\"<>|\x00-\x1f]{1,80}$")     # a file name without its folder
CELL_TYPES = ("code", "markdown", "raw")
MAX_SOURCE = 200_000
MAX_TEXT_OUTPUT = 100_000
MAX_IMAGE = 4 * 1024 * 1024
MAX_OUTPUTS = 40
INSTALL_TIMEOUT = 900
RICH = ("image/png", "image/jpeg", "image/svg+xml", "text/html", "application/json", "image/gif")
IDLE, STARTING, BUSY, DEAD = "idle", "starting", "busy", "dead"
IDLE_MINUTES = 60          # a kernel nothing ran on for this long is shut down (config: "notebooks": {"idle_minutes": n}, 0: never)
REAP_EVERY = 30            # seconds between checks
_pip_lock = asyncio.Lock()


class NotebookError(ValueError):
    """Something about a notebook that can't be done; the message says what."""


# --- Files ---

def root():
    """The project folder (nanocode's project_dir() is its .nanocode folder): code runs here, its venv is here."""
    return nc.project_dir().parent


def dir_path():
    return nc.project_dir() / "notebooks"


def safe_name(name):
    """A notebook's file name, checked: no folders, no path tricks. ".ipynb" is added when missing."""
    name = " ".join(str(name or "").split()).removesuffix(".ipynb").strip()
    if not name or not NAME_RE.match(name) or name in (".", "..") or name.startswith("."):
        raise NotebookError("the name is 1-80 letters, digits, spaces, - _ ( ) and the like, without a path")
    return name + ".ipynb"


def path_of(name):
    return dir_path() / safe_name(name)


def new_cell(kind="code", source=""):
    return {"cell_type": kind, "id": uuid.uuid4().hex[:8], "metadata": {},
            **({"source": source, "execution_count": None, "outputs": []} if kind == "code" else {"source": source})}


def lines_of(source):
    """nbformat keeps a cell's source as a list of lines (each ending in \\n, except maybe the last)."""
    if isinstance(source, str):
        source = source.splitlines(keepends=True)
    out = [s if s.endswith("\n") else s + "\n" for s in source]
    if out:
        out[-1] = out[-1].rstrip("\n")
    return out or [""]


def text_of(source):
    return "".join(source) if isinstance(source, list) else str(source or "")


def file_time(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return 0


def load(name):
    path = path_of(name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise NotebookError(f"no notebook {safe_name(name)[:-6]!r}") from None
    except (OSError, ValueError):
        raise NotebookError(f"the notebook {safe_name(name)[:-6]!r} isn't a readable .ipynb file") from None
    return normalize(data)


def normalize(data):
    """Any nbformat 4 notebook (also one Jupyter made): the fields nanocode uses, checked."""
    if not isinstance(data, dict) or not isinstance(data.get("cells"), list):
        raise NotebookError("that isn't a notebook (no cells)")
    cells, seen = [], set()
    for cell in data["cells"][:500]:
        if not isinstance(cell, dict):
            continue
        kind = cell.get("cell_type") if cell.get("cell_type") in CELL_TYPES else "raw"
        src = text_of(cell.get("source"))
        if len(src) > MAX_SOURCE:
            src = src[:MAX_SOURCE] + "\n# … [cut: this cell was too large]"
        cid = str(cell.get("id") or "")[:64] or uuid.uuid4().hex[:8]
        while cid in seen:
            cid = uuid.uuid4().hex[:8]
        seen.add(cid)
        if kind == "code":
            count = cell.get("execution_count")
            cells.append({"cell_type": "code", "id": cid, "metadata": {}, "source": lines_of(src),
                          "execution_count": count if isinstance(count, int) else None,
                          "outputs": [o for o in (cell.get("outputs") or []) if isinstance(o, dict)][:MAX_OUTPUTS]})
        else:
            cells.append({"cell_type": kind, "id": cid, "metadata": {}, "source": lines_of(src)})
    if not cells:
        cells.append(new_cell())
    return {"cells": cells, "metadata": {}, "nbformat": 4, "nbformat_minor": 5}


def save(name, nb, expected_mtime=None):
    """Writes the file (Jupyter's own shape); expected_mtime: refuse with Conflict if it changed since it was read."""
    path = path_of(name)
    if expected_mtime is not None and abs(file_time(path) - expected_mtime) > 0.001:
        raise Conflict(normalize(json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else nb)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return file_time(path)


class Conflict(Exception):
    """The notebook was saved by someone else (another tab, the model, Jupyter) since it was read."""
    def __init__(self, notebook):
        super().__init__("the notebook was changed elsewhere")
        self.notebook = notebook


def create(name, source=None):
    name = safe_name(name)
    path = path_of(name)
    if path.exists():
        raise Conflict(load(name))
    nb = normalize({"cells": [new_cell("markdown", f"# {name[:-6]}"), *[new_cell("code", s) for s in (source or "").split("\n#---\n")]]})   # none: one to start in
    save(name, nb)
    return name


def list_all():
    out = []
    for path in sorted(dir_path().glob("*.ipynb"), key=lambda p: (file_time(p), p.name.lower()), reverse=True)[:200]:
        try:
            nb = normalize(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, NotebookError):
            continue
        out.append({"name": path.stem, "cells": len(nb["cells"]), "updated": file_time(path), "mtime": file_time(path)})
    return out


def delete(name):
    path = path_of(name)
    if not path.is_file():
        raise NotebookError(f"no notebook {safe_name(name)[:-6]!r}")
    path.unlink()


def rename(old, new):
    new = safe_name(new)
    path_of(new)                                     # checked
    src, dst = path_of(old), path_of(new)
    if not src.is_file():
        raise NotebookError(f"no notebook {safe_name(old)[:-6]!r}")
    if dst.exists() and dst != src:
        raise Conflict(load(new))
    os.replace(src, dst)
    return new


# --- The Python a project's notebooks run on ---

def _venv_pythons(folder):
    for name in (".venv", "venv", ".virtualenv", "env"):
        for bin_ in ("bin", "Scripts"):
            python = folder / name / bin_ / ("python.exe" if bin_ == "Scripts" else "python")
            if python.is_file():
                yield python, f"{name} ({'Windows' if bin_ == 'Scripts' else 'venv'})"


def probe(python, timeout=20):
    """(has ipykernel, version or why not) of a Python, by running it."""
    try:
        done = subprocess.run([str(python), "-c", "import sys\ntry:\n import ipykernel\nexcept ImportError:\n print('NO', sys.version.split()[0])\nelse:\n print('YES', sys.version.split()[0])"],
                              capture_output=True, text=True, timeout=timeout, cwd=str(root()))
    except (OSError, subprocess.SubprocessError):
        return False, "can't run"
    out = (done.stdout or "").strip().split()
    if done.returncode == 0 and len(out) == 2:
        return out[0] == "YES", out[1]
    return False, ((done.stderr or "").strip().splitlines() or ["can't run"])[-1][:120]


def pythons():
    """The Pythons to choose from: the project's virtual environment(s) first, then nanocode's own."""
    here = root()
    found, seen = [], set()

    def add(path, label, own=False):
        key = os.path.abspath(path)      # not resolved: a venv's python links to the Python it was made from
        if key in seen:
            return
        seen.add(key)
        found.append({"path": str(path), "label": label, "own": own})
    for python, label in _venv_pythons(here):
        add(python, label)
    add(sys.executable, "nanocode's Python", own=True)
    for python in found:
        python["ipykernel"], python["version"] = probe(python["path"])
    return found


def settings_file():
    return dir_path() / ".notebooks.json"


def python_for():
    """The Python this project's notebooks run on, and where it comes from: the one chosen in the page (a project
    venv, or nanocode's own), else the project's first virtual environment, else nanocode's own."""
    data = {}
    try:
        data = json.loads(settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    chosen = data.get("python") if isinstance(data, dict) else None
    own = Path(sys.executable)
    project = [p for p, _ in _venv_pythons(root()) if p.is_file()]
    for p in project:
        if chosen and str(p) == str(chosen):
            return p, "project"
    if chosen == "nanocode" or not project:
        return own, "nanocode"
    return project[0], "project"            # not chosen yet: the project's own environment, when it has one


def choose_python(path):
    """Only a Python nanocode found itself (a project venv, or nanocode's own): never any program a client names."""
    if path not in (None, "", "nanocode"):
        found = {str(p) for p, _ in _venv_pythons(root())}
        if str(path) not in found:
            raise NotebookError("choose one of the Pythons listed (GET /v1/notebooks/pythons)")
    data = {"python": "nanocode" if path in (None, "", "nanocode") else str(Path(str(path)))}
    settings_file().parent.mkdir(parents=True, exist_ok=True)
    tmp = settings_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(settings_file())
    return data["python"]


def has_jupyter_client():
    import importlib.util
    return importlib.util.find_spec("jupyter_client") is not None


async def pip(python, package):
    """`python -m pip install package`: (ok, the last lines of what pip said)."""
    env = {**os.environ, "PIP_USER": "0", "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
    env.pop("PIP_TARGET", None)
    env.pop("PIP_PREFIX", None)
    def run():
        try:
            done = subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--upgrade", package], env=env,
                                  capture_output=True, text=True, timeout=INSTALL_TIMEOUT)
        except (OSError, subprocess.SubprocessError) as e:
            return False, str(e)
        return done.returncode == 0, "\n".join(((done.stderr or done.stdout or "").strip().splitlines())[-8:])
    async with _pip_lock:
        return await asyncio.to_thread(run)


async def setup(python_path=None):
    """What notebooks need, installed once: jupyter_client where nanocode runs, ipykernel in the chosen Python."""
    python, _ = python_for()
    if python_path not in (None, "", "nanocode", str(python)):
        known = {str(p) for p, _ in _venv_pythons(root())} | {sys.executable}
        if str(python_path) not in known:            # only a Python nanocode found itself: never any program a client names
            raise NotebookError("set up one of the Pythons listed (GET /v1/notebooks/pythons)")
        python = Path(str(python_path))
    elif python_path == "nanocode":
        python = Path(sys.executable)
    notes = []
    if not has_jupyter_client():
        ok, said = await pip(sys.executable, "jupyter_client")
        if not ok:
            raise NotebookError(f"couldn't install jupyter_client into nanocode's Python: {said}")
        notes.append("jupyter_client installed")
    ready, version = probe(python)
    if not ready:
        ok, said = await pip(python, "ipykernel")
        if not ok:
            raise NotebookError(f"couldn't install ipykernel into {python}: {said}")
        ready, version = probe(python)
        if not ready:
            raise NotebookError(f"ipykernel was installed into {python}, but it doesn't import ({version})")
        notes.append("ipykernel installed")
    return {"python": str(python), "version": version, "installed": notes}


# --- Output ---

ALLOWED_TAGS = {"table": 0, "thead": 0, "tbody": 0, "tfoot": 0, "tr": 0, "th": 0, "td": 0, "caption": 0, "colgroup": 0, "col": 0,
                "span": 0, "div": 0, "p": 0, "b": 0, "i": 0, "em": 0, "strong": 0, "u": 0, "s": 0, "code": 0, "pre": 0, "br": 0,
                "sub": 0, "sup": 0, "small": 0, "mark": 0, "h1": 0, "h2": 0, "h3": 0, "h4": 0, "h5": 0, "h6": 0, "ul": 0, "ol": 0,
                "li": 0, "a": 0, "img": 0, "details": 0, "summary": 0, "style": 1, "svg": 0, "g": 0, "path": 0, "rect": 0, "circle": 0,
                "line": 0, "polyline": 0, "polygon": 0, "ellipse": 0, "text": 0, "tspan": 0, "defs": 0, "clipPath": 0, "use": 0,
                "linearGradient": 0, "radialGradient": 0, "stop": 0, "marker": 0, "pattern": 0, "mask": 0, "image": 0, "switch": 0,
                "title": 1, "desc": 1, "label": 0, "figure": 0, "figcaption": 0}
ALLOWED_ATTRS = {"a": {"href", "title", "target"}, "img": {"src", "alt", "width", "height"}, "td": {"colspan", "rowspan"},
                 "th": {"colspan", "rowspan"}, "col": {"span"}, "colgroup": {"span"}, "details": {"open"},
                 "svg": {"viewBox", "width", "height", "xmlns", "preserveAspectRatio"}, "path": {"d", "fill", "stroke", "stroke-width", "transform", "opacity", "stroke-dasharray"},
                 "g": {"transform", "fill", "stroke", "clip-path", "opacity", "style"}, "rect": {"x", "y", "width", "height", "fill", "stroke", "transform"},
                 "circle": {"cx", "cy", "r", "fill", "stroke"}, "line": {"x1", "y1", "x2", "y2", "stroke", "stroke-width"},
                 "polyline": {"points", "fill", "stroke"}, "polygon": {"points", "fill", "stroke"}, "ellipse": {"cx", "cy", "rx", "ry", "fill"},
                 "text": {"x", "y", "fill", "font-size", "text-anchor", "transform", "style", "font-family", "dy"}, "tspan": {"x", "y", "fill", "dy"},
                 "use": {"href", "xlink:href"}, "clipPath": {"id", "clipPathUnits"}, "defs": {"id"}, "linearGradient": {"id", "x1", "y1", "x2", "y2"},
                 "radialGradient": {"id", "cx", "cy", "r"}, "stop": {"offset", "stop-color", "stop-opacity"}, "image": {"href", "xlink:href", "width", "height"}}
ALLOWED_TAGS = {tag.lower(): level for tag, level in ALLOWED_TAGS.items()}     # looked up by their lower-case name
ALLOWED_ATTRS = {tag.lower(): attrs for tag, attrs in ALLOWED_ATTRS.items()}
TEXT_TAGS = {"style", "title", "desc"}
URL_IN_CSS = re.compile(r"url\s*\(|@import|expression\s*\(|javascript:|-webkit-|behaviour|behavior:", re.I)


# HTMLParser lower-cases tag and attribute names; SVG's are case-sensitive (viewBox, clipPath…), so they're put back.
MIXED_CASE = {name.lower(): name for name in (
    "viewBox", "clipPath", "preserveAspectRatio", "gradientUnits", "gradientTransform", "patternUnits", "patternTransform",
    "textAnchor", "dominantBaseline", "alignmentBaseline", "baselineShift", "fontFamily", "fontSize", "fontWeight", "fontStyle",
    "markerWidth", "markerHeight", "markerUnits", "refX", "refY", "orient", "strokeWidth", "strokeLinecap", "strokeLinejoin",
    "strokeDasharray", "strokeDashoffset", "strokeOpacity", "fillOpacity", "fillRule", "clipRule", "xmlSpace", "xlinkHref",
    "systemLanguage", "requiredFeatures", "spreadMethod", "stopsColor", "paintOrder", "letterSpacing", "wordSpacing",
    "textLength", "lengthAdjust", "limitingConeAngle", "linearGradient", "radialGradient", "clipPath", "textPath",
    "feGaussianBlur", "feOffset", "feBlend", "feComposite", "feFlood", "feMerge", "feMergeNode", "feColorMatrix",
    "feConvolveMatrix", "feComponentTransfer", "feFuncR", "feFuncG", "feFuncB", "feFuncA", "feDropShadow",
    "feMorphology", "feTile", "feImage", "feDistantLight", "fePointLight", "feSpecularLighting", "feTurbulence")}


def proper(name):
    return MIXED_CASE.get(name, name)


def safe_css(text):
    return not URL_IN_CSS.search(text) and "\\" not in text and len(text) <= 20_000


class _Sanitizer(HTMLParser):
    """Keeps the tags and attributes above (tables, formatting, SVG, the styles pandas and matplotlib use); drops
    scripts, event handlers and anything that loads from the network."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.stack, self.skip = [], [], 0

    def handle_starttag(self, tag, attrs):
        if self.skip or tag not in ALLOWED_TAGS:
            if tag in ("script", "iframe", "object", "embed", "link", "meta", "base", "form"):
                self.skip += 1
                self.stack.append(tag)
            return
        allowed = {a.lower() for a in ALLOWED_ATTRS.get(tag, set())} | {"style", "class", "id", "title", "align", "width", "height"}
        kept = []
        for k, v in attrs:                       # HTMLParser lower-cases names: viewBox, clipPath… are matched so
            k, v = (k or "").lower(), v if v is not None else ""
            if k not in allowed:
                continue
            if k == "style" and not safe_css(v):
                continue
            if k == "href" and not re.match(r"^(https?:|mailto:|#)", v, re.I):
                continue
            if k in ("href", "xlink:href") and tag in ("use", "image") and not v.startswith("#"):
                continue                              # SVG references: only inside this figure
            if k == "src" and not v.startswith("data:image/"):
                continue
            kept.append((k, v))
        self.out.append("<" + proper(tag) + "".join(f' {proper(k)}="{html.escape(v, quote=True)}"' for k, v in kept) + ">")
        self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        if self.skip or tag not in ALLOWED_TAGS:
            return
        self.handle_starttag(tag, attrs)
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
            self.out[-1] = self.out[-1][:-1] + " />"

    def handle_endtag(self, tag):
        if self.skip:
            if self.stack and self.stack[-1] == tag:
                self.skip -= 1
                self.stack.pop()
            return
        if tag in ALLOWED_TAGS and tag in self.stack:
            while self.stack:
                open_ = self.stack.pop()
                self.out.append("</" + proper(open_) + ">")
                if open_ == tag:
                    break

    def handle_data(self, data):
        if self.skip:
            return
        if self.stack and self.stack[-1] == "style":
            if safe_css(data):                     # a whole stylesheet: kept only when nothing in it reaches out
                self.out.append(data)
            else:
                self.out.pop()                     # drop the <style> with it
                self.stack.pop()
            return
        self.out.append(data if self.stack and self.stack[-1] in ("title", "desc") else html.escape(data))


def sanitize_html(markup):
    if len(markup) > 2_000_000:
        return "<p>[HTML output too large to show]</p>"
    p = _Sanitizer()
    with contextlib.suppress(Exception):
        p.feed(markup)
        p.close()
    while p.stack:
        p.out.append("</" + proper(p.stack.pop()) + ">")
    return "".join(p.out)


def display_output(mime_bundle):
    """A kernel's rich output (display_data / execute_result) as the page shows it."""
    data = mime_bundle.get("data") or {}
    out = {"output_type": "display", "html": None, "image": None, "svg": None, "text": None, "json": None}
    if "image/png" in data or "image/jpeg" in data:
        mime = "image/png" if "image/png" in data else "image/jpeg"
        raw = data[mime]
        if isinstance(raw, str) and len(raw) <= MAX_IMAGE * 4 // 3:
            out["image"] = f"data:{mime};base64,{raw}"
    elif "image/svg+xml" in data:
        svg = data["image/svg+xml"]
        out["svg"] = sanitize_html(svg if isinstance(svg, str) else "")
    elif "text/html" in data:
        markup = data["text/html"]
        out["html"] = sanitize_html(markup if isinstance(markup, str) else "")
    if "application/json" in data and len(json.dumps(data["application/json"])) <= MAX_TEXT_OUTPUT:
        out["json"] = data["application/json"]
    plain = data.get("text/plain")
    if plain is not None:
        out["text"] = cap_text(plain if isinstance(plain, str) else "")
    return out


def page_output(o):
    """An output as saved in the .ipynb (nbformat: stream, execute_result, display_data, error) as the page and the
    model see it: {output_type: stream|result|display|error, ...}, rich parts made safe to show."""
    kind = o.get("output_type")
    if kind == "stream":
        return {"output_type": "stream", "name": o.get("name") if o.get("name") in ("stdout", "stderr") else "stdout",
                "text": cap_text(text_of(o.get("text")))}
    if kind in ("execute_result", "display_data"):
        data = {k: text_of(v) if isinstance(v, list) else v for k, v in (o.get("data") or {}).items()}
        out = display_output({"data": data})
        out["output_type"] = "result" if kind == "execute_result" else "display"
        return out
    if kind == "error":
        tb = o.get("traceback") or []
        return {"output_type": "error", "ename": str(o.get("ename") or "Error"), "evalue": cap_text(str(o.get("evalue") or "")),
                "traceback": [cap_text(str(t)) for t in (tb if isinstance(tb, list) else [tb])][-30:]}
    return None


def page_outputs(outputs):
    return [x for x in (page_output(o) for o in outputs or [] if isinstance(o, dict)) if x]


def file_output(kind, content, count=None):
    """A kernel message as nbformat keeps it in the file (what Jupyter itself would save), large parts dropped."""
    if kind == "error":
        return {"output_type": "error", "ename": str(content.get("ename") or "Error"), "evalue": str(content.get("evalue") or "")[:MAX_TEXT_OUTPUT],
                "traceback": [str(t)[:MAX_TEXT_OUTPUT] for t in (content.get("traceback") or [])][-30:]}
    data = {}
    for mime, value in (content.get("data") or {}).items():
        size = len(value) if isinstance(value, str) else len(json.dumps(value))
        if size <= (MAX_IMAGE * 4 // 3 if mime.startswith("image/") else MAX_TEXT_OUTPUT):
            data[mime] = value
    out = {"output_type": kind, "data": data, "metadata": content.get("metadata") or {}}
    if kind == "execute_result":
        out["execution_count"] = count
    return out


def cap_text(text):
    if len(text) <= MAX_TEXT_OUTPUT:
        return text
    return text[:MAX_TEXT_OUTPUT] + f"\n… [{len(text) - MAX_TEXT_OUTPUT} characters cut]"


# --- The kernel ---

class Run:
    """One cell being run: its outputs as they come (awaited by the page, the model, or both)."""
    def __init__(self, index, source):
        self.index, self.source, self.outputs = index, source, []
        self.raw = []                   # the same outputs as the .ipynb file keeps them
        self.cell_id = None
        self.queue = asyncio.Queue()
        self.count = None
        self.error = None
        self.done = asyncio.Event()
        self.stopped = False

    def stop(self):
        self.stopped = True
        self.queue.put_nowait(None)


class Kernel:
    """A notebook's Jupyter kernel: started with the project's Python, in the project folder. One cell runs at a
    time (others wait); interrupt stops the running one; restart gives a clean one."""
    def __init__(self, name):
        self.name = name
        self.km = self.kc = None
        self.state = IDLE
        self.error = None
        self.lock = asyncio.Lock()
        self.active = None
        self.gen = 0                  # bumped when the kernel is replaced or stopped: runs of the old one end
        self.last_used = time.monotonic()

    def info(self):
        return {"state": self.state, "error": self.error, "active": self.active.index if self.active else None}

    async def ensure(self):
        if self.km is not None and self.state not in (DEAD,):
            return self.kc
        from jupyter_client.manager import AsyncKernelManager
        from jupyter_client.kernelspec import KernelSpec
        python, _ = python_for()
        ready, version = probe(python)
        if not has_jupyter_client():
            raise NotebookError("notebooks aren't set up yet: POST /v1/notebooks/setup installs Jupyter's parts")
        if not ready:
            raise NotebookError(f"{python} has no ipykernel: POST /v1/notebooks/setup installs it")
        self.state, self.error = STARTING, None
        km = AsyncKernelManager()
        km._kernel_spec = KernelSpec(argv=[str(python), "-m", "ipykernel_launcher", "-f", "{connection_file}"],
                                     display_name="Python", language="python")
        try:
            await km.start_kernel(cwd=str(root()))      # the project folder: relative paths work as in a terminal
            kc = km.client()
            kc.start_channels()
            await kc.wait_for_ready(timeout=90)
        except Exception as e:
            with contextlib.suppress(Exception):
                await km.shutdown_kernel(now=True)
            self.state, self.error, self.km = DEAD, f"couldn't start the kernel: {e}", None
            raise NotebookError(self.error)
        self.km, self.kc, self.state = km, kc, IDLE
        self.last_used = time.monotonic()
        await self._welcome(kc)
        watch_idle()
        return kc

    @staticmethod
    async def _welcome(kc):
        """What Jupyter does for a new notebook: plots show under the cell (matplotlib's inline backend, when it's
        installed). It doesn't count as a cell."""
        setup = ("try:\n import matplotlib\n matplotlib.use('module://matplotlib_inline.backend_inline')\n"
                 "except Exception:\n pass\n")
        with contextlib.suppress(Exception):
            mid = kc.execute(setup, silent=True, allow_stdin=False, store_history=False)
            import queue
            while True:
                try:
                    msg = await kc.get_iopub_msg(timeout=5)
                except queue.Empty:
                    return
                if msg["parent_header"].get("msg_id") == mid and msg["msg_type"] == "status" and \
                        msg["content"]["execution_state"] == "idle":
                    return

    async def _stop_kernel(self):
        if self.active:
            self.active.stop()
        km, self.km, self.kc = self.km, None, None
        if km is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(km.shutdown_kernel(now=True), 10)

    async def restart(self):
        self.gen += 1
        await self._stop_kernel()
        self.state = IDLE
        await self.ensure()

    async def shutdown(self):
        self.gen += 1
        await self._stop_kernel()
        self.state = DEAD
        self.error = None

    async def interrupt(self):
        """Stops the cell that's running (Ctrl+C in a terminal): an interrupt_request on the control channel, as
        Jupyter's own interrupt button sends. The kernel then answers with a KeyboardInterrupt output."""
        kc = self.kc
        if kc is None:
            return
        if not kc.channels_running:
            return
        try:
            await kc.control_channel.send("interrupt_request")
            await asyncio.wait_for(kc.control_channel.get_msg(timeout=15), 15)   # its reply: the kernel got it
        except Exception as e:
            self.error = f"couldn't interrupt: {type(e).__name__}: {e}"

    async def run(self, index, source):
        """Runs one cell; returns its Run at once: its outputs come on run.queue, None last."""
        await self.ensure()
        self.last_used = time.monotonic()
        run = Run(index, source)
        gen = self.gen

        async def worker():
            try:
                async with self.lock:
                    if gen != self.gen or run.stopped:
                        run.queue.put_nowait(None)
                        return
                    await self._execute(run)
            except Exception as e:
                run.error = str(e) or type(e).__name__
                self.state = DEAD if self.km is None else IDLE
                self.error = run.error
                run.queue.put_nowait(None)
            finally:
                self.last_used = time.monotonic()
                run.done.set()
        asyncio.ensure_future(worker())
        return run

    async def _execute(self, run):
        import queue
        kc = await self.ensure()
        self.active, self.state = run, BUSY
        gen = self.gen
        try:
            mid = kc.execute(run.source, allow_stdin=False, stop_on_error=True)
            while True:
                try:
                    msg = await kc.get_iopub_msg(timeout=1)
                except queue.Empty:
                    if run.stopped or gen != self.gen:
                        break                           # interrupted for good (a restart, shutdown)
                    if self.km is not None and not await self.km.is_alive():
                        run.error = "the kernel stopped (it ran out of memory, or was killed): restart it"
                        self.state = DEAD
                        break
                    continue
                if msg["parent_header"].get("msg_id") != mid:
                    continue
                kind, content = msg["msg_type"], msg["content"]
                if kind == "status":
                    if content["execution_state"] == "idle":
                        break
                    continue
                if kind == "execute_input":
                    run.count = content.get("execution_count")
                    continue
                out = None
                if kind == "stream":
                    text = cap_text(content.get("text") or "")
                    name = content.get("name") if content.get("name") in ("stdout", "stderr") else "stdout"
                    last = run.outputs[-1] if run.outputs else None
                    if last and last.get("output_type") == "stream" and last["name"] == name:
                        last["text"] = cap_text(last["text"] + text)      # one output, as Jupyter shows it
                        run.raw[-1]["text"] = last["text"]
                        run.queue.put_nowait({"output_type": "stream", "name": name, "text": text})   # the page adds it on
                        continue
                    out = {"output_type": "stream", "name": name, "text": text}
                    raw = {"output_type": "stream", "name": name, "text": text}
                elif kind in ("display_data", "execute_result"):
                    out = display_output(content)
                    if kind == "execute_result":
                        out["output_type"] = "result"
                    if not any(out[k] for k in ("html", "image", "svg", "text", "json")):
                        out = None
                    raw = file_output(kind, content, run.count)
                elif kind == "error":
                    out = {"output_type": "error", "ename": content.get("ename", "Error"),
                           "evalue": cap_text(str(content.get("evalue") or "")),
                           "traceback": [cap_text("".join(t) if isinstance(t, list) else str(t)) for t in (content.get("traceback") or [])][-30:]}
                    run.error = out["ename"] + ": " + out["evalue"]
                    raw = file_output(kind, content)
                if out is not None and len(run.outputs) < MAX_OUTPUTS:
                    run.outputs.append(out)
                    run.raw.append(raw)
                    run.queue.put_nowait(dict(out))
                elif out is not None and len(run.outputs) == MAX_OUTPUTS:
                    cut = {"output_type": "stream", "name": "stderr", "text": "… [more output cut]"}
                    run.outputs.append(dict(cut))
                    run.raw.append(dict(cut))
                    run.queue.put_nowait(dict(cut))
        finally:
            self.active = None
            if self.km is not None:
                self.state = IDLE
            run.queue.put_nowait(None)


KERNELS = {}


def kernel(name):
    key = safe_name(name)
    if key not in KERNELS:
        KERNELS[key] = Kernel(key[:-6])
    return KERNELS[key]


# --- Kernels nothing ran on for a while are shut down (their memory back); the next run starts a fresh one ---

STOPPED = {}               # notebook file name -> why its kernel was stopped (told once, to the next run)
_reaper = None


def idle_minutes():
    cfg = (getattr(nc.st, "config", None) or {}).get("notebooks") or {}
    value = cfg.get("idle_minutes", IDLE_MINUTES) if isinstance(cfg, dict) else IDLE_MINUTES
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else IDLE_MINUTES


async def reap_idle(now=None):
    """Shuts down the kernels idle for longer than idle_minutes(): not running, nothing waiting to run."""
    minutes = idle_minutes()
    if not minutes:
        return []
    now = time.monotonic() if now is None else now
    stopped = []
    for key, k in list(KERNELS.items()):
        if k.km is not None and k.state == IDLE and k.active is None and not k.lock.locked() and now - k.last_used >= minutes * 60:
            KERNELS.pop(key, None)
            with contextlib.suppress(Exception):
                await k.shutdown()
            STOPPED[key] = f"its kernel was shut down after {minutes:g} minutes unused"
            stopped.append(key[:-6])
    return stopped


def watch_idle():
    """Starts the check (once, while kernels run): every REAP_EVERY seconds; it ends when none is left."""
    global _reaper
    if _reaper is not None and not _reaper.done():
        return

    async def loop():
        while KERNELS:
            await asyncio.sleep(REAP_EVERY)
            with contextlib.suppress(Exception):
                await reap_idle()
    _reaper = asyncio.ensure_future(loop())


def stopped_note(name):
    """Why the kernel a run is about to start is a new one (variables gone), once; None if it isn't."""
    return STOPPED.pop(safe_name(name), None)


async def shutdown_all():
    for k in list(KERNELS.values()):
        with contextlib.suppress(Exception):
            await k.shutdown()
    KERNELS.clear()


def brief(nb_name):
    """The state of a notebook's kernel, for the model: off when none was started."""
    k = KERNELS.get(safe_name(nb_name))
    return k.info()["state"] if k else "off"


# --- Running a cell, and saving its result ---

async def run_cell(nb_name, index):
    """Runs cell `index`: (the Run, the notebook as saved). Its outputs are saved into the file when it ends."""
    name = safe_name(nb_name)
    nb = load(name)
    if not 0 <= index < len(nb["cells"]) or nb["cells"][index]["cell_type"] != "code":
        raise NotebookError(f"cell {index} isn't a code cell")
    k = kernel(name)
    run = await k.run(index, text_of(nb["cells"][index]["source"]))
    run.cell_id = nb["cells"][index]["id"]
    return run, nb


def add_output(outs, item):
    """Adds an output as it comes: a stream's next text goes on its last output (as the page does it)."""
    last = outs[-1] if outs else None
    if item.get("output_type") == "stream" and last and last.get("output_type") == "stream" and last["name"] == item["name"]:
        last["text"] = cap_text(last["text"] + item["text"])
    else:
        outs.append(dict(item))


async def collect(run):
    """Waits for a run, collecting its outputs as they come."""
    outs = []
    while True:
        item = await run.queue.get()
        if item is None:
            break
        add_output(outs, item)
    await run.done.wait()
    return outs


def persist_outputs(name, index, run):
    """Puts a finished cell's outputs and count into the file as it is on disk now: into the cell it ran from (found
    by its id: cells may have moved meanwhile), else the cell at its index."""
    path = path_of(name)
    try:
        current = normalize(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return
    cell = next((c for c in current["cells"] if run.cell_id and c["id"] == run.cell_id), None)
    if cell is None and run.cell_id is None and index < len(current["cells"]):
        cell = current["cells"][index]
    if cell is not None and cell["cell_type"] == "code":
        cell["outputs"] = run.raw
        cell["execution_count"] = run.count
        try:
            save(name, current)
        except Exception:
            pass


# --- The model's notebook tool ---

def _summ(out, limit=1500):
    if out.get("output_type") in ("execute_result", "display_data") or isinstance(out.get("text"), list):   # as saved in the file
        out = page_output(out)
    kind = out.get("output_type")
    if kind == "stream":
        return f"[{out['name']}] " + out["text"][:limit]
    if kind == "error":
        tb = "\n".join(out.get("traceback") or [])[-limit:]
        return f"[error] {out.get('ename')}: {out.get('evalue')}\n{tb}"
    if kind in ("display", "result"):
        parts = []
        if out.get("text"):
            parts.append(out["text"][:limit])
        for key_, what in (("html", "an HTML table/figure"), ("image", "a picture"), ("svg", "an SVG figure"), ("json", "JSON data")):
            if out.get(key_):
                parts.append(f"[{what}{' ' + json.dumps(out['json'])[:limit] if key_ == 'json' else ''}]")
        return "\n".join(parts)
    return ""


def read_view(nb, kernel_state=None):
    lines = [f"notebook {nb['name']}.ipynb ({len(nb['cells'])} cells, kernel {kernel_state or 'not running'})"]
    for i, c in enumerate(nb["cells"]):
        src = text_of(c["source"])
        lines.append(f"\n--- cell {i} [{c['cell_type']}{' #' + str(c['execution_count']) if c.get('execution_count') else ''}] ---")
        lines.append(src if len(src) <= 6000 else src[:6000] + "\n… [cut]")
        if c["cell_type"] == "code" and c.get("outputs"):
            shown = [_summ(o) for o in c["outputs"][:6]]
            lines.append(">>> " + "\n>>> ".join(s for s in shown if s)[:4000])
    return "\n".join(lines)


@nc.tool("notebook", "Python notebooks in the project's .nanocode/notebooks (standard .ipynb files, run on Jupyter): the web "
         "app shows them. action: list; read (notebook); create (notebook, source: Python for the first code cell, cells "
         "separated by a line '#---'); edit (notebook, cells: the whole list, each {cell_type: code|markdown|raw, "
         "source: string or list of lines}; the notebook's cells become exactly these, outputs are kept for cells that "
         "didn't change); delete (notebook); run (notebook, cells: [indices], or from: index, and all: true for every "
         "code cell) : returns each cell's output. Variables stay between cells in one kernel until it's restarted.",
         {"action": {"type": "string", "enum": ["list", "read", "create", "edit", "delete", "run"]},
          "notebook": {"type": "string", "description": "the notebook's name, with or without .ipynb"},
          "source": {"type": "string", "description": "create: Python for the first code cell"},
          "cells": {"type": "array", "description": "edit: the cells; run: the indices of the cells to run"},
          "from": {"type": "integer", "description": "run: from this cell on (the code cells)"},
          "all": {"type": "boolean", "description": "run: every code cell, in order"}}, ["action"])
async def tool_notebook(args):
    action = args.get("action")
    try:
        return await _tool(action, args)
    except NotebookError as e:
        raise nc.ToolError(str(e)) from None
    except Conflict:
        raise nc.ToolError("a notebook with that name exists already: read it first, then edit it") from None


def _event(kind, **data):
    with contextlib.suppress(Exception):
        nc.emit("notebook", notebook=kind, **data)


async def _tool(action, args):          # noqa: C901 (one branch per action)
    import asyncio
    name = args.get("notebook") or ""
    if action == "list":
        found = await asyncio.to_thread(list_all)
        return "\n".join(f"- {n['name']}.ipynb ({n['cells']} cells)" for n in found) or "no notebooks yet"
    if action == "create":
        src = args.get("source")
        created = await asyncio.to_thread(create, name, src)
        _event(created[:-6], change="created")
        nb = await asyncio.to_thread(load, created)
        return "created:\n" + read_view({"name": created[:-6], **nb})
    if not name:
        raise NotebookError("which notebook? (its name)")
    if action == "read":
        nb = await asyncio.to_thread(load, name)
        return read_view({"name": safe_name(name)[:-6], **nb}, brief(name))
    if action == "delete":
        k = KERNELS.pop(safe_name(name), None)
        if k:
            await k.shutdown()
        await asyncio.to_thread(delete, name)
        _event(safe_name(name)[:-6], change="deleted")
        return f"deleted {safe_name(name)}"
    if action == "edit":
        cells = args.get("cells")
        if not isinstance(cells, list) or not cells:
            raise NotebookError("edit needs cells: the whole list of {cell_type, source}")
        wanted = []
        for c in cells[:500]:
            if not isinstance(c, dict):
                raise NotebookError("each cell is an object: {cell_type, source}")
            kind = c.get("cell_type") if c.get("cell_type") in CELL_TYPES else ("markdown" if c.get("cell_type") == "md" else "code")
            src = c.get("source")
            if isinstance(src, list):
                src = "\n".join(str(x) for x in src)
            src = str(src or "")
            if len(src) > MAX_SOURCE:
                raise NotebookError(f"a cell is too long (over {MAX_SOURCE // 1000}k characters)")
            wanted.append((kind, src))
        nb = await asyncio.to_thread(load, name)
        # cells that didn't change keep their outputs and count
        fresh, old = [], {(c["cell_type"], text_of(c["source"])): c for c in nb["cells"]}
        for kind, src in wanted:
            same = old.get((kind, src))
            if same is not None:
                fresh.append({**same, "id": same["id"]})
            else:
                fresh.append(new_cell(kind, src))
        for c in fresh:                            # an id each, never twice
            if sum(1 for x in fresh if x["id"] == c["id"]) > 1:
                c["id"] = uuid.uuid4().hex[:8]
        nb["cells"] = fresh
        await asyncio.to_thread(save, name, nb)
        _event(safe_name(name)[:-6], change="edited")
        return f"saved {safe_name(name)} with {len(fresh)} cells:\n" + read_view({"name": safe_name(name)[:-6], **nb}, brief(name))
    if action == "run":
        wanted = args.get("cells")
        nb = await asyncio.to_thread(load, name)
        if args.get("all") is True:
            indices = [i for i, c in enumerate(nb["cells"]) if c["cell_type"] == "code"]
        elif wanted is not None:
            if not isinstance(wanted, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in wanted):
                raise NotebookError("cells are the indices of the cells to run: a list of numbers")
            indices = [i for i in wanted if 0 <= i < len(nb["cells"]) and nb["cells"][i]["cell_type"] == "code"]
            missing = [i for i in wanted if i not in indices]
            if missing:
                raise NotebookError(f"cell {missing[0]} isn't a code cell of this notebook")
        elif isinstance(args.get("from"), int):
            indices = [i for i in range(args["from"], len(nb["cells"])) if nb["cells"][i]["cell_type"] == "code"]
        else:
            raise NotebookError("run needs cells: [indices], or from: index, or all: true")
        if not indices:
            raise NotebookError("there are no code cells to run")
        if not await nc.allowed("notebook", f"run {len(indices)} cell{'s' * (len(indices) > 1)} of {safe_name(name)}"):
            return nc.DENIED
        _event(safe_name(name)[:-6], change="run", cells=indices)
        note = stopped_note(name)
        parts = [f"[{note}: this is a new one, variables from before are gone; run the cells they come from first]"] if note else []
        for i in indices:
            src = text_of(nb["cells"][i]["source"])
            run = await kernel(name).run(i, src)
            run.cell_id = nb["cells"][i]["id"]
            outs = await collect(run)
            await asyncio.to_thread(persist_outputs, name, i, run)
            shown = [_summ(o) for o in outs[:8]]
            parts.append(f"--- cell {i}{' #' + str(run.count) if run.count else ''} ---\n{src[:300]}\n" +
                         ("\n".join(">>> " + s for s in shown if s)[:5000] if shown else ">>> (no output)") +
                         (f"\n>>> [kernel error: {run.error}]" if run.error and not any(o.get("output_type") == "error" for o in outs) else ""))
        return "\n\n".join(parts)
    raise NotebookError(f"unknown action {action!r}")
