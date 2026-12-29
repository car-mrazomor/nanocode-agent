"""Ports: the TCP ports programs listen on, on this machine, for the web app's Ports pane. The ones started in this
project (a dev server the model ran) come first, with what runs them; the rest of the machine's are below."""
import os
import re
import subprocess
import sys

MAX_PORTS = 200


def _run(args, timeout=8):
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout, errors="replace")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode in (0, 1) else None


def _lsof():
    out = _run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-F", "pcn"])
    if out is None:
        return None
    found, pid, cmd = [], None, ""
    for line in out.splitlines():
        if line.startswith("p"):
            pid, cmd = int(line[1:]), ""
        elif line.startswith("c"):
            cmd = line[1:]
        elif line.startswith("n") and pid is not None:
            m = re.match(r"^(.*):(\d+)$", line[1:])
            if m:
                found.append({"port": int(m.group(2)), "address": m.group(1).strip("[]"), "pid": pid, "command": cmd})
    return found


def _ss():
    out = _run(["ss", "-ltnpH"])
    if out is None:
        return None
    found = []
    for line in out.splitlines():
        cols = line.split()
        if len(cols) < 4:
            continue
        m = re.match(r"^(.*):(\d+)$", cols[3])
        if not m:
            continue
        users = re.search(r'\("([^"]+)",pid=(\d+)', line)
        found.append({"port": int(m.group(2)), "address": m.group(1).strip("[]"),
                      "pid": int(users.group(2)) if users else None, "command": users.group(1) if users else ""})
    return found


def _cwd(pid):
    if not pid:
        return None
    if sys.platform.startswith("linux"):
        try:
            return os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            return None
    out = _run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"], timeout=4)
    for line in (out or "").splitlines():
        if line.startswith("n"):
            return line[1:]
    return None


def listening(own_port=None):
    """[{port, address, pid, command, cwd, here, local_only, nanocode}], this project's first, one per port."""
    if sys.platform == "win32":
        raise RuntimeError("the Ports pane works on macOS and Linux")
    found = _lsof()
    if found is None:
        found = _ss()
    if found is None:
        raise RuntimeError("can't list ports: neither lsof nor ss is installed")
    project = os.path.realpath(os.getcwd())
    by_port, cwds = {}, {}
    for f in found:
        p = by_port.setdefault(f["port"], dict(f, addresses=[]))
        if f["address"] not in p["addresses"]:
            p["addresses"].append(f["address"])
    ports = []
    for p in sorted(by_port.values(), key=lambda p: p["port"])[:MAX_PORTS]:
        pid = p["pid"]
        if pid not in cwds:
            cwds[pid] = _cwd(pid)
        cwd = cwds[pid]
        real = os.path.realpath(cwd) if cwd else None
        here = bool(real) and (real == project or real.startswith(project + os.sep))
        local_only = all(a in ("127.0.0.1", "::1", "localhost") for a in p["addresses"])
        ports.append({"port": p["port"], "addresses": p["addresses"], "pid": pid, "command": p["command"],
                      "cwd": cwd, "here": here, "local_only": local_only,
                      "nanocode": own_port is not None and p["port"] == own_port})
    ports.sort(key=lambda p: (not p["here"], p["port"]))
    return ports
