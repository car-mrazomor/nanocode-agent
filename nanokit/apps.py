"""Apps: small web apps the model builds for you (a habit tracker, a budget, a tool for your team), on a Home screen.

An app is one HTML page (its scripts and styles inline, or from https CDNs) kept in the project:
.nanocode/apps/<id>/index.html, with meta.json (name, icon, description, versions) and data.json (what the app
saves). The web app's Home shows them as tiles and opens one in a sandboxed frame from a signed link; inside,
`nanocode.storage` keeps the app's data (get, set, remove, all: they return promises) through the page, and
`nanocode.ask(text)` puts text in the chat's message box. The app can't reach anything else here."""
import json
import re
import secrets
import time

import nanocode as nc
from nanokit import widgets

ID_RE = re.compile(r"^a_[0-9a-f]{10}$")
MAX_HTML = 2_000_000
MAX_DATA = 5_000_000
VERSIONS = 30
COLORS = ("red", "orange", "yellow", "green", "teal", "blue", "purple", "pink", "gray")
HELPER = """<script>(function(){var n=0,wait={};function call(op,key,value){return new Promise(function(ok,no){var id=++n;wait[id]=[ok,no];
parent.postMessage({nanocodeApp:op,key:key,value:value,id:id},"*");});}
addEventListener("message",function(e){var d=e.data;if(!d||!d.nanocodeAppReply||!wait[d.id])return;var w=wait[d.id];delete wait[d.id];d.error?w[1](new Error(d.error)):w[0](d.value);});
window.nanocode={storage:{get:function(k){return call("get",String(k));},set:function(k,v){return call("set",String(k),v);},
remove:function(k){return call("remove",String(k));},all:function(){return call("all");}},
ask:function(t){parent.postMessage({nanocodeApp:"ask",value:String(t).slice(0,20000)},"*");}};})();</script>"""


def root():
    return nc.project_dir() / "apps"


def token(app_id):
    return widgets.token("app:" + app_id, 0)


