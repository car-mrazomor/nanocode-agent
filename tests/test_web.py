import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from api import server  # noqa: E402
from nanokit import web  # noqa: E402
from test_api import KEY, fake_openrouter, request, text_reply, with_server  # noqa: E402
from test_nanocode import tool_call_chunk  # noqa: E402


def test_page_and_pwa_files_need_no_key(sandbox):
    async def test(port, api):
        status, headers, body = await request(port, "GET", "/", key=None)
        assert status == 200 and headers["content-type"].startswith("text/html")
        assert "content-security-policy" in headers
        assert "/v1/runs" in body and "localStorage" in body and "manifest.webmanifest" in body
        assert "http://" not in body.replace("http://www.w3.org", "") and "https://cdn" not in body   # no CDN
        status, headers, body = await request(port, "GET", "/manifest.webmanifest", key=None)
        assert status == 200 and json.loads(body)["display"] == "standalone"
        status, headers, body = await request(port, "GET", "/logo.png", key=None, as_bytes=True)
        assert status == 200 and headers["content-type"] == "image/png" and body.startswith(b"\x89PNG")
        status, headers, body = await request(port, "GET", "/logos/forest.png", key=None, as_bytes=True)
        assert status == 200 and headers["content-type"] == "image/png" and body.startswith(b"\x89PNG")   # a theme's logo
        for bad in ("/logos/nope.png", "/logos/../logo.png", "/logos/%2e%2e%2flogo.png", "/logos/forest.svg"):
            assert (await request(port, "GET", bad, key=None))[0] in (401, 404), bad
        status, _, body = await request(port, "GET", "/sw.js", key=None)
        assert status == 200 and "fetch" in body
        status, _, _ = await request(port, "GET", "/v1/sessions", key=None)
        assert status == 401                                   # the data still needs the key
    with_server(test)


def test_languages_and_your_own(sandbox):
    codes = {lang["code"]: lang for lang in web.languages()}
    assert {"es", "de", "fr", "it", "pt", "hr", "sr"} <= set(codes) and codes["es"]["name"] == "Español"
    english = set(json.loads((web.LANG_DIR / "es.json").read_text(encoding="utf-8"))["strings"])
    for code in codes:                                     # every language has every string
        assert set(web.language(code)["strings"]) == english, code
    mine = nc.home_dir() / "lang"
    mine.mkdir(parents=True)
    (mine / "sv.json").write_text(json.dumps({"name": "Svenska", "strings": {"New chat": "Ny chatt"}}))
    (mine / "es.json").write_text(json.dumps({"strings": {"New chat": "Charla nueva", "Extra": "Más"}}))
    (mine / "bad.json").write_text("not json")
    assert web.language("sv") == {"name": "Svenska", "strings": {"New chat": "Ny chatt"}}
    es = web.language("es")["strings"]
    assert es["New chat"] == "Charla nueva" and es["Extra"] == "Más" and es["Search"] == "Buscar"
    assert "sv" in {lang["code"] for lang in web.languages()} and web.language("xx") is None
    kind, body, _ = web.static("/lang/sv.json")
    assert kind == "application/json" and json.loads(body)["strings"]["New chat"] == "Ny chatt"
    assert web.static("/lang/../config.json") is None and web.static("/lang/xx.json") is None


def test_page_uses_the_theme_colors():
    page = web.PAGE.read_text(encoding="utf-8")
    for name in ("bg", "panel", "text", "accent", "accent2", "error", "success"):
        assert nc.THEMES["opencode"][name] in page


def test_page_switches_providers_and_sets_its_bubbles():
    page = web.PAGE.read_text(encoding="utf-8")
    assert "/v1/providers" in page and "/v1/provider" in page      # the provider switch, from the model picker
    assert "nanocode.bubbles" in page and "b-user-bar" in page      # the bubble settings, kept in this browser


