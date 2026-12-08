"""Notes: your own notes, like Google Keep (and Odysseus's Notes). A note has a title and a body in
Markdown, where "- [ ] task" lines are a checklist; a color; pictures and drawings; it can be pinned or archived,
and have a reminder (once, or repeating). Each keeps its earlier versions, and can be shared with a link (to view,
or to edit). They're kept in ~/.nanocode/notes.json (pictures in ~/.nanocode/notes-files), the same for every
project.

The web page shows them (GET/POST/PUT/DELETE /v1/notes, see api/server.py); the model reads and changes them with
the `notes` tool ("add milk to my shopping list")."""
from __future__ import annotations

import calendar
import contextlib
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta

import nanocode as nc

COLORS = ("", "red", "orange", "yellow", "green", "blue", "purple")
REPEATS = ("none", "daily", "weekdays", "weekly", "monthly", "yearly")
MAX_NOTES = 2000
MAX_IMAGES = 24          # pictures and drawings in one note
MAX_FILE = 10 * 1024 * 1024
MAX_VERSIONS = 50
VERSION_GAP = 300        # typing in one burst is one version: a new one at most every 5 minutes (per source)
VERSION_FIELDS = ("title", "content", "color", "images")
IMAGE_NAME_RE = re.compile(r"^[0-9a-f]{20}\.(png|jpg|webp|gif)$")
IMAGE_MAGIC = [(b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF87a", "gif"), (b"GIF89a", "gif")]
MAX_TITLE = 200
MAX_CONTENT = 100_000
TASK_RE = re.compile(r"^(\s*)[-*+] \[( |x|X)\] ?(.*)$")
_lock = threading.Lock()   # one change at a time in this process; the file lock covers other processes

nc.READ_ONLY_TOOLS.add("notes")   # the user's own notes, not the project: no question to add or tick an item


def notes_file():
    return nc.home_dir() / "notes.json"


@contextlib.contextmanager
def file_lock():
    """Only one nanocode at a time changes the notes (the terminal and the web app can both be open)."""
    path = notes_file().with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock, open(path, "a+") as f:
        try:
            if os.name == "nt":
                import msvcrt
                for _ in range(50):
                    try:
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        time.sleep(0.1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        except (OSError, ImportError):
            pass
        yield


def files_dir():
    return nc.home_dir() / "notes-files"


def store_file(data):
    """Keeps a picture (or a drawing) for notes; its name is its content's hash. Only real images are kept."""
    kind = next((ext for magic, ext in IMAGE_MAGIC if data.startswith(magic)), None)
    if kind is None and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        kind = "webp"
    if kind is None:
        raise NoteError("that isn't a picture (PNG, JPEG, WebP or GIF)")
    if len(data) > MAX_FILE:
        raise NoteError(f"the picture is over {MAX_FILE // (1024 * 1024)} MB")
    import hashlib
    name = f"{hashlib.sha256(data).hexdigest()[:20]}.{kind}"
    folder = files_dir()
    folder.mkdir(parents=True, exist_ok=True)
    if not (folder / name).is_file():
        tmp = folder / f".{name}.{os.getpid()}.tmp"
        tmp.write_bytes(data)
        tmp.replace(folder / name)
    return name


def file_path(name):
    """A note picture's file, or None (only names this module makes)."""
    if not IMAGE_NAME_RE.match(str(name or "")):
        return None
    path = files_dir() / name
    return path if path.is_file() else None


def prune_files(notes):
    """Deletes the pictures that no note (nor any of their earlier versions) has any more."""
    used = {img for n in notes for img in n.get("images") or []}
    used |= {img for n in notes for v in n.get("versions") or [] for img in v.get("images") or []}
    folder = files_dir()
    if not folder.is_dir():
        return
    for path in folder.iterdir():
        if IMAGE_NAME_RE.match(path.name) and path.name not in used:
            with contextlib.suppress(OSError):
                path.unlink()


def load():
    try:
        data = json.loads(notes_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return []
    notes = data.get("notes") if isinstance(data, dict) else data
    return [n for n in notes or [] if isinstance(n, dict) and n.get("id")]


def save(notes):
    path = notes_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # notes can hold private things
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "notes": notes}, f, ensure_ascii=False)
    tmp.replace(path)


class NoteError(ValueError):
    """Something about a note that can't be done; the message says what."""


def parse_due(value):
    """An ISO date-time (the page sends its local time with the offset), or None."""
    if value in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise NoteError(f"the reminder isn't a date and time: {value!r}") from None


def next_due(due, repeat, after=None):
    """The next time a repeating reminder is due, after `after` (now): daily, on weekdays, weekly, monthly (the same
    day of the month, or its last day), yearly."""
    when = parse_due(due)
    if when is None or repeat in (None, "", "none"):
        return None
    now = after or datetime.now(when.tzinfo)
    start, step = when, 0
    while when <= now and step < 5000:
        step += 1
        if repeat == "daily":
            when += timedelta(days=1)
        elif repeat == "weekdays":
            when += timedelta(days=1)
            while when.weekday() >= 5:
                when += timedelta(days=1)
        elif repeat == "weekly":
            when += timedelta(weeks=1)
        elif repeat in ("monthly", "yearly"):            # counted from the first date: the 31st stays the 31st
            month = start.month - 1 + step * (1 if repeat == "monthly" else 12)
            year, month = start.year + month // 12, month % 12 + 1
            when = start.replace(year=year, month=month, day=min(start.day, calendar.monthrange(year, month)[1]))
        else:
            return None
    return when.isoformat()


def clean(data, base=None):
    """A note made from what was sent (only the fields a note has, checked); `base` is the note it changes."""
    note = dict(base or {})
    if "title" in data:
        note["title"] = " ".join(str(data["title"] or "").split())[:MAX_TITLE]
    if "content" in data:
        content = str(data["content"] or "").replace("\r\n", "\n")
        if len(content) > MAX_CONTENT:
            raise NoteError(f"the note is too long (over {MAX_CONTENT // 1000}k characters)")
        note["content"] = content
    if "color" in data:
        if (data["color"] or "") not in COLORS:
            raise NoteError(f"the color is one of: {', '.join(c or 'none' for c in COLORS)}")
        note["color"] = data["color"] or ""
    for flag in ("pinned", "archived"):
        if flag in data:
            note[flag] = bool(data[flag])
    if "due_date" in data:
        due = parse_due(data["due_date"])
        note["due_date"] = due.isoformat() if due else None
    if "repeat" in data:
        if (data["repeat"] or "none") not in REPEATS:
            raise NoteError(f"repeat is one of: {', '.join(REPEATS)}")
        note["repeat"] = data["repeat"] or "none"
    if "images" in data:
        images = data["images"] or []
        if not isinstance(images, list) or not all(isinstance(i, str) and IMAGE_NAME_RE.match(i) for i in images):
            raise NoteError("images are the names the upload gave (POST /v1/notes/files)")
        if len(images) > MAX_IMAGES:
            raise NoteError(f"a note holds up to {MAX_IMAGES} pictures")
        missing = [i for i in images if file_path(i) is None]
        if missing:
            raise NoteError(f"no uploaded picture {missing[0]!r}")
        note["images"] = list(dict.fromkeys(images))
    if "sort_order" in data:
        try:
            note["sort_order"] = float(data["sort_order"])
        except (TypeError, ValueError):
            raise NoteError("sort_order is a number") from None
    for key, default in (("title", ""), ("content", ""), ("color", ""), ("pinned", False), ("archived", False),
                         ("due_date", None), ("repeat", "none"), ("images", [])):
        note.setdefault(key, default)
    if not note["due_date"]:
        note["repeat"] = "none"
    return note


def tasks(content):
    """The checklist lines of a note's body: [(line number, done, text)]."""
    found = []
    for i, line in enumerate((content or "").split("\n")):
        m = TASK_RE.match(line)
        if m:
            found.append((i, m.group(2).lower() == "x", m.group(3)))
    return found


def public(note):
    """A note as the page and the API see it: its checklist counted, how many earlier versions (not them)."""
    items = tasks(note.get("content"))
    shown = {k: v for k, v in note.items() if k != "versions"}
    return {**shown, "items": [{"index": n, "done": done, "text": text} for n, (_, done, text) in enumerate(items)],
            "done": sum(done for _, done, _ in items), "total": len(items), "versions": len(note.get("versions") or [])}


def shared_view(note):
    """What a shared link shows: the note, not its share settings, history or reminders."""
    return {"id": note["id"], "title": note.get("title") or "", "content": note.get("content") or "",
            "color": note.get("color") or "", "images": note.get("images") or [], "updated_at": note.get("updated_at"),
            "mode": (note.get("share") or {}).get("mode", "view")}


def all_notes(archived=None):
    """Pinned first, then by their order (newest on top)."""
    notes = load()
    if archived is not None:
        notes = [n for n in notes if bool(n.get("archived")) == archived]
    return sorted(notes, key=lambda n: (not n.get("pinned"), -float(n.get("sort_order") or 0)))


def find(notes, key):
    """A note by id, or by title (exact, then the only one that contains it)."""
    key = str(key or "").strip()
    for n in notes:
        if n["id"] == key:
            return n
    low = key.lower()
    exact = [n for n in notes if (n.get("title") or "").lower() == low]
    if len(exact) == 1:
        return exact[0]
    partial = [n for n in notes if low and low in (n.get("title") or "").lower()]
    if len(partial) == 1:
        return partial[0]
    if len(exact) + len(partial) > 1:
        raise NoteError(f"more than one note is called like {key!r}: use its id")
    raise NoteError(f"no note {key!r}")


def create(data):
    with file_lock():
        notes = load()
        if len(notes) >= MAX_NOTES:
            raise NoteError(f"there are already {MAX_NOTES} notes: delete some first")
        now = time.time()
        note = clean(data)
        if not note["title"] and not note["content"].strip():
            raise NoteError("a note needs a title or some text")
        note.update(id=secrets.token_hex(6), created_at=now, updated_at=now,
                    sort_order=max([float(n.get("sort_order") or 0) for n in notes] + [0]) + 1)
        notes.append(note)
        save(notes)
        return note


def remember_version(note, before, source, force=False):
    """Keeps the note as it was before a change: a new version unless the last one is from the same burst of typing
    (same source, under VERSION_GAP seconds ago). The model's and a shared link's changes are always their own."""
    if all(before.get(f) == note.get(f) for f in VERSION_FIELDS):
        return
    versions = note.setdefault("versions", [])
    now = time.time()
    last = versions[-1] if versions else None
    if not force and last and last.get("source") == source == "you" and now - last.get("at", 0) < VERSION_GAP:
        return
    versions.append({"id": secrets.token_hex(4), "at": now, "source": source, **{f: before.get(f) for f in VERSION_FIELDS}})
    del versions[:-MAX_VERSIONS]


def update(key, data, base_updated_at=None, source="you", keep_version=False):
    """Changes a note. keep_version: the note as it is now is kept as a version even inside a burst of typing (a
    save on top of someone else's change: theirs stays in the history)."""
    with file_lock():
        notes = load()
        note = find(notes, key)
        if base_updated_at is not None and abs(float(note.get("updated_at") or 0) - float(base_updated_at)) > 1e-6:
            raise Conflict(note)
        before = {f: note.get(f) for f in VERSION_FIELDS}
        note.update(clean(data, note))
        remember_version(note, before, source, keep_version)
        note["updated_at"] = time.time()
        save(notes)
        if before.get("images") and set(before["images"]) - set(note.get("images") or []):
            prune_files(notes)
        return note


def versions(key):
    """A note's earlier versions, newest first (without their full text)."""
    note = find(load(), key)
    return [{"id": v["id"], "at": v["at"], "source": v.get("source", "you"), "title": v.get("title") or "",
             "preview": " ".join((v.get("content") or "").split())[:140], "images": len(v.get("images") or [])}
            for v in reversed(note.get("versions") or [])]


def version(key, version_id):
    note = find(load(), key)
    found = next((v for v in note.get("versions") or [] if v["id"] == version_id), None)
    if found is None:
        raise NoteError(f"no version {version_id!r} of this note")
    return found


def restore(key, version_id, base_updated_at=None):
    """Puts back an earlier version (the note as it is now becomes a version too, so this can be undone)."""
    old = version(key, version_id)
    fields = {f: old.get(f) for f in VERSION_FIELDS}
    fields["images"] = [i for i in fields.get("images") or [] if file_path(i)]
    return update(key, fields, base_updated_at, source="restore")


def share(key, mode):
    """A link that shows the note to whoever has it, without the API key: to view, or to edit too."""
    if mode not in ("view", "edit"):
        raise NoteError("a link lets people view the note, or edit it: mode is view or edit")
    with file_lock():
        notes = load()
        note = find(notes, key)
        current = note.get("share") or {}
        note["share"] = {"token": current.get("token") or secrets.token_urlsafe(24), "mode": mode,
                         "created": current.get("created") or time.time()}
        save(notes)
        return note


def unshare(key):
    with file_lock():
        notes = load()
        note = find(notes, key)
        note.pop("share", None)
        save(notes)
        return note


def by_token(token):
    """The note a shared link opens, or None (the link was turned off, or never existed)."""
    import hmac
    token = str(token or "")
    if len(token) < 20:
        return None
    for n in load():
        given = (n.get("share") or {}).get("token")
        if given and hmac.compare_digest(given, token):
            return n
    return None


class Conflict(Exception):
    """The note was changed elsewhere since the copy that was edited (the newer one comes with it)."""
    def __init__(self, note):
        super().__init__("the note was changed elsewhere")
        self.note = note


def delete(key):
    with file_lock():
        notes = load()
        note = find(notes, key)
        notes.remove(note)
        save(notes)
        prune_files(notes)
        return note


def toggle(key, index, done=None):
    """Ticks (or unticks) checklist item number `index`; `done` says which (else it flips)."""
    with file_lock():
        notes = load()
        note = find(notes, key)
        lines = (note.get("content") or "").split("\n")
        items = tasks(note.get("content"))
        if not 0 <= index < len(items):
            raise NoteError(f"the note has {len(items)} checklist item{'s' * (len(items) != 1)}")
        line_no, was, _ = items[index]
        now_done = (not was) if done is None else bool(done)
        m = TASK_RE.match(lines[line_no])
        lines[line_no] = lines[line_no][:m.start(2)] + ("x" if now_done else " ") + lines[line_no][m.end(2):]
        note["content"] = "\n".join(lines)
        note["updated_at"] = time.time()
        save(notes)
        return note


def reminder_fired(key):
    """A reminder went off: a repeating one moves on to its next time; a single one stays (shown as past)."""
    with file_lock():
        notes = load()
        note = find(notes, key)
        if note.get("repeat") not in (None, "none") and note.get("due_date"):
            note["due_date"] = next_due(note["due_date"], note["repeat"])
            note["updated_at"] = time.time()
            save(notes)
        return note


# --- The model's notes tool ---

def brief(note):
    first = next((line.strip() for line in (note.get("content") or "").split("\n") if line.strip()), "")
    items = tasks(note.get("content"))
    marks = ["pinned" if note.get("pinned") else "", "archived" if note.get("archived") else "",
             f"{sum(d for _, d, _ in items)}/{len(items)} done" if items else "",
             f"reminder {note['due_date']}" + (f" ({note['repeat']})" if note.get("repeat") not in (None, "none") else "")
             if note.get("due_date") else ""]
    extra = ", ".join(m for m in marks if m)
    return f"- [{note['id']}] {note.get('title') or '(untitled)'}" + (f" ({extra})" if extra else "") + \
        (f": {first[:90]}" if first and first != note.get("title") else "")


def full(note):
    items = tasks(note.get("content"))
    head = f"[{note['id']}] {note.get('title') or '(untitled)'}"
    meta = [f"color {note['color']}" if note.get("color") else "", "pinned" if note.get("pinned") else "",
            "archived" if note.get("archived") else "",
            f"reminder {note['due_date']}" + (f", repeats {note['repeat']}" if note.get("repeat") not in (None, "none") else "")
            if note.get("due_date") else ""]
    if note.get("images"):
        meta.append(f"{len(note['images'])} picture{'s' * (len(note['images']) > 1)} (you can't see them)")
    meta = ", ".join(m for m in meta if m)
    numbered = "\n".join(f"  {n}. [{'x' if d else ' '}] {t}" for n, (_, d, t) in enumerate(items))
    return head + (f" ({meta})" if meta else "") + "\n\n" + (note.get("content") or "(empty)") + \
        (f"\n\nChecklist items, by number (for action check):\n{numbered}" if items else "")


@nc.tool("notes", "The user's notes (lists, todos, reminders, ideas; the web app's Notes). "
         "action: list (titles; archived: true for the archive), search (query), read (note: id or title), "
         "add (title, content: Markdown, '- [ ] item' lines are a checklist; color, due_date: ISO date-time "
         "for a reminder, repeat: daily|weekdays|weekly|monthly|yearly), append (note, content: lines to add, "
         "e.g. '- [ ] milk'), check (note, item: the item's number from read, or its text; done: true/false), "
         "update (note, and any of title, content, color, pinned, due_date, repeat), archive (note), "
         "delete (note; asks the user). Use them when the user mentions their notes, lists or reminders.",
         {"action": {"type": "string", "enum": ["list", "search", "read", "add", "append", "check", "update",
                                                 "archive", "delete"]},
          "note": {"type": "string", "description": "the note's id, or its title"},
          "query": {"type": "string"}, "title": {"type": "string"}, "content": {"type": "string"},
          "item": {"type": "string", "description": "a checklist item's number (from read) or its text"},
          "done": {"type": "boolean"}, "color": {"type": "string", "enum": [c or "none" for c in COLORS]},
          "pinned": {"type": "boolean"}, "archived": {"type": "boolean"},
          "due_date": {"type": "string", "description": "ISO 8601, with the time zone offset"},
          "repeat": {"type": "string", "enum": list(REPEATS)}}, ["action"])
async def tool_notes(args):
    import asyncio
    try:
        return await asyncio.to_thread(run_tool, args) if args.get("action") != "delete" else await delete_asked(args)
    except NoteError as e:
        raise nc.ToolError(str(e)) from None


async def delete_asked(args):
    import asyncio
    note = find(load(), args.get("note"))
    if not await nc.allowed("notes", f"delete the note {note.get('title') or note['id']!r}"):
        return nc.DENIED
    await asyncio.to_thread(delete, note["id"])
    return f"deleted the note {note.get('title') or note['id']!r}"


def run_tool(args):
    action = args.get("action")
    fields = {k: args[k] for k in ("title", "content", "color", "pinned", "due_date", "repeat") if k in args}
    if fields.get("color") == "none":
        fields["color"] = ""
    if action == "list":
        notes = all_notes(archived=bool(args.get("archived")))
        return "\n".join(brief(n) for n in notes) or ("no archived notes" if args.get("archived") else "no notes yet")
    if action == "search":
        words = [w.lower() for w in str(args.get("query") or "").split()]
        found = [n for n in all_notes() if all(w in ((n.get("title") or "") + "\n" + (n.get("content") or "")).lower()
                                               for w in words)]
        return "\n".join(brief(n) for n in found) or "no note mentions that"
    if action == "read":
        return full(find(load(), args.get("note")))
    if action == "add":
        return "added:\n" + full(create(fields))
    if action == "append":
        note = find(load(), args.get("note"))
        addition = str(args.get("content") or "").strip("\n")
        if not addition:
            raise NoteError("append needs content: the lines to add")
        body = (note.get("content") or "").rstrip("\n")
        return "updated:\n" + full(update(note["id"], {"content": (body + "\n" if body else "") + addition}, source="model"))
    if action == "check":
        note = find(load(), args.get("note"))
        items = tasks(note.get("content"))
        item = str(args.get("item") or "").strip()
        if item.isdigit():
            index = int(item)
        else:
            matches = [n for n, (_, _, text) in enumerate(items) if item and item.lower() in text.lower()]
            if len(matches) != 1:
                raise NoteError(f"{'no' if not matches else 'more than one'} checklist item matches {item!r}: "
                                "use its number from read")
            index = matches[0]
        return "updated:\n" + full(toggle(note["id"], index, args.get("done", True)))
    if action == "update":
        if not fields and "archived" not in args:
            raise NoteError("update needs something to change: title, content, color, pinned, due_date or repeat")
        if "archived" in args:
            fields["archived"] = args["archived"]
        return "updated:\n" + full(update(find(load(), args.get("note"))["id"], fields, source="model"))
    if action == "archive":
        return "archived:\n" + full(update(find(load(), args.get("note"))["id"], {"archived": True}, source="model"))
    raise NoteError(f"unknown action {action!r}")


# --- The page a shared link opens (no key: it only reaches that one note) ---

SHARE_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>Shared note · nanocode</title>
<link rel="icon" href="/logo.png" type="image/png">
<style>
:root { --bg: #0f1115; --panel: #171a21; --fg: #e6e7ea; --muted: #9aa0aa; --border: #2a2f3a; --accent: #e5534b; color-scheme: dark; }
@media (prefers-color-scheme: light) { :root { --bg: #f6f7f9; --panel: #fff; --fg: #1b1d21; --muted: #5d6470; --border: #dde1e7; --accent: #d1342b; color-scheme: light; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg); font: 15px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
main { max-width: 680px; margin: 0 auto; padding: 32px 18px 60px; }
.card { background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 18px 20px; }
.card.red { background: color-mix(in srgb, #e06c75 16%, var(--panel)); } .card.orange { background: color-mix(in srgb, #d19a66 16%, var(--panel)); }
.card.yellow { background: color-mix(in srgb, #e5c07b 16%, var(--panel)); } .card.green { background: color-mix(in srgb, #98c379 16%, var(--panel)); }
.card.blue { background: color-mix(in srgb, #61afef 16%, var(--panel)); } .card.purple { background: color-mix(in srgb, #c678dd 16%, var(--panel)); }
h1 { font-size: 20px; margin: 0 0 10px; }
.body p { margin: 0 0 8px; white-space: pre-wrap; overflow-wrap: anywhere; }
.task { display: flex; gap: 8px; align-items: flex-start; margin: 0 0 6px; }
.task input { margin-top: 5px; accent-color: var(--accent); }
.task.done span { text-decoration: line-through; opacity: .55; }
.pics { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.pics img { max-width: 100%; max-height: 320px; border-radius: 8px; border: 1px solid var(--border); background: #fff; }
.meta { color: var(--muted); font-size: 12px; margin-top: 14px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
input.title, textarea { width: 100%; background: transparent; color: var(--fg); border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; font: inherit; }
input.title { font-size: 18px; font-weight: 600; margin-bottom: 8px; }
textarea { min-height: 260px; resize: vertical; }
button { font: inherit; font-size: 13px; padding: 6px 14px; border-radius: 8px; border: 1px solid var(--border); background: var(--panel); color: var(--fg); cursor: pointer; }
button.primary { border-color: var(--accent); color: var(--accent); }
.err { color: var(--accent); }
footer { text-align: center; color: var(--muted); font-size: 12px; margin-top: 18px; }
</style></head><body><main><div id="note" class="card">loading…</div><footer>Shared from nanocode</footer></main>
<script>
const token = location.pathname.split("/")[2];
let note = null, editing = false;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const TASK = /^(\\s*)[-*+] \\[( |x|X)\\] ?(.*)$/;
async function load() {
  const res = await fetch("/n/" + token + "/data", { cache: "no-store" });
  if (!res.ok) { $("note").innerHTML = '<p class="err">This link doesn\\'t work any more: the note was unshared or deleted.</p>'; return; }
  note = await res.json();
  if (!editing) show();
}
function show() {
  const box = $("note"), lines = (note.content || "").split("\\n");
  box.className = "card" + (note.color ? " " + note.color : "");
  let html = note.title ? "<h1>" + esc(note.title) + "</h1>" : "", para = [], i = 0;
  const flush = () => { if (para.join("").trim()) html += "<p>" + esc(para.join("\\n")) + "</p>"; para = []; };
  for (const line of lines) {
    const m = line.match(TASK);
    if (!m) { para.push(line); continue; }
    flush();
    const done = m[2].toLowerCase() === "x";
    html += '<label class="task' + (done ? " done" : "") + '"><input type="checkbox" data-i="' + i++ + '"' + (done ? " checked" : "") +
      (note.mode === "edit" ? "" : " disabled") + "><span>" + esc(m[3]) + "</span></label>";
  }
  flush();
  html = '<div class="body">' + html + "</div>";
  if (note.images.length) html += '<div class="pics">' + note.images.map((n) => '<img alt="" src="/n/' + token + "/files/" + n + '">').join("") + "</div>";
  html += '<div class="meta"><span>' + (note.mode === "edit" ? "You can edit this note" : "View only") + " · updated " +
    new Date(note.updated_at * 1000).toLocaleString() + "</span>" + (note.mode === "edit" ? '<button id="edit">Edit</button>' : "") + "</div>";
  box.innerHTML = html;
  for (const cb of box.querySelectorAll("input[data-i]")) cb.onchange = async () => {
    const res = await fetch("/n/" + token + "/toggle", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ index: Number(cb.dataset.i), done: cb.checked }) });
    if (res.ok) { note = await res.json(); show(); } else load();
  };
  if ($("edit")) $("edit").onclick = edit;
}
function edit() {
  editing = true;
  $("note").innerHTML = '<input class="title" id="t" placeholder="Title"><textarea id="c"></textarea><div class="meta">' +
    '<button class="primary" id="save">Save</button><button id="cancel">Cancel</button><span id="msg"></span></div>';
  $("t").value = note.title; $("c").value = note.content;
  $("cancel").onclick = () => { editing = false; show(); };
  $("save").onclick = async () => {
    const res = await fetch("/n/" + token, { method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: $("t").value, content: $("c").value, base_updated_at: note.updated_at }) });
    const data = await res.json().catch(() => ({}));
    if (res.ok) { note = data; editing = false; show(); return; }
    $("msg").className = "err";
    $("msg").textContent = res.status === 409 ? "It was changed meanwhile: copy your text, then reload the page." : ((data.error || {}).message || "Not saved");
  };
}
load();
setInterval(() => { if (!editing && !document.hidden) load(); }, 15000);
</script></body></html>
"""
