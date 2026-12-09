import asyncio
import base64
import json
import time
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from api import server  # noqa: E402
from test_nanocode import mock_http, sse, tool_call_chunk  # noqa: E402

KEY = "test-key-123456"


def fake_openrouter(monkeypatch, replies):
    """Each model call gets the next reply: a list of stream chunks."""
    requests = []

    def handler(req):
        requests.append(json.loads(req.content))
        return sse(replies[min(len(requests), len(replies)) - 1])

    mock_http(monkeypatch, handler)
    nc.st.backend, nc.st.model, nc.st.openrouter_key = "api", "z-ai/glm-5.3", "k"
    return requests


def text_reply(text, tokens=(10, 2)):
    return [{"choices": [{"delta": {"content": text}}]},
            {"choices": [], "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1], "cost": 0.001}}]


async def request(port, method, path, body=None, key=KEY, headers=None, as_bytes=False):
    """Raw HTTP, so the test client isn't affected by the mocked httpx."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    data = json.dumps(body).encode() if body is not None else b""
    head = [f"{method} {path} HTTP/1.1", "Host: localhost", f"Content-Length: {len(data)}",
            "Content-Type: application/json"]
    if key:
        head.append(f"Authorization: Bearer {key}")
    head += [f"{k}: {v}" for k, v in (headers or {}).items()]
    writer.write(("\r\n".join(head) + "\r\n\r\n").encode() + data)
    await writer.drain()
    raw = await reader.read()
    writer.close()
    head, _, payload = raw.partition(b"\r\n\r\n")
    lines = head.decode().split("\r\n")
    status = int(lines[0].split()[1])
    hdrs = {k.lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:])}
    return status, hdrs, payload if as_bytes else payload.decode()


def sse_events(text):
    events = []
    for block in text.strip().split("\n\n"):
        name, data = None, None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data = line[6:]
        events.append((name, data if data == "[DONE]" else json.loads(data)))
    return events


def with_server(test):
    async def main():
        server.nc = nc
        nc.st.headless = nc.st.serving = True
        nc.new_session()
        api = server.ApiServer(KEY)
        srv = await asyncio.start_server(api.handle, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        try:
            return await test(port, api)
        finally:
            srv.close()
    return asyncio.run(main())


def test_auth_health_and_discovery(sandbox, monkeypatch):
    fake_openrouter(monkeypatch, [text_reply("hi")])

    async def test(port, api):
        assert (await request(port, "GET", "/health", key=None))[0] == 200
        assert (await request(port, "GET", "/v1/models", key=None))[0] == 401
        assert (await request(port, "GET", "/v1/models", key="wrong-key-0000"))[0] == 401
        status, _, body = await request(port, "GET", "/v1/models")
        assert status == 200 and json.loads(body)["data"][0]["id"] == "nanocode"
        caps = json.loads((await request(port, "GET", "/v1/capabilities"))[2])
        assert caps["features"]["responses_api"] and caps["auth"]["required"]
        tools = json.loads((await request(port, "GET", "/v1/tools"))[2])
        assert {"name": "read", "read_only": True} .items() <= next(t for t in tools if t["name"] == "read").items()
        assert (await request(port, "GET", "/v1/nope"))[0] == 404
        assert (await request(port, "POST", "/v1/chat/completions", {"messages": []}))[0] == 400

    with_server(test)


def test_chat_completion_runs_tools_and_answers(sandbox, monkeypatch):
    Path("app.py").write_text("")
    requests = fake_openrouter(monkeypatch, [
        [tool_call_chunk("c1", "glob", {"pattern": "*.py"})], text_reply("One file: app.py", (100, 5))])

    async def test(port, api):
        status, headers, body = await request(port, "POST", "/v1/chat/completions", {
            "model": "nanocode", "messages": [{"role": "system", "content": "Be brief."},
                                              {"role": "user", "content": "Which python files are there?"}]})
        assert status == 200, body
        data = json.loads(body)
        assert data["choices"][0]["message"]["content"] == "One file: app.py"
        assert data["usage"]["prompt_tokens"] == 100 + 0 and headers["x-nanocode-session-id"] == data["session_id"]
        prompt = requests[0]["messages"][-1]["content"]
        assert "Be brief." in prompt and "Which python files" in prompt
        assert requests[1]["messages"][-1]["role"] == "tool" and requests[1]["messages"][-1]["content"] == "app.py"
        assert (nc.sessions_dir() / f"{data['session_id']}.json").is_file()   # resumable in the app

    with_server(test)


def test_chat_completion_streams(sandbox, monkeypatch):
    fake_openrouter(monkeypatch, [[tool_call_chunk("c1", "glob", {"pattern": "*.md"})], text_reply("Nothing.")])

    async def test(port, api):
        status, headers, body = await request(port, "POST", "/v1/chat/completions", {
            "stream": True, "messages": [{"role": "user", "content": "find docs"}]})
        assert status == 200 and headers["content-type"] == "text/event-stream"
        events = sse_events(body)
        assert events[-1] == (None, "[DONE]")
        assert any(n == "nanocode.tool.progress" and d["tool"] == "glob" for n, d in events)
        text = "".join(d["choices"][0]["delta"].get("content", "") for n, d in events
                       if n is None and isinstance(d, dict) and "choices" in d)
        assert "Nothing." in text
        assert events[-2][1]["choices"][0]["finish_reason"] == "stop"

    with_server(test)


def test_responses_continue_a_conversation(sandbox, monkeypatch):
    requests = fake_openrouter(monkeypatch, [text_reply("Noted: 42."), text_reply("It was 42.")])

    async def test(port, api):
        first = json.loads((await request(port, "POST", "/v1/responses",
                                          {"input": "remember 42", "conversation": "demo"}))[2])
        assert first["status"] == "completed" and first["output_text"] == "Noted: 42."
        assert first["output"][-1]["content"][0]["text"] == "Noted: 42."
        second = json.loads((await request(port, "POST", "/v1/responses",
                                           {"input": "what number?", "conversation": "demo"}))[2])
        assert second["previous_response_id"] == first["id"] and second["session_id"] == first["session_id"]
        assert [m["content"] for m in requests[1]["messages"] if m["role"] == "user"] == ["remember 42", "what number?"]
        third = json.loads((await request(port, "POST", "/v1/responses",
                                          {"input": "and again?", "previous_response_id": first["id"]}))[2])
        assert third["session_id"] == first["session_id"]
        status, _, body = await request(port, "GET", f"/v1/responses/{first['id']}")
        assert status == 200 and json.loads(body)["id"] == first["id"]
        assert (await request(port, "DELETE", f"/v1/responses/{first['id']}"))[0] == 200
        assert (await request(port, "GET", f"/v1/responses/{first['id']}"))[0] == 404
        assert (await request(port, "POST", "/v1/responses", {"input": "x", "previous_response_id": "resp_x"}))[0] == 404

    with_server(test)
    assert "demo" in server.ApiServer(KEY).conversations   # stored on disk, survives a restart


def test_runs_events_and_status(sandbox, monkeypatch):
    fake_openrouter(monkeypatch, [[tool_call_chunk("c1", "glob", {"pattern": "*"})], text_reply("Done.")])

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "list files", "session_id": "my-run"})
        assert status == 202
        run_id = json.loads(body)["run_id"]
        events = sse_events((await request(port, "GET", f"/v1/runs/{run_id}/events"))[2])
        kinds = [n for n, _ in events]
        assert kinds[0] == "run.started" and kinds[-1] == "run.completed"
        assert "tool.started" in kinds and "tool.completed" in kinds and "delta" in kinds
        info = json.loads((await request(port, "GET", f"/v1/runs/{run_id}"))[2])
        assert info["status"] == "completed" and info["output"] == "Done." and info["session_id"] == "my-run"
        assert api.chats["my-run"].session["id"] == "my-run" and api.runs[run_id].tab is api.chats["my-run"]

    with_server(test)


def test_read_only_permissions_deny_edits(sandbox, monkeypatch):
    fake_openrouter(monkeypatch, [[tool_call_chunk("c1", "write", {"path": "x.txt", "content": "hi"})],
                                  text_reply("Couldn't write.")])

    async def test(port, api):
        nc.st.auto_approve = False      # "api": {"permissions": "read-only"}
        status, _, body = await request(port, "POST", "/v1/chat/completions",
                                        {"messages": [{"role": "user", "content": "write x.txt"}]})
        assert status == 200 and not Path("x.txt").exists()

    with_server(test)


def test_providers_are_listed_and_switched(sandbox, monkeypatch):
    """The page's provider switch: what /provider does in the terminal, over the API."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "k-test")
    fake_openrouter(monkeypatch, [text_reply("hello again")])

    async def test(port, api):
        status, _, body = await request(port, "GET", "/v1/providers")
        listed = json.loads(body)
        router = next(p for p in listed["data"] if p["id"] == "openrouter")
        assert status == 200 and [p["id"] for p in listed["data"]] == list(nc.PROVIDERS)
        assert listed["provider"] == nc.st.provider == "claude" and listed["permissions"] == "auto"
        assert router["ready"] and router["problem"] is None and router["model"] == "openrouter/auto-code"
        assert all(p["ready"] == (p["problem"] is None) for p in listed["data"])
        # what can't be done says why, and changes nothing
        assert (await request(port, "POST", "/v1/provider", {"provider": "nope"}))[0] == 400
        nc.st.auto_approve = False                      # "api": {"permissions": "read-only"}
        status, _, body = await request(port, "POST", "/v1/provider", {"provider": "openrouter"})
        assert status == 400 and "read-only" in body
        nc.st.auto_approve = True
        api.runs["run_busy"] = types.SimpleNamespace(done=False)       # a reply is being written
        status, _, body = await request(port, "POST", "/v1/provider", {"provider": "openrouter"})
        assert status == 409 and "wait for it" in body
        del api.runs["run_busy"]
        assert nc.st.provider == "claude"
        # the switch
        nc.st.config["permissions"] = "ask"             # the terminal's setting: the server keeps its own
        status, _, body = await request(port, "POST", "/v1/provider", {"provider": "OpenRouter"})
        assert status == 200, body
        switched = json.loads(body)
        assert switched["provider"] == nc.st.provider == "openrouter" and switched["label"] == "OpenRouter"
        assert switched["model"] == nc.st.model == "openrouter/auto-code" and switched["backend"] == "api"
        assert nc.st.auto_approve and nc.load_config()["provider"] == "openrouter"
        workspace = json.loads((await request(port, "GET", "/v1/workspace"))[2])
        assert workspace["provider"] == "openrouter" and workspace["model"] == "openrouter/auto-code"
        assert (await request(port, "POST", "/v1/provider", {"provider": "openrouter"}))[0] == 200   # already on it
        # a chat made with another provider of the same kind goes on with this provider's model
        nc.ensure_project_dir()
        nc.sessions_dir().mkdir(parents=True, exist_ok=True)
        chat = {"id": "other", "title": "older", "backend": "api", "provider": "openai", "model": "gpt-4o", "messages": []}
        (nc.sessions_dir() / "other.json").write_text(json.dumps(chat))
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "hello again", "session_id": "other"})
        run = api.runs[json.loads(body)["run_id"]]
        await run.task
        assert run.status == "completed" and run.tab.session["id"] == "other" and run.tab.model == "openrouter/auto-code"
        assert nc.st.model == "openrouter/auto-code"
        assert json.loads((nc.sessions_dir() / "other.json").read_text())["provider"] == "openrouter"
        monkeypatch.setattr(nc, "provider_status", lambda name: "Ollama isn't running" if name == "ollama" else None)
        status, _, body = await request(port, "POST", "/v1/provider", {"provider": "ollama"})
        assert status == 400 and "Ollama isn't running" in body and nc.st.provider == "openrouter"
        listed = json.loads((await request(port, "GET", "/v1/providers"))[2])
        ollama = next(p for p in listed["data"] if p["id"] == "ollama")
        assert not ollama["ready"] and ollama["problem"] == "Ollama isn't running"

    with_server(test)


