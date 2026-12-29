"""nanocode's HTTP API: `nanocode serve` makes nanocode an OpenAI-compatible endpoint, like hermes-agent's.

Any OpenAI client (curl, the openai SDK, Open WebUI, LobeChat...) can use nanocode as a "model" with all its
tools. One turn runs at a time (nanocode has one active chat); other requests wait their turn. Each API
conversation is a normal saved nanocode session, so you can also /resume it in the app.

The running nanocode module is passed in (`serve(nanocode_module, ...)`), so this shares its state.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import signal
import sys
import time
import urllib.parse
from pathlib import Path

nc = None  # the nanocode module, set by serve()
remote = None  # nanokit.remote (sign-in password, devices, tunnel), imported with the first ApiServer

API_DEFAULT_PORT = 8765
API_MAX_BODY = 60 * 1024 * 1024  # room for a few base64 images and files
API_MAX_IMAGE = 20 * 1024 * 1024
API_MAX_FILE = 25 * 1024 * 1024
FILE_PARTS = ("input_file", "file")
API_MAX_STORED = 100  # responses kept for previous_response_id
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
API_MAX_QUEUED = 20  # turns waiting for the one before them; more get 429
SSE_PING = 15  # seconds of quiet on an event stream before a keep-alive comment
API_OPEN_CHATS = 12  # chats kept open (their state, a Claude connection each); the least recently used close
API_HEADER_TIMEOUT = 30  # seconds to send the request line and headers
API_BODY_TIMEOUT = 120  # seconds to send the body (room for big images on a slow link)
API_MAX_HEADERS = 100
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
HTTP_REASONS = {200: "OK", 202: "Accepted", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 409: "Conflict",
                405: "Method Not Allowed", 408: "Request Timeout", 413: "Payload Too Large",
                429: "Too Many Requests", 431: "Request Header Fields Too Large", 500: "Internal Server Error"}


class ApiError(Exception):
    def __init__(self, status, message, code="invalid_request_error"):
        super().__init__(message)
        self.status, self.code = status, code


class ApiRun:
    """One agent turn requested over the API: its events, so clients can stream, poll or attach later."""

    def __init__(self, prompt, session_id=None, images=None, command=False, confirmed=False, mode=None, temporary=False):
        self.temporary = temporary  # a temporary chat: never saved, no memory or skills (the web app's)
        self.images = images or []  # [(mime, bytes)] sent with the prompt
        self.command, self.confirmed, self.mode = command, confirmed, mode   # a slash command (see web_command)
        self.id = "run_" + os.urandom(8).hex()
        self.prompt, self.session_id = prompt, session_id
        self.status = "queued"  # queued, running, completed, failed, cancelled
        self.events, self.listeners = [], []
        self.texts, self.tools = [""], []
        self.usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "cost": 0.0}
        self.error, self.task, self.created, self.started = None, None, int(time.time()), False
        self.tab = None  # the nanocode tab (chat state) it runs in
        self.asked_before = None  # how many messages the chat had from the user before this turn

    @property
    def text(self):
        return "\n\n".join(t.strip() for t in self.texts if t.strip())

    @property
    def done(self):
        return self.status in ("completed", "failed", "cancelled")

    def emit(self, kind, data):
        if kind == "delta":
            self.texts[-1] += data["text"]
        elif kind == "text_end":
            self.texts.append("")
            return
        elif kind == "tool.started":
            self.tools.append({**data, "output": None, "is_error": False})
            self.texts.append("")
        elif kind == "tool.completed":
            for t in self.tools:
                if t["id"] == data["id"]:
                    t.update(output=data["output"], is_error=data["is_error"])
        elif kind == "usage":
            self.usage["input_tokens"] += data["input"]
            self.usage["output_tokens"] += data["output"]
            self.usage["total_tokens"] = self.usage["input_tokens"] + self.usage["output_tokens"]
            self.usage["cost"] += data["cost"]
        event = {"event": kind, "run_id": self.id, "time": time.time(), **data}
        self.events.append(event)
        for queue in self.listeners:
            queue.put_nowait(event)

    def finish(self, status, error=None):
        self.status, self.error = status, error
        self.emit(f"run.{status}", {"session_id": self.session_id, "output": self.text, "usage": self.usage,
                                    **({"error": error} if error else {})})
        for queue in self.listeners:
            queue.put_nowait(None)

    async def follow(self):
        """Every event so far, then the new ones as they happen, until the run ends."""
        queue = asyncio.Queue()
        backlog = list(self.events)
        if not self.done:
            self.listeners.append(queue)
        try:
            for event in backlog:
                yield event
            while not self.done or not queue.empty():
                event = await queue.get()
                if event is None:
                    break
                yield event
        finally:
            if queue in self.listeners:
                self.listeners.remove(queue)

    def info(self):
        return {"object": "nanocode.run", "run_id": self.id, "status": self.status, "session_id": self.session_id,
                "model": nc.st.model, "created": self.created, "output": self.text, "usage": self.usage,
                "error": self.error}


class ApiServer:
    def __init__(self, key):
        global remote
        if remote is None:
            try:
                from nanokit import remote
            except ImportError:           # an older install without it: the key is the only way in
                remote = None
        self.key = key
        nc.st.email_in_page = True   # the model's email_send waits in the chat for the user's Send (nanokit/email.py)
        self.lock = asyncio.Lock()   # held while the provider changes: no turn starts meanwhile
        # Each chat runs in a tab of its own (nanocode's per-chat state, as the terminal's tabs), so several chats
        # can be answered at once. One turn at a time per chat: its lock.
        self.chats = {}              # session id -> nanocode Tab, the most recently used last
        self.temporary_ids = set()   # temporary chats: only in memory (their tab), never listed or saved
        self.chat_locks = {}         # session id -> asyncio.Lock ("" for commands not about a chat)
        self.runs = {}
        self.responses, self.conversations = self.load()
        self.tunnel = remote.Tunnel() if remote is not None else None
        self.port = None             # where it listens (a tunnel points there)
        try:                         # widget links are signed with the key: they last as long as it does
            from nanokit import widgets
            widgets.SECRET = hashlib.sha256(b"widgets:" + key.encode()).digest()
        except ImportError:
            pass
        try:                         # chats sending each other messages (the chats tool) go through this server
            from nanokit import crosschat
            crosschat.BRIDGE = self.chat_message
            crosschat.running_chats = lambda: {r.session_id for r in self.runs.values() if not r.done and not r.command}
        except ImportError:
            pass

    # Stored responses (previous_response_id) survive restarts: .nanocode/api.json in the project
    def store_path(self):
        return nc.project_dir() / "api.json"

    def load(self):
        try:
            data = json.loads(self.store_path().read_text(encoding="utf-8"))
            return dict(data.get("responses") or {}), dict(data.get("conversations") or {})
        except (OSError, json.JSONDecodeError):
            return {}, {}

    def save(self):
        while len(self.responses) > API_MAX_STORED:
            self.responses.pop(next(iter(self.responses)))
        try:
            nc.ensure_project_dir()
            tmp = self.store_path().with_suffix(".tmp")
            tmp.write_text(json.dumps({"responses": self.responses, "conversations": self.conversations}),
                           encoding="utf-8")
            tmp.replace(self.store_path())
        except OSError as e:
            nc.log_error(e)

    # --- running turns ---

    def start(self, prompt, session_id=None, instructions=None, images=None, command=False, confirmed=False,
              mode=None, temporary=False):
        if sum(r.status == "queued" for r in self.runs.values()) >= API_MAX_QUEUED:
            raise ApiError(429, f"{API_MAX_QUEUED} turns are already waiting; try again later", "rate_limit_error")
        run = ApiRun(prompt, session_id, images, command, confirmed, mode, temporary)
        self.runs[run.id] = run
        while len(self.runs) > 200:  # forget the oldest finished runs
            old = next((r for r in self.runs.values() if r.done), None)
            if old is None:
                break
            self.runs.pop(old.id)
        run.task = asyncio.ensure_future(self.execute(run, instructions))
        return run

    async def execute(self, run, instructions):
        # Listing commands (/memory, /stats...) only print, so they don't wait for a reply that's running.
        lock_free = run.command and run.prompt.strip() in LOCK_FREE_COMMANDS
        home = nc.st.active_tab                  # the server's own tab: commands that aren't about a chat
        try:
            async with self.lock:                # a provider switch under way finishes first
                pass
            if lock_free:
                lock = contextlib.nullcontext()
            elif run.command and not run.session_id:
                lock = self.chat_locks.setdefault("", asyncio.Lock())
            else:
                run.session_id = run.session_id or nc.make_session_id()
                lock = self.chat_locks.setdefault(run.session_id, asyncio.Lock())
            async with lock:
                if lock_free:
                    tab = self.chats.get(run.session_id) or home
                elif run.command and not run.session_id:
                    tab = home
                else:
                    tab = await self.chat_tab(run.session_id)
                run.tab = tab
                tab_token = nc.CURRENT_TAB.set(tab)
                try:
                    await self.run_in_tab(run, instructions, tab, home, lock_free)
                finally:
                    nc.CURRENT_TAB.reset(tab_token)
            run.finish("completed")
        except asyncio.CancelledError:
            if run.tab is not None:
                with nc.for_tab(run.tab):
                    nc.stream_end()
            run.finish("cancelled")
        except Exception as e:
            nc.log_error(e)
            run.finish("failed", str(e))

    async def run_in_tab(self, run, instructions, tab, home, lock_free):
        run.status, run.started = "running", True
        if tab is not home and not lock_free:
            await sync_model(home.model)          # the model is the server's, whichever chat it answers
        if run.mode and not lock_free:
            from nanokit import modes
            modes.set_mode(run.mode)
        if run.temporary and not run.command:
            if not nc.st.session.get("temporary") and (nc.st.session.get("title") or nc.st.messages):
                raise ValueError("a saved chat can't become temporary: start a new one")
            nc.st.session["temporary"] = True          # for as long as it's open; it's gone when it's closed
        if nc.st.session.get("temporary"):
            self.temporary_ids.add(nc.st.session["id"])
        run.session_id = nc.st.session["id"]
        if not run.command:   # a Claude chat's transcript is written as the turn runs: its history stops here
            run.asked_before = await asyncio.to_thread(user_turns_saved, run.session_id)
        run.emit("run.started", {"session_id": run.session_id, "model": nc.st.model})
        text = run.prompt if not instructions else \
            f"Extra instructions from the app calling nanocode's API:\n{instructions}\n\n---\n\n{run.prompt}"
        token = nc.EVENTS.set(run.emit)
        if not lock_free:
            nc.st.task, nc.st.task_started = run.task, time.time()   # this chat is busy (e.g. for /delete)
            tab.events = run.emit        # for tools Claude Code calls from its own connection (see nc.emit)
        try:
            nc.st.last_error = None
            nc.out(f"{nc.DIM}API {run.id} · session {run.session_id}{nc.RESET}")
            if run.command:
                tokens = nc.COMMAND_OUTPUT.set(True), nc.CONFIRMED.set(run.confirmed)
                try:
                    await nc.run_input(run.prompt)
                finally:
                    nc.COMMAND_OUTPUT.reset(tokens[0])
                    nc.CONFIRMED.reset(tokens[1])
                run.session_id = nc.st.session["id"]
                if tab is not home and tab.model != home.model:   # /model in a chat: the server's model now
                    home.model = tab.model
            else:
                images = [nc.save_image(data, mime) for mime, data in run.images]
                display = run.prompt + (f"\n[{len(images)} image{'s' * (len(images) > 1)}]" if images else "")
                await nc.send(nc.expand_mentions(text, images), display=display, images=images)
        finally:
            nc.EVENTS.reset(token)
            if not lock_free:
                nc.st.task = None
                tab.events = None
                nc.stream_end()

    async def chat_tab(self, session_id):
        """The tab a chat runs in: opened (a saved chat) or made (a new one) the first time it's used."""
        tab = self.chats.pop(session_id, None)
        if tab is None or tab not in nc.st.tabs:
            tab = nc.Tab(model=nc.st.active_tab.model)
            nc.st.tabs.append(tab)
            try:
                with nc.for_tab(tab):
                    await api_open_chat(session_id)
            except BaseException:
                nc.st.tabs.remove(tab)
                raise
        self.chats[session_id] = tab
        await self.close_idle_chats()
        return tab

    async def chat_message(self, target, text, wait, sender_id, sender_title):
        """The chats tool's send: into the running reply of `target`, or a new reply there (a new chat for 'new'),
        waited for when asked. A chat that's answering is never waited on, so two chats can't wait on each other."""
        from nanokit import crosschat
        if target != "new":
            if not SESSION_ID_RE.match(target):
                raise nc.ToolError("that isn't a chat id")
            if target not in self.chats and target not in self.temporary_ids:
                try:
                    await asyncio.to_thread(read_session_file, target)
                except ApiError:
                    raise nc.ToolError(f"no chat {target!r} in this folder") from None
            if target in self.temporary_ids:
                raise nc.ToolError("that's a temporary chat: it can't get messages from other chats")
        note = f"A message from the chat “{sender_title or 'untitled'}” (id {sender_id}), sent by its model:\n\n{text}"
        running = next((r for r in self.runs.values() if r.session_id == target and not r.done and not r.command
                        and r.started and r.tab is not None), None)
        if running is not None and nc.st.backend != "sdk":
            running.tab.steer.append(note)
            return {"id": target, "status": "steered"}
        run = self.start(note, nc.make_session_id() if target == "new" else target)
        if not wait or running is not None:
            return {"id": run.session_id, "status": "started", "run_id": run.id}
        try:
            await asyncio.wait_for(asyncio.shield(run.task), timeout=crosschat.WAIT_SECONDS)
        except asyncio.TimeoutError:
            return {"id": run.session_id, "status": "timeout", "run_id": run.id}
        if run.status != "completed":
            return {"id": run.session_id, "status": "failed", "error": run.error or run.status}
        return {"id": run.session_id, "status": "replied", "reply": run.text}

    def chat_busy(self, session_id):
        lock = self.chat_locks.get(session_id)
        return (lock is not None and lock.locked()) or \
            any(r.session_id == session_id and not r.done for r in self.runs.values())

    async def close_chat(self, session_id, save=True):
        """Closes a chat's tab (saved first; its Claude connection ends). It's opened again when it's used."""
        tab = self.chats.pop(session_id, None)
        self.chat_locks.pop(session_id, None)
        self.temporary_ids.discard(session_id)
        if tab is None:
            return
        if (tab.session or {}).get("temporary"):       # gone for good: Claude Code's own copy too
            sdk_id = tab.session.get("sdk_session_id")
            path = nc.claude_transcript(sdk_id) if sdk_id else None
            if path:
                with contextlib.suppress(OSError):
                    path.unlink()
        if tab in nc.st.tabs:
            nc.st.tabs.remove(tab)
        with nc.for_tab(tab):
            if save:
                nc.save_session()
            if tab.client:
                try:
                    await tab.client.disconnect()
                except Exception as e:
                    nc.log_error(e)
                tab.client = None

    async def close_idle_chats(self, keep=API_OPEN_CHATS):
        """Keeps at most `keep` chats open: the ones used least recently that aren't answering are closed."""
        for session_id in list(self.chats):
            if len(self.chats) <= keep:
                break
            temporary = session_id in self.temporary_ids     # closing one ends it: the newest few stay open
            if not self.chat_busy(session_id) and (not temporary or len(self.temporary_ids) > keep):
                await self.close_chat(session_id)

    async def stop(self, run):
        if run.done:
            return
        tab = run.tab
        if run.started and tab is not None and nc.st.backend == "sdk" and tab.client:
            try:
                await tab.client.interrupt()
                return
            except Exception as e:
                nc.log_error(e)
        run.task.cancel()

    # --- HTTP ---

    async def stop_on_disconnect(self, reader, run):
        """A client that gives up (closes the connection, or times out and retries) shouldn't leave its turn
        running: its edits and commands would happen twice."""
        try:
            while await reader.read(65536):
                pass
        except (ConnectionError, OSError):
            pass
        if not run.done:
            nc.out(f"{nc.DIM}API {run.id}: the client disconnected; stopping it{nc.RESET}")
            await self.stop(run)

    async def streaming(self, reader, run, stream):
        watcher = asyncio.ensure_future(self.stop_on_disconnect(reader, run)) if reader else None
        try:
            await stream
        except (ConnectionError, OSError):
            await self.stop(run)                     # the client went away mid-stream
            raise
        finally:
            if watcher:
                watcher.cancel()

    async def wait_for_run(self, reader, run):
        watcher = asyncio.ensure_future(self.stop_on_disconnect(reader, run))
        try:
            await asyncio.shield(run.task)
        finally:
            watcher.cancel()

    async def handle(self, reader, writer):
        try:
            method, path, headers, body = await read_http_request(reader)
            peer = writer.get_extra_info("peername")
            headers[":peer"] = peer[0] if isinstance(peer, tuple) else ""   # no header can be called that
            await self.route(method, path, headers, body, writer, reader)
        except ApiError as e:
            await write_json(writer, e.status, {"error": {"message": str(e), "type": e.code}})
        except (ConnectionError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            pass
        except Exception as e:
            nc.log_error(e)
            try:
                await write_json(writer, 500, {"error": {"message": str(e), "type": "server_error"}})
            except ConnectionError:
                pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except (ConnectionError, OSError):
                pass

    def check_auth(self, headers):
        sent = headers.get("authorization", "")
        token = sent[7:].strip() if sent.lower().startswith("bearer ") else ""
        if token and hmac.compare_digest(token, self.key):
            return None
        device = remote.device_for(token) if token and remote is not None else None
        if device:
            return device
        raise ApiError(401, "missing or wrong API key (send: Authorization: Bearer <key>)", "authentication_error")

    async def route(self, method, path, headers, body, writer, reader=None):
        path, _, query = path.partition("?")
        path = path.rstrip("/") or "/"
        query = dict(urllib.parse.parse_qsl(query))
        if path in ("/health", "/v1/health"):
            # "installed": the version on disk (after nanocode update, before this server is restarted it differs)
            return await write_json(writer, 200, {"status": "ok", "version": nc.__version__, "installed": installed_version(),
                                                  "login": remote is not None and remote.password_set()})
        if method == "POST" and path == "/v1/login":     # a password for a device token (Settings → Remote)
            return await self.login(headers, body, writer)
        if method == "POST" and path == "/v1/join":      # an invite link's code and a name for a device token
            if remote is None:
                raise ApiError(404, "joining needs nanokit/remote.py: nanocode update", "not_found")
            data = parse_json(body)
            try:
                joined = await asyncio.to_thread(remote.join, data.get("code"), data.get("name"), client_address(headers))
            except remote.RemoteError as e:
                raise ApiError(e.status, str(e), "authentication_error" if e.status in (401, 429) else "invalid_request_error") from None
            return await write_json(writer, 200, joined)
        if method == "GET" and path.startswith("/p/"):   # a plugin's panel: its signed link is the key, to it only
            from nanokit import plugins, widgets
            bits = path.split("/")[2:]
            ok = len(bits) >= 2 and hmac.compare_digest(bits[1], widgets.token("plugin:" + bits[0], 0))
            html = await plugins.panel_page(bits[0]) if ok else None
            if html is None:
                raise ApiError(404, "no such panel", "not_found")
            data = html.encode()
            writer.write(http_head(200, "text/html; charset=utf-8", {"Content-Security-Policy": widgets.CSP,
                                                                     "Cache-Control": "no-store"}, len(data)) + data)
            return await writer.drain()
        if method == "GET" and path.startswith("/a/"):   # an app's page: its signed link is the key, to it only
            from nanokit import apps, widgets
            bits = path.split("/")[2:]
            html = await asyncio.to_thread(apps.page, bits[0], bits[1]) if len(bits) >= 2 else None
            if html is None:
                raise ApiError(404, "no such app", "not_found")
            data = html.encode()
            writer.write(http_head(200, "text/html; charset=utf-8", {"Content-Security-Policy": widgets.CSP,
                                                                     "Cache-Control": "no-store"}, len(data)) + data)
            return await writer.drain()
        if method == "GET" and path.startswith("/w/"):   # a widget's page: its signed link is the key, to it only
            from nanokit import widgets
            bits = path.split("/")[2:]
            html = await asyncio.to_thread(widgets.page, *bits) if len(bits) == 3 else None
            if html is None:
                raise ApiError(404, "no such widget", "not_found")
            data = html.encode()
            writer.write(http_head(200, "text/html; charset=utf-8", {"Content-Security-Policy": widgets.CSP,
                                                                     "Cache-Control": "private, max-age=3600"}, len(data)) + data)
            return await writer.drain()
        if path.startswith("/n/"):                # a shared note: its secret link is the key, to that note only
            return await self.shared_note(method, path.split("/")[2:], body, writer)
        page = web_page(path) if method == "GET" else None
        if page:                                 # the browser chat page (nanokit/web): no data in it, so no key
            content_type, body, extra = page
            writer.write(http_head(200, content_type, extra, len(body)) + body)
            return await writer.drain()
        who = self.check_auth(headers)          # None: the API key; else the device that signed in with the password
        parts = path.strip("/").split("/")
        role = remote.role_of(who) if who and remote is not None else "owner"
        if role != "owner":
            people_gate(role, method, parts, who)
        if method == "GET" and path == "/v1/me":
            return await write_json(writer, 200, {"role": role, "name": who.get("name") if who and role != "owner" else None,
                                                  "device": who["id"] if who else None})
        if method == "GET" and path == "/v1/models":
            return await write_json(writer, 200, {"object": "list", "data": [
                {"id": "nanocode", "object": "model", "created": int(time.time()), "owned_by": "nanocode",
                 "backend_model": nc.st.model, "provider": nc.st.provider}]})
        if method == "GET" and path == "/v1/capabilities":
            return await write_json(writer, 200, api_capabilities())
        if method == "GET" and path == "/v1/skills":
            return await write_json(writer, 200, [{"name": n, "description": s["description"]}
                                                  for n, s in nc.list_skills().items()])
        if method == "GET" and path == "/v1/tools":
            return await write_json(writer, 200, [{"name": t["name"], "description": t["description"],
                                                   "read_only": nc.tool_is_read_only(t)} for t in nc.active_tools()])
        if method == "GET" and path == "/v1/sessions":
            chats = await asyncio.to_thread(nc.list_sessions, 200)    # reads up to 200 files: not on the loop
            answering = {r.session_id: r for r in self.runs.values() if not r.done and not r.command and r.session_id}
            pins = pinned_ids()
            listed = [{"id": c["id"], "title": c.get("title"), "created": c.get("created"), "updated": c.get("updated"),
                       "model": c.get("model"), "running": c["id"] in answering,
                       **({"pinned": True} if c["id"] in pins else {})} for c in chats]
            saved = {c["id"] for c in listed}
            new = [{"id": sid, "title": ((r.tab.session.get("title") if r.tab else None) or r.prompt[:60].strip()),
                    "created": r.created, "updated": r.created, "model": nc.st.model, "running": True}
                   for sid, r in answering.items() if sid not in saved and sid not in self.temporary_ids and not r.temporary]     # a new chat's first reply: no file yet
            return await write_json(writer, 200, {"object": "list", "data": new + listed})
        if method == "GET" and parts[:2] == ["v1", "sessions"] and len(parts) == 3:
            return await write_json(writer, 200, await self.session_with_run(parts[2]))
        if method == "GET" and parts[:2] == ["v1", "sessions"] and parts[3:] == ["context"]:
            session_id = api_session_id(parts[2])
            tab = self.chats.get(session_id)
            return await write_json(writer, 200, await asyncio.to_thread(api_context, session_id, tab))
        if method == "GET" and parts[:2] == ["v1", "sessions"] and len(parts) in (4, 5) and parts[3] == "agents":
            session_id = api_session_id(parts[2])
            tab = self.chats.get(session_id)
            if tab is not None and tab.agents:
                agents = list(tab.agents)
            else:
                try:
                    agents = (await asyncio.to_thread(read_session_file, session_id)).get("agents") or []
                except ApiError:
                    agents = []
            if len(parts) == 4:
                return await write_json(writer, 200, {"object": "list", "data": [nc.agent_summary(a) for a in agents]})
            found = next((a for a in agents if a.get("id") == parts[4] or a.get("call_id") == parts[4]), None)
            if found is None:
                raise ApiError(404, "no such sub-agent in this chat", "not_found")
            return await write_json(writer, 200, nc.saved_agent(found))
        if method == "GET" and parts[:2] == ["v1", "sessions"] and parts[3:] == ["info"]:
            session_id = api_session_id(parts[2])
            return await write_json(writer, 200, await asyncio.to_thread(
                api_session_info, session_id, self.chats.get(session_id),
                any(r.session_id == session_id and not r.done and not r.command for r in self.runs.values())))
        if parts[:2] in (["v1", "machines"], ["v1", "terminals"]):
            return await self.machines(method, parts[1], parts[2:], query, body, writer, reader)
        if parts[:2] == ["v1", "plugins"]:
            return await self.plugins(method, parts[2:], body, writer, role)
        if parts[:2] == ["v1", "apps"]:
            return await self.apps(method, parts[2:], body, writer)
        if parts[:2] == ["v1", "backups"]:
            from nanokit import backups
            try:
                if len(parts) == 2 and method == "GET":
                    return await write_json(writer, 200, {"object": "list", "data": await asyncio.to_thread(backups.listing),
                                                          "folder": nc.tilde(backups.folder()), **backups.settings()})
                if len(parts) == 2 and method == "POST":
                    return await write_json(writer, 200, await asyncio.to_thread(backups.make, parse_json(body).get("note") or "by hand"))
                if len(parts) == 3 and method == "GET":
                    data = await asyncio.to_thread(backups.find(parts[2]).read_bytes)
                    writer.write(http_head(200, "application/zip", {"Content-Disposition": f'attachment; filename="{parts[2]}"',
                                                                    "Cache-Control": "no-store"}, len(data)) + data)
                    return await writer.drain()
                if len(parts) == 3 and method == "DELETE":
                    await asyncio.to_thread(backups.remove, parts[2])
                    return await write_json(writer, 200, {"name": parts[2], "deleted": True})
                if parts[3:] == ["restore"] and method == "POST":
                    if who is not None:
                        raise ApiError(403, "only the computer running nanocode puts a backup back", "forbidden")
                    return await write_json(writer, 200, await asyncio.to_thread(backups.restore, parts[2]))
            except KeyError:
                raise ApiError(404, "no such backup", "not_found") from None
        if parts[:2] == ["v1", "vault"]:            # secrets: names and notes out, values only in
            from nanokit import vault
            try:
                if len(parts) == 2 and method == "GET":
                    return await write_json(writer, 200, {"object": "list", "data": await asyncio.to_thread(vault.listing), "backend": vault.backend()})
                if len(parts) == 2 and method == "POST":
                    data = parse_json(body)
                    return await write_json(writer, 200, await asyncio.to_thread(vault.put, data.get("name"), data.get("value"), data.get("note")))
                if len(parts) == 3 and method == "DELETE":
                    await asyncio.to_thread(vault.remove, parts[2])
                    return await write_json(writer, 200, {"name": parts[2], "deleted": True})
            except KeyError:
                raise ApiError(404, "no such secret", "not_found") from None
            except vault.VaultError as e:
                raise ApiError(400, str(e)) from None
        if parts[:2] == ["v1", "canvas"]:
            return await self.canvas(method, parts[2:], body, writer)
        if parts[:2] == ["v1", "documents"]:
            return await self.documents(method, parts[2:], body, writer)
        if method == "GET" and parts[:2] == ["v1", "widgets"] and len(parts) == 3:
            from nanokit import widgets
            m = await asyncio.to_thread(widgets.meta, parts[2])
            if m is None:
                raise ApiError(404, "no such widget", "not_found")
            return await write_json(writer, 200, widgets.public(m))
        if method == "GET" and path == "/v1/ports":
            from nanokit import ports
            try:
                return await write_json(writer, 200, {"object": "list", "data": await asyncio.to_thread(ports.listening, getattr(self, "port", None))})
            except RuntimeError as e:
                raise ApiError(400, str(e)) from None
        if method == "POST" and parts[:2] == ["v1", "sessions"] and parts[3:] == ["pin"]:
            session_id = api_session_id(parts[2])
            return await write_json(writer, 200, {"id": session_id, "pinned": set_pinned(session_id, bool(parse_json(body).get("pinned", True)))})
        if method == "POST" and parts[:2] == ["v1", "sessions"] and parts[3:] == ["rename"]:
            return await write_json(writer, 200, await self.rename(api_session_id(parts[2]), parse_json(body).get("title")))
        if parts[:2] == ["v1", "cookbook"]:
            return await self.cookbook(method, [urllib.parse.unquote(x) for x in parts[2:]], query, body, writer)
        if parts[:2] == ["v1", "email"]:
            return await self.email(method, [urllib.parse.unquote(x) for x in parts[2:]], query, body, writer)
        if method == "GET" and path == "/v1/changes":
            from nanokit import changes
            try:
                return await write_json(writer, 200, await asyncio.to_thread(changes.changes, query.get("base") or None))
            except changes.ChangesError as e:
                raise ApiError(400, str(e)) from None
        if parts[:2] == ["v1", "inbox"]:
            return await self.inbox(method, parts[2:], body, writer)
        if method == "GET" and path == "/v1/mentions":
            from nanokit import mentions
            return await write_json(writer, 200, {"object": "list",
                                                  "data": await asyncio.to_thread(mentions.suggest, query.get("q", ""))})
        if parts[:2] == ["v1", "remote"]:
            return await self.remote(method, parts[2:], who, body, writer)
        if method == "POST" and path == "/v1/log":
            # An error in the web app (or another client): into nanocode's error log, so it can be found and
            # reported (nanocode doctor, bug reports). Text only, cut short; read-only servers take it too.
            data = parse_json(body)
            fields = {k: str(data.get(k) or "")[:limit] for k, limit in
                      (("message", 2000), ("stack", 6000), ("where", 500), ("version", 40), ("agent", 300))}
            if not fields["message"]:
                raise ApiError(400, 'send {"message": "..."}')
            await asyncio.to_thread(nc.log_text, "web app error: " + fields["message"],
                                    "\n".join(f"{k}: {v}" for k, v in fields.items() if v and k != "message"))
            return await write_json(writer, 200, {"object": "log", "logged": True})
        if method == "POST" and path == "/v1/context":
            if not nc.st.auto_approve:
                raise ApiError(400, "this changes the server's settings, and this API is read-only "
                                    '(set "api": {"permissions": "auto"} to allow it)')
            data = parse_json(body)
            if not isinstance(data.get("auto_compact"), bool):
                raise ApiError(400, 'send {"auto_compact": true} or {"auto_compact": false}')
            if data["auto_compact"]:
                nc.st.config.pop("auto_compact", None)
            else:
                nc.st.config["auto_compact"] = False
            nc.save_config()
            return await write_json(writer, 200, {"object": "nanocode.context_settings", "auto_compact": data["auto_compact"]})
        if method == "DELETE" and parts[:2] == ["v1", "sessions"] and len(parts) == 3:
            sid = api_session_id(parts[2])
            temporary = sid in self.temporary_ids            # only in memory: ending it is deleting it
            deleted = await self.delete_sessions([sid])
            if temporary:
                deleted = [sid]
            if not deleted:
                raise ApiError(404, f"no saved session '{parts[2]}'", "not_found")
            return await write_json(writer, 200, {"object": "list", "deleted": deleted})
        if method == "POST" and path == "/v1/sessions/delete":
            data = parse_json(body)
            if data.get("all") is True:
                ids = [c["id"] for c in await asyncio.to_thread(nc.list_sessions, 100_000)]
            elif isinstance(data.get("ids"), list):
                ids = [api_session_id(i) for i in data["ids"]]
            else:
                raise ApiError(400, 'send {"ids": [...]} or {"all": true}')
            return await write_json(writer, 200, {"object": "list", "deleted": await self.delete_sessions(ids)})
        if method == "GET" and parts[:2] == ["v1", "sessions"] and parts[3:] == ["export"]:
            return await write_json(writer, 200, api_export(parts[2], query.get("format", "md")))
        if method == "POST" and parts[:2] == ["v1", "sessions"] and parts[3:] == ["fork"]:
            data = parse_json(body) if body else {}
            cut = {k: data[k] for k in ("before", "through") if isinstance(data.get(k), int) and not isinstance(data[k], bool) and data[k] >= 0}
            async with self.chat_locks.setdefault(parts[2], asyncio.Lock()):   # not while a turn writes that chat
                fork = api_fork(parts[2], **cut)
            return await write_json(writer, 200, fork)
        if method == "GET" and parts[:2] == ["v1", "files"] and len(parts) == 3:
            return await self.send_outbox_file(parts[2], writer)
        if method == "GET" and parts[:2] == ["v1", "images"] and len(parts) == 3:
            return await self.send_saved_file("images", parts[2], writer)
        if method == "GET" and parts[:2] == ["v1", "uploads"] and len(parts) == 3:
            return await self.send_saved_file("uploads", urllib.parse.unquote(parts[2]), writer)
        if method == "POST" and parts[:2] == ["v1", "sessions"] and parts[3:] == ["remove"]:
            data = parse_json(body)
            if not isinstance(data.get("message"), int) or isinstance(data.get("message"), bool) or data["message"] < 0:
                raise ApiError(400, 'send {"message": <n>} (your messages counted from 0), and "following": true to '
                                    "remove everything after it too")
            return await write_json(writer, 200, await self.remove_message(
                api_session_id(parts[2]), data["message"], data.get("following") is True, data.get("keep_reply") is True))
        if method == "POST" and parts[:2] == ["v1", "sessions"] and parts[3:] == ["edit-reply"]:
            data = parse_json(body)
            numbers = [data.get(k) for k in ("message", "part")]
            if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in numbers) or not isinstance(data.get("text"), str):
                raise ApiError(400, 'send {"message": <n>, "part": <n>, "text": "..."}: your message n (from 0), its reply '
                                    "number part (from 0: a reply in steps has several), and the new text")
            if len(data["text"]) > 500_000:
                raise ApiError(400, "that's too long for a reply")
            return await write_json(writer, 200, await self.edit_reply(api_session_id(parts[2]), *numbers, data["text"]))
        if method == "GET" and path == "/v1/search":
            return await write_json(writer, 200, await api_search(query.get("q", "")))
        if method == "GET" and path == "/v1/workspace":
            return await write_json(writer, 200, api_workspace())
        if method == "GET" and path == "/v1/providers":
            return await write_json(writer, 200, await api_providers())
        if method == "POST" and path == "/v1/provider":
            data = parse_json(body)
            name = str(data.get("provider") or "").strip().lower()
            if name not in nc.PROVIDERS:
                raise ApiError(400, f"unknown provider '{name}' (choose: {', '.join(nc.PROVIDERS)})")
            if not nc.st.auto_approve:
                raise ApiError(400, "switching the provider changes the server, and this API is read-only "
                                    '(set "api": {"permissions": "auto"} to allow it)')
            if any(not r.done for r in self.runs.values()):
                raise ApiError(409, "a reply is being written: wait for it, or stop it, before switching providers",
                               "conflict")
            async with self.lock:                    # no turn runs meanwhile (one may have started since the check)
                if any(not r.done for r in self.runs.values()):
                    raise ApiError(409, "a reply is being written: wait for it, or stop it, before switching providers",
                                   "conflict")
                for session_id in list(self.chats):   # saved on the old provider; converted when opened again
                    await self.close_chat(session_id)
                switched = await api_switch_provider(name, str(data.get("model") or "").strip() or None)
            return await write_json(writer, 200, switched)
        if parts[:2] == ["v1", "providers"] and (
                (method == "POST" and len(parts) in (2, 3)) or (method == "DELETE" and len(parts) == 3)):
            if not nc.st.auto_approve:
                raise ApiError(400, "provider settings change the server, and this API is read-only "
                                    '(set "api": {"permissions": "auto"} to allow it)')
            data = parse_json(body) if method == "POST" else {}
            if not isinstance(data, dict):
                raise ApiError(400, "send a JSON object")
            if len(parts) == 3 and parts[2] == nc.st.provider and any(not r.done for r in self.runs.values()):
                raise ApiError(409, "a reply is being written with this provider: wait for it, or stop it", "conflict")
            if len(parts) == 2:                      # POST /v1/providers: add one
                result = await api_edit_provider(data.get("id") or data.get("name"), data, create=True)
            else:
                result = await api_edit_provider(parts[2], data, remove=method == "DELETE")
            return await write_json(writer, 200, result)
        if parts[:2] == ["v1", "notebooks"]:
            return await self.notebooks(method, [urllib.parse.unquote(x) for x in parts[2:]], query, body, writer)
        if parts[:3] == ["v1", "notes", "files"] and method == "GET" and len(parts) == 4:
            return await self.send_note_file(parts[3], writer)
        if parts[:2] == ["v1", "notes"]:
            return await write_json(writer, 200, await api_notes(method, parts[2:], query, body))
        if method == "POST" and path == "/v1/chat/completions":
            return await self.chat_completions(parse_json(body), headers, writer, reader)
        if method == "POST" and path == "/v1/responses":
            return await self.create_response(parse_json(body), writer, reader)
        if parts[:2] == ["v1", "responses"] and len(parts) == 3:
            stored = self.responses.get(parts[2])
            if stored is None:
                raise ApiError(404, f"no stored response '{parts[2]}'", "not_found")
            if method == "GET":
                return await write_json(writer, 200, stored["response"])
            if method == "DELETE":
                self.responses.pop(parts[2])
                self.save()
                return await write_json(writer, 200, {"id": parts[2], "object": "response", "deleted": True})
        if method == "POST" and path == "/v1/runs":
            data = parse_json(body)
            session_id = api_session_id(data.get("session_id") or data.get("conversation"))
            mode = data.get("mode")
            if mode not in (None, "plan", "build"):
                raise ApiError(400, "mode is plan or build")
            if data.get("command"):                  # a slash command, like typing it in the terminal
                text = web_command(data.get("input"), True if role != "owner" else None)
                run = self.start(text, session_id, command=True, confirmed=bool(data.get("confirmed")), mode=mode)
                return await write_json(writer, 202, {"run_id": run.id, "status": "started"})
            prompt, history, instructions, images = api_prompt(data.get("input"), data.get("instructions"))
            run = self.start(api_with_history(prompt, history), session_id, instructions, images, mode=mode,
                             temporary=data.get("temporary") is True)
            return await write_json(writer, 202, {"run_id": run.id, "status": "started"})
        if parts[:2] == ["v1", "runs"] and len(parts) >= 3:
            run = self.runs.get(parts[2])
            if run is None:
                raise ApiError(404, f"no run '{parts[2]}'", "not_found")
            if method == "GET" and len(parts) == 3:
                return await write_json(writer, 200, run.info())
            if method == "GET" and parts[3:] == ["events"]:
                # ?after=N skips the events a client already has (it reconnects after a dropped connection).
                after = query.get("after", "0")
                after = int(after) if after.isdigit() else 0
                await start_sse(writer)
                await stream_run(writer, run, after)
                return
            if method == "POST" and parts[3:] == ["stop"]:
                await self.stop(run)
                return await write_json(writer, 200, {"run_id": run.id, "status": "stopping"})
            if method == "POST" and parts[3:] == ["steer"]:
                # A message into the running turn: the model gets it at its next step (after the tools it's
                # running now). Not on the Claude subscription (Claude Code keeps its own turn): queue it there.
                text = str(parse_json(body).get("text") or "").strip()
                if not text:
                    raise ApiError(400, "nothing to send: give {\"text\": \"...\"}")
                if run.done or run.command or run.tab is None or not run.started:
                    raise ApiError(409, "that reply isn't running any more: send it as a new message", "conflict")
                if nc.st.backend == "sdk":
                    raise ApiError(409, "steering isn't possible on the Claude subscription: queue it instead", "conflict")
                run.tab.steer.append(text[:100_000])
                return await write_json(writer, 200, {"run_id": run.id, "status": "steered"})
        raise ApiError(404, f"{method} {path} isn't an endpoint (GET /v1/capabilities lists them)", "not_found")

    async def send_outbox_file(self, file_id, writer):
        """A file the model sent the user (send_file): its bytes, shown inline when it's a picture."""
        from nanokit import outbox
        found = outbox.find(file_id)
        if found is None:
            raise ApiError(404, f"no sent file '{file_id}'", "not_found")
        path, name, mime = found
        data = await asyncio.to_thread(path.read_bytes)
        quoted = urllib.parse.quote(name)
        disposition = "inline" if mime.startswith("image/") else "attachment"
        writer.write(http_head(200, mime, {"Content-Disposition": f"{disposition}; filename*=UTF-8''{quoted}",
                                           "Cache-Control": "private, max-age=86400"}, len(data)) + data)
        await writer.drain()

    async def send_saved_file(self, folder, name, writer):
        """An image sent with a message (.nanocode/images) or a file attached to one (.nanocode/uploads, a long paste
        too), for the page to show again. Only those two folders, by file name."""
        name = os.path.basename(str(name or ""))
        path = nc.project_dir() / folder / name
        if not name or name.startswith(".") or not path.is_file():
            raise ApiError(404, f"no {folder[:-1]} '{name}'", "not_found")
        data = await asyncio.to_thread(path.read_bytes)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if mime.startswith("text/") or (b"\0" not in data[:8192] and not mime.startswith(("image/", "application/pdf", "application/zip"))):
            try:
                data.decode("utf-8")
                mime = "text/plain; charset=utf-8"
            except UnicodeDecodeError:
                pass
        quoted = urllib.parse.quote(name)
        writer.write(http_head(200, mime, {"Content-Disposition": f"inline; filename*=UTF-8''{quoted}",
                                           "Cache-Control": "private, max-age=86400",
                                           "X-Content-Type-Options": "nosniff"}, len(data)) + data)
        await writer.drain()

    async def remove_message(self, session_id, k, following, keep_reply=False):
        """Removes your message number k (counted from 0) and its reply, or with `following` everything from it on
        (an edit: the new text is sent next). On the Claude subscription, Claude Code's conversation can't be changed,
        so the chat goes on in a new one that gets the chat as it is now with the next message."""
        if self.chat_busy(session_id):
            raise ApiError(409, "a reply is being written in that chat: wait for it, or stop it", "conflict")
        read_session_file(session_id)                # 404 for a chat that isn't saved
        async with self.chat_locks.setdefault(session_id, asyncio.Lock()):
            tab = await self.chat_tab(session_id)
            with nc.for_tab(tab):
                claude = nc.st.backend == "sdk"
                if claude:
                    nc.save_session()
                    items = nc.saved_turns(read_session_file(session_id))
                    users = [i for i, t in enumerate(items) if t.get("role") == "user"]
                else:
                    items = nc.st.messages
                    users = [i for i, m in enumerate(items) if m.get("role") == "user" and nc.part_text(m.get("content"))]
                if k >= len(users):
                    raise ApiError(404, f"the chat has {len(users)} message{'s' * (len(users) != 1)} from you", "not_found")
                start = users[k]
                end = len(items) if following or k + 1 >= len(users) else users[k + 1]
                removed = end - start
                if keep_reply:                           # Regenerate: the old reply (and its own earlier ones) goes
                    reply = nc.last_reply(items[start:users[k + 1] if k + 1 < len(users) else len(items)])
                    if reply is not None:                # to the next reply, as its earlier versions
                        text = reply.get("text") if claude else nc.part_text(reply.get("content"))
                        if text:
                            nc.st.session["pending_variants"] = list(reply.get("variants") or []) + \
                                [{"text": text, **({"stats": reply["stats"]} if isinstance(reply.get("stats"), dict) else {})}]
                del items[start:end]
                if claude:
                    nc.st.session.update(turns=items, sdk_session_id=None,
                                         handoff=nc.history_note(items) if items else None)
                    if nc.st.client is not None:
                        try:
                            await nc.st.client.disconnect()
                        except Exception as e:
                            nc.log_error(e)
                        nc.st.client = None              # a new conversation starts with the next message
                nc.st.ctx_tokens = 0
                nc.st.trim_notice = False
                nc.save_session()
        return {"object": "nanocode.session", "id": session_id, "removed": removed,
                "messages": len(users) - (len(users) - k if following else 1)}

    async def edit_reply(self, session_id, k, part, text):
        """Rewrites a reply: the one number `part` (from 0) after your message k. The model sees the new text from the
        next message on (on the Claude subscription, a new Claude conversation starts with the chat as it is now)."""
        if self.chat_busy(session_id):
            raise ApiError(409, "a reply is being written in that chat: wait for it, or stop it", "conflict")
        read_session_file(session_id)
        async with self.chat_locks.setdefault(session_id, asyncio.Lock()):
            tab = await self.chat_tab(session_id)
            with nc.for_tab(tab):
                claude = nc.st.backend == "sdk"
                if claude:
                    nc.save_session()
                    items = nc.saved_turns(read_session_file(session_id))
                    users = [i for i, t in enumerate(items) if t.get("role") == "user"]
                    said = lambda t: t.get("role") == "assistant" and (t.get("text") or "").strip()     # noqa: E731
                else:
                    items = nc.st.messages
                    users = [i for i, m in enumerate(items) if m.get("role") == "user" and nc.part_text(m.get("content"))]
                    said = lambda m: m.get("role") == "assistant" and nc.part_text(m.get("content")).strip()   # noqa: E731
                if k >= len(users):
                    raise ApiError(404, f"the chat has {len(users)} message{'s' * (len(users) != 1)} from you", "not_found")
                replies = [it for it in items[users[k] + 1:users[k + 1] if k + 1 < len(users) else len(items)] if said(it)]
                if part >= len(replies):
                    raise ApiError(404, f"that message has {len(replies)} repl{'ies' if len(replies) != 1 else 'y'}", "not_found")
                if claude:
                    replies[part]["text"] = text
                    nc.st.session.update(turns=items, sdk_session_id=None, handoff=nc.history_note(items))
                    if nc.st.client is not None:
                        try:
                            await nc.st.client.disconnect()
                        except Exception as e:
                            nc.log_error(e)
                        nc.st.client = None              # the next message: a new conversation, with the edited chat
                else:
                    replies[part]["content"] = text
                nc.save_session()
        return {"object": "nanocode.session", "id": session_id, "edited": True}

    async def cookbook(self, method, rest, query, body, writer):
        """The Cookbook (nanokit/cookbook.py): hardware, the models that fit, downloads, serves, servers. Looking is
        allowed on a read-only server; starting, stopping and changing run commands, so they need edits allowed."""
        try:
            from nanokit import cookbook as cb
        except ImportError:
            raise ApiError(404, "the Cookbook needs nanokit/cookbook.py: nanocode update", "not_found") from None
        data = parse_json(body) if method == "POST" and body else {}
        if not isinstance(data, dict):
            raise ApiError(400, "send a JSON object")
        flag = lambda k: query.get(k) in ("1", "true")   # noqa: E731
        call = lambda fn, *a, **k: asyncio.to_thread(fn, *a, **k)   # noqa: E731
        try:
            if method == "GET":
                if rest == ["settings"]:
                    return await write_json(writer, 200, await call(cb.settings))
                if rest == ["hardware"]:
                    return await write_json(writer, 200, await call(cb.hardware, query.get("server", "local"), flag("fresh")))
                if rest == ["fit"]:
                    num = lambda k, d: int(query[k]) if str(query.get(k, "")).lstrip("-").isdigit() else d   # noqa: E731
                    manual = None
                    if query.get("manual_vram") or query.get("manual_ram"):
                        manual = {"gpus": num("manual_gpus", 0), "vram": float(query.get("manual_vram") or 0),
                                  "ram": float(query.get("manual_ram") or 0), "backend": query.get("manual_backend", "")}
                    if flag("refresh"):
                        await call(cb.refresh_catalog, True)
                    gpus = num("gpus", -1)
                    out = await call(cb.fit, query.get("server", "local"), fresh=flag("fresh"),
                                     gpus=None if gpus < 0 else gpus, ctx=num("ctx", 32768), quant=query.get("quant", ""),
                                     use_case=query.get("use", "general"), search=query.get("q", ""), fit_only=flag("fit_only"),
                                     engine=query.get("engine", ""), ignore_gpu=flag("no_gpu"), ignore_ram=flag("no_ram"),
                                     manual=manual, sort=query.get("sort", "score"))
                    return await write_json(writer, 200, out)
                if rest == ["search"]:
                    hw = await call(cb.hardware, query.get("server", "local"))
                    rows = await call(cb.search_hf, query.get("q", ""))
                    return await write_json(writer, 200, {"models": cb.rank(hw, models=rows, ctx=int(query.get("ctx") or 32768))})
                if rest == ["gguf"]:
                    return await write_json(writer, 200, {"files": await call(cb.gguf_files, query.get("repo", ""))})
                if rest == ["cached"]:
                    return await write_json(writer, 200, {"models": await call(cb.cached, query.get("server", "local"))})
                if rest == ["dependencies"]:
                    return await write_json(writer, 200, await call(cb.dependencies, query.get("server", "local"), flag("fresh")))
                if rest == ["tasks"]:
                    return await write_json(writer, 200, {"tasks": await call(cb.tasks, not flag("cached"))})
                if len(rest) == 3 and rest[0] == "tasks" and rest[2] == "log":
                    return await write_json(writer, 200, {"log": await call(cb.log_of, rest[1])})
            if method == "POST":
                if rest == ["serve"] and data.get("dry_run"):
                    return await write_json(writer, 200, await call(cb.serve, data))
                self.need_edits("the Cookbook (it runs commands)")
                if rest == ["settings"]:
                    return await write_json(writer, 200, await call(cb.set_settings, data))
                if rest == ["servers"]:
                    return await write_json(writer, 200, await call(cb.save_server, data))
                if rest == ["key"]:
                    return await write_json(writer, 200, await call(cb.make_key))
                if len(rest) == 3 and rest[0] == "servers" and rest[2] == "test":
                    return await write_json(writer, 200, await call(cb.test_server, rest[1]))
                if len(rest) == 3 and rest[0] == "servers" and rest[2] == "trust":
                    return await write_json(writer, 200, await call(cb.trust_server, rest[1], data.get("fingerprint")))
                if len(rest) == 3 and rest[0] == "servers" and rest[2] == "delete":
                    return await write_json(writer, 200, await call(cb.delete_server, rest[1]))
                if rest == ["download"]:
                    return await write_json(writer, 200, await call(cb.download, data))
                if rest == ["serve"]:
                    return await write_json(writer, 200, await call(cb.serve, data))
                if rest == ["install"]:
                    return await write_json(writer, 200, await call(cb.install, data))
                if rest == ["catalog"]:
                    return await write_json(writer, 200, await call(cb.refresh_catalog, True))
                if len(rest) == 3 and rest[0] == "tasks" and rest[2] in ("stop", "remove"):
                    fn = cb.stop if rest[2] == "stop" else cb.remove
                    return await write_json(writer, 200, await call(fn, rest[1]))
            raise ApiError(404, f"{method} /v1/cookbook/{'/'.join(rest)} isn't an endpoint", "not_found")
        except cb.CookbookError as e:
            raise ApiError(400, str(e)) from None

    async def login(self, headers, body, writer):
        if remote is None:
            raise ApiError(404, "signing in needs nanokit/remote.py: nanocode update", "not_found")
        data = parse_json(body)
        try:
            signed = await asyncio.to_thread(remote.login, data.get("password"), headers.get("user-agent", ""),
                                             client_address(headers))
        except remote.RemoteError as e:
            raise ApiError(e.status, str(e), "authentication_error" if e.status in (401, 429) else "invalid_request_error") from None
        return await write_json(writer, 200, signed)

    async def remote(self, method, rest, who, body, writer):
        """Settings → Remote: the sign-in password, signed-in devices, and the tunnel to this server. A device that
        signed in with the password can see it all and sign devices out; the password and the tunnel take the key
        (the page on the computer running nanocode has it), so a lost phone can't lock you out."""
        if remote is None:
            raise ApiError(404, "remote access needs nanokit/remote.py: nanocode update", "not_found")
        data = parse_json(body) if method == "POST" and body else {}
        try:
            if not rest and method == "GET":
                return await write_json(writer, 200, self.remote_state(who))
            if rest == ["invites"] and method == "POST":
                made = await asyncio.to_thread(remote.invite, data.get("role"), data.get("note"), data.get("days") or 7, data.get("uses") or 1)
                return await write_json(writer, 200, made)
            if method != "POST":
                raise ApiError(404, "not found", "not_found")
            if who and rest[:1] in (["password"], ["tunnel"]):
                raise ApiError(403, "only the computer running nanocode (signed in with the API key) can change this",
                               "permission_error")
            if rest == ["password"]:
                if data.get("password") is None:
                    await asyncio.to_thread(remote.remove_password)
                else:
                    await asyncio.to_thread(remote.set_password, data.get("password"))
            elif rest == ["tunnel"]:
                kind = data.get("kind")
                if kind in (None, "off"):
                    await self.tunnel.stop()
                else:
                    if not remote.password_set() and not data.get("without_password"):
                        raise remote.RemoteError("set a password first: it's how your other devices sign in")
                    await self.tunnel.start(kind, self.port, data.get("url"))
            elif len(rest) == 3 and rest[0] == "invites" and rest[2] == "revoke":
                await asyncio.to_thread(remote.revoke_invite, rest[1])
            elif len(rest) == 3 and rest[0] == "devices" and rest[2] == "role":
                if who and rest[1] == who["id"]:
                    raise ApiError(400, "you can't change your own role")
                await asyncio.to_thread(remote.set_role, rest[1], data.get("role"))
            elif rest == ["devices", "sign-out-all"]:
                await asyncio.to_thread(remote.sign_out_all)
            elif len(rest) == 3 and rest[0] == "devices" and rest[2] == "sign-out":
                await asyncio.to_thread(remote.sign_out, rest[1])
            else:
                raise ApiError(404, "not found", "not_found")
        except remote.RemoteError as e:
            raise ApiError(e.status, str(e), "invalid_request_error") from None
        return await write_json(writer, 200, self.remote_state(who))

    async def documents(self, method, rest, body, writer):
        """Documents you and the model write together (nanokit/documents.py). A change on an older revision than
        the saved one gets 409 with the document as it is now."""
        from nanokit import documents as docs
        try:
            if not rest and method == "GET":
                return await write_json(writer, 200, {"object": "list", "data": await asyncio.to_thread(docs.listing)})
            if not rest and method == "POST":
                data = parse_json(body)
                return await write_json(writer, 200, await asyncio.to_thread(docs.create, data.get("title"), data.get("content") or ""))
            if len(rest) == 1 and method == "GET":
                d = await asyncio.to_thread(docs.get, rest[0], True)
                if d is None:
                    raise KeyError(rest[0])
                return await write_json(writer, 200, d)
            if len(rest) == 1 and method in ("PUT", "PATCH"):
                data = parse_json(body)
                d = await asyncio.to_thread(docs.update, rest[0], data.get("content"), data.get("title"), data.get("rev"), "you")
                return await write_json(writer, 200, d)
            if len(rest) == 1 and method == "DELETE":
                await asyncio.to_thread(docs.remove, rest[0])
                return await write_json(writer, 200, {"id": rest[0], "deleted": True})
        except KeyError:
            raise ApiError(404, "no such document", "not_found") from None
        except docs.Conflict as e:
            return await write_json(writer, 409, {"error": {"message": str(e), "type": "conflict"}, "document": e.doc})
        except ValueError as e:
            raise ApiError(400, str(e)) from None
        raise ApiError(404, "not found", "not_found")

    async def machines(self, method, kind, rest, query, body, writer, reader):
        """This machine and the SSH servers (nanokit/machines.py): their terminals (kept running here: a page
        reattaches and gets the output from where it was) and their files."""
        try:
            from nanokit import machines as mc
        except ImportError:
            raise ApiError(404, "machines need nanokit/machines.py: nanocode update", "not_found") from None
        try:
            if kind == "machines" and not rest and method == "GET":
                return await write_json(writer, 200, {"object": "list", "data": await asyncio.to_thread(mc.machines),
                                                      "terminals": [t.info() for t in mc.TERMINALS.values()]})
            if kind == "machines" and len(rest) == 2:
                mid, what = rest
                if what == "files" and method == "GET":
                    return await write_json(writer, 200, await asyncio.to_thread(mc.list_dir, mid, query.get("path") or ""))
                if what == "file" and method == "GET":
                    got = await asyncio.to_thread(mc.read_file, mid, query.get("path") or "")
                    raw = got.pop("data")
                    if query.get("raw"):
                        name = os.path.basename(got["path"]) or "file"
                        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
                        writer.write(http_head(200, ctype, {"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(name),
                                                            "Cache-Control": "no-store"}, len(raw)) + raw)
                        return await writer.drain()
                    try:
                        text = raw.decode("utf-8")
                        binary = "\x00" in text[:8000]
                    except UnicodeDecodeError:
                        text, binary = None, True
                    return await write_json(writer, 200, {**got, "binary": binary, "text": None if binary else text})
                if what == "file" and method == "PUT":
                    self.need_edits("changing files")
                    data = parse_json(body)
                    raw = base64.b64decode(data["base64"]) if data.get("base64") is not None else str(data.get("text") or "").encode()
                    return await write_json(writer, 200, await asyncio.to_thread(mc.write_file, mid, str(data.get("path") or ""), raw))
                if what == "mkdir" and method == "POST":
                    self.need_edits("making folders")
                    return await write_json(writer, 200, await asyncio.to_thread(mc.make_dir, mid, str(parse_json(body).get("path") or "")))
            if kind == "terminals" and not rest and method == "POST":
                self.need_edits("a terminal")
                data = parse_json(body)
                t = mc.open_terminal(data.get("machine") or "local", data.get("cols") or 80, data.get("rows") or 24)
                return await write_json(writer, 200, t.info())
            if kind == "terminals" and rest:
                t = mc.terminal(rest[0])
                if len(rest) == 1 and method == "DELETE":
                    mc.close_terminal(t.id)
                    return await write_json(writer, 200, {"id": t.id, "closed": True})
                if rest[1:] == ["input"] and method == "POST":
                    self.need_edits("a terminal")
                    t.write(str(parse_json(body).get("data") or ""))
                    return await write_json(writer, 200, {"ok": True})
                if rest[1:] == ["resize"] and method == "POST":
                    data = parse_json(body)
                    t.resize(data.get("cols"), data.get("rows"))
                    return await write_json(writer, 200, t.info())
                if rest[1:] == ["title"] and method == "POST":
                    t.title = str(parse_json(body).get("title") or t.title)[:80]
                    return await write_json(writer, 200, t.info())
                if rest[1:] == ["stream"] and method == "GET":
                    await start_sse(writer)
                    stream = t.follow(int(query.get("after") or 0))
                    try:
                        while True:
                            try:
                                data, end = await asyncio.wait_for(anext(stream), SSE_PING)
                            except asyncio.TimeoutError:
                                writer.write(b": ping\n\n")
                                await writer.drain()
                                continue
                            except StopAsyncIteration:
                                break
                            if data:
                                writer.write(b"data: " + json.dumps({"d": base64.b64encode(data).decode(), "end": end}).encode() + b"\n\n")
                                await writer.drain()
                        writer.write(b"event: end\ndata: " + json.dumps({"exit_code": t.exit_code}).encode() + b"\n\n")
                        await writer.drain()
                    finally:
                        await stream.aclose()
                    return
        except KeyError:
            raise ApiError(404, "that terminal has ended (they end when nanocode stops)", "not_found") from None
        except mc.MachineError as e:
            raise ApiError(400, str(e)) from None
        except (ValueError, binascii.Error) as e:
            raise ApiError(400, str(e)) from None
        raise ApiError(404, "not found", "not_found")

    async def plugins(self, method, rest, body, writer, role):
        """Plugins (nanokit/plugins.py): what's there and what each added; trust the project's; turn one off or on;
        a plugin panel's signed link; and the calls its page makes (nanocode.call → @web_api)."""
        from nanokit import plugins, widgets
        import nanokit
        try:
            if not rest and method == "GET":
                listed = await asyncio.to_thread(plugins.listing)       # loads them the first time
                panels = [{"id": k, "label": v["label"], "icon": v["icon"], "description": v["description"]}
                          for k, v in nanokit.WEB_PANELS.items()]
                return await write_json(writer, 200, {"object": "list", "data": listed, "panels": panels,
                                                      "folder": nc.tilde(nc.home_dir() / "plugins")})
            if rest[:1] == ["panels"] and len(rest) == 2 and method == "GET":
                if rest[1] not in nanokit.WEB_PANELS:
                    raise KeyError(rest[1])
                return await write_json(writer, 200, {"url": f"/p/{rest[1]}/{widgets.token('plugin:' + rest[1], 0)}/"})
            if rest[:1] == ["call"] and len(rest) == 2 and method == "POST":
                value = await plugins.call_api(rest[1], parse_json(body).get("data"))
                return await write_json(writer, 200, {"value": value})
            if method == "POST" and (rest == ["trust"] or (len(rest) == 2 and rest[1] in ("on", "off"))):
                if role != "owner":
                    raise ApiError(403, "only the owner trusts or turns plugins on and off", "permission_error")
                if rest == ["trust"]:
                    names = await asyncio.to_thread(plugins.trust_project)
                    return await write_json(writer, 200, {"trusted": names})
                await asyncio.to_thread(plugins.set_enabled, rest[0], rest[1] == "on")
                return await write_json(writer, 200, {"name": rest[0], "on": rest[1] == "on"})
        except KeyError:
            raise ApiError(404, "no such plugin, panel or call", "not_found") from None
        except ApiError:
            raise
        except Exception as e:                    # a plugin's own error: said, not a crash
            nc.log_error(e)
            raise ApiError(500, f"the plugin failed: {type(e).__name__}: {e}") from None
        raise ApiError(404, "not found", "not_found")

    async def apps(self, method, rest, body, writer):
        """The Home screen's apps (nanokit/apps.py): list, make one from a widget, rename, order, versions, delete,
        and each app's own data (what its page saves through nanocode.storage)."""
        from nanokit import apps, widgets
        try:
            if not rest and method == "GET":
                return await write_json(writer, 200, {"object": "list", "data": await asyncio.to_thread(apps.listing)})
            if not rest and method == "POST":                 # a widget's version, kept as an app
                data = parse_json(body)
                w = widgets.meta(str(data.get("widget") or ""))
                if w is None:
                    raise KeyError("widget")
                n = int(data.get("version") or w["versions"][-1]["n"])
                html = (widgets.root() / w["id"] / f"{n}.html").read_text(encoding="utf-8")
                m = await asyncio.to_thread(apps.save, html, data.get("name") or w["title"], None, data.get("icon"), None,
                                            data.get("description") or "", f"from the widget {w['id']}")
                return await write_json(writer, 200, apps.public(m))
            if rest == ["order"] and method == "POST":
                await asyncio.to_thread(apps.set_order, list(parse_json(body).get("ids") or []))
                return await write_json(writer, 200, {"ok": True})
            if len(rest) == 1 and method == "GET":
                m = apps.meta(rest[0])
                if m is None:
                    raise KeyError(rest[0])
                return await write_json(writer, 200, apps.public(m))
            if len(rest) == 1 and method in ("PUT", "PATCH"):
                data = parse_json(body)
                m = await asyncio.to_thread(apps.save, "", data.get("name"), rest[0], data.get("icon"), data.get("color"), data.get("description"))
                return await write_json(writer, 200, apps.public(m))
            if len(rest) == 1 and method == "DELETE":
                await asyncio.to_thread(apps.remove, rest[0])
                return await write_json(writer, 200, {"id": rest[0], "deleted": True})
            if rest[1:] == ["back"] and method == "POST":
                m = await asyncio.to_thread(apps.go_back, rest[0], parse_json(body).get("version"))
                return await write_json(writer, 200, apps.public(m))
            if rest[1:] == ["data"] and method == "POST":
                data = parse_json(body)
                value = await asyncio.to_thread(apps.store, rest[0], data.get("op"), data.get("key"), data.get("value"))
                return await write_json(writer, 200, {"value": value})
        except (KeyError, OSError):
            raise ApiError(404, "no such app", "not_found") from None
        except ValueError as e:
            raise ApiError(400, str(e)) from None
        raise ApiError(404, "not found", "not_found")

    async def canvas(self, method, rest, body, writer):
        """Whiteboards (nanokit/canvas.py): the page sends the whole board on its revision (409 if it's older)."""
        from nanokit import canvas
        try:
            if not rest and method == "GET":
                return await write_json(writer, 200, {"object": "list", "data": await asyncio.to_thread(canvas.listing)})
            if not rest and method == "POST":
                data = parse_json(body)
                return await write_json(writer, 200, await asyncio.to_thread(canvas.create, data.get("title"), data.get("shapes") or []))
            if len(rest) == 1 and method == "GET":
                b = await asyncio.to_thread(canvas.get, rest[0])
                if b is None:
                    raise KeyError(rest[0])
                return await write_json(writer, 200, b)
            if len(rest) == 1 and method in ("PUT", "PATCH"):
                data = parse_json(body)
                b = await asyncio.to_thread(canvas.put, rest[0], data.get("shapes"), data.get("title"), data.get("rev"), "you")
                return await write_json(writer, 200, b)
            if len(rest) == 1 and method == "DELETE":
                await asyncio.to_thread(canvas.remove, rest[0])
                return await write_json(writer, 200, {"id": rest[0], "deleted": True})
        except KeyError:
            raise ApiError(404, "no such board", "not_found") from None
        except canvas.Conflict as e:
            return await write_json(writer, 409, {"error": {"message": str(e), "type": "conflict"}, "board": e.board})
        except (ValueError, TypeError) as e:
            raise ApiError(400, str(e)) from None
        raise ApiError(404, "not found", "not_found")

    async def inbox(self, method, rest, body, writer):
        """The questions the model waits on (ask_user), across chats; answering or declining one goes on with its turn."""
        try:
            from nanokit import inbox
        except ImportError:
            raise ApiError(404, "the inbox needs nanokit/inbox.py: nanocode update", "not_found") from None
        if not rest and method == "GET":
            return await write_json(writer, 200, {"object": "list", "data": inbox.pending()})
        if method == "POST" and len(rest) == 2 and rest[1] in ("answer", "decline"):
            try:
                if rest[1] == "answer":
                    inbox.answer(rest[0], parse_json(body).get("answer"))
                else:
                    inbox.decline(rest[0])
            except KeyError:
                raise ApiError(404, "that question isn't waiting any more", "not_found") from None
            except ValueError as e:
                raise ApiError(400, str(e)) from None
            return await write_json(writer, 200, {"object": "list", "data": inbox.pending()})
        raise ApiError(404, "not found", "not_found")

    def remote_state(self, who):
        state = {**remote.state(self.tunnel), "signed_in_with": "password" if who else "key",
                 "this_device": who["id"] if who else None, "role": remote.role_of(who)}
        if state["role"] != "owner":              # invited people see their own device, nothing else
            state.update(devices=[d for d in state["devices"] if d["id"] == who["id"]], invites=[],
                         tunnel={"status": state["tunnel"].get("status"), "kind": None, "url": None, "available": {}})
        return state

    async def email(self, method, rest, query, body, writer):
        """The page's mailbox (nanokit/email.py: the same IMAP/SMTP as the model's email tools): folders, a list,
        a message, its attachments; writing a draft, sending (the page asks first), marking and moving."""
        try:
            from nanokit import email as mail
        except ImportError:
            raise ApiError(404, "email needs nanokit/email.py: nanocode update", "not_found") from None
        data = parse_json(body) if method == "POST" and body else {}
        try:
            if rest == ["settings"]:
                if method == "GET":
                    return await write_json(writer, 200, await asyncio.to_thread(mail.api_settings))
                self.need_edits("setting up email")
                return await write_json(writer, 200, await asyncio.to_thread(mail.api_setup, data))
            if rest == ["folders"] and method == "GET":
                return await write_json(writer, 200, {"object": "list", "data": await asyncio.to_thread(mail.api_folders)})
            if not rest and method == "GET":
                limit = query.get("limit", "50")
                listed = await asyncio.to_thread(mail.api_list, query.get("folder", "inbox"), query.get("q", ""),
                                                 int(limit) if limit.isdigit() else 50, query.get("unread") == "1")
                return await write_json(writer, 200, {"object": "list", **listed})
            if rest == ["draft"] and method == "POST":
                self.need_edits("saving an email draft")
                return await write_json(writer, 200, await asyncio.to_thread(mail.api_draft, data))
            if rest == ["send"] and method == "POST":
                self.need_edits("sending email")
                return await write_json(writer, 200, await asyncio.to_thread(mail.api_send, data))
            if rest == ["tag"] and method == "POST":
                self.need_edits("changing email")
                return await write_json(writer, 200, await asyncio.to_thread(mail.api_tag, data))
            if len(rest) == 4 and rest[2] == "attachments" and rest[1].isdigit() and rest[3].isdigit() and method == "GET":
                name, mime, content = await asyncio.to_thread(mail.api_attachment, rest[0], rest[1], rest[3])
                quoted = urllib.parse.quote(name)
                writer.write(http_head(200, mime, {"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}",
                                                   "Content-Length": str(len(content)), "X-Content-Type-Options": "nosniff",
                                                   "Cache-Control": "private, max-age=3600"}, len(content)) + content)
                return await writer.drain()
            if len(rest) == 2 and rest[1].isdigit() and method == "GET":
                return await write_json(writer, 200, await asyncio.to_thread(mail.api_read, rest[0], rest[1]))
            raise ApiError(404, f"{method} /v1/email/{'/'.join(rest)} isn't an endpoint", "not_found")
        except mail.EmailError as e:
            raise ApiError(400, str(e)) from None

    async def notebooks(self, method, rest, query, body, writer):
        """The project's Python notebooks (nanokit/notebooks.py). Reading them needs the key; changing or running them
        needs a server that allows edits and commands (code runs on this machine, as the bash tool does). A run is an
        event stream: each output as the kernel produces it, then run.completed."""
        try:
            from nanokit import notebooks as nb
        except ImportError:
            raise ApiError(404, "notebooks need nanokit/notebooks.py: nanocode update", "not_found") from None
        data = parse_json(body) if method in ("POST", "PUT") and body else {}
        try:
            if rest == ["setup"]:
                self.need_edits("running notebooks")
                return await write_json(writer, 200, await nb.setup(data.get("python")))
            if rest == ["python"] and method == "POST":
                self.need_edits("choosing the notebooks' Python")
                chosen = await asyncio.to_thread(nb.choose_python, data.get("path"))
                for k in list(nb.KERNELS.values()):    # running kernels use the old one: they stop (restarted on next run)
                    await k.shutdown()
                nb.KERNELS.clear()
                return await write_json(writer, 200, {"object": "notebook.python", "python": chosen})
            if rest == ["pythons"] and method == "GET":
                return await write_json(writer, 200, {"object": "list", "data": await asyncio.to_thread(nb.pythons),
                                                      "chosen": [str(p) for p in nb.python_for()[:1]],
                                                      "client": nb.has_jupyter_client()})
            if not rest:
                if method == "GET":
                    found = await asyncio.to_thread(nb.list_all)
                    for n in found:
                        n["kernel"] = nb.kernel(n["name"]).info()["state"] if nb.safe_name(n["name"]) in nb.KERNELS else "off"
                    return await write_json(writer, 200, {"object": "list", "data": found})
                self.need_edits("making a notebook")
                return await write_json(writer, 200, await asyncio.to_thread(nb.create, data.get("name"), data.get("source")))
            name, what = rest[0], rest[1:]
            if what == ["run"]:
                self.need_edits("running a notebook")
                return await self.notebook_run(name, data.get("cells"), writer)
            if what == ["interrupt"] and method == "POST":
                self.need_edits("interrupting a notebook")
                await nb.kernel(name).interrupt()
            elif what == ["restart"] and method == "POST":
                self.need_edits("restarting a notebook's kernel")
                nb.stopped_note(name)
                await nb.kernel(name).restart()
            elif what == ["shutdown"] and method == "POST":
                self.need_edits("stopping a notebook's kernel")
                nb.stopped_note(name)                       # you stopped it: nothing to tell later
                k = nb.KERNELS.pop(nb.safe_name(name), None)
                if k:
                    await k.shutdown()
            elif not what and method == "GET":
                return await write_json(writer, 200, await asyncio.to_thread(self.notebook_view, name))
            elif not what and method == "DELETE":
                self.need_edits("deleting a notebook")
                k = nb.KERNELS.pop(nb.safe_name(name), None)
                if k:
                    await k.shutdown()
                await asyncio.to_thread(nb.delete, name)
            elif not what and method == "PUT" and "cells" in data:
                self.need_edits("saving a notebook")
                cells = data["cells"]
                if not isinstance(cells, list):
                    raise nb.NotebookError("send {\"cells\": [...]}")
                current = await asyncio.to_thread(nb.load, name)
                fresh = []
                for c in cells[:500]:
                    if not isinstance(c, dict) or (c.get("cell_type") not in nb.CELL_TYPES):
                        raise nb.NotebookError("each cell is {cell_type: code|markdown|raw, source, id}")
                    src = c.get("source")
                    src = "".join(src) if isinstance(src, list) else str(src or "")
                    if len(src) > nb.MAX_SOURCE:
                        raise nb.NotebookError("a cell is too long")
                    kind = c["cell_type"]
                    same = next((x for x in current["cells"] if x["id"] == c.get("id")), None)
                    cell = nb.new_cell(kind, src)
                    if isinstance(c.get("id"), str) and re.fullmatch(r"[\w-]{1,64}", c["id"]) and \
                            not any(x["id"] == c["id"] for x in fresh):
                        cell["id"] = c["id"]                # the page's id: its outputs come back to the same cell
                    if same and same["cell_type"] == kind == "code":
                        cell.update(outputs=same.get("outputs") or [], execution_count=same.get("execution_count"))
                    cell["source"] = nb.lines_of(src)
                    fresh.append(cell)
                current["cells"] = fresh
                await asyncio.to_thread(nb.save, name, current, data.get("mtime"))
            elif what == ["rename"] and method == "POST":
                self.need_edits("renaming a notebook")
                new = await asyncio.to_thread(nb.rename, name, data.get("name"))
                k = nb.KERNELS.pop(nb.safe_name(name), None)
                if k:
                    nb.KERNELS[nb.safe_name(new)] = k
                return await write_json(writer, 200, {"object": "notebook", "name": new[:-6]})
            else:
                raise ApiError(404, f"{method} /v1/notebooks/{'/'.join(rest)} isn't an endpoint", "not_found")
            return await write_json(writer, 200, await asyncio.to_thread(self.notebook_view, name))
        except nb.Conflict:
            raise ApiError(409, "it exists already, or was changed elsewhere: it's shown as it is now", "conflict") from None
        except nb.NotebookError as e:
            raise ApiError(400, str(e)) from None

    def need_edits(self, what):
        if not nc.st.auto_approve:
            raise ApiError(400, f"{what} runs code or changes files, and this API is read-only "
                                '(set "api": {"permissions": "auto"} to allow it, or start with nanocode serve --yes)')

    async def notebook_run(self, name, cells, writer):
        """POST /v1/notebooks/{name}/run: runs the cells (their indices, else every code cell), streaming each output."""
        from nanokit import notebooks as nb
        view = await asyncio.to_thread(self.notebook_view, name)
        wanted = [i for i, c in enumerate(view["cells"]) if c["cell_type"] == "code"]    # no cells named: all of them
        if isinstance(cells, list):
            wanted = [i for i in cells if isinstance(i, int) and 0 <= i < len(view["cells"]) and view["cells"][i]["cell_type"] == "code"]
            if len(wanted) != len(cells):
                raise ApiError(400, "cells are the indices of code cells")
        await start_sse(writer)
        k = nb.kernel(name)
        note = nb.stopped_note(name)                     # a fresh kernel after an idle shutdown: the page says so
        await write_sse(writer, {"event": "run.started", "kernel": k.info(), "cells": wanted, **({"note": note} if note else {})}, "run.started")
        for i in wanted:
            run, _ = await nb.run_cell(name, i)
            await write_sse(writer, {"event": "cell.started", "index": i, "id": run.cell_id}, "cell.started")
            outs = []
            while True:                                  # each output as the kernel produces it (a long cell's prints)
                item = await run.queue.get()
                if item is None:
                    break
                nb.add_output(outs, item)
                await write_sse(writer, {"event": "output", "index": i, "id": run.cell_id, "output": item}, "output")
            await run.done.wait()
            await asyncio.to_thread(nb.persist_outputs, name, i, run)
            await write_sse(writer, {"event": "cell.done", "index": i, "id": run.cell_id, "execution_count": run.count, "outputs": outs,
                                     "mtime": nb.file_time(nb.path_of(name)),
                                     **({"kernel_error": run.error} if run.error and not any(o.get("output_type") == "error" for o in outs) else {})},
                             "cell.done")
            if run.error:
                break                                    # as in Jupyter: the cells after an error don't run
        await write_sse(writer, {"event": "run.completed", "kernel": k.info(), "mtime": nb.file_time(nb.path_of(name))}, "run.completed")

    def notebook_view(self, name):
        """A notebook for the page: its cells, when its file was last saved, the Python it runs on, its kernel."""
        from nanokit import notebooks as nb
        nbd = nb.load(name)
        for c in nbd["cells"]:
            if c["cell_type"] == "code":
                c["outputs"] = nb.page_outputs(c["outputs"])   # the file keeps nbformat; the page gets what it shows
        python, origin = nb.python_for()
        ready, version = nb.probe(python, timeout=8)
        k = nb.KERNELS.get(nb.safe_name(name))
        return {"object": "notebook", "name": nb.safe_name(name)[:-6], "cells": nbd["cells"], "mtime": nb.file_time(nb.path_of(name)),
                "python": {"path": str(python), "where": origin, "ipykernel": ready, "version": version},
                "jupyter_client": nb.has_jupyter_client(), "kernel": k.info() if k else {"state": "off", "error": None, "active": None}}

    async def send_note_file(self, name, writer, only=None):
        """A note's picture (or drawing); `only`: the names a shared link may show."""
        from nanokit import notes
        path = notes.file_path(name)
        if path is None or (only is not None and name not in only):
            raise ApiError(404, "no such picture", "not_found")
        data = await asyncio.to_thread(path.read_bytes)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        writer.write(http_head(200, mime, {"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"},
                               len(data)) + data)
        await writer.drain()

    async def shared_note(self, method, rest, body, writer):
        """What a shared link opens, without the API key: the page, the note, its pictures; with an "edit" link,
        saving changes and ticking items too. Nothing else is reachable this way."""
        try:
            from nanokit import notes
            from nanokit.web import csp_for
        except ImportError:
            raise ApiError(404, "no shared notes here", "not_found") from None
        token = rest[0] if rest else ""
        note = await asyncio.to_thread(notes.by_token, token)
        if method == "GET" and len(rest) == 1:
            page = notes.SHARE_PAGE.encode()
            writer.write(http_head(200 if note else 404, "text/html; charset=utf-8",
                                   {"Content-Security-Policy": csp_for(page), "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                    "X-Content-Type-Options": "nosniff"}, len(page)) + page)
            return await writer.drain()
        if note is None:
            raise ApiError(404, "this link doesn't work any more", "not_found")
        if method == "GET" and rest[1:] == ["data"]:
            return await write_json(writer, 200, notes.shared_view(note))
        if method == "GET" and len(rest) == 3 and rest[1] == "files":
            return await self.send_note_file(rest[2], writer, only=note.get("images") or [])
        if (note.get("share") or {}).get("mode") != "edit":
            raise ApiError(403, "this link is to view the note only", "permission_error")
        data = parse_json(body)
        try:
            if method == "PUT" and len(rest) == 1:
                fields = {k: data[k] for k in ("title", "content") if k in data}
                changed = await asyncio.to_thread(notes.update, note["id"], fields, data.get("base_updated_at"), "shared link")
            elif method == "POST" and rest[1:] == ["toggle"] and isinstance(data.get("index"), int):
                changed = await asyncio.to_thread(notes.toggle, note["id"], data["index"], data.get("done"))
            else:
                raise ApiError(404, "not an endpoint of a shared note", "not_found")
        except notes.Conflict:
            raise ApiError(409, "the note was changed meanwhile", "conflict") from None
        except notes.NoteError as e:
            raise ApiError(400, str(e)) from None
        return await write_json(writer, 200, notes.shared_view(changed))

    async def rename(self, session_id, title):
        """A chat's new title: in its file, and in its tab if it's open (so the tab's next save keeps it)."""
        title = " ".join(str(title or "").split())[:120]
        if not title:
            raise ApiError(400, "send the new title: {\"title\": \"...\"}")
        data = read_session_file(session_id)
        tab = self.chats.get(session_id)
        if tab is not None and tab.session:
            tab.session["title"] = title
        data["title"] = title
        path = nc.sessions_dir() / f"{session_id}.json"
        tmp = path.with_suffix(f".{os.getpid()}.rename.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        tmp.replace(path)
        return {"object": "nanocode.session", "id": session_id, "title": title}

    async def delete_sessions(self, ids):
        """Deletes saved chats; a chat whose reply is still being written can't be (stop it first)."""
        from nanokit import sessions
        running = {r.session_id for r in self.runs.values() if not r.done} & set(ids)
        if running or any(self.chat_busy(i) for i in ids):
            raise ApiError(409, "a reply is being written in that chat: stop it first", "conflict")
        for session_id in ids:
            await self.close_chat(session_id, save=False)
        return await sessions.delete_chats(ids)

    async def session_with_run(self, session_id):
        """A saved chat, plus the turn still running in it (so a page opened mid-reply can follow it). A new chat
        whose first turn is still running has no file yet: it's shown with just that turn."""
        run = next((r for r in reversed(list(self.runs.values()))
                    if r.session_id == session_id and not r.done and not r.command), None)
        try:
            data = await asyncio.to_thread(api_session, session_id)   # a long Claude transcript: off the loop
        except ApiError as e:
            if run is None or e.status != 404:
                raise
            data = {"object": "nanocode.session", "id": session_id, "title": None, "turns": []}
        if run is not None:
            data["run"] = {"id": run.id, "status": run.status, "prompt": run.prompt}
            # What the turn has done so far comes with its events: cut the history where it began, or a Claude
            # chat (whose transcript Claude writes while it runs) would show that message and its tools twice.
            if run.asked_before is not None:
                asked = 0
                for i, turn in enumerate(data["turns"]):
                    if turn.get("role") == "user":
                        asked += 1
                        if asked > run.asked_before:
                            data["turns"] = data["turns"][:i]
                            break
        return data

    # --- POST /v1/chat/completions ---

    async def chat_completions(self, data, headers, writer, reader=None):
        messages = data.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ApiError(400, "'messages' must be a non-empty list")
        system = "\n\n".join(message_text(m.get("content")) for m in messages if m.get("role") in ("system", "developer"))
        turns = [m for m in messages if m.get("role") in ("user", "assistant")]
        if not turns or turns[-1].get("role") != "user":
            raise ApiError(400, "the last message must be from the user")
        session_id = api_session_id(headers.get("x-nanocode-session-id"))
        prompt, images = content_parts(turns[-1].get("content"))
        if session_id is None:  # stateless, like OpenAI: the history comes with every request
            prompt = api_with_history(prompt, [(m["role"], message_text(m.get("content"))) for m in turns[:-1]])
        run = self.start(prompt, session_id, system or None, images)
        cid, created = "chatcmpl-" + run.id[4:], int(time.time())

        def chunk(delta, finish=None, **extra):
            return {"id": cid, "object": "chat.completion.chunk", "created": created, "model": "nanocode",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}], **extra}

        if data.get("stream"):
            await self.streaming(reader, run, self.stream_chat(writer, run, chunk))
            return
        await self.wait_for_run(reader, run) if reader else await asyncio.shield(run.task)
        if run.status == "failed":
            raise ApiError(500, run.error or "the turn failed", "server_error")
        await write_json(writer, 200, {
            "id": cid, "object": "chat.completion", "created": created, "model": "nanocode",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": run.text},
                         "finish_reason": "stop" if run.status == "completed" else "cancelled"}],
            "usage": openai_usage(run.usage), "session_id": run.session_id},
            {"X-Nanocode-Session-Id": run.session_id or ""})

    async def stream_chat(self, writer, run, chunk):
        await start_sse(writer, {"X-Nanocode-Run-Id": run.id})
        await write_sse(writer, chunk({"role": "assistant", "content": ""}))
        async for event in run.follow():
            if event["event"] == "run.started":
                await write_sse(writer, {"run_id": run.id, "session_id": event["session_id"]}, "nanocode.session")
            elif event["event"] == "delta":
                await write_sse(writer, chunk({"content": event["text"]}))
            elif event["event"] == "text_end" or event["event"] == "tool.started":
                if event["event"] == "tool.started":
                    await write_sse(writer, {"tool": event["name"], "arguments": event["arguments"],
                                             "call_id": event["id"]}, "nanocode.tool.progress")
                    await write_sse(writer, chunk({"content": "\n\n"}))
        if run.status == "failed":
            await write_sse(writer, {"error": {"message": run.error, "type": "server_error"}})
        else:
            await write_sse(writer, chunk({}, "stop", usage=openai_usage(run.usage)))
        await write_sse(writer, "[DONE]")

    # --- POST /v1/responses ---

    async def create_response(self, data, writer, reader=None):
        prompt, history, instructions, images = api_prompt(data.get("input"), data.get("instructions"))
        previous, conversation = data.get("previous_response_id"), data.get("conversation")
        if isinstance(conversation, dict):
            conversation = conversation.get("id")
        if conversation is not None and not SESSION_ID_RE.match(str(conversation)):
            raise ApiError(400, "'conversation' must be 1-64 letters, digits, '.', '_' or '-'")
        if previous is None and conversation:
            previous = self.conversations.get(conversation)
        session_id = None
        if previous:
            stored = self.responses.get(previous)
            if stored is None:
                raise ApiError(404, f"no stored response '{previous}' to continue from", "not_found")
            session_id = stored["session_id"]
        elif history:
            prompt = api_with_history(prompt, history)
        run = self.start(prompt, session_id, instructions, images)
        rid = "resp_" + run.id[4:]

        def response(status):
            output = []
            for t in run.tools:
                output.append({"type": "function_call", "id": "fc_" + t["id"][5:], "call_id": t["id"], "name": t["name"],
                               "arguments": json.dumps(t["arguments"]), "status": "completed"})
                if t["output"] is not None:
                    output.append({"type": "function_call_output", "call_id": t["id"], "output": t["output"],
                                   "status": "completed"})
            if run.text or status == "completed":
                output.append({"type": "message", "id": "msg_" + run.id[4:], "role": "assistant", "status": status,
                               "content": [{"type": "output_text", "text": run.text, "annotations": []}]})
            usage = {"input_tokens": run.usage["input_tokens"], "output_tokens": run.usage["output_tokens"],
                     "total_tokens": run.usage["total_tokens"]}
            return {"id": rid, "object": "response", "created_at": run.created, "status": status, "model": "nanocode",
                    "output": output, "output_text": run.text, "usage": usage, "previous_response_id": previous,
                    "conversation": conversation, "session_id": run.session_id,
                    **({"error": {"message": run.error}} if run.error else {})}

        def remember(final):
            if data.get("store", True) and final["status"] == "completed":
                self.responses[rid] = {"session_id": run.session_id, "response": final}
                if conversation:
                    self.conversations[conversation] = rid
                self.save()

        async def stream():
            await start_sse(writer)
            await write_sse(writer, {"type": "response.created", "response": response("in_progress")}, "response.created")
            async for event in run.follow():
                kind = event["event"]
                if kind == "delta":
                    await write_sse(writer, {"type": "response.output_text.delta", "item_id": "msg_" + run.id[4:],
                                             "delta": event["text"]}, "response.output_text.delta")
                elif kind == "tool.started":
                    await write_sse(writer, {"type": "response.output_item.added", "item": {
                        "type": "function_call", "call_id": event["id"], "name": event["name"],
                        "arguments": json.dumps(event["arguments"]), "status": "in_progress"}},
                        "response.output_item.added")
                elif kind == "tool.completed":
                    await write_sse(writer, {"type": "response.output_item.done", "item": {
                        "type": "function_call_output", "call_id": event["id"], "output": event["output"],
                        "status": "completed"}}, "response.output_item.done")
            status = "completed" if run.status == "completed" else "failed" if run.status == "failed" else "cancelled"
            final = response(status)
            remember(final)
            await write_sse(writer, {"type": f"response.{status}", "response": final}, f"response.{status}")

        if data.get("stream"):
            await self.streaming(reader, run, stream())
            return
        await self.wait_for_run(reader, run) if reader else await asyncio.shield(run.task)
        status = "completed" if run.status == "completed" else "failed" if run.status == "failed" else "cancelled"
        final = response(status)
        remember(final)
        await write_json(writer, 500 if status == "failed" else 200, final)