def test_sessions_endpoints_show_a_chat(sandbox, monkeypatch):
    Path("a.txt").write_text("hello\n")
    fake_openrouter(monkeypatch, [[tool_call_chunk("c1", "read", {"path": "a.txt"})], text_reply("It says hello.")])

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "read a.txt"})
        run = api.runs[json.loads(body)["run_id"]]
        await run.task
        status, _, body = await request(port, "GET", "/v1/sessions")
        sessions = json.loads(body)["data"]
        assert status == 200 and sessions[0]["id"] == run.session_id and sessions[0]["title"] == "read a.txt"
        status, _, body = await request(port, "GET", f"/v1/sessions/{run.session_id}")
        turns = json.loads(body)["turns"]
        assert [t["role"] for t in turns] == ["user", "tool", "tool_result", "assistant"]
        assert turns[1]["name"] == "read" and "hello" in turns[2]["text"] and turns[3]["text"] == "It says hello."
        status, _, _ = await request(port, "GET", "/v1/sessions/nope")
        assert status == 404
        status, _, _ = await request(port, "GET", "/v1/sessions/..%2f..")
        assert status in (400, 404)
    with_server(test)


def test_session_list_is_read_off_the_event_loop(sandbox, monkeypatch):
    import threading
    threads = []
    real = nc.list_sessions
    monkeypatch.setattr(nc, "list_sessions", lambda *a: threads.append(threading.get_ident()) or real(*a))

    async def test(port, api):
        status, _, body = await request(port, "GET", "/v1/sessions")
        assert status == 200 and json.loads(body)["data"] == []
        assert threads and threads[0] != threading.get_ident()
    with_server(test)


def test_subscription_chats_show_their_screen():
    turns = web.session_turns({"messages": [], "screen": nc.user_block("hi") + "\nHello!"})
    assert turns == [{"role": "screen", "text": "> hi\nHello!"}]


def test_web_command_starts_the_server_and_opens_the_browser(sandbox, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    nc.st.config = {"provider": "openrouter"}
    opened, served = [], []
    monkeypatch.setattr(web.webbrowser, "open", lambda url: opened.append(url))

    async def fake_serve(module, host=None, port=None, tunnel=None):
        import asyncio
        await asyncio.sleep(1.2)
        served.append((host, port))
        return 0
    monkeypatch.setattr(server, "serve", fake_serve)
    monkeypatch.setattr(nc, "load_config", lambda: {"provider": "openrouter"})
    assert nc.main(["web", "--port", "9123"]) == 0
    key = nc.st.config["api"]["key"]
    assert served == [("127.0.0.1", 9123)] and opened == [f"http://127.0.0.1:9123/#key={key}"]


# --- The page's workspace: commands, search, fork, export ---

def run_events(api, body):
    return [e for e in api.runs[json.loads(body)["run_id"]].events]


def test_commands_run_and_their_output_streams(sandbox):
    nc.st.auto_approve = True

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "/think high", "command": True})
        assert status == 202
        run = api.runs[json.loads(body)["run_id"]]
        await run.task
        text = "".join(e["text"] for e in run.events if e["event"] == "output")
        assert run.status == "completed" and "Thinking: high" in text and nc.st.config["think"] == "high"
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "/memory", "command": True})
        await api.runs[json.loads(body)["run_id"]].task
        assert any(e["event"] == "output" for e in run_events(api, body))
    with_server(test)


def test_listing_commands_dont_wait_for_a_running_reply(sandbox):
    import asyncio

    async def test(port, api):
        async with api.chat_locks.setdefault("busy", asyncio.Lock()):    # a reply is running in that chat
            status, _, body = await request(port, "POST", "/v1/runs", {"input": "/help", "command": True,
                                                                         "session_id": "busy"})
            run = api.runs[json.loads(body)["run_id"]]
            await asyncio.wait_for(run.task, 5)
            assert run.status == "completed" and "Commands" in run.text + "".join(
                e.get("text", "") for e in run.events if e["event"] == "output")
    with_server(test)


