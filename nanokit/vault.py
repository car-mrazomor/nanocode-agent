"""The vault: secrets (API keys, tokens, passwords) the model can use without ever seeing them.

Each secret has a NAME (like GITHUB_TOKEN) and a note. Its value is kept in the system's keychain (the macOS
Keychain, or the Secret Service on Linux through secret-tool), else in ~/.nanocode/vault.json readable only by
you. The commands the model runs (bash, background shells) get each secret as an environment variable ($NAME);
the model is told the names, and any value that shows up in a tool's output is replaced by [secret NAME] before
the model sees it. Values are never sent back to the web app: you can only replace or delete one."""
import json
import os
import re
import shutil
import subprocess
import sys
import time

import nanocode as nc
from nanokit import on

SERVICE = "nanocode"
NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
RESERVED = {"PATH", "HOME", "SHELL", "USER", "PWD", "TERM", "LANG", "PYTHONPATH", "LD_PRELOAD", "DYLD_INSERT_LIBRARIES"}
_cache = {}           # name -> value, read once per process


class VaultError(Exception):
    pass


def index_path():
    return nc.home_dir() / "vault-index.json"


def file_path():
    return nc.home_dir() / "vault.json"


def _write_private(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def index():
    try:
        data = json.loads(index_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def backend():
    """Where values are kept: keychain (macOS), secret-tool (Linux Secret Service) or file."""
    forced = os.environ.get("NANOCODE_VAULT")
    if forced in ("keychain", "secret-tool", "file"):
        return forced
    if sys.platform == "darwin" and shutil.which("security"):
        return "keychain"
    if sys.platform.startswith("linux") and shutil.which("secret-tool") and os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return "secret-tool"
    return "file"


def _store(name, value, where):
    if where == "keychain":
        done = subprocess.run(["security", "add-generic-password", "-U", "-s", SERVICE, "-a", name, "-w", value],
                              capture_output=True, text=True, timeout=20)
        if done.returncode:
            raise VaultError(f"the Keychain didn't take it: {done.stderr.strip()[:200]}")
    elif where == "secret-tool":
        done = subprocess.run(["secret-tool", "store", "--label", f"nanocode {name}", "service", SERVICE, "name", name],
                              input=value, capture_output=True, text=True, timeout=20)
        if done.returncode:
            raise VaultError(f"the Secret Service didn't take it: {done.stderr.strip()[:200]}")
    else:
        try:
            data = json.loads(file_path().read_text())
        except (OSError, ValueError):
            data = {}
        data[name] = value
        _write_private(file_path(), data)


def _load(name, where):
    try:
        if where == "keychain":
            done = subprocess.run(["security", "find-generic-password", "-s", SERVICE, "-a", name, "-w"],
                                  capture_output=True, text=True, timeout=20)
            return done.stdout.rstrip("\n") if done.returncode == 0 else None
        if where == "secret-tool":
            done = subprocess.run(["secret-tool", "lookup", "service", SERVICE, "name", name],
                                  capture_output=True, text=True, timeout=20)
            return done.stdout if done.returncode == 0 else None
        return json.loads(file_path().read_text()).get(name)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _drop(name, where):
    try:
        if where == "keychain":
            subprocess.run(["security", "delete-generic-password", "-s", SERVICE, "-a", name], capture_output=True, timeout=20)
        elif where == "secret-tool":
            subprocess.run(["secret-tool", "clear", "service", SERVICE, "name", name], capture_output=True, timeout=20)
        else:
            data = json.loads(file_path().read_text())
            data.pop(name, None)
            _write_private(file_path(), data)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass


def listing():
    """[{name, note, where, created, updated, length}]: never the values."""
    return sorted(({"name": k, **v} for k, v in index().items()), key=lambda s: s["name"])


def put(name, value, note=""):
    name = str(name or "").strip().upper()
    if not NAME_RE.match(name) or name in RESERVED or name.startswith("NANOCODE"):
        raise VaultError("a name is CAPITALS, digits and _ (like GITHUB_TOKEN), and not one the system uses")
    value = str(value or "")
    if not value or len(value) > 20_000:
        raise VaultError("the value is empty or too long")
    where = backend()
    _store(name, value, where)
    idx = index()
    old = idx.get(name) or {}
    if old.get("where") and old["where"] != where:
        _drop(name, old["where"])
    idx[name] = {"note": " ".join(str(note or old.get("note") or "").split())[:200], "where": where,
                 "created": old.get("created") or time.time(), "updated": time.time(), "length": len(value)}
    _write_private(index_path(), idx)
    _cache[name] = value
    return {"name": name, **idx[name]}


def remove(name):
    idx = index()
    if name not in idx:
        raise KeyError(name)
    _drop(name, idx[name].get("where") or "file")
    del idx[name]
    _write_private(index_path(), idx)
    _cache.pop(name, None)


def values():
    """{name: value} for every secret (read from the keychain once, then kept in memory)."""
    out = {}
    for name, info in index().items():
        if name not in _cache:
            _cache[name] = _load(name, info.get("where") or "file")
        if _cache[name]:
            out[name] = _cache[name]
    return out


def redact(text):
    if not text or not index():
        return text
    for name, value in sorted(values().items(), key=lambda kv: -len(kv[1])):
        if len(value) >= 4 and value in text:
            text = text.replace(value, f"[secret {name}]")
    return text


nc.ENV_SOURCES.append(values)
nc.REDACTORS.append(redact)


@on("system_prompt")
def tell_the_model():
    secrets = listing()
    if not secrets:
        return None
    lines = ["# Secrets", "The user keeps these secrets in nanocode's vault. The commands you run (bash, shell) have each "
             "as an environment variable: use $NAME in commands (e.g. curl -H \"Authorization: Bearer $GITHUB_TOKEN\"). "
             "You never see the values, and never need to: don't print them, write them into files, or ask for them."]
    lines += [f"- ${s['name']}" + (f": {s['note']}" if s.get("note") else "") for s in secrets]
    return "\n".join(lines)
