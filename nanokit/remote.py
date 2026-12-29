"""Reaching nanocode web from your phone or any other device.

- A password to sign in with, instead of pasting the API key. Each device that signs in gets a token of its own,
  listed in Settings → Remote, where it can be signed out. Changing the password signs every device out.
- People: an invite link (Settings → Remote → People) lets someone join under their own name, as an editor (they
  chat and work on documents, boards and apps, but can't reach settings, providers, secrets, backups, machines or
  email) or a viewer (they read along). You can change their role or sign them out.
- A tunnel that gives this server an https address: a Cloudflare quick tunnel (cloudflared, no account; a new
  address each start), Tailscale (`tailscale serve`: only your own devices on your tailnet), or an address of your
  own (a reverse proxy, ngrok…), only shown so it can be copied.

Kept in ~/.nanocode/remote.json (only you can read it): the password's scrypt hash, the devices' token hashes
(never the tokens) and the tunnel to start with the server."""
import asyncio
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path

import nanocode as nc

MIN_PASSWORD = 10
TRIES = 5                 # wrong passwords from one address in WINDOW seconds, then it waits
ALL_TRIES = 30            # from everywhere together (a tunnel can hide who's asking)
WINDOW = 600
TOKEN_PREFIX = "ncd_"
INVITE_PREFIX = "nci_"
INVITED = ("editor", "viewer")
TUNNELS = ("cloudflared", "tailscale", "custom")
URL_WAIT = 40             # seconds for a tunnel to say its address
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}


class RemoteError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def path():
    return nc.home_dir() / "remote.json"


def load():
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save(data):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    tmp.replace(p)


# --- the password ---

def _hash(password, salt, params=SCRYPT):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), dklen=32, maxmem=64 * 1024 * 1024,
                          **params).hex()


def password_set():
    return bool((load().get("password") or {}).get("hash"))


def set_password(password, current=None):
    """Sets (or changes) the password; every device signed in with the old one is signed out."""
    password = password or ""
    if len(password) < MIN_PASSWORD:
        raise RemoteError(f"the password needs at least {MIN_PASSWORD} characters")
    if password.strip() != password:
        raise RemoteError("the password can't start or end with a space")
    data = load()
    salt = secrets.token_hex(16)
    data["password"] = {"salt": salt, "hash": _hash(password, salt), **SCRYPT, "set": time.time()}
    data["devices"] = [d for d in data.get("devices") or [] if d.get("role") in INVITED]   # people you invited stay
    save(data)


def remove_password():
    data = load()
    data.pop("password", None)
    data["devices"] = [d for d in data.get("devices") or [] if d.get("role") in INVITED]
    save(data)


def _check_password(password):
    stored = load().get("password") or {}
    if not stored.get("hash") or not isinstance(password, str):
        return False
    params = {k: stored.get(k, v) for k, v in SCRYPT.items()}
    return hmac.compare_digest(_hash(password, stored["salt"], params), stored["hash"])


# --- signing in: rate-limited per address, and in total ---

_failures = {}            # address -> [times]


def _recent(times, now):
    return [t for t in times if now - t < WINDOW]


def wait_for(address, now=None):
    """Seconds until `address` may try again (0: now)."""
    now = now or time.time()
    mine = _recent(_failures.get(address, []), now)
    every = sorted(t for times in _failures.values() for t in _recent(times, now))
    waits = []
    if len(mine) >= TRIES:
        waits.append(mine[-TRIES] + WINDOW - now)
    if len(every) >= ALL_TRIES:
        waits.append(every[-ALL_TRIES] + WINDOW - now)
    return max([0] + waits)


def login(password, name="", address=""):
    """A new device token for the right password: {"token", "device"}. Wrong ones are counted per address."""
    if not password_set():
        raise RemoteError("signing in with a password is off: set one in Settings → Remote on the computer "
                          "running nanocode (or paste the API key)", 404)
    wait = wait_for(address)
    if wait:
        raise RemoteError(f"too many wrong passwords: try again in {int(wait // 60) + 1} min", 429)
    if not _check_password(password):
        _failures.setdefault(address, []).append(time.time())
        raise RemoteError("wrong password", 401)
    _failures.pop(address, None)
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    data = load()
    device = _new_device(data, token, device_name(name), address)
    save(data)
    return {"token": token, "device": public(device)}