def test_commands_that_need_a_terminal_or_change_things_are_refused(sandbox):
    async def test(port, api):
        async def status_of(text):
            status, _, body = await request(port, "POST", "/v1/runs", {"input": text, "command": True})
            if status == 202:
                await api.runs[json.loads(body)["run_id"]].task
            return status
        nc.st.auto_approve = True
        assert await status_of("/tab new") == 400 and await status_of("/provider ollama") == 400
        assert await status_of("/auto on") == 400 and await status_of("/editor") == 400
        assert await status_of("/permissions") == 202
        nc.st.auto_approve = False                 # a read-only API
        assert await status_of("/permissions allow bash") == 400
        assert await status_of("/plan /permissions allow bash") == 400      # not even after switching modes
        assert await status_of("# remember this") == 400 and await status_of("/undo") == 400
        assert await status_of("/think low") == 202 and await status_of("/rollback") == 202
        assert await status_of("/cron list") == 202 and await status_of("/cron add every day | hi") == 400
    with_server(test)


def test_undo_from_the_page_counts_as_asked_but_the_model_never_gets_that_yes(sandbox, monkeypatch):
    import nanokit
    from nanokit import snapshots
    seen = []

    async def fake_undo(arg):
        seen.append(("command", await snapshots._confirm("undo", "x")))
        await nc.send("go on")

    async def fake_send(text, display=None, images=None):
        seen.append(("turn", await snapshots._confirm("rollback", "x")))
    monkeypatch.setitem(nanokit.COMMANDS, "/undo", {**nanokit.COMMANDS["/undo"], "fn": fake_undo})
    monkeypatch.setattr(nc, "_send", fake_send)
    nc.st.auto_approve = True

    async def test(port, api):
        for confirmed in (False, True):
            status, _, body = await request(port, "POST", "/v1/runs", {"input": "/undo", "command": True,
                                                                       "confirmed": confirmed})
            await api.runs[json.loads(body)["run_id"]].task
        assert seen == [("command", False), ("turn", False), ("command", True), ("turn", False)]
    with_server(test)


def test_workspace_has_models_mode_themes_and_the_commands_the_page_may_run(sandbox, monkeypatch):
    fake_openrouter(monkeypatch, [text_reply("hi")])
    nc.st.auto_approve = True

    async def test(port, api):
        status, _, body = await request(port, "GET", "/v1/workspace")
        ws = json.loads(body)
        names = {c["name"] for c in ws["commands"]}
        assert status == 200 and ws["model"] == "z-ai/glm-5.3" and ws["mode"] == "build"
        assert ws["themes"]["opencode"] == nc.THEMES["opencode"] and "tokyonight" in ws["themes"]
        assert {"/memory", "/undo", "/cron", "/stats"} <= names and not names & {"/tab", "/q", "/provider", "/auto"}
        assert ws["think"] in ws["think_levels"] and ws["models"]
    with_server(test)


def test_mode_comes_with_the_message(sandbox, monkeypatch):
    from nanokit import modes
    fake_openrouter(monkeypatch, [text_reply("A plan.")])

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "plan it", "mode": "plan"})
        run = api.runs[json.loads(body)["run_id"]]
        await run.task
        assert modes.current_mode(run.tab) == "plan"          # that chat's mode
        status, _, _ = await request(port, "POST", "/v1/runs", {"input": "x", "mode": "yolo"})
        assert status == 400
    with_server(test)


def test_search_fork_and_export_a_chat(sandbox, monkeypatch):
    fake_openrouter(monkeypatch, [text_reply("Zebras are striped.")])

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "tell me about zebras"})
        run = api.runs[json.loads(body)["run_id"]]
        await run.task
        status, _, body = await request(port, "GET", "/v1/search?q=zebras")
        hits = json.loads(body)["data"]
        assert status == 200 and hits and hits[0]["id"] == run.session_id
        status, _, body = await request(port, "GET", "/v1/search?q=")
        assert json.loads(body)["data"] == []
        status, _, body = await request(port, "POST", f"/v1/sessions/{run.session_id}/fork", {})
        fork = json.loads(body)
        assert status == 200 and fork["id"] != run.session_id and fork["title"].startswith("fork of")
        status, _, body = await request(port, "GET", f"/v1/sessions/{fork['id']}")
        assert [t["role"] for t in json.loads(body)["turns"]] == ["user", "assistant"]
        status, _, body = await request(port, "GET", f"/v1/sessions/{run.session_id}/export?format=md")
        export = json.loads(body)
        assert status == 200 and export["filename"].endswith(".md") and "Zebras are striped." in export["content"]
        status, _, body = await request(port, "GET", f"/v1/sessions/{run.session_id}/export?format=json")
        assert json.loads(json.loads(body)["content"])["id"] == run.session_id
        status, _, _ = await request(port, "GET", f"/v1/sessions/{run.session_id}/export?format=pdf")
        assert status == 400
        status, _, _ = await request(port, "POST", "/v1/sessions/nope/fork", {})
        assert status == 404
    with_server(test)


