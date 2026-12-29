"""nanocode in the browser: a chat page served by `nanocode serve` (GET /), and `nanocode web` to open it.

The page (nanokit/web/index.html, one file, no CDN) talks to nanocode's HTTP API like any other client: it lists
the saved chats, starts turns with POST /v1/runs and follows their events. It asks for the API key once and keeps
it in the browser. It can be installed as an app (a PWA): the manifest, icon and a small service worker are
served next to it.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import re
import sys
import webbrowser
from pathlib import Path

import nanocode as nc
from nanokit import cli

PAGE = Path(__file__).resolve().parent / "web" / "index.html"

LOGO = PAGE.parent / "logo.png"     # the logo (favicon, installed app, the mark beside replies): the default theme's
LOGOS = PAGE.parent / "logos"       # the logo in each theme's colors: logos/<theme>.png

MANIFEST = {
    "name": "nanocode", "short_name": "nanocode", "description": "A small coding agent",
    "start_url": "./", "scope": "./", "display": "standalone",
    "background_color": "#0a0a0a", "theme_color": "#0a0a0a",
    "icons": [{"src": "logo.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}],
}

# Makes the page installable; it never caches anything (the chat is always live).
SERVICE_WORKER = """self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
"""

CSP = ("default-src 'none'; script-src {scripts} 'self'; style-src 'unsafe-inline'; connect-src 'self'; "
       "img-src 'self' data: blob:; frame-src 'self'; manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'none'")
_CSP_CACHE = {}


def csp_for(page):
    """The page's security policy: only its own scripts run (each allowed by its SHA-256), never one that got in
    some other way (a chat or a tool output that slipped HTML through), nor inline event handlers."""
    key = hashlib.sha256(page).hexdigest()
    if key not in _CSP_CACHE:
        hashes = ["'sha256-" + base64.b64encode(hashlib.sha256(m.encode()).digest()).decode() + "'"
                  for m in re.findall(r"<script>(.*?)</script>", page.decode("utf-8"), re.S)]
        _CSP_CACHE.clear()
        _CSP_CACHE[key] = CSP.format(scripts=" ".join(hashes) or "'none'")
    return _CSP_CACHE[key]


def static(path):
    """(content type, bytes, extra headers) of one of the page's files, or None. No key needed: they hold no data."""
    if path in ("/", "/index.html"):
        try:
            page = PAGE.read_bytes()
            return "text/html; charset=utf-8", page, {"Content-Security-Policy": csp_for(page), "Cache-Control": "no-cache"}
        except OSError:
            return None
    if path == "/manifest.webmanifest":
        return "application/manifest+json", json.dumps(MANIFEST).encode(), {}
    if path == "/logo.png" or re.fullmatch(r"/logos/[a-z0-9-]{1,40}\.png", path):
        try:
            data = (LOGO if path == "/logo.png" else LOGOS / path.rsplit("/", 1)[1]).read_bytes()
        except OSError:
            return None
        return "image/png", data, {"Cache-Control": "max-age=86400"}
    if path == "/sw.js":
        return "text/javascript", SERVICE_WORKER.encode(), {"Cache-Control": "no-cache"}
    return None


def session_turns(data):
    """A saved chat as the page shows it: [{role: user|assistant|tool|tool_result|screen, ...}], whatever
    provider made it; a chat with nothing but a terminal screen shows that."""
    from nanokit.sessions import screen_text
    turns = nc.saved_turns(data)
    if not turns and data.get("screen"):
        turns.append({"role": "screen", "text": screen_text(data["screen"])})
    return turns


@cli("web", "open nanocode's chat page in your browser (starts the HTTP API on this machine)")
def web_cli(argv):
    parser = argparse.ArgumentParser(prog="nanocode web", description="nanocode in the browser.")
    parser.add_argument("--port", type=int, help="port (default: the API's, 8765)")
    parser.add_argument("--no-open", action="store_true", help="don't open the browser")
    parser.add_argument("-m", "--model")
    parser.add_argument("--provider", choices=list(nc.PROVIDERS))
    parser.add_argument("--tunnel", choices=["cloudflared", "tailscale"],
                        help="also reach it from other devices, through this tunnel (see docs/remote.md)")
    args = parser.parse_args(argv)
    try:
        from api import server
    except ImportError:
        print("the api/ folder is missing next to nanocode.py: run `nanocode update`", file=sys.stderr)
        return 1
    if args.model:
        os.environ["MODEL"] = args.model
    nc.migrate_legacy()
    error = nc.apply_config(args.provider)
    if error:
        print(f"nanocode web: {error}", file=sys.stderr)
        return 1
    server.nc = nc
    host, port, key = server.api_settings("127.0.0.1", args.port)
    url = f"http://{host}:{port}/#key={key}"

    async def main():
        if not args.no_open:
            asyncio.get_running_loop().call_later(1.0, webbrowser.open, url)
        return await server.serve(nc, host, port, tunnel=args.tunnel)
    print(f"nanocode web: {url.split('#')[0]}" + ("" if args.no_open else "  (opening it in your browser)"),
          file=sys.stderr)
    try:
        return asyncio.run(main())
    except KeyboardInterrupt:
        return 0


claude_turns = nc.claude_turns          # older name, kept for callers
