"""@ mentions in a message: what the web app suggests as you type `@`, and what a mention puts into the message.

- `@path/to/file`: the file (nanocode itself attaches it, see expand_mentions in nanocode.py)
- `@note:<id>`: one of your notes, its text
- `@chat:<id>`: another chat of this folder, its conversation (cut short when it's long)
- `@agent-name`: a custom agent (`@reviewer check this` runs it; see nanokit/agents.py)
"""
import json
import os
import re
import subprocess

import nanocode as nc

KINDS = ("file", "note", "chat", "agent")
NOTE_RE = re.compile(r"@note:([A-Za-z0-9_-]{1,64})")
CHAT_RE = re.compile(r"@chat:([A-Za-z0-9._-]{1,64})")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".nanocode", "dist", "build", ".next", ".cache",
             "target", ".mypy_cache", ".pytest_cache", ".tox"}
MAX_FILES = 20_000
CHAT_LIMIT = 30_000


def project_files():
    """The folder's files, relative: git's list when it's a repository (ignored files left out), else a walk."""
    try:
        listed = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True,
                                timeout=5, cwd=os.getcwd())
        if listed.returncode == 0 and listed.stdout.strip():
            return [f for f in listed.stdout.splitlines() if not f.startswith((".nanocode/", ".git/"))][:MAX_FILES]
    except (OSError, subprocess.SubprocessError):
        pass
    found = []
    for root, dirs, files in os.walk("."):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            found.append(os.path.relpath(os.path.join(root, name)).replace(os.sep, "/"))   # @src/x.py on Windows too
            if len(found) >= MAX_FILES:
                return found
    return found


def _score(text, q):
    """Lower is better: a match at the start of the name, then of a word, then anywhere; None: no match."""
    low = text.lower()
    if not q:
        return 0
    if q not in low:
        return None
    name = low.rsplit("/", 1)[-1]
    return (0 if name.startswith(q) else 1 if q in name else 2) * 1000 + len(low)


def suggest(q="", limit=30):
    """What `@q` could mean: [{kind, label, insert, description}], best first, each kind mixed in."""
    q = q.strip().lower()
    out = []

    def add(kind, label, insert, description, rank):
        out.append({"kind": kind, "label": label, "insert": insert, "description": description, "_rank": rank})

    try:
        from nanokit import agents
        for name, a in agents.list_agents().items():
            r = _score(name, q)
            if r is not None:
                add("agent", name, "@" + name, a.get("description") or "custom agent", r - 500)
    except Exception:
        pass
    try:
        from nanokit import notes
        for n in notes.all_notes(archived=False)[:500]:
            title = n.get("title") or (n.get("content") or "").strip().split("\n")[0][:60] or "untitled note"
            r = _score(title, q)
            if r is not None:
                add("note", title, f"@note:{n['id']}", "note", r)
    except Exception:
        pass
    for c in nc.list_sessions(200):
        title = c.get("title") or "untitled"
        r = _score(title, q)
        if r is not None:
            add("chat", title, f"@chat:{c['id']}", "chat", r + 100)
    files = [f for f in project_files() if _score(f, q) is not None] if q else project_files()[:200]
    for f in files:
        add("file", f, "@" + (f'"{f}"' if " " in f else f), "file", _score(f, q) + 50)
    out.sort(key=lambda x: x["_rank"])
    picked, per_kind = [], {}
    for item in out:                                   # no kind crowds out the others
        if per_kind.get(item["kind"], 0) < limit // 2:
            per_kind[item["kind"]] = per_kind.get(item["kind"], 0) + 1
            picked.append({k: v for k, v in item.items() if k != "_rank"})
        if len(picked) >= limit:
            break
    return picked


def transcript(chat_id, limit=CHAT_LIMIT):
    """(the chat's saved file, its words as "User: … / Assistant: …" with the start cut past `limit`), or None."""
    path = nc.sessions_dir() / f"{chat_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    lines = []
    for t in nc.saved_turns(data):
        if t["role"] in ("user", "assistant") and t.get("text"):
            lines.append(("User: " if t["role"] == "user" else "Assistant: ") + t["text"])
    body = "\n\n".join(lines)
    if len(body) > limit:
        body = "[…the start is cut…]\n\n" + body[-limit:]
    return data, body


def expand(text):
    """The notes and chats a message mentions, attached after it (files are nanocode's own expand_mentions)."""
    attached = []
    if NOTE_RE.search(text):
        try:
            from nanokit import notes
            stored = notes.load()
            for note_id in dict.fromkeys(NOTE_RE.findall(text)):
                note = next((n for n in stored if n["id"] == note_id), None)
                if note:
                    attached.append(f'<note id="{note_id}">\n{notes.full(note)}\n</note>')
                    nc.out(f"  {nc.DIM}⎿  attached the note “{note.get('title') or note_id}”{nc.RESET}")
        except Exception as e:
            nc.log_error(e)
    for chat_id in dict.fromkeys(CHAT_RE.findall(text)):
        found = transcript(chat_id)
        if found is None:
            continue
        data, body = found
        attached.append(f'<chat id="{chat_id}" title="{data.get("title") or ""}">\n{body}\n</chat>')
        nc.out(f"  {nc.DIM}⎿  attached the chat “{data.get('title') or chat_id}”{nc.RESET}")
    return text + ("\n\n" + "\n\n".join(attached) if attached else "")