def meta(app_id):
    if not ID_RE.match(app_id or ""):
        return None
    try:
        return json.loads((root() / app_id / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def public(m):
    return {**m, "url": f"/a/{m['id']}/{token(m['id'])}/"}


def listing():
    apps = []
    if root().is_dir():
        for p in root().glob("a_*/meta.json"):
            m = meta(p.parent.name)
            if m:
                apps.append(public(m))
    order = {a: i for i, a in enumerate(home_order())}
    return sorted(apps, key=lambda a: (order.get(a["id"], 10_000), -a["created"]))


def home_order():
    try:
        return json.loads((root() / "order.json").read_text())
    except (OSError, ValueError):
        return []


def set_order(ids):
    nc.ensure_project_dir()
    root().mkdir(parents=True, exist_ok=True)
    (root() / "order.json").write_text(json.dumps([i for i in ids if ID_RE.match(str(i))][:500]))


def _save_meta(m):
    path = root() / m["id"] / "meta.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(m), encoding="utf-8")
    tmp.replace(path)


def save(html, name=None, app_id=None, icon=None, color=None, description=None, note=""):
    html = str(html or "")
    if app_id and html == "":
        html = None                                   # only the name, icon or description change
    elif not html.strip():
        raise ValueError("the app has no HTML")
    if html is not None and len(html) > MAX_HTML:
        raise ValueError(f"the app is too big ({len(html)} characters; at most {MAX_HTML})")
    m = meta(app_id) if app_id else None
    if app_id and m is None:
        raise KeyError(app_id)
    if m is None:
        m = {"id": "a_" + secrets.token_hex(5), "name": "", "icon": "", "color": "", "description": "",
             "created": time.time(), "session_id": (nc.st.session or {}).get("id"), "versions": []}
    if name is not None:
        m["name"] = " ".join(str(name).split())[:60]
    m["name"] = m["name"] or "App"
    if icon is not None:
        m["icon"] = str(icon).strip()[:4]
    m["icon"] = m["icon"] or m["name"][:1].upper()
    if color is not None:
        m["color"] = color if color in COLORS else ""
    m["color"] = m["color"] or COLORS[sum(map(ord, m["name"])) % len(COLORS)]
    if description is not None:
        m["description"] = " ".join(str(description).split())[:300]
    folder = root() / m["id"]
    nc.ensure_project_dir()
    folder.mkdir(parents=True, exist_ok=True)
    if html is not None:
        n = (m["versions"][-1]["n"] if m["versions"] else 0) + 1
        (folder / f"v{n}.html").write_text(html, encoding="utf-8")
        (folder / "index.html").write_text(html, encoding="utf-8")
        m["versions"].append({"n": n, "time": time.time(), "note": " ".join(str(note or "").split())[:200]})
        for old in m["versions"][:-VERSIONS]:
            (folder / f"v{old['n']}.html").unlink(missing_ok=True)
        m["versions"] = m["versions"][-VERSIONS:]
    m["updated"] = time.time()
    _save_meta(m)
    if m["id"] not in home_order():
        set_order(home_order() + [m["id"]])
    return m


def go_back(app_id, n):
    """Makes an earlier version the app's page again (as a new version)."""
    m = meta(app_id)
    if m is None:
        raise KeyError(app_id)
    try:
        html = (root() / app_id / f"v{int(n)}.html").read_text(encoding="utf-8")
    except (OSError, ValueError):
        raise KeyError(f"{app_id} v{n}") from None
    return save(html, app_id=app_id, note=f"back to version {n}")


def remove(app_id):
    import shutil
    if meta(app_id) is None:
        raise KeyError(app_id)
    shutil.rmtree(root() / app_id, ignore_errors=True)
    set_order([i for i in home_order() if i != app_id])


def source(app_id):
    try:
        return (root() / app_id / "index.html").read_text(encoding="utf-8")
    except OSError:
        raise KeyError(app_id) from None


def page(app_id, tok):
    """The app's page with the helper, if the link is right; else None."""
    import hmac
    if not ID_RE.match(app_id or "") or not hmac.compare_digest(str(tok), token(app_id)):
        return None
    try:
        html = source(app_id)
    except KeyError:
        return None
    if re.search(r"<head[^>]*>", html, re.I):
        return re.sub(r"(<head[^>]*>)", lambda mm: mm.group(1) + HELPER, html, count=1, flags=re.I)
    return HELPER + html


# --- the app's own data ---

def data(app_id):
    if meta(app_id) is None:
        raise KeyError(app_id)
    try:
        got = json.loads((root() / app_id / "data.json").read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def store(app_id, op, key=None, value=None):
    d = data(app_id)
    if op == "get":
        return d.get(key)
    if op == "all":
        return d
    if op == "set":
        d[str(key)[:200]] = value
    elif op == "remove":
        d.pop(key, None)
    else:
        raise ValueError("storage is get, set, remove or all")
    text = json.dumps(d)
    if len(text) > MAX_DATA:
        raise ValueError(f"the app's data would be over {MAX_DATA // 1_000_000} MB")
    path = root() / app_id / "data.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return value if op == "set" else None


@nc.tool("app",
         "Build the user a small web app that lives on their Home screen in the web app (a habit tracker, a budget, "
         "a recipe box, a dashboard, a tool for a task they repeat). One whole HTML page with inline <style> and "
         "<script> (libraries from https CDNs work), designed to look good full-screen and on a phone. It runs "
         "sandboxed: no access to the machine, nanocode or the user's files, so put any data it starts with in the "
         "page. To keep data between visits, use await nanocode.storage.get(key) / .set(key, value) / .remove(key) "
         "/ .all() (JSON values; never localStorage, which doesn't work there). nanocode.ask(text) puts text in the "
         "chat's message box. action: create (name, html, icon: an emoji, description), update (id, html: the whole "
         "new page, and/or name, icon, description; each html change is a version), list, read (id: its HTML), "
         "data (id: what it has stored).",
         {"action": {"type": "string", "enum": ["create", "update", "list", "read", "data"]},
          "id": {"type": "string"}, "name": {"type": "string"}, "html": {"type": "string"},
          "icon": {"type": "string", "description": "one emoji"}, "description": {"type": "string"},
          "note": {"type": "string", "description": "what changed (with update)"}},
         required=["action"])
async def tool_app(args):
    action = args.get("action")
    try:
        if action == "list":
            return "\n".join(f"- {a['id']} · {a['icon']} {a['name']} · {a['description']}" for a in listing()) or "No apps yet."
        if action == "read":
            return source(str(args.get("id") or ""))
        if action == "data":
            return json.dumps(data(str(args.get("id") or "")), indent=1)[:30_000]
        if action == "create":
            m = save(args.get("html"), args.get("name"), None, args.get("icon"), None, args.get("description"), "first version")
        elif action == "update":
            m = save(args.get("html") or "", args.get("name"), str(args.get("id") or ""), args.get("icon"), None,
                     args.get("description"), args.get("note"))
        else:
            raise nc.ToolError("action is create, update, list, read or data")
    except KeyError:
        raise nc.ToolError(f"no app {args.get('id')!r} (action list shows them)") from None
    except ValueError as e:
        raise nc.ToolError(str(e)) from None
    nc.emit("app.changed", id=m["id"])
    return f"the app “{m['name']}” ({m['id']}) is on the Home screen, version {m['versions'][-1]['n']} [app:{m['id']}]"