async def api_open_chat(session_id):
    """Opens a chat in the current tab (a new one made for it): a saved one, or a new one with that id."""
    match = None
    if session_id and nc.sessions_dir().is_dir():
        path = nc.sessions_dir() / f"{session_id}.json"
        try:
            match = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        except (OSError, json.JSONDecodeError):
            match = None
    if match:
        await nc.open_session(match)
    else:
        await nc.new_chat(announce=False)
        if session_id:
            nc.st.session["id"] = session_id  # the client named it: later requests continue it
    return match


async def api_switch_session(session_id):
    """Makes a chat the current one in the current tab (the gateway: one chat at a time, in its own process)."""
    if session_id and session_id == nc.st.session.get("id"):
        return
    nc.leave_current_chat()
    model = nc.st.model
    match = await api_open_chat(session_id)
    if match and match.get("provider") not in (None, nc.st.provider):
        nc.st.model = model         # a chat made with another provider goes on with this provider's model


async def sync_model(model):
    """The current tab answers with the server's model (a chat opened from disk brings its own)."""
    if not model or nc.st.model == model:
        return
    nc.st.model = model
    if nc.st.backend == "sdk" and nc.st.client:
        await nc.st.client.set_model(model)


def web_page(path):
    """The browser chat page's files (nanokit/web), or None without nanokit."""
    try:
        from nanokit import web
    except ImportError:
        return None
    return web.static(path)


