"""Backups: nanocode's own data in one zip, made by hand or every day, and put back when you need it.

A backup holds ~/.nanocode (the config, memory, notes, skills, agents, chats, pictures) and this project's
.nanocode (its chats, memory, documents, boards, widgets, notebooks), without what's reinstalled or rebuilt
(Python environments, tools, logs, the search index, the git snapshots) and without the vault's secrets.
They're kept in ~/.nanocode/backups, readable only by you (the config holds your API keys). Putting one back
first backs up what's there now, so it can be undone. Config: "backups": {"every_hours": 24, "keep": 10}."""
import json
import os
import re
import time
import zipfile
from pathlib import Path

import nanocode as nc
from nanokit import cli, command

HOME_SKIP = {"backups", "venv", "tools", "bin", "app", "cookbook", "logs", "shells", "search.db", "vault.json",
             "update.json", "__pycache__"}
PROJECT_SKIP = {"snapshots", "scratch", "__pycache__"}
MAX_FILE = 100 * 1024 * 1024
NAME_RE = re.compile(r"^nanocode-[\w.-]{1,80}\.zip$")


def folder():
    return nc.home_dir() / "backups"


def settings():
    cfg = nc.st.config.get("backups")
    cfg = cfg if isinstance(cfg, dict) else {}
    return {"every_hours": float(cfg.get("every_hours", 24) or 0), "keep": max(1, int(cfg.get("keep", 10) or 10))}


def _files(root, skip):
    if not root.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        if rel == Path("."):
            dirnames[:] = [d for d in dirnames if d not in skip]
            filenames = [f for f in filenames if f not in skip]
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for f in filenames:
            p = Path(dirpath) / f
            if f.endswith((".lock", ".tmp")) or p.is_symlink():
                continue
            try:
                if p.stat().st_size > MAX_FILE:
                    continue
            except OSError:
                continue
            yield p, rel / f


def make(note=""):
    """Writes a backup; returns its entry."""
    folder().mkdir(parents=True, exist_ok=True)
    os.chmod(folder(), 0o700)
    project = nc.project_dir()
    slug = re.sub(r"[^\w.-]+", "-", Path.cwd().name)[:40] or "project"
    stamp, n = time.strftime('%Y%m%d-%H%M%S'), 1
    path = folder() / f"nanocode-{slug}-{stamp}.zip"
    while path.exists():                             # two in one second (one made before putting another back)
        n += 1
        path = folder() / f"nanocode-{slug}-{stamp}-{n}.zip"
    tmp = path.with_suffix(".tmp")
    count = 0
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as raw, zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
        for p, rel in _files(nc.home_dir(), HOME_SKIP):
            z.write(p, "home/" + rel.as_posix())
            count += 1
        if project.resolve() != nc.home_dir().resolve():
            for p, rel in _files(project, PROJECT_SKIP):
                z.write(p, "project/" + rel.as_posix())
                count += 1
        z.writestr("backup.json", json.dumps({"made": time.time(), "note": str(note or "")[:200], "files": count,
                                              "project": str(Path.cwd()), "version": nc.__version__}))
    tmp.replace(path)
    prune()
    return entry(path)


def entry(path):
    try:
        with zipfile.ZipFile(path) as z:
            meta = json.loads(z.read("backup.json"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        meta = {}
    st = path.stat()
    return {"name": path.name, "size": st.st_size, "made": meta.get("made") or st.st_mtime, "note": meta.get("note") or "",
            "files": meta.get("files"), "project": meta.get("project") or ""}


def listing():
    if not folder().is_dir():
        return []
    return sorted((entry(p) for p in folder().glob("nanocode-*.zip")), key=lambda b: -b["made"])


def find(name):
    if not NAME_RE.match(name or "") or not (folder() / name).is_file():
        raise KeyError(name)
    return folder() / name


def prune():
    """Keeps the newest `keep` automatic and manual backups (ones made before a restore are kept too)."""
    keep = settings()["keep"]
    for b in listing()[keep:]:
        if not b["note"].startswith("before putting back"):
            (folder() / b["name"]).unlink(missing_ok=True)


def remove(name):
    find(name).unlink()


def restore(name):
    """Puts a backup back over the files there now (after backing those up). Files it doesn't hold are left."""
    path = find(name)
    before = make(f"before putting back {name}")
    home, project = nc.home_dir().resolve(), nc.project_dir().resolve()
    written = 0
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if info.is_dir() or info.filename == "backup.json":
                continue
            top, _, rest = info.filename.partition("/")
            root = home if top == "home" else project if top == "project" else None
            if root is None or not rest:
                continue
            dest = (root / rest).resolve()
            if root not in dest.parents:              # a name that climbs out of the folder: never
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as out:
                out.write(src.read())
            written += 1
    return {"restored": name, "files": written, "backup_before": before["name"]}


def due():
    every = settings()["every_hours"]
    if every <= 0:
        return False
    newest = next((b for b in listing() if not b["note"].startswith("before putting back")), None)
    return newest is None or time.time() - newest["made"] >= every * 3600


def auto():
    """Makes a backup if the last one is older than every_hours (the server checks every hour)."""
    if due():
        try:
            return make("automatic")
        except OSError as e:
            nc.log_error(e)
    return None


def size_text(n):
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{max(1, n // 1024)} KB"


@command("/backup", "Back up nanocode's data, list the backups, or put one back: /backup [list | restore <name>]")
async def cmd_backup(arg=""):
    words = arg.split()
    if words and words[0] == "list":
        rows = listing()
        if not rows:
            nc.out("  no backups yet: /backup makes one")
        for b in rows:
            nc.out(f"  {b['name']}  {size_text(b['size'])}" + (f"  {nc.DIM}{b['note']}{nc.RESET}" if b["note"] else ""))
        return
    if words and words[0] == "restore":
        if len(words) < 2:
            nc.out("  which one? /backup list shows them")
            return
        try:
            done = restore(words[1])
        except KeyError:
            nc.out(f"  no backup {words[1]}")
            return
        nc.out(f"  put back {done['files']} files from {done['restored']} (what was there is in {done['backup_before']}). "
               "Restart nanocode to use them.")
        return
    b = make("by hand")
    nc.out(f"  backed up {b['files']} files to {nc.tilde(folder() / b['name'])} ({size_text(b['size'])})")


@cli("backup", "Back up nanocode's data (~/.nanocode and this project's .nanocode): backup [list | restore NAME]")
def cli_backup(argv):
    if argv[:1] == ["list"]:
        for b in listing():
            print(f"{b['name']}  {size_text(b['size'])}  {b['note']}")
        return 0
    if argv[:1] == ["restore"] and len(argv) > 1:
        try:
            done = restore(argv[1])
        except KeyError:
            print(f"no backup {argv[1]}")
            return 1
        print(f"put back {done['files']} files from {done['restored']}; what was there is in {done['backup_before']}")
        return 0
    b = make("by hand")
    print(f"backed up {b['files']} files to {folder() / b['name']} ({size_text(b['size'])})")
    return 0