def device_name(agent):
    """A short name for a browser from its User-Agent: "Safari on iPhone", "Chrome on Mac"…"""
    agent = agent or ""
    if not agent or len(agent) < 12:
        return (agent or "a browser")[:40]
    system = next((n for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                                  ("Mac OS", "Mac"), ("Windows", "Windows"), ("CrOS", "ChromeOS"), ("Linux", "Linux"))
                   if k in agent), "")
    browser = next((n for k, n in (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("FxiOS", "Firefox"),
                                   ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari")) if k in agent), "")
    return (" on ".join(x for x in (browser, system) if x) or agent)[:40]


def public(device):
    return {**{k: device.get(k) for k in ("id", "name", "created", "seen", "address")}, "role": role_of(device)}


def role_of(device):
    """None (the API key) and devices that signed in with the password: "owner"; invited people: their role."""
    return (device or {}).get("role") if (device or {}).get("role") in INVITED else "owner"


# --- people: invite links ---

def _new_device(data, token, name, address, role=None):
    device = {"id": secrets.token_hex(6), "name": name, "created": time.time(), "seen": time.time(),
              "address": address, "hash": hashlib.sha256(token.encode()).hexdigest(), **({"role": role} if role else {})}
    owners = [d for d in data.get("devices") or [] if d.get("role") not in INVITED][-49:]
    people = [d for d in data.get("devices") or [] if d.get("role") in INVITED][-199:]
    data["devices"] = owners + people + [device]
    return device


def invite(role, note="", days=7, uses=1):
    """A new invite link's code (shown once; only its hash is kept)."""
    if role not in INVITED:
        raise RemoteError("the role is editor or viewer")
    code = INVITE_PREFIX + secrets.token_urlsafe(18)
    entry = {"id": secrets.token_hex(5), "role": role, "note": " ".join(str(note or "").split())[:80],
             "created": time.time(), "expires": time.time() + max(1, min(int(days or 7), 90)) * 86400,
             "uses": max(1, min(int(uses or 1), 100)), "used": 0, "hash": hashlib.sha256(code.encode()).hexdigest()}
    data = load()
    data["invites"] = [i for i in data.get("invites") or [] if i["expires"] > time.time()][-49:] + [entry]
    save(data)
    return {**public_invite(entry), "code": code}


def public_invite(entry):
    return {k: entry.get(k) for k in ("id", "role", "note", "created", "expires", "uses", "used")}


def invites():
    return [public_invite(i) for i in load().get("invites") or [] if i["expires"] > time.time() and i["used"] < i["uses"]]


def revoke_invite(invite_id):
    data = load()
    before = len(data.get("invites") or [])
    data["invites"] = [i for i in data.get("invites") or [] if i.get("id") != invite_id]
    if len(data["invites"]) == before:
        raise RemoteError("no such invite", 404)
    save(data)


def join(code, name, address=""):
    """Someone opening an invite link, under their own name: {"token", "device"}. Wrong codes count as wrong passwords."""
    wait = wait_for(address)
    if wait:
        raise RemoteError(f"too many tries: try again in {int(wait // 60) + 1} min", 429)
    name = " ".join(str(name or "").split())[:40]
    if not name:
        raise RemoteError("say who you are: your name")
    digest = hashlib.sha256(str(code or "").encode()).hexdigest()
    data = load()
    entry = next((i for i in data.get("invites") or [] if hmac.compare_digest(i.get("hash", ""), digest)), None)
    if entry is None or entry["expires"] <= time.time() or entry["used"] >= entry["uses"]:
        _failures.setdefault(address, []).append(time.time())
        raise RemoteError("this invite link doesn't work any more: ask for a new one", 401)
    entry["used"] += 1
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    device = _new_device(data, token, name, address, entry["role"])
    device["invite"] = entry["id"]
    save(data)
    return {"token": token, "device": public(device)}


def set_role(device_id, role):
    if role not in INVITED + ("owner",):
        raise RemoteError("the role is owner, editor or viewer")
    data = load()
    device = next((d for d in data.get("devices") or [] if d.get("id") == device_id), None)
    if device is None:
        raise RemoteError("no such device", 404)
    if role == "owner":
        device.pop("role", None)
    else:
        device["role"] = role
    save(data)


_seen_saved = {}


def device_for(token):
    """The device a token belongs to, or None. When it was last used is saved now and then (not on every request)."""
    if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX):
        return None
    digest = hashlib.sha256(token.encode()).hexdigest()
    data = load()
    for device in data.get("devices") or []:
        if hmac.compare_digest(device.get("hash", ""), digest):
            now = time.time()
            if now - _seen_saved.get(device["id"], 0) > 300:
                _seen_saved[device["id"]] = now
                device["seen"] = now
                with contextlib.suppress(OSError):
                    save(data)
            return device
    return None


def devices():
    return [public(d) for d in load().get("devices") or []]


def sign_out(device_id):
    data = load()
    before = len(data.get("devices") or [])
    data["devices"] = [d for d in data.get("devices") or [] if d.get("id") != device_id]
    if len(data["devices"]) == before:
        raise RemoteError("no such device", 404)
    save(data)


def sign_out_all():
    """Every device that signed in with the password (the people you invited stay: sign them out one by one)."""
    data = load()
    data["devices"] = [d for d in data.get("devices") or [] if d.get("role") in INVITED]
    save(data)


# --- the tunnel ---

CLOUDFLARE_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


class Tunnel:
    """One tunnel to this server at a time: its kind, status (off, starting, on, failed), address and error."""

    def __init__(self):
        self.kind, self.status, self.url, self.error = None, "off", None, None
        self.proc, self.reader, self.lines, self.port = None, None, [], None

    def info(self):
        return {"kind": self.kind, "status": self.status, "url": self.url, "error": self.error,
                "available": available()}

    async def start(self, kind, port, url=None, remember=True):
        if kind not in TUNNELS:
            raise RemoteError(f"no tunnel called {kind!r}: cloudflared, tailscale or custom")
        await self.stop(remember=False)
        self.kind, self.port, self.status, self.url, self.error, self.lines = kind, port, "starting", None, None, []
        if remember:
            remember_tunnel(kind, url)
        try:
            if kind == "custom":
                url = (url or "").strip().rstrip("/")
                if not re.match(r"^https?://[^\s/]+", url):
                    raise RemoteError("give the address your proxy serves this on, like https://nanocode.example.com")
                self.url, self.status = url, "on"
            elif kind == "cloudflared":
                await self._cloudflared()
            else:
                await self._tailscale()
        except RemoteError as e:
            self.status, self.error = "failed", str(e)
        except (OSError, asyncio.TimeoutError) as e:
            self.status, self.error = "failed", str(e) or type(e).__name__
        return self.info()

    async def _cloudflared(self):
        exe = shutil.which("cloudflared")
        if not exe:
            raise RemoteError("cloudflared isn't installed: brew install cloudflared (Mac), or see "
                              "https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/")
        self.proc = await asyncio.create_subprocess_exec(
            exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            start_new_session=True)
        found = asyncio.get_running_loop().create_future()
        self.reader = asyncio.ensure_future(self._read(self.proc, found))
        try:
            self.url = await asyncio.wait_for(asyncio.shield(found), URL_WAIT)
        except asyncio.TimeoutError:
            raise RemoteError("cloudflared didn't give an address in time: " + self.last_lines()) from None
        if not self.url:
            raise RemoteError("cloudflared stopped: " + self.last_lines())
        self.status = "on"

    async def _read(self, proc, found):
        """Reads cloudflared's log: its address once, then keeps the pipe drained until it ends."""
        async for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").rstrip()
            self.lines = (self.lines + [line])[-20:]
            match = CLOUDFLARE_URL.search(line)
            if match and not found.done():
                found.set_result(match.group(0))
        await proc.wait()
        if not found.done():
            found.set_result(None)
        elif self.proc is proc and self.status == "on":
            self.status, self.error = "failed", "cloudflared stopped: " + self.last_lines()

    def last_lines(self):
        useful = [re.sub(r"^\S+ (INF|ERR|WRN) ", "", x) for x in self.lines if "ERR" in x or "error" in x.lower()]
        return (useful or self.lines or ["no output"])[-1][:300]

    async def _tailscale(self):
        exe = shutil.which("tailscale") or next(
            (p for p in ("/Applications/Tailscale.app/Contents/MacOS/Tailscale",) if os.path.exists(p)), None)
        if not exe:
            raise RemoteError("Tailscale isn't installed: https://tailscale.com/download (on this computer and "
                              "your phone, signed in to the same account)")
        status = await _run(exe, "status", "--json")
        try:
            me = json.loads(status).get("Self") or {}
        except json.JSONDecodeError:
            raise RemoteError("Tailscale isn't running or signed in: " + status.strip()[:200]) from None
        name = (me.get("DNSName") or "").rstrip(".")
        if not name:
            raise RemoteError("Tailscale is signed out: open it and sign in")
        out = await _run(exe, "serve", "--bg", str(self.port))
        if re.search(r"error|not enabled|denied|invalid", out, re.I) and "Available within your tailnet" not in out:
            raise RemoteError("tailscale serve: " + out.strip()[:300])
        self.exe, self.url, self.status = exe, f"https://{name}", "on"

    async def stop(self, remember=True):
        if remember:
            remember_tunnel(None)
        proc, self.proc = self.proc, None
        if proc and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
        if self.reader:
            self.reader.cancel()
            self.reader = None
        if self.kind == "tailscale" and self.status == "on":
            with contextlib.suppress(OSError, asyncio.TimeoutError, RemoteError):
                await _run(getattr(self, "exe", "tailscale"), "serve", "--https=443", "off")
        self.kind, self.status, self.url, self.error = None, "off", None, None
        return self.info()


async def _run(*argv, timeout=20):
    try:
        proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    except OSError as e:
        raise RemoteError(f"can't run {Path(argv[0]).name}: {e}") from None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        raise RemoteError(f"{Path(argv[0]).name} {argv[1]} took too long") from None
    return out.decode("utf-8", "replace")


def available():
    return {"cloudflared": bool(shutil.which("cloudflared")),
            "tailscale": bool(shutil.which("tailscale") or os.path.exists("/Applications/Tailscale.app"))}


def remember_tunnel(kind, url=None):
    data = load()
    if kind:
        data["tunnel"] = {"kind": kind, **({"url": url} if url else {})}
    else:
        data.pop("tunnel", None)
    save(data)


def remembered_tunnel():
    tunnel = load().get("tunnel") or {}
    return (tunnel.get("kind"), tunnel.get("url")) if tunnel.get("kind") in TUNNELS else (None, None)


def state(tunnel):
    return {"password_set": password_set(), "min_password": MIN_PASSWORD, "devices": devices(),
            "invites": invites(), "tunnel": tunnel.info()}