def api_session(session_id):
    """A saved chat of this folder: its title and turns (user and assistant text, tool calls and results)."""
    data = read_session_file(session_id)
    try:
        from nanokit.web import session_turns
        turns = session_turns(data)
    except ImportError:
        turns = [{"role": m["role"], "text": message_text(m.get("content"))} for m in data.get("messages") or []
                 if m.get("role") in ("user", "assistant") and m.get("content")]
    return {"object": "nanocode.session", "id": data.get("id"), "title": data.get("title"),
            "created": data.get("created"), "updated": data.get("updated"), "model": data.get("model"),
            "backend": data.get("backend"), "turns": turns}


_INSTALLED = {}


def installed_version():
    """The version of nanocode.py on disk now: after `nanocode update` it's newer than the one this server runs, and
    the page says to restart (a reload would get a page newer than the server)."""
    path = Path(nc.__file__)
    try:
        stamp = path.stat().st_mtime
        if _INSTALLED.get("stamp") != stamp:
            found = re.search(r'^__version__ = "([^"]+)"', path.read_text(encoding="utf-8"), re.M)
            _INSTALLED.update(stamp=stamp, version=found.group(1) if found else nc.__version__)
        return _INSTALLED["version"]
    except OSError:
        return nc.__version__


def api_session_id(value):
    if value in (None, ""):
        return None
    if not SESSION_ID_RE.match(str(value)):
        raise ApiError(400, "a session id must be 1-64 letters, digits, '.', '_' or '-'")
    return str(value)