def test_a_forked_claude_chat_gets_the_chat_so_far_with_its_first_message(sandbox):
    nc.st.backend = "sdk"
    nc.sessions_dir().mkdir(parents=True, exist_ok=True)
    (nc.sessions_dir() / "orig.json").write_text(json.dumps({"id": "orig", "title": "t", "backend": "sdk",
                                                              "messages": [], "screen": "> hi\nearlier answer"}))
    fork = server.api_fork("orig")
    data = json.loads((nc.sessions_dir() / f"{fork['id']}.json").read_text())
    assert data["sdk_session_id"] is None and "earlier answer" in data["handoff"]


# --- Chat history for every provider, a reply that's still running, files ---

def test_claude_chats_keep_their_own_copy_of_what_was_said(sandbox, monkeypatch):
    import asyncio
    Path("a.txt").write_text("hello\n")
    nc.st.backend = "sdk"
    nc.new_session()

    async def fake_sdk_query(text, images=None):
        await nc.run_tool("read", {"path": "a.txt"})
        nc.stream_text("It says hello.")
        nc.stream_end()
    monkeypatch.setattr(nc, "sdk_query", fake_sdk_query)
    asyncio.run(nc.send("what's in a.txt?", display="what's in a.txt?"))
    data = json.loads((nc.sessions_dir() / f"{nc.st.session['id']}.json").read_text())
    turns = web.session_turns(data)
    assert [t["role"] for t in turns] == ["user", "tool", "tool_result", "assistant"]
    assert turns[0]["text"] == "what's in a.txt?" and "hello" in turns[2]["text"] and turns[3]["text"] == "It says hello."
    assert "turns" in nc.SESSION_KEYS                       # kept when the chat is opened again and continued
    from nanokit import sessions
    assert "It says hello." in sessions.chat_body(data)     # and /search finds it


def test_older_claude_chats_come_from_claude_codes_transcript(sandbox, monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    folder = tmp_path / "claude" / "projects" / "-somewhere"
    folder.mkdir(parents=True)
    lines = [
        {"type": "user", "message": {"role": "user", "content": "fix the bug"}},
        {"type": "user", "isMeta": True, "message": {"role": "user", "content": "<system-reminder>x"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "mcp__nano__read", "input": {"path": "a.py"}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "print(1)"}]}]}},
        {"type": "assistant", "isSidechain": True, "message": {"role": "assistant", "content": "a sub-agent"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Fixed."}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Run it."}]}},
    ]
    (folder / "1234abcd-0000.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
    turns = web.session_turns({"backend": "sdk", "sdk_session_id": "1234abcd-0000", "messages": [], "screen": "old"})
    assert [(t["role"], t.get("text") or t.get("name")) for t in turns] == [
        ("user", "fix the bug"), ("tool", "read"), ("tool_result", "print(1)"), ("assistant", "Fixed.\n\nRun it.")]
    assert web.claude_turns("../../etc/passwd") == []


def test_a_reloaded_page_finds_the_reply_still_running(sandbox, monkeypatch):
    import asyncio
    release = asyncio.Event()

    async def slow_send(text, display=None, images=None):
        nc.st.session["title"] = "slow"
        nc.stream_text("Working on it")
        await release.wait()
    monkeypatch.setattr(nc, "_send", slow_send)

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "do it", "session_id": "chat-1"})
        run = api.runs[json.loads(body)["run_id"]]
        while run.status != "running":
            await asyncio.sleep(0.01)
        status, _, body = await request(port, "GET", "/v1/sessions/chat-1")   # no file yet: just the running turn
        data = json.loads(body)
        assert status == 200 and data["run"] == {"id": run.id, "status": "running", "prompt": "do it"}
        release.set()
        await run.task
        status, _, body = await request(port, "GET", "/v1/sessions/chat-1")
        assert "run" not in json.loads(body)
    with_server(test)