def test_a_chat_keeps_its_history_when_the_page_switches_to_claude(sandbox, monkeypatch):
    """Switching from an API provider onto the Claude subscription used to save the chat after the switch, when
    its messages are written as [] (Claude keeps the conversation): everything said before was lost."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "k-test")
    nc.st.config["provider"] = "openrouter"
    nc.apply_config("openrouter")
    nc.st.auto_approve = True

    class FakeClient:
        async def disconnect(self):
            pass

        async def set_model(self, model):
            pass

    async def fake_client(resume=None):
        return FakeClient()
    monkeypatch.setattr(nc, "make_client", fake_client)
    monkeypatch.setattr(nc, "sdk", nc.sdk or object())

    async def test(port, api):
        nc.st.session["title"] = "a chat on OpenRouter"
        nc.st.messages[:] = [{"role": "user", "content": "first question"},
                             {"role": "assistant", "content": "first answer"}]
        sid = nc.st.session["id"]
        status, _, body = await request(port, "POST", "/v1/provider", {"provider": "claude"})
        assert status == 200, body
        saved = json.loads((nc.sessions_dir() / f"{sid}.json").read_text())
        said = json.dumps(saved)
        assert "first question" in said and "first answer" in said
        assert nc.st.session["id"] == sid and nc.st.session.get("turns")
        nc.save_session()                               # saved again on Claude: the turns stay
        assert "first answer" in (nc.sessions_dir() / f"{sid}.json").read_text()

    with_server(test)


def test_several_chats_are_answered_at_once(sandbox, monkeypatch):
    """Each chat runs in its own tab: one chat's reply doesn't wait for another's. Turns of one chat still go one
    at a time, and a provider switch saves every open chat first (converted when it's opened again)."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "k-test")
    nc.st.config["provider"] = "openrouter"
    nc.apply_config("openrouter")
    nc.st.auto_approve = True
    gate, started = asyncio.Event(), []

    async def fake_send(text, display=None, images=None):
        started.append((nc.st.session["id"], text, nc.st.current_tab()))
        nc.st.session["title"] = nc.st.session.get("title") or text
        nc.st.messages.append({"role": "user", "content": text})
        await gate.wait()
        nc.st.messages.append({"role": "assistant", "content": f"answer to {text}"})
        nc.save_session()
    monkeypatch.setattr(nc, "send", fake_send)

    class FakeClient:
        async def disconnect(self):
            pass

        async def set_model(self, model):
            pass

    async def fake_client(resume=None):
        return FakeClient()
    monkeypatch.setattr(nc, "make_client", fake_client)
    monkeypatch.setattr(nc, "sdk", nc.sdk or object())

    async def start(body):
        status, _, text = await request(port_box[0], "POST", "/v1/runs", body)
        assert status == 202, text
        return api_box[0].runs[json.loads(text)["run_id"]]

    port_box, api_box = [], []

    async def test(port, api):
        port_box.append(port)
        api_box.append(api)
        a = await start({"input": "question a", "session_id": "chat-a"})
        b = await start({"input": "question b", "session_id": "chat-b"})
        again = await start({"input": "more a", "session_id": "chat-a"})
        for _ in range(100):
            if len(started) >= 2:
                break
            await asyncio.sleep(0.01)
        # both chats are being answered, each in its own tab; the second turn of chat a waits for the first
        assert sorted(s[0] for s in started) == ["chat-a", "chat-b"] and started[0][2] is not started[1][2]
        assert a.status == b.status == "running" and again.status == "queued"
        assert a.tab in nc.st.tabs and b.tab in nc.st.tabs and nc.st.active_tab.session.get("title") is None
        # nothing that needs every chat idle happens meanwhile
        assert (await request(port, "POST", "/v1/provider", {"provider": "claude"}))[0] == 409
        assert (await request(port, "POST", "/v1/sessions/delete", {"ids": ["chat-b"]}))[0] == 409
        gate.set()
        await asyncio.gather(a.task, b.task, again.task)
        assert a.status == b.status == again.status == "completed" and again.tab is a.tab
        assert [m["content"] for m in a.tab.messages] == ["question a", "answer to question a", "more a",
                                                          "answer to more a"]
        # a provider switch saves the open chats on the old provider and closes them
        status, _, body = await request(port, "POST", "/v1/provider", {"provider": "claude"})
        assert status == 200, body
        assert not api.chats and a.tab not in nc.st.tabs
        saved = json.loads((nc.sessions_dir() / "chat-a.json").read_text())
        assert "answer to more a" in json.dumps(saved)
        # opened again on Claude: converted, with its history
        gate.clear()
        c = await start({"input": "on claude now", "session_id": "chat-a"})
        for _ in range(100):
            if c.tab is not None and c.status == "running" and len(started) == 4:
                break
            await asyncio.sleep(0.01)
        assert "answer to more a" in json.dumps(c.tab.session.get("turns"))
        gate.set()
        await c.task
        # deleting a chat closes its tab; only so many idle chats stay open
        assert (await request(port, "POST", "/v1/sessions/delete", {"ids": ["chat-a"]}))[0] == 200
        assert "chat-a" not in api.chats and c.tab not in nc.st.tabs
        await start({"input": "x", "session_id": "chat-x"})
        await start({"input": "y", "session_id": "chat-y"})
        await asyncio.gather(*(r.task for r in api.runs.values()))
        await api.close_idle_chats(keep=1)
        assert list(api.chats) == ["chat-y"] and (nc.sessions_dir() / "chat-x.json").is_file()

    with_server(test)


def test_a_running_chat_opened_again_shows_its_message_once(sandbox, monkeypatch):
    """A Claude chat's transcript is written while the turn runs: the page, opening that chat mid-reply, gets the
    history up to that turn (the turn itself comes with the run's events), not the message twice."""
    gate = asyncio.Event()

    async def fake_send(text, display=None, images=None):
        nc.st.session["title"] = nc.st.session.get("title") or text
        nc.st.messages.append({"role": "user", "content": text})
        nc.st.messages.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": "t1", "type": "function", "function": {"name": "glob", "arguments": "{}"}}]})
        nc.save_session()                               # what Claude Code's transcript has, mid-turn
        await gate.wait()
        nc.st.messages.append({"role": "tool", "tool_call_id": "t1", "content": "a.py"})
        nc.st.messages.append({"role": "assistant", "content": f"answer to {text}"})
        nc.save_session()
    monkeypatch.setattr(nc, "send", fake_send)

    async def test(port, api):
        gate.set()
        first = json.loads((await request(port, "POST", "/v1/runs", {"input": "first", "session_id": "c"}))[2])
        await api.runs[first["run_id"]].task
        gate.clear()
        run = api.runs[json.loads((await request(port, "POST", "/v1/runs", {"input": "second", "session_id": "c"}))[2])["run_id"]]
        for _ in range(100):
            if run.asked_before is not None and "second" in (nc.sessions_dir() / "c.json").read_text():
                break
            await asyncio.sleep(0.01)
        data = json.loads((await request(port, "GET", "/v1/sessions/c"))[2])
        said = [t["text"] for t in data["turns"] if t["role"] == "user"]
        assert said == ["first"] and data["run"]["prompt"] == "second" and run.asked_before == 1
        assert [t["role"] for t in data["turns"]][-1] == "assistant"     # nothing of the running turn
        gate.set()
        await run.task
        data = json.loads((await request(port, "GET", "/v1/sessions/c"))[2])
        assert [t["text"] for t in data["turns"] if t["role"] == "user"] == ["first", "second"] and "run" not in data

    with_server(test)


def test_a_chats_context_rename_and_auto_compact(sandbox, monkeypatch):
    """The page's chat top bar: how full the chat's context is, renaming it, and auto compact on or off."""
    fake_openrouter(monkeypatch, [text_reply("Zebras are striped.")])

    async def test(port, api):
        run = api.runs[json.loads((await request(port, "POST", "/v1/runs", {"input": "tell me about zebras", "session_id": "z"}))[2])["run_id"]]
        await run.task
        status, _, body = await request(port, "GET", "/v1/sessions/z/context")
        ctx = json.loads(body)
        assert status == 200 and ctx["messages"] == 2 and ctx["context_length"] == 150_000
        assert 0 < ctx["used_tokens"] < 150_000 and ctx["percent"] == round(100 * ctx["used_tokens"] / 150_000, 1)
        assert ctx["cost"] > 0 and ctx["auto_compact"] and ctx["auto_compact_applies"] and 0 < ctx["auto_compact_at"] < 100
        assert not ctx["can_compact"]                    # one message: nothing to summarize yet
        assert (await request(port, "GET", "/v1/sessions/nope/context"))[0] == 404
        # rename: the file, the list, and the open chat (whose next save keeps it)
        status, _, body = await request(port, "POST", "/v1/sessions/z/rename", {"title": "  All about   zebras "})
        assert status == 200 and json.loads(body)["title"] == "All about zebras"
        assert json.loads((nc.sessions_dir() / "z.json").read_text())["title"] == "All about zebras"
        assert api.chats["z"].session["title"] == "All about zebras"
        listed = json.loads((await request(port, "GET", "/v1/sessions"))[2])["data"]
        assert listed[0]["title"] == "All about zebras"
        assert (await request(port, "POST", "/v1/sessions/z/rename", {"title": "  "}))[0] == 400
        assert (await request(port, "POST", "/v1/sessions/nope/rename", {"title": "x"}))[0] == 404
        # auto compact off and on again, saved in the config
        assert (await request(port, "POST", "/v1/context", {"auto_compact": "no"}))[0] == 400
        assert (await request(port, "POST", "/v1/context", {"auto_compact": False}))[0] == 200
        assert nc.load_config()["auto_compact"] is False
        assert json.loads((await request(port, "GET", "/v1/sessions/z/context"))[2])["auto_compact"] is False
        assert (await request(port, "POST", "/v1/context", {"auto_compact": True}))[0] == 200
        assert "auto_compact" not in nc.load_config()
        nc.st.auto_approve = False
        assert (await request(port, "POST", "/v1/context", {"auto_compact": False}))[0] == 400

    with_server(test)


def test_tools_run_by_claude_stream_while_the_turn_runs(sandbox, monkeypatch):
    """On the Claude subscription, nanocode's tools are called from Claude's connection: a task made when the chat
    was opened, not the turn's. Their events still go to the turn that's running, as they happen."""
    import contextvars
    seen_mid_turn = []

    async def fake_send(text, display=None, images=None):
        nc.st.session["title"] = text
        tab = nc.st.current_tab()
        connection = contextvars.Context()          # Claude's connection: the chat's tab, no turn of its own
        connection.run(nc.CURRENT_TAB.set, tab)
        await connection.run(asyncio.ensure_future, nc.run_tool("glob", {"pattern": "*"}))
        running = next(r for r in api_box[0].runs.values() if r.tab is tab)
        seen_mid_turn.extend(e["event"] for e in running.events)
        nc.emit("delta", text="done")
    monkeypatch.setattr(nc, "send", fake_send)
    api_box = []

    async def test(port, api):
        api_box.append(api)
        body = json.loads((await request(port, "POST", "/v1/runs", {"input": "look around", "session_id": "t"}))[2])
        run = api.runs[body["run_id"]]
        await run.task
        assert run.status == "completed"
        assert "tool.started" in seen_mid_turn and "tool.completed" in seen_mid_turn     # before the turn ended
        assert [t["name"] for t in run.tools] == ["glob"] and run.tab.events is None     # nothing left behind

    with_server(test)


def test_a_claude_connection_made_during_a_turn_streams_the_next_turns_tools(sandbox, monkeypatch):
    """Claude's connection is sometimes made during a turn (memory changed, a reconnect, a chat's first turn after
    it was closed). Its background task must not keep that turn as where events go: the next turn's tools would
    stream to a turn that's over, and show only when the chat is opened again."""
    import dataclasses

    class FakeClient:
        def __init__(self, options=None):
            self.calls = asyncio.Queue()

        async def connect(self):                      # like the SDK: a reader task, made in this context
            self.reader = asyncio.ensure_future(self.read())

        async def read(self):
            while True:
                name, args, done = await self.calls.get()
                done.set_result(await nc.run_tool(name, args))

        async def disconnect(self):
            self.reader.cancel()

    @dataclasses.dataclass
    class Options:
        mcp_servers: dict = None
        model: str = None
        allowed_tools: list = None
        disallowed_tools: list = None
        system_prompt: str = None
        include_partial_messages: bool = False
        resume: str = None
        cwd: str = None
        setting_sources: list = None
        strict_mcp_config: bool = False
        can_use_tool: object = None
    fake_sdk = types.SimpleNamespace(ClaudeSDKClient=FakeClient, ClaudeAgentOptions=Options, SdkMcpTool=lambda **kw: kw,
                                     create_sdk_mcp_server=lambda **kw: kw, PermissionResultDeny=lambda **kw: kw)
    monkeypatch.setattr(nc, "sdk", fake_sdk)
    seen = []

    async def fake_send(text, display=None, images=None):
        nc.st.session["title"] = "t"
        if text == "first":
            nc.st.client = await nc.make_client()     # connected during this turn (e.g. memory changed)
            return
        done = asyncio.get_running_loop().create_future()
        await nc.st.client.calls.put(("glob", {"pattern": "*"}, done))
        await done
        running = next(r for r in boxes[0].runs.values() if r.prompt == text)
        seen.extend(e["event"] for e in running.events)
    monkeypatch.setattr(nc, "send", fake_send)
    boxes = []

    async def test(port, api):
        boxes.append(api)
        for text in ("first", "second"):
            body = json.loads((await request(port, "POST", "/v1/runs", {"input": text, "session_id": "c"}))[2])
            await api.runs[body["run_id"]].task
        assert "tool.started" in seen and "tool.completed" in seen        # the second turn got its tool, live
        first = next(r for r in api.runs.values() if r.prompt == "first")
        assert not any(e["event"].startswith("tool.") for e in first.events)

    with_server(test)


def test_provider_settings_from_the_page(sandbox, monkeypatch):
    """Settings on the page: a key saved (never sent back whole), a provider added, used and removed."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    async def test(port, api):
        listed = json.loads((await request(port, "GET", "/v1/providers"))[2])
        openai = next(p for p in listed["data"] if p["id"] == "openai")
        assert listed["editable"] and openai["key"] is None and openai["takes_key"] and not openai["ready"]
        # a key
        status, _, body = await request(port, "POST", "/v1/providers/openai", {"api_key": "sk-abcdefghijklmnop"})
        assert status == 200, body and "sk-abcdefghijklmnop" not in body
        openai = next(p for p in json.loads(body)["data"] if p["id"] == "openai")
        assert openai["ready"] and openai["key_source"] == "config" and openai["key"] == "sk-abc…mnop"
        assert nc.load_config()["api_keys"]["openai"] == "sk-abcdefghijklmnop"
        await request(port, "POST", "/v1/providers/openai", {"api_key": ""})       # removed
        assert "api_keys" not in nc.load_config()
        # a new provider
        bad = await request(port, "POST", "/v1/providers", {"id": "my proxy", "base_url": "https://x/v1"})
        assert bad[0] == 400 and "letters" in bad[2]
        assert (await request(port, "POST", "/v1/providers", {"id": "openai", "base_url": "https://x/v1"}))[0] == 400
        assert (await request(port, "POST", "/v1/providers", {"id": "proxy", "base_url": "ftp://x"}))[0] == 400
        status, _, body = await request(port, "POST", "/v1/providers", {
            "id": "proxy", "label": "My proxy", "base_url": "https://llm.example.com/v1/", "api_key": "secret-key-123456",
            "models": "big-model, small-model"})
        assert status == 200, body and "secret-key-123456" not in body
        proxy = next(p for p in json.loads(body)["data"] if p["id"] == "proxy")
        assert proxy["label"] == "My proxy" and proxy["user_added"] and proxy["ready"]
        assert proxy["base_url"] == "https://llm.example.com/v1" and proxy["models_list"] == ["big-model", "small-model"]
        assert nc.load_config()["providers"]["proxy"]["api_key"] == "secret-key-123456"
        # it can be switched to, and is still there after the config is read again (a restart)
        status, _, body = await request(port, "POST", "/v1/provider", {"provider": "proxy"})
        assert status == 200, body
        assert nc.st.provider == "proxy" and nc.st.model == "big-model"
        assert nc.API_PROVIDERS["proxy"].url() == "https://llm.example.com/v1/chat/completions"
        nc.st.config = nc.load_config()
        assert nc.apply_config() is None and nc.st.provider == "proxy"
        nc.st.auto_approve = True                       # apply_config set the terminal's permission
        assert (await request(port, "DELETE", "/v1/providers/proxy"))[0] == 400     # in use
        assert (await request(port, "DELETE", "/v1/providers/openai"))[0] == 400    # built in
        monkeypatch.setenv("OPENROUTER_API_KEY", "k-test")
        assert (await request(port, "POST", "/v1/provider", {"provider": "openrouter"}))[0] == 200
        status, _, body = await request(port, "DELETE", "/v1/providers/proxy")
        assert status == 200 and "proxy" not in nc.PROVIDERS and "providers" not in nc.load_config()
        # a read-only server changes nothing
        nc.st.auto_approve = False
        status, _, body = await request(port, "POST", "/v1/providers/openai", {"api_key": "sk-abcdefghijklmnop"})
        assert status == 400 and "read-only" in body and "api_keys" not in nc.load_config()

    with_server(test)


def test_settings_make_and_keep_a_key(sandbox, monkeypatch):
    server.nc = nc
    nc.st.config = {}
    host, port, key = server.api_settings()
    assert (host, port) == ("127.0.0.1", 8765) and len(key) >= 32
    assert server.api_settings()[2] == key and nc.load_config()["api"]["key"] == key
    monkeypatch.setenv("NANOCODE_API_KEY", "from-env-key")
    assert server.api_settings(port=9000) == ("127.0.0.1", 9000, "from-env-key")


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 24


def b64(data):
    return base64.b64encode(data).decode()


def test_message_content(sandbox):
    assert server.message_text([{"type": "text", "text": "a"}, {"type": "input_text", "text": "b"}]) == "a\nb"
    with pytest.raises(server.ApiError):
        server.message_text([{"type": "input_audio", "input_audio": {}}])
    prompt, history, instructions, images = server.api_prompt(
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "q1"},
         {"role": "assistant", "content": "a1"}, {"role": "user", "content": "q2"}])
    assert (prompt, history, instructions, images) == ("q2", [("user", "q1"), ("assistant", "a1")], "sys", [])
    assert "Our conversation so far" in server.api_with_history("q2", history)


def test_image_parts(sandbox):
    # chat completions, Responses and Anthropic shapes; the type comes from the bytes, not the label
    text, images = server.content_parts([
        {"type": "text", "text": "look"},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64(JPEG)}"}},
        {"type": "input_image", "image_url": f"data:image/png;base64,{b64(PNG)}"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64(PNG)}}])
    assert text == "look" and images == [("image/jpeg", JPEG), ("image/png", PNG), ("image/png", PNG)]
    assert server.content_parts([{"type": "image_url", "image_url": {"url": b64(PNG)}}])[1] == [("image/png", PNG)]
    assert server.message_text(["hi", {"type": "image_url", "image_url": {"url": "x"}}]) == "hi\n[image]"
    for url in ("https://example.com/a.png", "data:image/png;base64,not base64!", f"data:image/png,{b64(PNG)}",
                f"data:image/png;base64,{b64(b'just text')}"):
        with pytest.raises(server.ApiError):
            server.content_parts([{"type": "image_url", "image_url": {"url": url}}])


def test_chat_completion_with_an_image(sandbox, monkeypatch):
    requests = fake_openrouter(monkeypatch, [text_reply("A red square."), text_reply("Still red.")])

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": [
            {"type": "text", "text": "what is this?"},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64(PNG)}"}}]}]},
            headers={"X-Nanocode-Session-Id": "pics"})
        assert status == 200 and json.loads(body)["choices"][0]["message"]["content"] == "A red square."
        sent = requests[0]["messages"][-1]["content"]
        assert sent[0] == {"type": "text", "text": "what is this?"}
        assert sent[1]["image_url"]["url"] == f"data:image/png;base64,{b64(PNG)}"
        saved = json.loads((nc.sessions_dir() / "pics.json").read_text())
        name = saved["messages"][0]["images"][0]
        assert b64(PNG) not in json.dumps(saved) and (nc.project_dir() / "images" / name).read_bytes() == PNG
        # next turn in the same session: only text is sent, and the image is still in the history
        await request(port, "POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "and now?"}]},
                      headers={"X-Nanocode-Session-Id": "pics"})
        assert requests[1]["messages"][1]["content"][1]["image_url"]["url"].endswith(b64(PNG))

    with_server(test)


def test_images_for_ollama(sandbox):
    name = nc.save_image(PNG, "image/png")
    msgs = nc.to_ollama_messages([{"role": "user", "content": "see", "images": [name]}])
    assert msgs == [{"role": "user", "content": "see", "images": [b64(PNG)]}]


def test_images_for_claude_subscription(sandbox, monkeypatch):
    name = nc.save_image(JPEG, "image/jpeg")
    sent = []

    class Client:
        async def query(self, prompt):
            sent.extend([m async for m in prompt])

        async def receive_response(self):
            return
            yield

    monkeypatch.setattr(nc.st, "client", Client())
    monkeypatch.setattr(nc, "sdk", type("sdk", (), {"StreamEvent": None, "types": None}))
    asyncio.run(nc.sdk_query("what's this?", [name]))
    content = sent[0]["message"]["content"]
    assert content[0] == {"type": "text", "text": "what's this?"}
    assert content[1]["source"] == {"type": "base64", "media_type": "image/jpeg", "data": b64(JPEG)}


def test_saved_images_are_not_committed(sandbox):
    nc.save_image(PNG, "image/png")
    ignored = (nc.project_dir() / ".gitignore").read_text().splitlines()
    assert "images/" in ignored and "api.json" in ignored


def test_run_stops_when_the_client_disconnects():
    async def main():
        server.nc = nc
        nc.st.backend = "api"
        api = server.ApiServer(KEY)
        run = server.ApiRun("hi")
        run.started = True

        async def forever():
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                run.finish("cancelled")
                raise
        run.task = asyncio.ensure_future(forever())
        await asyncio.sleep(0)                        # the turn is running
        reader = asyncio.StreamReader()
        reader.feed_eof()                             # the client closed the connection
        await api.stop_on_disconnect(reader, run)
        await asyncio.sleep(0)
        return run.status
    assert asyncio.run(main()) == "cancelled"


def test_slow_clients_and_too_many_queued_runs_are_refused(monkeypatch):
    monkeypatch.setattr(server, "API_HEADER_TIMEOUT", 0.2)

    async def test(port, api):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"POST /v1/runs HTTP/1.1\r\n")      # ...and never finishes the headers
        await writer.drain()
        closed = await asyncio.wait_for(reader.read(), 3)
        writer.close()
        for _ in range(server.API_MAX_QUEUED):
            run = server.ApiRun("x")
            api.runs[run.id] = run
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "hi"})
        return closed, status, body
    closed, status, body = with_server(test)
    assert closed == b""
    assert status == 429 and "already waiting" in body


# --- Images for text-only models, files sent with messages, editing and deleting your messages ---

def test_a_model_that_cant_see_images_gets_a_note_instead(sandbox, monkeypatch):
    """Z.AI's GLM models take only text: an image part made every request of the chat fail. The first refusal is
    remembered and the turn goes on at once with a note saying where the image is; a provider known to be
    text-only gets the note from the start."""
    from test_nanocode import mock_http, sse
    sent = []

    def handler(req):
        body = json.loads(req.content)
        sent.append(body["messages"])
        if any(isinstance(m["content"], list) for m in body["messages"]):
            return httpx.Response(400, json={"error": {"message": "messages.content.type is invalid, allowed values: ['text']"}})
        return sse(text_reply("I can't see it"))
    import httpx
    mock_http(monkeypatch, handler)
    nc.st.backend, nc.st.model, nc.st.openrouter_key = "api", "some/text-model", "k"

    async def test(port, api):
        body = {"input": [{"role": "user", "content": [{"type": "input_text", "text": "what's this?"},
                                                        {"type": "input_image", "image_url": f"data:image/png;base64,{b64(PNG)}"}]}],
                "session_id": "img"}
        run = api.runs[json.loads((await request(port, "POST", "/v1/runs", body))[2])["run_id"]]
        await run.task
        assert run.status == "completed" and run.text == "I can't see it"
        assert isinstance(sent[0][-1]["content"], list)                       # tried with the image once
        note = sent[-1][-1]["content"]
        assert isinstance(note, str) and note.startswith("what's this?") and "can't see images" in note and ".png" in note
        assert ("images", "some/text-model") in nc.st.no_think
        # the image is kept with the chat: shown again, and served to the page
        turns = json.loads((await request(port, "GET", "/v1/sessions/img"))[2])["turns"]
        name = turns[0]["images"][0]
        status, headers, data = await request(port, "GET", f"/v1/images/{name}", as_bytes=True)
        assert status == 200 and data == PNG and headers["content-type"] == "image/png"
        assert (await request(port, "GET", "/v1/images/..%2F..%2Fconfig.json"))[0] == 404
        assert (await request(port, "GET", "/v1/images/nope.png"))[0] == 404
    with_server(test)
    # a provider that says which of its models are text-only: no failed request first
    zai = nc.API_PROVIDERS["zai"]
    assert not zai.sees_images("glm-5.4") and zai.sees_images("glm-5v")
    nc.st.config["providers"] = {"zai": {"vision": True}}
    assert zai.sees_images("glm-5.4")                                   # the config wins


def test_a_pasted_text_or_file_can_be_opened_again(sandbox, monkeypatch):
    fake_openrouter(monkeypatch, [text_reply("Read it.")])

    async def test(port, api):
        body = {"input": [{"role": "user", "content": [{"type": "input_text", "text": "check this log"},
                                                        {"type": "input_file", "filename": "pasted-text-1.txt",
                                                         "file_data": "data:text/plain;base64," + b64("line one\nline two ✓".encode())}]}],
                "session_id": "p"}
        run = api.runs[json.loads((await request(port, "POST", "/v1/runs", body))[2])["run_id"]]
        await run.task
        turns = json.loads((await request(port, "GET", "/v1/sessions/p"))[2])["turns"]
        path = turns[0]["text"].split('<file path="')[1].split('"')[0]
        name = path.split("/")[-1]
        status, headers, data = await request(port, "GET", "/v1/uploads/" + name, as_bytes=True)
        assert status == 200 and data.decode() == "line one\nline two ✓" and headers["content-type"].startswith("text/plain")
        assert (await request(port, "GET", "/v1/uploads/..%2Fapi.json"))[0] == 404
        assert (await request(port, "GET", "/v1/uploads/.hidden"))[0] == 404
    with_server(test)


def test_your_messages_can_be_deleted_or_edited(sandbox, monkeypatch):
    fake_openrouter(monkeypatch, [text_reply("answer")])

    async def test(port, api):
        for text in ("one", "two", "three"):
            run = api.runs[json.loads((await request(port, "POST", "/v1/runs", {"input": text, "session_id": "e"}))[2])["run_id"]]
            await run.task
        said = lambda: [t["text"] for t in json.loads(_said[0])["turns"] if t["role"] == "user"]   # noqa: E731
        _said = [None]

        async def users():
            _said[0] = (await request(port, "GET", "/v1/sessions/e"))[2]
            return said()
        # delete "two" and its reply: the others stay, with theirs
        status, _, body = await request(port, "POST", "/v1/sessions/e/remove", {"message": 1})
        assert status == 200 and json.loads(body)["messages"] == 2
        assert await users() == ["one", "three"]
        assert [m["content"] for m in api.chats["e"].messages] == ["one", "answer", "three", "answer"]
        # edit "three": it and everything after it go (the page then sends the new text)
        assert (await request(port, "POST", "/v1/sessions/e/remove", {"message": 1, "following": True}))[0] == 200
        assert await users() == ["one"]
        assert (await request(port, "POST", "/v1/sessions/e/remove", {"message": 5}))[0] == 404
        assert (await request(port, "POST", "/v1/sessions/e/remove", {"message": "1"}))[0] == 400
        assert (await request(port, "POST", "/v1/sessions/nope/remove", {"message": 0}))[0] == 404
        api.runs["busy"] = types.SimpleNamespace(done=False, session_id="e", command=False)
        assert (await request(port, "POST", "/v1/sessions/e/remove", {"message": 0}))[0] == 409
        del api.runs["busy"]
    with_server(test)


def test_editing_a_claude_chat_goes_on_in_a_new_conversation(sandbox, monkeypatch):
    """Claude Code's conversation can't be changed: the chat goes on in a new one, which gets the chat as it is now."""
    disconnected = []

    class FakeClient:
        async def disconnect(self):
            disconnected.append(True)

    async def fake_client(resume=None):
        return FakeClient()
    monkeypatch.setattr(nc, "make_client", fake_client)
    monkeypatch.setattr(nc, "sdk", nc.sdk or object())
    nc.st.backend, nc.st.provider, nc.st.model = "sdk", "claude", "claude-opus-5-5"
    nc.ensure_project_dir()
    nc.sessions_dir().mkdir(parents=True, exist_ok=True)
    turns = [{"role": "user", "text": "first"}, {"role": "assistant", "text": "reply one"},
             {"role": "user", "text": "second"}, {"role": "tool", "id": "t", "name": "glob", "arguments": {}},
             {"role": "tool_result", "id": "t", "text": "x"}, {"role": "assistant", "text": "reply two"}]
    (nc.sessions_dir() / "c.json").write_text(json.dumps({"id": "c", "title": "a Claude chat", "backend": "sdk",
                                                          "sdk_session_id": "abc", "turns": turns, "messages": []}))

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/sessions/c/remove", {"message": 1})
        assert status == 200, body
        saved = json.loads((nc.sessions_dir() / "c.json").read_text())
        assert [t["text"] for t in saved["turns"] if t["role"] == "user"] == ["first"]
        assert saved["sdk_session_id"] is None and "reply one" in saved["handoff"] and "second" not in saved["handoff"]
        assert disconnected and api.chats["c"].client is None
    with_server(test)


def test_an_event_stream_resumes_and_keeps_an_idle_connection_alive(sandbox, monkeypatch):
    """A page whose connection dropped asks again with ?after=N and gets only what it missed; while a turn is quiet
    (a long tool call) the stream sends keep-alive comments."""
    gate = asyncio.Event()

    async def fake_send(text, display=None, images=None):
        nc.st.session["title"] = text
        nc.emit("delta", text="one ")
        await gate.wait()
        nc.emit("delta", text="two")
    monkeypatch.setattr(nc, "send", fake_send)
    monkeypatch.setattr(server, "SSE_PING", 0.05)

    async def test(port, api):
        run = api.runs[json.loads((await request(port, "POST", "/v1/runs", {"input": "go", "session_id": "r"}))[2])["run_id"]]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(f"GET /v1/runs/{run.id}/events HTTP/1.1\r\nAuthorization: Bearer {KEY}\r\n\r\n".encode())
        await writer.drain()
        got = b""
        while got.count(b": ping") < 2:                 # quiet: keep-alives come
            got += await asyncio.wait_for(reader.read(4096), 2)
        assert b"event: delta" in got and b"one " in got
        writer.close()                                   # the connection drops mid-turn; the turn goes on
        gate.set()
        await run.task
        everything = sse_events((await request(port, "GET", f"/v1/runs/{run.id}/events"))[2])
        missed = sse_events((await request(port, "GET", f"/v1/runs/{run.id}/events?after=2"))[2])
        assert [n for n, _ in everything][:3] == ["run.started", "delta", "delta"]
        assert [n for n, _ in missed] == [n for n, _ in everything][2:] and missed[0][1]["text"] == "two"
        assert run.status == "completed" and run.text == "one two"
    with_server(test)


def test_a_temporary_chat_is_never_saved_and_uses_no_memory(sandbox, monkeypatch):
    """The web app's temporary chat: answered like any other, but never written, listed or remembered."""
    nc.global_memory_file().parent.mkdir(parents=True, exist_ok=True)
    nc.global_memory_file().write_text("The user's name is Secret Person.\n")
    sent = fake_openrouter(monkeypatch, [text_reply("first"), text_reply("second"), text_reply("saved one")])

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/runs", {"input": "hello there", "temporary": True})
        assert status == 202
        run_id = json.loads(body)["run_id"]
        events = sse_events((await request(port, "GET", f"/v1/runs/{run_id}/events"))[2])
        sid = next(d for n, d in events if n == "run.started")["session_id"]
        assert events[-1][0] == "run.completed"
        # the next message continues it (the page sends its id; no flag needed)
        run2 = json.loads((await request(port, "POST", "/v1/runs", {"input": "and again", "session_id": sid}))[2])["run_id"]
        await request(port, "GET", f"/v1/runs/{run2}/events")
        system = sent[1]["messages"][0]["content"]
        assert "Secret Person" not in system and "# Temporary chat" in system and "# Learning" not in system
        assert [m["content"] for m in sent[1]["messages"] if m["role"] == "user"] == ["hello there", "and again"]
        tools = {t["function"]["name"] for t in sent[1]["tools"]}
        assert "read" in tools and not tools & nc.TEMPORARY_HIDDEN_TOOLS
        # nothing on disk, nothing in the list; it lives in its open tab only
        assert not list(nc.sessions_dir().glob("*.json")) if nc.sessions_dir().is_dir() else True
        assert json.loads((await request(port, "GET", "/v1/sessions"))[2])["data"] == []
        assert sid in api.temporary_ids and api.chats[sid].session["temporary"]
        ctx = await request(port, "GET", f"/v1/sessions/{sid}/context")
        assert ctx[0] == 200 and json.loads(ctx[2])["messages"] >= 2, ctx
        # a normal chat beside it still has its memory and is saved
        run3 = json.loads((await request(port, "POST", "/v1/runs", {"input": "normal", "session_id": "normal-1"}))[2])["run_id"]
        await request(port, "GET", f"/v1/runs/{run3}/events")
        assert "Secret Person" in sent[2]["messages"][0]["content"]
        await api.close_chat("normal-1")
        assert [s["id"] for s in json.loads((await request(port, "GET", "/v1/sessions"))[2])["data"]] == ["normal-1"]
        # a saved chat can't be turned temporary
        bad = json.loads((await request(port, "POST", "/v1/runs", {"input": "x", "session_id": "normal-1", "temporary": True}))[2])["run_id"]
        await request(port, "GET", f"/v1/runs/{bad}/events")
        assert api.runs[bad].status == "failed" and "can't become temporary" in api.runs[bad].error
        # ending it (the page deletes it when you leave): gone, and still nothing written
        assert (await request(port, "DELETE", f"/v1/sessions/{sid}"))[0] == 200
        assert sid not in api.chats and sid not in api.temporary_ids
        assert sorted(p.stem for p in nc.sessions_dir().glob("*.json")) == ["normal-1"]

    with_server(test)


def test_messages_keep_their_time_and_it_never_reaches_the_model(sandbox, monkeypatch):
    """The page shows when each message was said, also in a chat opened again; the model never sees that field."""
    sent = fake_openrouter(monkeypatch, [text_reply("first answer"), text_reply("second answer")])

    async def test(port, api):
        before = time.time()
        for text in ("one", "two"):
            run = json.loads((await request(port, "POST", "/v1/runs", {"input": text, "session_id": "timed"}))[2])["run_id"]
            await request(port, "GET", f"/v1/runs/{run}/events")
        assert all("time" not in m for body in sent for m in body["messages"])
        await api.close_chat("timed")
        turns = json.loads((await request(port, "GET", "/v1/sessions/timed"))[2])["turns"]
        said = [(t["role"], t["text"]) for t in turns]
        assert said == [("user", "one"), ("assistant", "first answer"), ("user", "two"), ("assistant", "second answer")]
        assert all(before <= t["time"] <= time.time() for t in turns)
        assert [t["time"] for t in turns] == sorted(t["time"] for t in turns)

    with_server(test)


def test_times_survive_a_provider_switch_and_old_chats_have_none(sandbox):
    msgs = [{"role": "user", "content": "hi", "time": 100.0}, {"role": "assistant", "content": "hello", "time": 101.0},
            {"role": "user", "content": "old one"}]
    turns = nc.messages_to_turns(msgs)
    assert [t.get("time") for t in turns] == [100.0, 101.0, None]
    assert [m.get("time") for m in nc.turns_to_messages(turns)] == [100.0, 101.0, None]
    assert all("time" not in m for m in nc.with_images(msgs))
    assert all("time" not in m for m in nc.to_ollama_messages(msgs))     # Ollama's are built field by field
    assert nc.transcript_time({"timestamp": "2026-12-07T20:28:30.000Z"}) == {"time": 1796675310.0}
    assert nc.transcript_time({}) == {}


def test_a_reply_keeps_its_numbers_and_model(sandbox, monkeypatch):
    """The line under a reply (tokens, cost) and which model wrote it: saved with it, for the web app to show again."""
    sent = fake_openrouter(monkeypatch, [text_reply("first", tokens=(1200, 40)), text_reply("second", tokens=(1300, 50))])

    async def test(port, api):
        for text in ("one", "two"):
            run = json.loads((await request(port, "POST", "/v1/runs", {"input": text, "session_id": "numbers"}))[2])["run_id"]
            await request(port, "GET", f"/v1/runs/{run}/events")
        assert all("stats" not in m for body in sent for m in body["messages"])      # never to the model
        await api.close_chat("numbers")
        turns = json.loads((await request(port, "GET", "/v1/sessions/numbers"))[2])["turns"]
        replies = [t for t in turns if t["role"] == "assistant"]
        assert [(r["stats"]["in"], r["stats"]["out"], r["stats"]["model"]) for r in replies] == [(1200, 40, "z-ai/glm-5.3"), (1300, 50, "z-ai/glm-5.3")]
        assert replies[0]["stats"]["cost"] == 0.001

    with_server(test)


def test_a_reply_can_be_edited_regenerated_with_its_earlier_versions_and_forked(sandbox, monkeypatch):
    sent = fake_openrouter(monkeypatch, [text_reply("first answer"), text_reply("second answer"),
                                         text_reply("after the edit"), text_reply("regenerated")])

    async def test(port, api):
        async def say(text):
            run = api.runs[json.loads((await request(port, "POST", "/v1/runs", {"input": text, "session_id": "v"}))[2])["run_id"]]
            await run.task

        async def turns(sid="v"):
            return json.loads((await request(port, "GET", f"/v1/sessions/{sid}"))[2])["turns"]
        await say("one")
        await say("two")
        # edit the first reply: saved, and the model gets the edited text from the next message on
        status, _, body = await request(port, "POST", "/v1/sessions/v/edit-reply", {"message": 0, "part": 0, "text": "an EDITED answer"})
        assert status == 200, body
        assert [t["text"] for t in await turns() if t["role"] == "assistant"] == ["an EDITED answer", "second answer"]
        await say("three")
        assert "an EDITED answer" in [m["content"] for m in sent[-1]["messages"] if m["role"] == "assistant"]
        assert (await request(port, "POST", "/v1/sessions/v/edit-reply", {"message": 0, "part": 1, "text": "x"}))[0] == 404
        assert (await request(port, "POST", "/v1/sessions/v/edit-reply", {"message": 0, "part": 0}))[0] == 400
        # regenerate the last reply: the old one is kept with the new one, as its earlier version
        assert (await request(port, "POST", "/v1/sessions/v/remove", {"message": 2, "following": True, "keep_reply": True}))[0] == 200
        await say("three")
        last = [t for t in await turns() if t["role"] == "assistant"][-1]
        assert last["text"] == "regenerated" and [v["text"] for v in last["variants"]] == ["after the edit"]
        assert all("variants" not in m and "stats" not in m for body in sent for m in body["messages"])   # not to the model
        # forks: before a message (it and what follows aren't copied), and through one (up to its reply)
        before = json.loads((await request(port, "POST", "/v1/sessions/v/fork", {"before": 1}))[2])["id"]
        assert [t["text"] for t in await turns(before)] == ["one", "an EDITED answer"]
        through = json.loads((await request(port, "POST", "/v1/sessions/v/fork", {"through": 1}))[2])["id"]
        assert [t["text"] for t in await turns(through) if t["role"] == "user"] == ["one", "two"]
        whole = json.loads((await request(port, "POST", "/v1/sessions/v/fork", {}))[2])["id"]
        assert len(await turns(whole)) == len(await turns())
    with_server(test)


def test_editing_a_claude_reply_hands_the_edited_chat_to_a_new_conversation(sandbox, monkeypatch):
    disconnected = []

    class FakeClient:
        async def disconnect(self):
            disconnected.append(True)

    async def fake_client(resume=None):
        return FakeClient()
    monkeypatch.setattr(nc, "make_client", fake_client)
    monkeypatch.setattr(nc, "sdk", nc.sdk or object())
    nc.st.backend, nc.st.provider, nc.st.model = "sdk", "claude", "claude-opus-5-5"
    nc.ensure_project_dir()
    nc.sessions_dir().mkdir(parents=True, exist_ok=True)
    turns = [{"role": "user", "text": "first"}, {"role": "assistant", "text": "reply one"},
             {"role": "user", "text": "second"}, {"role": "assistant", "text": "reply two"}]
    (nc.sessions_dir() / "c.json").write_text(json.dumps({"id": "c", "title": "a Claude chat", "backend": "sdk",
                                                          "sdk_session_id": "abc", "turns": turns, "messages": []}))

    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/sessions/c/edit-reply", {"message": 0, "part": 0, "text": "reply ONE, edited"})
        assert status == 200, body
        saved = json.loads((nc.sessions_dir() / "c.json").read_text())
        assert [t["text"] for t in saved["turns"]] == ["first", "reply ONE, edited", "second", "reply two"]
        assert saved["sdk_session_id"] is None and "reply ONE, edited" in saved["handoff"]   # Claude gets it next time
        assert disconnected
    with_server(test)