# --- What the web page (and other apps) can do besides chatting ---

# Slash commands an API client may run. The rest need a terminal (/tab, /editor, /terminal-setup...), change the
# server itself (/update, /auto; the provider has its own endpoint: POST /v1/provider), or the page does them its own
# way (new chat, search, fork, export).
API_COMMANDS = {"/help", "/model", "/think", "/plan", "/build", "/undo", "/redo", "/rollback", "/compact", "/handoff", "/init",
                "/learn", "/recap", "/memory", "/skills", "/stats", "/cost", "/cron", "/permissions", "/agents",
                "/commands", "/hooks", "/plugins", "/mcp", "/env", "/keybinds"}
# Read-only API: these change nothing (or only the model, how hard it thinks, the mode).
READ_ONLY_COMMANDS = {"/help", "/model", "/think", "/plan", "/build", "/compact", "/handoff", "/recap", "/memory", "/skills",
                      "/stats", "/cost", "/cron", "/permissions", "/agents", "/commands", "/hooks", "/plugins",
                      "/mcp", "/env", "/keybinds", "/rollback"}
READ_ONLY_ARGS = {"/model": None, "/think": None, "/plan": None, "/build": None, "/stats": None,
                  "/skills": ("hub",), "/cron": ("list",), "/mcp": ("tools",)}  # None: any argument
