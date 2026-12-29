"""Documents: Markdown documents you and the model write together (a plan, a spec, meeting notes, a report).

Kept in the project, .nanocode/documents/<id>.md, with <id>.json for the title, the revision and the history
(earlier versions, who wrote them). The web app's Documents pane edits them and shows the model's changes as they
come; the `document` tool lets the model list, read, write and edit them. A change made on an older revision than
the saved one is refused (the API answers 409 with the document as it is now), so nobody overwrites the other."""
import json
import re
import secrets
import time

import nanocode as nc

ID_RE = re.compile(r"^d_[0-9a-f]{10}$")
MAX_CONTENT = 2_000_000
HISTORY = 40


class Conflict(Exception):
    def __init__(self, doc):
        super().__init__("the document changed meanwhile")
        self.doc = doc


def root():
    return nc.project_dir() / "documents"


def _meta_path(doc_id):
    return root() / f"{doc_id}.json"


def get(doc_id, history=False):
    if not ID_RE.match(doc_id or ""):
        return None
    try:
        meta = json.loads(_meta_path(doc_id).read_text(encoding="utf-8"))
        content = (root() / f"{doc_id}.md").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    doc = {**meta, "content": content}
    if not history:
        doc.pop("history", None)
    return doc


def listing():
    docs = []
    if root().is_dir():
        for p in root().glob("d_*.json"):
            d = get(p.stem)
            if d:
                text = d.pop("content")
                d["words"] = len(text.split())
                d["snippet"] = " ".join(re.sub(r"[#*_`>\[\]-]", " ", text).split())[:140]
                docs.append(d)
    return sorted(docs, key=lambda d: -d.get("updated", 0))


def find(ref):
    """A document by id, or by title (exact, then the only one containing it)."""
    ref = str(ref or "").strip()
    if ID_RE.match(ref):
        return get(ref)
    docs = listing()
    exact = [d for d in docs if d["title"].lower() == ref.lower()]
    near = exact or [d for d in docs if ref.lower() in d["title"].lower()]
    return get(near[0]["id"]) if len(near) == 1 else None


def _write(meta, content):
    nc.ensure_project_dir()
    root().mkdir(parents=True, exist_ok=True)
    md, js = root() / f"{meta['id']}.md", _meta_path(meta["id"])
    for path, text in ((md, content), (js, json.dumps(meta))):
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)


def create(title, content="", by="you"):
    content = str(content or "")
    if len(content) > MAX_CONTENT:
        raise ValueError("the document is too big")
    now = time.time()
    meta = {"id": "d_" + secrets.token_hex(5), "title": " ".join(str(title or "Untitled").split())[:160] or "Untitled",
            "created": now, "updated": now, "rev": 1, "by": by, "session_id": (nc.st.session or {}).get("id"),
            "history": []}
    _write(meta, content)
    return get(meta["id"])


def update(doc_id, content=None, title=None, base_rev=None, by="you"):
    doc = get(doc_id, history=True)
    if doc is None:
        raise KeyError(doc_id)
    if base_rev is not None and int(base_rev) != doc["rev"]:
        doc.pop("history", None)
        raise Conflict(doc)
    old = doc.pop("content")
    new = old if content is None else str(content)
    if len(new) > MAX_CONTENT:
        raise ValueError("the document is too big")
    new_title = doc["title"] if title is None else (" ".join(str(title).split())[:160] or doc["title"])
    if new == old and new_title == doc["title"]:
        doc.pop("history", None)
        return {**doc, "content": old}
    history = doc.get("history") or []
    # one entry per author's stretch of typing: someone typing saves often, so a version a minute is kept for them
    if new != old and not (history and history[-1]["by"] == by == doc.get("by") and time.time() - doc["updated"] < 60):
        history.append({"rev": doc["rev"], "time": doc["updated"], "by": doc.get("by", "you"), "content": old})
    doc.update(history=history[-HISTORY:], rev=doc["rev"] + 1, updated=time.time(), by=by, title=new_title)
    _write(doc, new)
    return get(doc_id)


def remove(doc_id):
    if get(doc_id) is None:
        raise KeyError(doc_id)
    for p in (root() / f"{doc_id}.md", _meta_path(doc_id)):
        p.unlink(missing_ok=True)


@nc.tool("document",
         "Markdown documents the user and you write together, in this project (the web app's Documents: the user "
         "sees your changes as you make them, and can edit too). action: list, read (doc: id or title), create "
         "(title, content), write (doc, content: the whole new text), edit (doc, old: exact text in it, new: its "
         "replacement; the way to change a part), rename (doc, title). Use them for plans, specs, reports and notes "
         "the user wants to keep working on; read a document again before changing it, since the user may have.",
         {"action": {"type": "string", "enum": ["list", "read", "create", "write", "edit", "rename"]},
          "doc": {"type": "string", "description": "the document's id, or its title"},
          "title": {"type": "string"}, "content": {"type": "string"},
          "old": {"type": "string"}, "new": {"type": "string"}},
         required=["action"])
async def tool_document(args):
    action = args.get("action")
    if action == "list":
        docs = listing()
        return "\n".join(f"- {d['id']} · {d['title']} · {d['words']} words" for d in docs) or "No documents yet."
    if action == "create":
        d = create(args.get("title"), args.get("content") or "", by="nanocode")
        nc.emit("document.changed", id=d["id"], rev=d["rev"])
        return f"created the document “{d['title']}” ({d['id']})"
    d = find(args.get("doc"))
    if d is None:
        raise nc.ToolError(f"no document {args.get('doc')!r} (action list shows them)")
    if action == "read":
        return f"# {d['title']} ({d['id']}, revision {d['rev']})\n\n{d['content']}"
    if action == "write":
        if args.get("content") is None:
            raise nc.ToolError("give the whole new text in content")
        d = update(d["id"], content=args["content"], by="nanocode")
    elif action == "edit":
        old, new = args.get("old"), args.get("new")
        if not old or new is None:
            raise nc.ToolError("give old (exact text in the document) and new")
        count = d["content"].count(old)
        if count != 1:
            raise nc.ToolError("old isn't in the document (read it again: the user may have changed it)" if not count
                               else f"old is in the document {count} times: give more of the text around it")
        d = update(d["id"], content=d["content"].replace(old, new), by="nanocode")
    elif action == "rename":
        d = update(d["id"], title=args.get("title") or d["title"], by="nanocode")
    else:
        raise nc.ToolError("action is list, read, create, write, edit or rename")
    nc.emit("document.changed", id=d["id"], rev=d["rev"])
    return f"saved “{d['title']}” ({d['id']}), revision {d['rev']}"
