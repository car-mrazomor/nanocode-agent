"""Machines: this computer and your SSH servers (the same list as the Cookbook's), each with Terminal and Files.

A terminal is a shell in a pseudo-terminal, on this machine or over `ssh -t`. It runs in the server, not the page:
closing the page leaves it running, and the page shows it again from its output kept here (the last 512 KB).
Terminals end when nanocode stops. Files lists, reads and writes files there (over SSH with a small Python script,
so the server needs python3). macOS and Linux."""
import asyncio
import base64
import json
import os
import shlex
import signal
import stat
import struct
import sys
import time
from pathlib import Path

BUFFER = 512 * 1024
MAX_READ = 2 * 1024 * 1024
MAX_WRITE = 20 * 1024 * 1024
TERMINALS = {}            # id -> Terminal


class MachineError(Exception):
    pass


def cookbook():
    from nanokit import cookbook as cb
    return cb


def machines():
    return [{"id": s["id"], "name": s["name"], "host": s.get("host") or "", "port": s.get("port") or 22}
            for s in cookbook().servers()]


def machine(mid):
    try:
        return cookbook().server(mid or "local")
    except cookbook().CookbookError as e:
        raise MachineError(str(e)) from None


# --- terminals ---

class Terminal:
    def __init__(self, srv, cols, rows):
        if sys.platform == "win32":
            raise MachineError("terminals work on macOS and Linux")
        self.id = "t_" + os.urandom(5).hex()
        self.machine, self.name = srv["id"], srv["name"]
        self.created, self.title = time.time(), srv["name"]
        self.buf, self.offset = bytearray(), 0      # offset: how many bytes came before buf[0]
        self.listeners, self.exit_code = set(), None
        self.master, slave = os.openpty()
        self.resize(cols, rows)
        if srv.get("host"):
            argv = ["ssh", "-t", "-o", "StrictHostKeyChecking=yes"]
            if int(srv.get("port") or 22) != 22:
                argv += ["-p", str(int(srv["port"]))]
            argv.append(srv["host"])
            cwd = str(Path.home())
        else:
            argv = [os.environ.get("SHELL") or "/bin/bash", "-l"]
            cwd = os.getcwd()
        env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor", "NANOCODE_TERMINAL": "1"}
        import subprocess
        self.proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, cwd=cwd, env=env,
                                     start_new_session=True, close_fds=True)
        os.close(slave)
        os.set_blocking(self.master, False)
        asyncio.get_running_loop().add_reader(self.master, self._read)

    def _read(self):
        try:
            data = os.read(self.master, 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            return self._ended()
        self.buf += data
        if len(self.buf) > BUFFER:
            cut = len(self.buf) - BUFFER
            del self.buf[:cut]
            self.offset += cut
        for q in list(self.listeners):
            q.put_nowait(data)

    def _ended(self):
        try:
            asyncio.get_running_loop().remove_reader(self.master)
        except (RuntimeError, ValueError):
            pass
        self.exit_code = self.proc.poll()
        if self.exit_code is None:
            try:
                self.exit_code = self.proc.wait(timeout=1)
            except Exception:
                self.exit_code = -1
        for q in list(self.listeners):
            q.put_nowait(None)

    @property
    def alive(self):
        return self.exit_code is None

    def write(self, data):
        if not self.alive:
            raise MachineError("this terminal has ended")
        view = memoryview(data.encode() if isinstance(data, str) else data)
        while view:
            try:
                n = os.write(self.master, view)
            except BlockingIOError:
                time.sleep(0.01)
                continue
            view = view[n:]

    def resize(self, cols, rows):
        import fcntl
        import termios
        cols, rows = max(10, min(500, int(cols or 80))), max(4, min(200, int(rows or 24)))
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        self.cols, self.rows = cols, rows

    def close(self):
        if self.alive:
            try:
                os.killpg(self.proc.pid, signal.SIGHUP)
            except OSError:
                pass
            try:
                self.proc.wait(timeout=2)
            except Exception:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except OSError:
                    pass
            self._ended()
        try:
            os.close(self.master)
        except OSError:
            pass

    def info(self):
        return {"id": self.id, "machine": self.machine, "name": self.name, "title": self.title,
                "created": self.created, "alive": self.alive, "exit_code": self.exit_code,
                "cols": self.cols, "rows": self.rows, "end": self.offset + len(self.buf)}

    async def follow(self, after=0):
        """The output from byte `after` on (what's still kept), then as it comes, until the terminal ends."""
        q = asyncio.Queue()
        self.listeners.add(q)
        try:
            start = max(int(after or 0), self.offset)
            yield bytes(self.buf[start - self.offset:]), self.offset + len(self.buf)
            end = self.offset + len(self.buf)
            if not self.alive:
                return
            while True:
                data = await q.get()
                if data is None:
                    return
                end += len(data)
                yield data, end
        finally:
            self.listeners.discard(q)


def open_terminal(mid, cols=80, rows=24):
    t = Terminal(machine(mid), cols, rows)
    TERMINALS[t.id] = t
    return t


def terminal(tid):
    t = TERMINALS.get(tid)
    if t is None:
        raise KeyError(tid)
    return t


def close_terminal(tid):
    terminal(tid).close()
    TERMINALS.pop(tid, None)


def close_all():
    for tid in list(TERMINALS):
        try:
            close_terminal(tid)
        except Exception:
            pass


# --- files ---

REMOTE = r'''
import base64, json, os, stat, sys
op, path, data = sys.argv[1], os.path.expanduser(sys.argv[2] or "~"), sys.stdin.read()
def out(x): print("@@NC@@" + json.dumps(x))
try:
    if op == "list":
        items = []
        for e in os.scandir(path):
            try:
                s = e.stat(follow_symlinks=True)
                items.append({"name": e.name, "dir": stat.S_ISDIR(s.st_mode), "size": s.st_size, "mtime": s.st_mtime})
            except OSError:
                items.append({"name": e.name, "dir": False, "size": 0, "mtime": 0, "broken": True})
        out({"path": os.path.abspath(path), "items": items})
    elif op == "read":
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            raw = f.read(MAX)
        out({"path": os.path.abspath(path), "size": size, "data": base64.b64encode(raw).decode()})
    elif op == "write":
        raw = base64.b64decode(data)
        with open(path, "wb") as f:
            f.write(raw)
        out({"path": os.path.abspath(path), "size": len(raw)})
    elif op == "mkdir":
        os.makedirs(path, exist_ok=True)
        out({"path": os.path.abspath(path)})
except OSError as e:
    out({"error": e.strerror or str(e)})
'''


def _remote(srv, op, path, data=""):
    script = REMOTE.replace("MAX", str(MAX_READ))
    cb = cookbook()
    run = f"python3 -c {shlex.quote(script)} {shlex.quote(op)} {shlex.quote(path or '~')} <<'NCEOF'\n{data}\nNCEOF\n"
    try:
        code, out = cb.run(srv, run, timeout=60)
    except cb.CookbookError as e:
        raise MachineError(str(e)) from None
    for line in out.splitlines():
        if line.startswith("@@NC@@"):
            got = json.loads(line[6:])
            if got.get("error"):
                raise MachineError(got["error"])
            return got
    if "python3" in out and ("not found" in out or "No such file" in out):
        raise MachineError(f"{srv['name']} needs python3 for Files")
    raise MachineError(out.strip()[-300:] or f"no answer from {srv['name']}")


def _local_path(path):
    return Path(os.path.expanduser(path or os.getcwd()))


def list_dir(mid, path):
    srv = machine(mid)
    if srv.get("host"):
        got = _remote(srv, "list", path or "~")
    else:
        p = _local_path(path)
        items = []
        try:
            for e in os.scandir(p):
                try:
                    s = e.stat(follow_symlinks=True)
                    items.append({"name": e.name, "dir": stat.S_ISDIR(s.st_mode), "size": s.st_size, "mtime": s.st_mtime})
                except OSError:
                    items.append({"name": e.name, "dir": False, "size": 0, "mtime": 0, "broken": True})
        except OSError as e:
            raise MachineError(e.strerror or str(e)) from None
        got = {"path": str(p.resolve()), "items": items}
    got["items"].sort(key=lambda i: (not i["dir"], i["name"].lower()))
    got["parent"] = os.path.dirname(got["path"].rstrip("/")) or "/"
    got["machine"] = srv["id"]
    return got


def read_file(mid, path):
    """{path, size, data: bytes (at most MAX_READ), cut}."""
    srv = machine(mid)
    if srv.get("host"):
        got = _remote(srv, "read", path)
        raw = base64.b64decode(got["data"])
        return {"path": got["path"], "size": got["size"], "data": raw, "cut": got["size"] > len(raw)}
    p = _local_path(path)
    try:
        size = p.stat().st_size
        with open(p, "rb") as f:
            raw = f.read(MAX_READ)
    except OSError as e:
        raise MachineError(e.strerror or str(e)) from None
    return {"path": str(p.resolve()), "size": size, "data": raw, "cut": size > len(raw)}


def write_file(mid, path, raw):
    if len(raw) > MAX_WRITE:
        raise MachineError(f"files up to {MAX_WRITE // (1024 * 1024)} MB")
    srv = machine(mid)
    if srv.get("host"):
        return _remote(srv, "write", path, base64.b64encode(raw).decode())
    p = _local_path(path)
    try:
        p.write_bytes(raw)
    except OSError as e:
        raise MachineError(e.strerror or str(e)) from None
    return {"path": str(p.resolve()), "size": len(raw)}


def make_dir(mid, path):
    srv = machine(mid)
    if srv.get("host"):
        return _remote(srv, "mkdir", path)
    p = _local_path(path)
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise MachineError(e.strerror or str(e)) from None
    return {"path": str(p.resolve())}