LOCK_FREE_COMMANDS = {"/help", "/memory", "/skills", "/stats", "/stats all", "/cost", "/cron", "/cron list",
                      "/permissions", "/agents", "/commands", "/hooks", "/plugins", "/mcp", "/env", "/keybinds",
                      "/rollback", "/think", "/model"}


def custom_prompt_command(word):
    """A skill or a custom command (.nanocode/commands/*.md): both are a prompt for the model, like a message."""
    import nanokit
    if word[1:] in nc.list_skills() and word not in nc.COMMANDS and word not in nanokit.COMMANDS:
        return True
    from nanokit import commands
    return word in commands.OURS          # their !`shell` lines ask, like the bash tool


def web_command(value, read_only=None):
    """The command, if an API client may run it; else ApiError (400) saying why."""
    if not isinstance(value, str) or not value.strip():
        raise ApiError(400, "input must be a command, like /memory")
    text = value.strip()
    read_only = (not nc.st.auto_approve) if read_only is None else read_only
    if text.startswith("#"):
        if read_only:
            raise ApiError(400, "saving to memory needs edits allowed (\"api\": {\"permissions\": \"auto\"})")
        return text
    word, _, arg = text.partition(" ")
    word, arg = nc.ALIASES.get(word, word), arg.strip()
    if word in ("/plan", "/build") and arg[:1] in ("/", "#"):
        web_command(arg, read_only)               # what runs after switching has to be allowed too
        return text
    if custom_prompt_command(word):
        return text
    if word not in API_COMMANDS:
        raise ApiError(400, f"{word} isn't available here (it needs the terminal)")
    if read_only:
        allowed = READ_ONLY_ARGS.get(word, ())
        if word not in READ_ONLY_COMMANDS or (arg and allowed is not None and arg.split()[0] not in allowed):
            raise ApiError(400, f"{text} changes things, and this API is read-only "
                                "(\"api\": {\"permissions\": \"auto\"} allows it)")
    return text


