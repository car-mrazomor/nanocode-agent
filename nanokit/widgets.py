"""Widgets: small HTML pages the model makes (a chart, a calculator, a form, a preview), shown live in the chat.

Each widget keeps every version: .nanocode/widgets/<id>/<n>.html, with meta.json. The web app shows one in a
sandboxed frame from a link of its own (/w/<id>/<n>/<token>): its scripts run there, apart from the page, the API
and your key."""
import hashlib
import hmac
import json
import re
import secrets
import time

import nanocode as nc

ID_RE = re.compile(r"^w_[0-9a-f]{10}$")
MAX_HTML = 1_000_000
SECRET = secrets.token_bytes(32)        # signs the links; set to the server's key by the API server
# The widget's frame: scripts and styles inline or from https (a chart library from a CDN), nothing from this
# server; it can't be framed elsewhere. The frame is also sandboxed without same-origin, so it has no storage
# or cookies of the page's and can't reach the API.
CSP = ("default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' https:; style-src 'unsafe-inline' https:; "
       "img-src data: blob: https:; font-src data: https:; media-src data: blob: https:; connect-src https:; "
       "form-action 'none'; base-uri 'none'; frame-ancestors 'self'")
# Added to every widget: it tells the chat its height (so the frame fits it) and offers nanocode.ask(text),
# which puts text in the chat's message box for the user to send.
HELPER = """<script>(function(){var last=0;function h(){var n=Math.ceil(Math.max(document.documentElement.scrollHeight,document.body?document.body.scrollHeight:0));if(n!==last){last=n;parent.postMessage({nanocodeWidget:"height",height:n},"*");}}
addEventListener("load",h);new ResizeObserver(h).observe(document.documentElement);setInterval(h,1000);
window.nanocode={ask:function(t){parent.postMessage({nanocodeWidget:"ask",text:String(t).slice(0,20000)},"*");}};})();</script>"""


def root():
    return nc.project_dir() / "widgets"


def token(widget_id, version):
    return hmac.new(SECRET, f"{widget_id}:{version}".encode(), hashlib.sha256).hexdigest()[:32]


def meta(widget_id):
    if not ID_RE.match(widget_id or ""):
        return None
    try:
        return json.loads((root() / widget_id / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def public(m):
    return {**m, "versions": [{**v, "url": f"/w/{m['id']}/{v['n']}/{token(m['id'], v['n'])}"} for v in m["versions"]]}


def save(html, title="", widget_id=None, note=""):
    html = str(html or "")
    if not html.strip():
        raise ValueError("the widget has no HTML")
    if len(html) > MAX_HTML:
        raise ValueError(f"the widget is too big ({len(html)} characters; at most {MAX_HTML})")
    m = meta(widget_id) if widget_id else None
    if widget_id and m is None:
        raise KeyError(widget_id)
    if m is None:
        m = {"id": "w_" + secrets.token_hex(5), "title": "", "created": time.time(), "session_id": None, "versions": []}
    m["title"] = " ".join(str(title or m["title"] or "Widget").split())[:120]
    m["session_id"] = m.get("session_id") or (nc.st.session or {}).get("id")
    n = len(m["versions"]) + 1
    folder = root() / m["id"]
    nc.ensure_project_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{n}.html").write_text(html, encoding="utf-8")
    m["versions"].append({"n": n, "time": time.time(), "note": " ".join(str(note or "").split())[:200]})
    m["updated"] = time.time()
    (folder / "meta.json").write_text(json.dumps(m), encoding="utf-8")
    return m, n


def page(widget_id, n, tok):
    """The widget's HTML with the helper, if the link is right; else None."""
    try:
        n = int(n)
    except ValueError:
        return None
    if not hmac.compare_digest(str(tok), token(widget_id, n)) or meta(widget_id) is None:
        return None
    try:
        html = (root() / widget_id / f"{n}.html").read_text(encoding="utf-8")
    except OSError:
        return None
    if re.search(r"<head[^>]*>", html, re.I):
        return re.sub(r"(<head[^>]*>)", lambda mm: mm.group(1) + HELPER, html, count=1, flags=re.I)
    return HELPER + html


@nc.tool("widget",
         "Show the user a small live HTML page in the chat: a chart, a table to sort, a calculator, a form, a "
         "preview of a design, a game. Give the whole page (HTML with inline <style> and <script>; libraries from "
         "https CDNs work). It runs sandboxed: it can't reach this machine, nanocode or the user's files, so put the "
         "data it needs into the page. To change a widget, call this again with its `id` and the whole new page: it "
         "becomes the next version (the user can go back to earlier ones). In the page, nanocode.ask(text) puts text "
         "in the chat's message box for the user to send. Use it when seeing or playing with something beats reading "
         "about it; not for plain text or code.",
         {"html": {"type": "string", "description": "the whole page"},
          "title": {"type": "string", "description": "a short title"},
          "id": {"type": "string", "description": "an existing widget's id, to make a new version of it"},
          "note": {"type": "string", "description": "what changed in this version (with id)"}},
         required=["html"])
async def tool_widget(args):
    try:
        m, n = save(args.get("html"), args.get("title"), args.get("id") or None, args.get("note"))
    except KeyError:
        raise nc.ToolError(f"no widget {args.get('id')!r} in this project: leave id out to make a new one") from None
    except ValueError as e:
        raise nc.ToolError(str(e)) from None
    shown = "in the chat" if nc.st.serving else "in the web app (nanocode web)"
    return f"widget “{m['title']}” ({m['id']}), version {n}, shown {shown} [widget:{m['id']}:{n}]"