def test_files_are_saved_and_given_to_the_model(sandbox, monkeypatch):
    import base64
    requests = fake_openrouter(monkeypatch, [text_reply("Got them.")])
    text = base64.b64encode(b"name,age\nada,36\n").decode()
    pdf = base64.b64encode(b"%PDF-1.4\x00\x01binary").decode()

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/runs", {"input": [{"role": "user", "content": [
            {"type": "input_text", "text": "read these"},
            {"type": "input_file", "filename": "../people.csv", "file_data": "data:text/csv;base64," + text},
            {"type": "input_file", "filename": "report.pdf", "file_data": pdf}]}]})
        assert status == 202
        run = api.runs[json.loads(body)["run_id"]]
        await run.task
        sent = json.dumps(requests[0]["messages"])
        assert "ada,36" in sent and "report.pdf" in sent and "open it with your tools" in sent
        saved = sorted(p.name for p in (nc.project_dir() / "uploads").iterdir())
        assert len(saved) == 2 and saved[0].endswith("people.csv") and saved[1].endswith("report.pdf")
        status, _, _ = await request(port, "POST", "/v1/runs", {"input": [{"role": "user", "content": [
            {"type": "input_file", "filename": "x.txt"}]}]})
        assert status == 400
    with_server(test)


def test_a_read_only_server_tells_the_model_why_a_command_was_refused(sandbox, monkeypatch):
    requests = fake_openrouter(monkeypatch, [[tool_call_chunk("c1", "bash", {"command": "touch x"})], text_reply("ok")])
    nc.st.auto_approve = False                  # nanocode serve --host 0.0.0.0, without --yes

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "make a file"})
        await api.runs[json.loads(body)["run_id"]].task
        result = requests[1]["messages"][-1]["content"]
        assert "read-only" in result and "nanocode serve --yes" in result and "user denied" not in result
        assert not Path("x").exists()
    with_server(test)


def test_serve_yes_allows_edits_even_when_reachable_from_other_devices(sandbox, monkeypatch):
    import asyncio

    async def no_listen(*a, **k):
        raise OSError("test")
    monkeypatch.setattr(server.asyncio, "start_server", no_listen)
    monkeypatch.setattr(nc, "make_client", None)
    nc.st.backend = "api"
    nc.st.config = {"api": {"key": "k" * 16}}
    assert asyncio.run(server.serve(nc, "0.0.0.0", 1)) == 1 and nc.st.auto_approve is False
    assert asyncio.run(server.serve(nc, "0.0.0.0", 1, yes=True)) == 1 and nc.st.auto_approve is True


def test_delete_chats_over_the_api(sandbox, monkeypatch):
    import asyncio
    fake_openrouter(monkeypatch, [text_reply("Zebras are striped.")])
    release = asyncio.Event()

    async def test(port, api):
        ids = []
        for _ in range(3):
            status, _, body = await request(port, "POST", "/v1/runs", {"input": "zebras?"})
            run = api.runs[json.loads(body)["run_id"]]
            await run.task
            ids.append(run.session_id)
        status, _, body = await request(port, "DELETE", f"/v1/sessions/{ids[0]}")
        assert status == 200 and json.loads(body)["deleted"] == [ids[0]]
        status, _, _ = await request(port, "DELETE", f"/v1/sessions/{ids[0]}")
        assert status == 404
        status, _, body = await request(port, "GET", "/v1/search?q=zebras")
        assert ids[0] not in [h["id"] for h in json.loads(body)["data"]]
        status, _, body = await request(port, "POST", "/v1/sessions/delete", {"ids": [ids[1]]})
        assert json.loads(body)["deleted"] == [ids[1]]

        async def slow(text, display=None, images=None):
            nc.st.session["title"] = "slow"
            await release.wait()
        monkeypatch.setattr(nc, "_send", slow)
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "x", "session_id": ids[2]})
        run = api.runs[json.loads(body)["run_id"]]
        while run.status != "running":
            await asyncio.sleep(0.01)
        status, _, _ = await request(port, "POST", "/v1/sessions/delete", {"all": True})
        assert status == 409                                   # a reply is running in one of them
        release.set()
        await run.task
        status, _, body = await request(port, "POST", "/v1/sessions/delete", {"all": True})
        assert ids[2] in json.loads(body)["deleted"]
        status, _, body = await request(port, "GET", "/v1/sessions")
        assert json.loads(body)["data"] == []
        status, _, _ = await request(port, "POST", "/v1/sessions/delete", {})
        assert status == 400
    with_server(test)