def api_commands():
    """Commands the client may run, with what they do (for the page's / menu)."""
    import nanokit
    out = []
    for name, description in {**nc.COMMANDS, **{n: c["description"] for n, c in nanokit.COMMANDS.items()}}.items():
        try:
            web_command(name)
        except ApiError:
            continue
        out.append({"name": name, "description": description})
    for name, skill in nc.list_skills().items():
        if not any(c["name"] == "/" + name for c in out):
            out.append({"name": "/" + name, "description": skill["description"], "skill": True})
    return sorted(out, key=lambda c: c["name"])


def api_workspace():
    """Everything the page shows around the chat: model and choices, mode, thinking, themes, commands."""
    from nanokit import modes
    theme = nc.st.config.get("theme")
    theme = theme if isinstance(theme, str) and theme in nc.THEMES else "opencode"
    return {"object": "nanocode.workspace", "version": nc.__version__, "folder": nc.tilde(os.getcwd()),
            "provider": nc.st.provider, "provider_label": nc.provider_label(), "model": nc.st.model,
            "models": [{"id": k, "description": v} for k, v in nc.model_choices().items()],
            "think": nc.think_level(), "think_levels": list(nc.THINK_LEVELS), "mode": modes.current_mode(),
            "permissions": "auto" if nc.st.auto_approve else "read-only", "theme": theme, "themes": nc.THEMES,
            "commands": api_commands()}


async def api_providers():
    """Every provider nanocode can run on: which one is in use, each one's model, and why another can't be used yet."""
    providers = provider_kit()
    if providers:
        providers.sync_user_providers()
    def statuses():
        return {name: nc.provider_status(name) for name in nc.PROVIDERS}
    problems = await asyncio.to_thread(statuses)     # asks Ollama whether it's running: not on the loop
    configured = nc.st.config.get("models", {})
    return {"object": "nanocode.providers", "provider": nc.st.provider, "model": nc.st.model,
            "permissions": "auto" if nc.st.auto_approve else "read-only", "editable": bool(providers),
            "data": [{"id": name, "label": label, "description": desc, "backend": backend,
                      "model": nc.st.model if name == nc.st.provider else configured.get(name) or nc.DEFAULT_MODELS.get(name),
                      "ready": not problems[name], "problem": problems[name] or None,
                      **(providers.describe_provider(name) if providers else {})}
                     for name, (backend, label, desc) in list(nc.PROVIDERS.items())]}


def provider_kit():
    """nanokit/providers.py (keys, addresses, the providers you add), or None when it didn't load."""
    import sys
    return sys.modules.get("nanokit.providers")


async def api_edit_provider(name, data, create=False, remove=False):
    """Settings on the page: save a provider's key, address or models, add a provider, remove one you added.
    The key is never sent back, only its first and last characters."""
    providers = provider_kit()
    if providers is None:
        raise ApiError(400, "provider settings need nanokit/providers.py, which didn't load (nanocode doctor)")
    try:
        if remove:
            providers.remove_provider(name)
        else:
            name = providers.update_provider(name, data, create=create) or name
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    listed = await api_providers()
    return {**listed, "changed": name}


async def api_set_model(model):
    """What /model <name> does: this model from now on, saved as the provider's default."""
    nc.st.model = model
    await nc.settle_connection()
    if nc.st.backend == "sdk" and nc.st.client:
        await nc.st.client.set_model(model)
    nc.st.config.setdefault("models", {})[nc.st.provider] = model
    nc.save_config()


async def api_switch_provider(name, model=None):
    """What /provider <name> does in the terminal, for the page: the server runs on another provider from now on,
    for every client. The chat in use goes on with it: as each turn opens its chat, it's converted if the new
    provider needs that (to or from the Claude subscription)."""
    label = nc.PROVIDERS[name][1]
    problem = await asyncio.to_thread(nc.provider_status, name)
    if problem:
        raise ApiError(400, f"can't switch to {label}: {problem}")
    old_backend, saved, auto = nc.st.backend, dict(nc.st.config), nc.st.auto_approve
    # The chat is saved and read back while it's still on the old provider: saved after the switch, onto the Claude
    # subscription, its messages would be written as [] (Claude keeps the conversation itself) and lost.
    carry = None
    if nc.st.session.get("title"):
        nc.save_session()
        try:
            carry = json.loads((nc.sessions_dir() / f"{nc.st.session['id']}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            carry = None
    os.environ.pop("MODEL", None)                    # a `-m` from the command line was meant for the old provider
    nc.st.config["provider"] = name
    error = await asyncio.to_thread(nc.apply_config, name)   # may ask Ollama for its models: not on the loop
    nc.st.auto_approve = auto                        # the server's own permission (serve --yes, or "api"): not the terminal's
    if error:
        nc.st.config.clear()
        nc.st.config.update(saved)
        await asyncio.to_thread(nc.apply_config)
        nc.st.auto_approve = auto
        raise ApiError(400, f"can't switch to {label}: {error}")
    if old_backend == "sdk" and nc.st.client:
        try:
            await nc.st.client.disconnect()
        except Exception as e:
            nc.log_error(e)
        nc.st.client = None
    if model:
        await api_set_model(model)
    if old_backend == "sdk" or nc.st.backend == "sdk":   # the chat has to be converted: open it again, as the terminal does
        if carry is not None:
            await nc.open_session(carry)
        else:
            nc.st.messages.clear()
            nc.new_session()
            if nc.st.backend == "sdk":
                nc.st.client = await nc.make_client()
    nc.save_config()
    nc.st.ctx_budget = nc.st.ctx_tokens = 0
    return {"object": "nanocode.provider", "provider": nc.st.provider, "label": nc.provider_label(),
            "backend": nc.st.backend, "model": nc.st.model}


def api_context(session_id, tab=None):
    """How full a chat's context window is (estimated as nanocode does: about 4 characters a token), with what the
    page's context popup shows: model, messages, cost, and when auto compact steps in."""
    try:
        data = read_session_file(session_id)
    except ApiError:
        if tab is None or not (tab.session or {}).get("temporary"):
            raise
        data = {"usage": {"cost": tab.usage.get("cost", 0)}}   # a temporary chat: only in its open tab
    if tab is not None and tab.messages:
        messages = list(tab.messages)                # the chat as it is now, mid-turn included
    else:
        messages = data.get("messages") or nc.turns_to_messages(nc.saved_turns(data))
    total = nc.local_context() or int(nc.st.config.get("context_tokens", 150_000))   # a local model's own size
    system_prompt = nc.build_system_prompt()
    overhead = nc.estimate_tokens(system_prompt) + nc.estimate_tokens(nc.api_tools())
    used = overhead + nc.estimate_tokens(messages)
    budget = nc.context_budget(system_prompt)       # what the chat may fill: the same sum the turn uses
    claude = nc.st.backend == "sdk"                  # Claude Code compacts its own context
    usage = data.get("usage") or {}
    asked = sum(m.get("role") == "user" for m in messages)
    return {"object": "nanocode.context", "id": session_id, "used_tokens": used, "context_length": total,
            "percent": round(min(100.0, 100 * used / total), 1), "model": data.get("model") or nc.st.model,
            "provider": data.get("provider") or nc.st.provider,
            "messages": sum(m.get("role") in ("user", "assistant") and bool(m.get("content")) for m in messages),
            "cost": round(float(usage.get("cost") or 0), 4), "tokens_in": int(usage.get("input") or 0),
            "tokens_out": int(usage.get("output") or 0), "tokens_cached": int(usage.get("cached") or 0),
            "auto_compact": nc.st.config.get("auto_compact") is not False, "auto_compact_applies": not claude,
            "auto_compact_at": None if claude else round(min(100.0, 100 * (overhead + 0.8 * budget) / total)),
            "can_compact": asked >= 2, "can_change": bool(nc.st.auto_approve)}


def api_session_info(session_id, tab=None, running=False):
    """What the Session Info pane shows: the chat's file and folder, its model and usage, the tools it used, the
    files it changed, its scratch folder, and the chats it was handed off from or to."""
    info = api_context(session_id, tab)
    try:
        data = read_session_file(session_id)
    except ApiError:
        data = {}
    if tab is not None and tab.messages:
        messages = list(tab.messages)
    else:
        messages = data.get("messages") or nc.turns_to_messages(nc.saved_turns(data))
    tools, files, commands = {}, [], 0
    for m in messages:
        for call in m.get("tool_calls") or []:
            fn = call.get("function") or {}
            name = fn.get("name") or "?"
            tools[name] = tools.get(name, 0) + 1
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except (TypeError, ValueError):
                args = {}
            if name in ("write", "edit", "notebook_edit") and isinstance(args, dict) and isinstance(args.get("path"), str):
                if args["path"] not in files:
                    files.append(args["path"])
            if name == "bash":
                commands += 1
    scratch = Path(".nanocode/scratch") / session_id
    scratch_files = []
    if scratch.is_dir():
        for f in sorted(scratch.rglob("*"))[:200]:
            if f.is_file():
                scratch_files.append({"path": str(f.relative_to(scratch)), "size": f.stat().st_size})
    times = [m.get("time") for m in messages if isinstance(m.get("time"), (int, float))]
    def title_of(sid):
        try:
            return read_session_file(sid).get("title") or sid
        except ApiError:
            return None
    linked = {}
    for key in ("handed_off_from", "handed_off_to"):
        sid = data.get(key) or ((tab.session or {}).get(key) if tab is not None else None)
        if isinstance(sid, str) and SESSION_ID_RE.match(sid):
            t = title_of(sid)
            if t:
                linked[key] = {"id": sid, "title": t}
    info.update({"object": "nanocode.session_info", "title": data.get("title") or ((tab.session or {}).get("title") if tab else "") or "",
                 "folder": os.getcwd(), "file": str(nc.sessions_dir() / f"{session_id}.json") if data else None,
                 "created": data.get("created"), "first_message": min(times) if times else None,
                 "last_message": max(times) if times else None, "tools": dict(sorted(tools.items(), key=lambda t: -t[1])),
                 "files_changed": files[:200], "commands": commands, "scratch": str(scratch),
                 "scratch_files": scratch_files, "linked": linked, "running": running})
    return info


async def api_notes(method, rest, query, body):
    """Your notes (nanokit/notes.py): list, add, change, delete a note, tick a checklist item, and move a
    repeating reminder on once it went off. A change made on an older copy than the saved one is refused with 409
    and the note as it is now (another tab or the model changed it)."""
    try:
        from nanokit import notes
    except ImportError:
        raise ApiError(404, "notes need nanokit/notes.py: nanocode update", "not_found") from None

    def run():
        if method == "GET" and not rest:
            archived = {"1": True, "true": True, "0": False, "false": False}.get(query.get("archived", ""), None)
            return {"object": "list", "data": [notes.public(n) for n in notes.all_notes(archived)]}
        if method == "POST" and not rest:
            return notes.public(notes.create(parse_json(body)))
        if method == "POST" and rest == ["files"]:              # a picture or a drawing: {"data": data: URL or base64}
            data = str(parse_json(body).get("data") or "")
            try:
                raw = base64.b64decode(data.partition(",")[2] if data.startswith("data:") else data, validate=False)
            except (binascii.Error, ValueError):
                raise notes.NoteError("the picture isn't valid base64") from None
            return {"object": "note.file", "name": notes.store_file(raw)}
        if len(rest) == 2 and method == "GET" and rest[1] == "versions":
            return {"object": "list", "data": notes.versions(rest[0])}
        if len(rest) == 3 and method == "GET" and rest[1] == "versions":
            return notes.version(rest[0], rest[2])
        if len(rest) == 4 and method == "POST" and rest[1] == "versions" and rest[3] == "restore":
            return notes.public(notes.restore(rest[0], rest[2], parse_json(body).get("base_updated_at")))
        if len(rest) == 2 and rest[1] == "share" and method in ("POST", "DELETE"):
            note = notes.share(rest[0], parse_json(body).get("mode") or "view") if method == "POST" else notes.unshare(rest[0])
            return notes.public(note)
        if len(rest) == 1 and method == "GET":
            return notes.public(notes.find(notes.load(), rest[0]))
        if len(rest) == 1 and method == "PUT":
            data = parse_json(body)
            return notes.public(notes.update(rest[0], {k: v for k, v in data.items() if k not in ("share", "keep_version")},
                                             data.get("base_updated_at"), keep_version=data.get("keep_version") is True))
        if len(rest) == 1 and method == "DELETE":
            return {"object": "note.deleted", "id": notes.delete(rest[0])["id"]}
        if len(rest) == 2 and method == "POST" and rest[1] == "toggle":
            data = parse_json(body)
            if not isinstance(data.get("index"), int) or isinstance(data.get("index"), bool):
                raise notes.NoteError('send {"index": <the item\'s number>, "done": true|false}')
            done = data.get("done") if isinstance(data.get("done"), bool) else None
            return notes.public(notes.toggle(rest[0], data["index"], done))
        if len(rest) == 2 and method == "POST" and rest[1] == "fired":
            return notes.public(notes.reminder_fired(rest[0]))
        raise ApiError(404, f"{method} /v1/notes/{'/'.join(rest)} isn't an endpoint", "not_found")
    try:
        return await asyncio.to_thread(run)
    except notes.Conflict as e:
        raise ApiError(409, f"the note {e.note.get('title') or ''!r} was changed elsewhere (another tab, or the model): "
                            "it's shown as it is now", "conflict") from None
    except notes.NoteError as e:
        status = 404 if str(e).startswith("no note") else 400
        raise ApiError(status, str(e), "not_found" if status == 404 else "invalid_request_error") from None


def user_turns_saved(session_id):
    """How many messages from the user a chat has saved (0 for a new one)."""
    try:
        return sum(t.get("role") == "user" for t in nc.saved_turns(read_session_file(session_id)))
    except ApiError:
        return 0


def read_session_file(session_id):
    if not SESSION_ID_RE.match(session_id):
        raise ApiError(400, "a session id must be 1-64 letters, digits, '.', '_' or '-'")
    try:
        return json.loads((nc.sessions_dir() / f"{session_id}.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ApiError(404, f"no saved session '{session_id}'", "not_found")


def api_export(session_id, kind):
    """A chat as Markdown or as its JSON file, for the page to download."""
    from nanokit import share
    if kind not in ("md", "json"):
        raise ApiError(400, "format is md or json")
    data = read_session_file(session_id)
    content = json.dumps(data, indent=1, ensure_ascii=False) if kind == "json" else share.to_markdown(data)
    return {"filename": f"{share.slug(data.get('title'))}.{kind}", "content": content}


def api_fork(session_id, before=None, through=None):
    """A copy of a chat under a new id, to try another direction (like /fork). A Claude chat's copy starts a new
    Claude conversation, which gets the chat so far with its first message. `before`: only what came before your
    message number n (from 0); `through`: up to that message's reply (everything after it isn't copied)."""
    from nanokit import sessions
    data = read_session_file(session_id)
    title = data.get("title") or "chat"
    now = time.time()
    fork = {**data, "id": nc.make_session_id(), "title": nc.short_title(f"fork of {title}"), "created": now,
            "updated": now, "sdk_session_id": None, "usage": {"input": 0, "output": 0, "cost": 0.0}}
    fork.pop("pending_variants", None)
    if before is not None or through is not None:
        fork["screen"] = ""                              # the terminal's view of the whole chat: not part of the copy

    def cut(items, is_user):
        if before is None and through is None:
            return items
        users = [i for i, it in enumerate(items) if is_user(it)]
        n = before if before is not None else through + 1
        return items[:users[n]] if n < len(users) else items
    if data.get("messages"):
        fork["messages"] = cut(data["messages"], lambda m: m.get("role") == "user" and nc.part_text(m.get("content")))
    if data.get("backend") == "sdk":
        turns = cut(nc.saved_turns(data), lambda t: t.get("role") == "user")
        fork["turns"] = turns
        fork["handoff"] = nc.history_note(turns) if turns else None if (before is not None or through is not None) else \
            sessions.screen_text(data.get("screen") or "")[-sessions.FORK_NOTE_LIMIT:]
    path = nc.sessions_dir() / f"{fork['id']}.json"
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(fork), encoding="utf-8")
        tmp.replace(path)
    except OSError as e:
        raise ApiError(500, f"can't save the fork: {e}", "server_error")
    return {"object": "nanocode.session", "id": fork["id"], "title": fork["title"]}


async def api_search(query):
    """This folder's chats that mention the words, best first."""
    from nanokit import sessions
    if not query.strip():
        return {"object": "list", "data": []}
    here = str(os.getcwd())

    def find():
        sessions.update_index(everywhere=False)
        return sessions.search(query, 30, project=here)
    try:
        found = await asyncio.to_thread(find)
    except Exception as e:                 # sqlite3.Error, OSError: the search index can't be read
        raise ApiError(500, f"search failed: {e}", "server_error")
    return {"object": "list", "data": [{"id": r["id"], "title": r["title"], "updated": r["updated"],
                                        "snippet": r["snippet"]} for r in found]}


IMAGE_PARTS = ("image_url", "input_image", "image")


def save_upload(part):
    """A file sent with a message (OpenAI's input_file / file parts: a filename and base64 data). It's saved in
    .nanocode/uploads; a text file is attached like an @mention in the terminal, any other file (PDF, zip, a
    spreadsheet…) is named so the model can open it with its tools."""
    source = part.get("file") if isinstance(part.get("file"), dict) else part
    name = os.path.basename(str(source.get("filename") or "file").replace("\\", "/")).strip() or "file"
    name = re.sub(r"[^\w.\- ]", "_", name)[:100].lstrip(".") or "file"
    data = source.get("file_data") or source.get("data") or ""
    if not isinstance(data, str) or not data:
        raise ApiError(400, f"the file '{name}' has no file_data (base64, or a data: URL)")
    if data.startswith("data:"):
        data = data.partition(",")[2]
    try:
        raw = base64.b64decode(data, validate=False)
    except (binascii.Error, ValueError):
        raise ApiError(400, f"the file '{name}' isn't valid base64")
    if len(raw) > API_MAX_FILE:
        raise ApiError(413, f"the file '{name}' is over {API_MAX_FILE // (1024 * 1024)} MB")
    nc.ensure_project_dir()
    folder = nc.project_dir() / "uploads"
    folder.mkdir(exist_ok=True)
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}"
    n = 1
    while path.exists():
        path, n = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{n}-{name}", n + 1
    path.write_bytes(raw)
    shown = nc.display_path(path)
    if b"\0" not in raw[:8192]:
        try:
            return f'<file path="{shown}">\n{nc.cap(raw.decode("utf-8"), 100_000)}\n</file>'
        except UnicodeDecodeError:
            pass
    return f'<file path="{shown}" size="{len(raw)} bytes">(saved there; open it with your tools)</file>'
IMAGE_MAGIC = [(b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF87a", "image/gif"),
               (b"GIF89a", "image/gif")]


def content_parts(content):
    """(text, images) of an OpenAI message content: a string, or a list of text and image parts.
    Images are [(mime type, bytes)]."""
    if content is None:
        return "", []
    if isinstance(content, str):
        return content, []
    if not isinstance(content, list):
        raise ApiError(400, "message content must be a string or a list of text and image parts")
    texts, images = [], []
    for part in content:
        if isinstance(part, str):
            texts.append(part)
        elif isinstance(part, dict) and part.get("type") in ("text", "input_text", "output_text"):
            texts.append(part.get("text") or "")
        elif isinstance(part, dict) and part.get("type") in IMAGE_PARTS:
            images.append(decode_image(part))
        elif isinstance(part, dict) and part.get("type") in FILE_PARTS:
            texts.append(save_upload(part))
        elif isinstance(part, dict):
            raise ApiError(400, f"'{part.get('type')}' content isn't supported: send text, images and files",
                           "unsupported_content_type")
    return "\n".join(texts), images


def message_text(content):
    """Text of a message from earlier in the chat; its images become "[image]"."""
    if isinstance(content, list):
        content = [{"type": "text", "text": "[image]"} if isinstance(p, dict) and p.get("type") in IMAGE_PARTS else p
                   for p in content]
    return content_parts(content)[0]


def decode_image(part):
    """(mime, bytes) from an image part: {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}},
    the Responses API's {"type": "input_image", "image_url": "data:..."}, or Anthropic's base64 "source"."""
    source = part.get("source")
    if isinstance(source, dict):
        url = source.get("data") or source.get("url") or ""
    else:
        url = part.get("image_url") or part.get("url") or ""
        if isinstance(url, dict):
            url = url.get("url") or ""
    if not isinstance(url, str) or not url:
        raise ApiError(400, "an image part needs its data: {\"url\": \"data:image/png;base64,...\"}")
    if url.startswith(("http://", "https://")):
        raise ApiError(400, "send images as base64 (data:image/png;base64,...); image URLs aren't downloaded",
                       "unsupported_content_type")
    if url.startswith("data:"):
        header, _, url = url.partition(",")
        if ";base64" not in header:
            raise ApiError(400, "image data URLs must be base64: data:image/png;base64,...")
    try:
        data = base64.b64decode("".join(url.split()), validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(400, "the image isn't valid base64")
    if len(data) > API_MAX_IMAGE:
        raise ApiError(413, f"an image can be at most {API_MAX_IMAGE // 1024 // 1024} MB")
    mime = image_type(data)
    if mime is None:
        raise ApiError(400, "images must be PNG, JPEG, WebP or GIF", "unsupported_content_type")
    return mime, data


def image_type(data):
    """The real type, from the bytes: clients often say image/png for any image."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return next((mime for magic, mime in IMAGE_MAGIC if data.startswith(magic)), None)


def api_prompt(value, instructions=None):
    """(prompt, earlier turns, system instructions, images) from a Responses/Runs `input`: a string or a list
    of messages; the images are the last user message's."""
    if isinstance(value, str) and value.strip():
        return value, [], instructions, []
    if isinstance(value, list) and value:
        messages = [m for m in value if isinstance(m, dict) and m.get("type", "message") == "message"]
        system = [message_text(m.get("content")) for m in messages if m.get("role") in ("system", "developer")]
        turns = [m for m in messages if m.get("role") in ("user", "assistant")]
        if turns and turns[-1].get("role") == "user":
            instructions = "\n\n".join(filter(None, [instructions, *system])) or None
            prompt, images = content_parts(turns[-1].get("content"))
            history = [(m.get("role"), message_text(m.get("content"))) for m in turns[:-1]]
            return prompt, history, instructions, images
    raise ApiError(400, "'input' must be a non-empty string, or a list of messages ending with one from the user")


def api_with_history(prompt, history):
    if not history:
        return prompt
    lines = [f"{'User' if role == 'user' else 'You (assistant)'}: {text}" for role, text in history if text]
    return "Our conversation so far:\n\n" + "\n\n".join(lines) + "\n\n---\n\nMy new message:\n" + prompt


def openai_usage(usage):
    return {"prompt_tokens": usage["input_tokens"], "completion_tokens": usage["output_tokens"],
            "total_tokens": usage["total_tokens"]}


def api_capabilities():
    return {"object": "nanocode.api.capabilities", "platform": "nanocode", "version": nc.__version__, "model": "nanocode",
            "backend_model": nc.st.model, "provider": nc.st.provider,
            "auth": {"type": "bearer", "required": True},
            "permissions": "auto" if nc.st.auto_approve else "read-only",
            "features": {"chat_completions": True, "chat_completions_streaming": True, "responses_api": True,
                         "responses_streaming": True, "previous_response_id": True, "conversations": True,
                         "run_submission": True, "run_status": True, "run_events_sse": True, "run_stop": True,
                         "skills": True, "tools": True, "images": True, "concurrent_runs": 1,
                         "sessions": True, "web_ui": True, "commands": True, "search": True, "fork": True,
                         "export": True, "workspace": True, "delete": True, "files_out": True, "provider": True},
            "session_header": "X-Nanocode-Session-Id",
            "endpoints": {"chat_completions": "POST /v1/chat/completions", "responses": "POST /v1/responses",
                          "response": "GET|DELETE /v1/responses/{id}", "runs": "POST /v1/runs",
                          "run": "GET /v1/runs/{id}", "run_events": "GET /v1/runs/{id}/events",
                          "run_stop": "POST /v1/runs/{id}/stop", "run_steer": "POST /v1/runs/{id}/steer", "models": "GET /v1/models",
                          "skills": "GET /v1/skills", "tools": "GET /v1/tools", "health": "GET /health",
                          "sessions": "GET /v1/sessions", "session": "GET /v1/sessions/{id}",
                          "export": "GET /v1/sessions/{id}/export?format=md|json",
                          "fork": "POST /v1/sessions/{id}/fork", "search": "GET /v1/search?q=",
                          "delete": "DELETE /v1/sessions/{id}", "delete_many": "POST /v1/sessions/delete",
                          "file": "GET /v1/files/{id}",
                          "workspace": "GET /v1/workspace", "web": "GET /",
                          "providers": "GET /v1/providers", "provider": "POST /v1/provider"}}


def parse_json(body):
    try:
        data = json.loads(body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ApiError(400, "the body must be JSON")
    if not isinstance(data, dict):
        raise ApiError(400, "the body must be a JSON object")
    return data


def pins_path():
    return nc.project_dir() / "pins.json"


def pinned_ids():
    """The chats pinned to the top of the list in this folder (newest pin first)."""
    try:
        ids = json.loads(pins_path().read_text(encoding="utf-8"))
        return [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def set_pinned(session_id, pinned):
    ids = [i for i in pinned_ids() if i != session_id]
    if pinned:
        ids.insert(0, session_id)
    nc.ensure_project_dir()
    tmp = pins_path().with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(ids[:200]), encoding="utf-8")
    tmp.replace(pins_path())
    return pinned


def client_address(headers):
    """Who is asking: the connection's address, or behind a tunnel on this machine (cloudflared, Tailscale, a proxy)
    the address it says it forwards for."""
    peer = headers.get(":peer", "")
    if peer in LOCAL_HOSTS or peer.startswith("127.") or peer == "::ffff:127.0.0.1":
        forwarded = headers.get("cf-connecting-ip") or headers.get("x-forwarded-for", "").split(",")[0].strip()
        return forwarded or peer
    return peer


async def read_http_request(reader):
    """Reads one request; a client that sends too slowly or too many headers is cut off."""
    method, path, headers = await asyncio.wait_for(read_http_head(reader), API_HEADER_TIMEOUT)
    length = int(headers.get("content-length") or 0)
    if length > API_MAX_BODY:
        raise ApiError(413, "request body too large")
    body = await asyncio.wait_for(reader.readexactly(length), API_BODY_TIMEOUT) if length else b""
    return method.upper(), path, headers, body


async def read_http_head(reader):
    line = await reader.readline()
    if not line:
        raise ConnectionError("closed")
    try:
        method, path, _ = line.decode("latin-1").split(" ", 2)
    except ValueError:
        raise ApiError(400, "bad request line")
    headers = {}
    while True:
        line = await reader.readline()
        if line in (b"\r\n", b"\n", b""):
            break
        name, _, value = line.decode("latin-1").partition(":")
        headers[name.strip().lower()] = value.strip()
        if len(headers) > API_MAX_HEADERS:
            raise ApiError(431, "too many headers")
    try:
        int(headers.get("content-length") or 0)
    except ValueError:
        raise ApiError(400, "bad Content-Length")
    return method, path, headers


def http_head(status, content_type, extra=None, length=None):
    lines = [f"HTTP/1.1 {status} {HTTP_REASONS.get(status, 'OK')}", f"Content-Type: {content_type}",
             "Connection: close", "X-Content-Type-Options: nosniff", "Referrer-Policy: no-referrer"]
    if length is not None:
        lines.append(f"Content-Length: {length}")
    lines += [f"{k}: {v}" for k, v in (extra or {}).items()]
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


async def write_json(writer, status, obj, extra=None):
    body = json.dumps(obj).encode()
    writer.write(http_head(status, "application/json", extra, len(body)) + body)
    await writer.drain()


async def start_sse(writer, extra=None):
    writer.write(http_head(200, "text/event-stream", {"Cache-Control": "no-cache", **(extra or {})}))
    await writer.drain()


async def stream_run(writer, run, after=0, ping=None):
    """A run's events as server-sent events, from number `after` on. While nothing happens (a long tool call), a
    comment line every SSE_PING seconds keeps proxies and phones from closing an idle connection, and lets the
    client tell a quiet stream from a dead one."""
    ping = SSE_PING if ping is None else ping
    events = run.follow()
    seen, step = 0, None
    try:
        while True:
            step = asyncio.ensure_future(anext(events))
            while True:
                done, _ = await asyncio.wait({step}, timeout=ping)
                if done:
                    break
                writer.write(b": ping\n\n")
                await writer.drain()
            try:
                event = step.result()
            except StopAsyncIteration:
                return
            seen += 1
            if seen > after:
                await write_sse(writer, event, event["event"])
    finally:                                     # the client went away (or the run ended): stop following it
        if step is not None and not step.done():
            step.cancel()
            with contextlib.suppress(BaseException):
                await step
        with contextlib.suppress(RuntimeError, StopAsyncIteration):
            await events.aclose()


async def write_sse(writer, data, event=None):
    payload = data if isinstance(data, str) else json.dumps(data)
    writer.write(((f"event: {event}\n" if event else "") + f"data: {payload}\n\n").encode())
    await writer.drain()


def api_settings(host=None, port=None):
    """(host, port, key): flags, then NANOCODE_API_* env vars, then "api" in the config. Makes a key if there's none."""
    cfg = nc.st.config.get("api") or {}
    host = host or os.environ.get("NANOCODE_API_HOST") or cfg.get("host") or "127.0.0.1"
    port = int(port or os.environ.get("NANOCODE_API_PORT") or cfg.get("port") or API_DEFAULT_PORT)
    key = os.environ.get("NANOCODE_API_KEY") or cfg.get("key")
    if not key:
        key = secrets.token_hex(24)
        nc.st.config["api"] = {**cfg, "key": key}
        nc.save_config()
    return host, port, key


# What the people you invited (Settings → Remote → People) can't reach: your settings and accounts.
OWNER_ONLY = {"vault", "backups", "machines", "terminals", "provider", "providers", "email", "cookbook", "ports", "notes",
              "context", "sessions/delete"}


def people_gate(role, method, parts, who):
    """ApiError (403) for what an editor or a viewer may not do. Editors chat and work on documents, boards and apps;
    viewers read. Neither reaches settings, providers, secrets, backups, machines, email or deleting chats."""
    top = "/".join(parts[1:3]) if parts[1:3] == ["sessions", "delete"] else (parts[1] if len(parts) > 1 else "")
    own_sign_out = parts[:3] == ["v1", "remote", "devices"] and parts[3:] == [who["id"], "sign-out"]
    if top in OWNER_ONLY:
        raise ApiError(403, f"you were invited as {'an editor' if role == 'editor' else 'a viewer'}: this is for the owner",
                       "permission_error")
    if top == "remote" and method != "GET" and not own_sign_out:
        raise ApiError(403, "only the owner manages who has access", "permission_error")
    if role == "editor" and method == "DELETE" and top == "sessions":
        raise ApiError(403, "only the owner deletes chats", "permission_error")
    if role == "viewer" and method not in ("GET", "HEAD") and not own_sign_out and parts[:2] != ["v1", "log"]:
        raise ApiError(403, "you were invited as a viewer: you can read along, not change anything", "permission_error")


async def auto_backups():
    """A backup when the last one is older than "backups": {"every_hours"} (a day), checked every hour."""
    try:
        from nanokit import backups
    except ImportError:
        return
    while True:
        await asyncio.sleep(60)                   # not in the way of starting up
        with contextlib.suppress(Exception):
            await asyncio.to_thread(backups.auto)
        await asyncio.sleep(3600 - 60)


async def start_tunnel(api, kind=None):
    """The tunnel asked for (nanocode web --tunnel), else the one that was on when nanocode last stopped."""
    url = None
    if not kind:
        kind, url = remote.remembered_tunnel()
    if not kind:
        return
    say(f"  {nc.DIM}starting the {kind} tunnel…{nc.RESET}")
    info = await api.tunnel.start(kind, api.port, url)
    if info["status"] == "on":
        say(f"{nc.GREEN}⏺ reachable at{nc.RESET} {info['url']}  {nc.DIM}(sign in with the password from Settings → Remote"
            f"{'' if remote.password_set() else ': none set yet, so only the API key works'}){nc.RESET}")
    else:
        say(f"{nc.YELLOW}⏺ the {kind} tunnel didn't start: {info['error']}{nc.RESET}")


def say(text):
    """A line for the person running the server (no colors when it goes to a log file)."""
    nc.headless_write(sys.stderr, text + "\n")


async def serve(module, host=None, port=None, yes=False, tunnel=None):
    global nc
    nc = module
    host, port, key = api_settings(host, port)
    if len(key) < 8:
        say(f"{nc.RED}⏺ the API key must be at least 8 characters{nc.RESET}")
        return 1
    nc.st.headless = nc.st.serving = True
    nc.SURFACE = "api"
    # Edits and commands are allowed by default only on this machine; reachable from others, they have to be
    # turned on explicitly with "permissions": "auto".
    default = "auto" if host in LOCAL_HOSTS else "read-only"
    nc.st.auto_approve = yes or (nc.st.config.get("api") or {}).get("permissions", default) == "auto"
    nc.new_session()
    if nc.st.backend == "sdk":
        nc.st.client = await nc.make_client()
    api = ApiServer(key)
    try:
        server = await asyncio.start_server(api.handle, host, port)
    except OSError as e:
        say(f"{nc.RED}⏺ can't listen on {host}:{port}: {e}{nc.RESET}")
        return 1
    api.port = server.sockets[0].getsockname()[1]
    cookbook = sys.modules.get("nanokit.cookbook")
    if cookbook is None:
        try:
            from nanokit import cookbook
        except ImportError:
            cookbook = None
    if cookbook is not None:                         # served models that stopped while nanocode was closed
        asyncio.get_running_loop().run_in_executor(None, cookbook.check_on_start)
    shown = key if (os.environ.get("NANOCODE_API_KEY") is None and sys.stderr.isatty()) else key[:4] + "…"
    say(f"{nc.GREEN}⏺ nanocode API{nc.RESET} on http://{host}:{port}/v1  {nc.DIM}·  {nc.pretty_model(nc.st.model)} · "
          f"{nc.provider_label()} · {os.getcwd()}{nc.RESET}\n"
          f"  {nc.DIM}key:{nc.RESET} {shown}  {nc.DIM}(Authorization: Bearer <key>; in ~/.nanocode/config.json under \"api\"){nc.RESET}\n"
          f"  {nc.DIM}edits and commands: {'allowed' if nc.st.auto_approve else 'off, read-only (--yes allows them)'}; "
          f"dangerous commands and sending email are always denied · Ctrl+C stops{nc.RESET}")
    if host not in LOCAL_HOSTS:
        say(f"  {nc.YELLOW}listening beyond this machine over plain HTTP: put it behind HTTPS"
            f"{'; anyone with the key can run commands here' if nc.st.auto_approve else ''}{nc.RESET}")
    if api.tunnel is not None:
        asyncio.ensure_future(start_tunnel(api, tunnel))
    backups_task = asyncio.ensure_future(auto_backups())
    with contextlib.suppress(Exception):          # your plugins and the trusted project ones, for the web app's panels
        from nanokit import plugins
        await asyncio.to_thread(plugins.load_all)
    main = asyncio.current_task()
    for sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGHUP", None)):
        if sig is not None:                       # stopped by kill or a closed terminal: shut down as on Ctrl+C
            with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
                asyncio.get_running_loop().add_signal_handler(sig, main.cancel)
    try:
        async with server:
            await server.serve_forever()
    except asyncio.CancelledError:
        pass
    finally:
        backups_task.cancel()
        running = [r.task for r in api.runs.values() if r.task and not r.task.done()]
        for task in running:                      # a reply being written is kept as far as it got, marked stopped
            task.cancel()
        if running:
            await asyncio.wait(running, timeout=5)
        if api.tunnel is not None:
            with contextlib.suppress(Exception):
                await api.tunnel.stop(remember=False)   # started again with the server next time
        for session_id in list(api.chats):        # saved, and their Claude connections closed
            await api.close_chat(session_id)
        await nc.stop_all_shells()
        with contextlib.suppress(Exception):
            from nanokit import machines
            machines.close_all()                  # terminals end with the server
        if nc.st.rea:
            await nc.st.rea.close()
        await nc.close_mcp()
        with contextlib.suppress(Exception):
            from nanokit import notebooks
            await notebooks.shutdown_all()
        if nc.st.client:
            await nc.st.client.disconnect()
    return 0