# --- Files the model sends the user (send_file) ---

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def test_send_file_is_offered_only_to_the_apps(sandbox):
    for surface in ("terminal", "gateway", "acp", "headless"):        # chat apps and editors can't show files
        nc.SURFACE = surface
        assert "send_file" not in [t["name"] for t in nc.active_tools()]
    nc.SURFACE = "api"
    assert "send_file" in [t["name"] for t in nc.active_tools()]
    assert "send_file" in nc.build_system_prompt()


def test_the_model_sends_a_picture_and_the_app_gets_it(sandbox, monkeypatch):
    Path("chart.png").write_bytes(PNG)
    fake_openrouter(monkeypatch, [[tool_call_chunk("c1", "send_file", {"path": "chart.png", "caption": "sales"})],
                                  text_reply("Here's the chart.")])
    nc.st.auto_approve = False                     # a read-only server can still send files

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "draw it"})
        run = api.runs[json.loads(body)["run_id"]]
        await run.task
        sent = [e for e in run.events if e["event"] == "file"]
        assert len(sent) == 1 and sent[0]["name"] == "chart.png" and sent[0]["mime"] == "image/png"
        assert sent[0]["caption"] == "sales" and sent[0]["url"] == f"/v1/files/{sent[0]['id']}"
        Path("chart.png").write_bytes(b"changed")      # the app still gets what was sent
        raw, _ = await asyncio_open(port, sent[0]["url"])
        head, _, payload = raw.partition(b"\r\n\r\n")
        assert b" 200 " in head.split(b"\r\n")[0] and b"Content-Type: image/png" in head and b"inline" in head
        assert payload == PNG
        status, _, _ = await request(port, "GET", sent[0]["url"], key=None)
        assert status == 401
        status, _, _ = await request(port, "GET", "/v1/files/0000000000000000")
        assert status == 404
        status, _, _ = await request(port, "GET", "/v1/files/..%2fsecret")
        assert status == 404
        status, _, body = await request(port, "GET", f"/v1/sessions/{run.session_id}")
        turns = json.loads(body)["turns"]
        result = next(t for t in turns if t["role"] == "tool_result")["text"]
        assert result.startswith("sent to the user: chart.png") and f"[file:{sent[0]['id']}:image/png]" in result
    with_server(test)


async def asyncio_open(port, path):
    """The raw bytes of a GET (the response can be binary)."""
    import asyncio
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"GET {path} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {KEY}\r\n\r\n".encode())
    await writer.drain()
    data = await reader.read()
    writer.close()
    return data, None


def test_send_file_refuses_what_isnt_a_file(sandbox):
    import asyncio
    nc.st.serving = True
    text, err = asyncio.run(nc.run_tool("send_file", {"path": "nope.txt"}))
    assert err and "isn't a file" in text


def test_the_pages_javascript_parses(tmp_path):
    """A syntax error anywhere in the page's scripts breaks the whole page: every inline script must parse."""
    import re
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("node isn't installed")
    page = (Path(__file__).resolve().parent.parent / "nanokit" / "web" / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", page, re.S)
    assert len(scripts) >= 2
    for n, code in enumerate(scripts):
        path = tmp_path / f"script{n}.js"
        path.write_text(code, encoding="utf-8")
        done = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        assert done.returncode == 0, f"script {n} doesn't parse:\n{done.stderr[-2000:]}"
