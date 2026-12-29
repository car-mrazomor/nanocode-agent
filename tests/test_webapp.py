"""The web app in a real browser: the page served by the real API server (in a sandbox, with a scripted model),
driven with Playwright. Skipped where Playwright or a browser isn't installed (CI has a job that installs them:
pip install playwright && python -m playwright install chromium)."""
import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from api import server  # noqa: E402
from test_nanocode import mock_http, sse, tool_call_chunk  # noqa: E402

# The sandbox moves HOME, where Playwright keeps its browsers: their real place, found before it does.
if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
    _home = Path.home()
    _cache = (_home / "Library" / "Caches" if sys.platform == "darwin"
              else Path(os.environ.get("LOCALAPPDATA", _home / "AppData" / "Local")) if os.name == "nt"
              else Path(os.environ.get("XDG_CACHE_HOME", _home / ".cache")))
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_cache / "ms-playwright")

sync_api = pytest.importorskip("playwright.sync_api")
KEY = "browser-key-123456"


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception:
            try:
                b = p.chromium.launch(channel="chrome")
            except Exception as e:
                pytest.skip(f"no browser for Playwright: {e}")
        yield b
        b.close()


def text_chunks(text, size=6):
    return [{"choices": [{"delta": {"content": text[i:i + size]}}]} for i in range(0, len(text), size)] + \
        [{"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.001}}]


@pytest.fixture
def app(sandbox, monkeypatch):
    """The API server on a free port, in its own thread; model replies come from app.replies (a list of chunk lists,
    the last one repeated). app.url opens the page with the key."""
    state = types_ns(replies=[text_chunks("Hello from the model.")], requests=[])

    def handler(req):
        state.requests.append(json.loads(req.content))
        reply = state.replies[min(len(state.requests), len(state.replies)) - 1]
        return reply if isinstance(reply, httpx.Response) else sse(reply)
    mock_http(monkeypatch, handler)
    nc.st.backend, nc.st.model, nc.st.openrouter_key, nc.st.provider = "api", "qwen/qwen3-coder", "k", "openrouter"
    ready, loop_box = threading.Event(), {}

    def serve():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        server.nc = nc
        nc.st.headless = nc.st.serving = True
        nc.new_session()
        state.api = server.ApiServer(KEY)
        srv = loop.run_until_complete(asyncio.start_server(state.api.handle, "127.0.0.1", 0))
        state.port = srv.sockets[0].getsockname()[1]
        loop_box["loop"], loop_box["srv"] = loop, srv
        ready.set()
        loop.run_forever()
        srv.close()
        loop.run_until_complete(srv.wait_closed())
        loop.close()
    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    assert ready.wait(10)
    state.url = f"http://127.0.0.1:{state.port}/#key={KEY}"
    yield state
    loop_box["loop"].call_soon_threadsafe(loop_box["loop"].stop)
    thread.join(10)


class types_ns:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def open_page(browser, app, phone=False, **ctx):
    size = {"width": 390, "height": 844} if phone else {"width": 1280, "height": 800}
    context = browser.new_context(viewport=size, is_mobile=phone, has_touch=phone, **ctx)
    page = context.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.on("console", lambda m: page.errors.append("console: " + m.text) if m.type == "error" and "Content Security Policy" in m.text else None)
    page.goto(app.url)
    until(page, "!!document.querySelector('#hero') || !!document.querySelector('.msg')")
    return page


def until(page, expr, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if page.evaluate(expr):
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"timed out waiting for: {expr}")


def send(page, text):
    page.fill("#input", text)
    page.press("#input", "Enter")
    until(page, "!state.busy && document.querySelectorAll('.msg.ai:not(.typing)').length > 0")


# --- the tests ---

def test_the_page_loads_and_only_its_own_scripts_run(browser, app):
    page = open_page(browser, app)
    assert page.errors == []
    # an injected handler or script (HTML that got into the page some other way) doesn't run: the policy allows
    # only the page's own scripts, by their hash
    page.evaluate("""() => {
        document.body.insertAdjacentHTML('beforeend', '<img src="x" onerror="window.pwned = 1"><svg onload="window.pwned = 2"></svg>');
        const s = document.createElement('script'); s.textContent = 'window.pwned = 3'; document.body.appendChild(s);
    }""")
    page.wait_for_timeout(300)
    assert page.evaluate("window.pwned") is None
    # the Markdown renderer escapes everything and only links http(s)
    html = page.evaluate("""() => markdown('<script>x()</script> <img src=x onerror=y> [a](javascript:alert(1)) **b** `<i>c</i>`')""")
    assert "<script" not in html and "<img" not in html and "javascript:" not in html.replace("javascript:alert(1))", "") \
        and "&lt;script&gt;" in html and "<b>b</b>" in html and "&lt;i&gt;" in html
    assert 'href="javascript' not in html
    page.context.close()


def test_a_reply_streams_shows_its_tools_and_comes_back_after_a_reload(browser, app):
    Path("app.py").write_text("x = 1\n")
    app.replies = [[tool_call_chunk("c1", "read", {"path": "app.py"})], text_chunks("Read it: **one** line.")]
    page = open_page(browser, app)
    send(page, "read app.py")
    until(page, "document.querySelector('.msg.ai .body') && document.querySelector('.msg.ai .body').textContent.includes('one line')")
    assert page.evaluate("document.querySelectorAll('.node').length") >= 1          # the tool call, shown
    assert "<b>one</b>" in page.evaluate("document.querySelector('.msg.ai .body').innerHTML")
    page.reload()
    until(page, "document.querySelectorAll('.msg.ai:not(.typing)').length > 0")
    assert "one line" in page.evaluate("document.querySelector('.msg.ai .body').textContent")
    assert page.evaluate("document.querySelector('.msg.user .role-timestamp').textContent") != ""   # times kept
    assert page.errors == []
    page.context.close()


def test_a_draft_is_kept_per_chat_and_sending_clears_it(browser, app):
    page = open_page(browser, app)
    page.fill("#input", "half a thought")
    page.dispatch_event("#input", "input")
    page.wait_for_timeout(500)
    page.reload()
    until(page, "!!document.querySelector('#hero')")
    assert page.input_value("#input") == "half a thought"
    page.press("#input", "Enter")
    until(page, "!state.busy && document.querySelectorAll('.msg.ai:not(.typing)').length > 0")
    page.wait_for_timeout(200)
    page.reload()
    until(page, "document.querySelectorAll('.msg.ai:not(.typing)').length > 0")
    assert page.input_value("#input") == ""
    page.context.close()


def test_a_message_sent_while_offline_waits_and_goes_when_back(browser, app):
    page = open_page(browser, app)
    blocked = {"on": True}
    page.route("**/v1/runs", lambda route: route.abort() if blocked["on"] and route.request.method == "POST" else route.continue_())
    page.route("**/health", lambda route: route.abort() if blocked["on"] else route.continue_())
    page.fill("#input", "are you there?")
    page.press("#input", "Enter")
    until(page, "!!document.querySelector('.msg.user.waiting .wait-note')")
    assert page.evaluate("document.querySelectorAll('.msg.ai').length") == 0
    blocked["on"] = False
    page.evaluate("checkHealth()")
    until(page, "!document.querySelector('.msg.waiting') && document.querySelectorAll('.msg.ai:not(.typing)').length > 0")
    assert app.requests and app.requests[-1]["messages"][-1]["content"] == "are you there?"
    page.context.close()


def test_errors_in_the_page_are_shown_and_logged(browser, app):
    page = open_page(browser, app)
    page.evaluate("setTimeout(() => { throw new Error('boom from a test'); }, 0)")
    until(page, "[...document.querySelectorAll('.toast')].some(t => t.textContent.includes('boom from a test'))")
    page.wait_for_timeout(500)
    logged = nc.log_file().read_text()
    assert "web app error:" in logged and "boom from a test" in logged and "stack: Error: boom from a test" in logged
    page.evaluate("() => { Promise.reject(new Error(\"can't reach nanocode (is it still running?)\")); }")   # expected: not one
    page.wait_for_timeout(300)
    assert "can't reach" not in nc.log_file().read_text()
    page.context.close()


def test_an_update_is_noticed(browser, app, monkeypatch):
    page = open_page(browser, app)
    monkeypatch.setattr(server, "installed_version", lambda: "99.0.0")       # nanocode update ran, not restarted
    page.evaluate("checkHealth()")
    until(page, "!$('updateBar').hidden")
    assert "restart" in page.inner_text("#updateBar") and not page.is_visible("#updateReload")
    monkeypatch.setattr(server, "installed_version", lambda: "99.0.0")
    monkeypatch.setattr(nc, "__version__", "99.0.0")                           # restarted with it: this page is old
    page.evaluate("checkHealth()")
    until(page, "$('updateBar').textContent.includes('reload')")
    assert page.is_visible("#updateReload")
    page.context.close()


def test_a_long_chat_shows_its_last_part_and_the_rest_when_asked(browser, app):
    sessions = nc.sessions_dir()
    sessions.mkdir(parents=True)
    messages = []
    for i in range(200):
        messages += [{"role": "user", "content": f"question {i}"}, {"role": "assistant", "content": f"answer {i}"}]
    (sessions / "long-1.json").write_text(json.dumps({"id": "long-1", "title": "Long", "created": time.time(), "updated": time.time(),
                                                      "model": "x", "backend": "api", "messages": messages}))
    page = open_page(browser, app)
    page.evaluate("openSession('long-1')")
    until(page, "!!document.querySelector('.show-earlier')")
    assert page.evaluate("document.querySelectorAll('.msg').length") == 150
    assert "answer 199" in page.evaluate("document.querySelector('.msg.ai:last-of-type').textContent")
    page.click(".show-earlier")
    until(page, "document.querySelectorAll('.msg').length === 400")
    assert not page.evaluate("!!document.querySelector('.show-earlier')")
    page.context.close()


def test_phones_welcome_screen_never_overlaps_and_the_keyboard_doesnt_open_by_itself(browser, app):
    page = open_page(browser, app, phone=True)
    overlap = """(() => { const c = $('composer').getBoundingClientRect(), t = $('top').getBoundingClientRect();
        return [...$('hero').children].filter(e => e.offsetHeight).some(e => { const r = e.getBoundingClientRect();
          return r.bottom > c.top + 1 || r.top < t.bottom - 1; }); })()"""
    assert page.evaluate("document.activeElement !== $('input')")                # no keyboard popping up
    page.evaluate("state.ws.permissions = 'read-only'; hero()")                   # the long read-only note
    page.wait_for_timeout(400)
    assert not page.evaluate(overlap)
    page.tap("#input")
    page.set_viewport_size({"width": 390, "height": 500})                        # the keyboard open
    page.wait_for_timeout(400)
    assert not page.evaluate(overlap)
    assert page.evaluate("$('composer').getBoundingClientRect().bottom <= innerHeight + 1")
    page.set_viewport_size({"width": 390, "height": 844})
    page.tap("#menu")
    page.wait_for_timeout(400)
    page.tap("#newBtn")
    page.wait_for_timeout(500)
    assert page.evaluate("document.activeElement !== $('input')")
    assert page.evaluate("getComputedStyle($('backdrop')).visibility") == "hidden"   # the sidebar's dim layer goes
    page.context.close()


def test_a_temporary_chat_isnt_listed_and_ends(browser, app):
    page = open_page(browser, app)
    page.on("dialog", lambda d: d.accept())                                       # "End the temporary chat?"
    page.click("#tempBtn")
    send(page, "a secret")
    assert page.inner_text("#title") == "Temporary chat"
    assert page.evaluate("state.sessions.length") == 0
    sid = page.evaluate("state.session")
    page.click("#tempInd")
    until(page, "!!document.querySelector('#hero') && !state.temp")
    page.wait_for_timeout(500)
    assert sid not in app.api.chats
    page.context.close()


def test_the_logo_follows_the_theme(browser, app):
    page = open_page(browser, app)
    assert page.get_attribute('link[rel="icon"]', "href") == "logo.png"
    page.evaluate("applyTheme('forest', true)")
    assert page.get_attribute('link[rel="icon"]', "href") == "logos/forest.png"
    assert page.get_attribute(".welcome-logo", "src") == "logos/forest.png"
    page.reload()
    until(page, "!!document.querySelector('#hero')")
    assert page.get_attribute('link[rel="icon"]', "href") == "logos/forest.png"
    page.context.close()


def test_the_thinking_indicator_counts_then_says_thinking(browser, app):
    page = open_page(browser, app)
    page.evaluate("status('waiting…', true)")
    page.wait_for_timeout(350)
    first = page.inner_text(".msg.typing .ai-spinner")
    assert first.startswith("Processing request · 0.") and first.endswith(("▁▂▃", "▂▃▄", "▃▄▅", "▄▅▆", "▅▆▅", "▆▅▄", "▅▄▃", "▄▃▂", "▃▂▁"))
    page.wait_for_timeout(300)
    assert page.inner_text(".msg.typing .ai-spinner") != first                 # the time and the wave move
    page.evaluate("status('thinking…', true)")
    assert page.inner_text(".msg.typing .ai-spinner").startswith("Thinking ")
    page.evaluate("status('')")
    assert page.evaluate("!document.querySelector('.msg.typing')")
    page.context.close()


def test_an_edit_shows_its_diff_only_when_opened(browser, app):
    Path("app.py").write_text("def add(a, b):\n    return a + b\n")
    app.replies = [[tool_call_chunk("c1", "read", {"path": "app.py"})],
                   [tool_call_chunk("c2", "edit", {"path": "app.py", "old": "    return a + b\n", "new": "    return a + b  # sum\n    # done\n"})],
                   text_chunks("Edited.")]
    page = open_page(browser, app)
    send(page, "change app.py")
    until(page, "document.querySelectorAll('.node.done').length === 2")
    node = page.locator(".node", has=page.locator(".node-tool", has_text="edit"))
    assert node.evaluate("n => !n.open") and node.locator(".node-diff").evaluate("d => !d.open")   # folded
    assert "app.py" in node.locator(".node-diff summary").text_content()
    assert node.locator(".diff-stat-add").text_content() == "+2" and node.locator(".diff-stat-del").text_content() == "−1"
    node.locator("summary.node-head").click()
    assert node.evaluate("n => n.open") and node.locator(".node-diff").evaluate("d => !d.open")      # still: one more click
    node.locator(".node-diff > summary").click()
    assert node.locator(".diff-pre .diff-add").count() == 2 and node.locator(".diff-pre .diff-del").count() == 1
    assert not node.locator(".args").count()                                       # the raw old/new: not shown twice
    page.reload()                                                                  # the same when the chat is opened again
    until(page, "document.querySelectorAll('.node-diff').length === 1")
    page.context.close()


def test_regenerate_keeps_the_old_reply_as_a_variant(browser, app):
    app.replies = [text_chunks("Answer one."), text_chunks("Answer two.")]
    page = open_page(browser, app)
    send(page, "a question")
    page.click(".msg.ai:not(.typing) .msg-more-btn")
    page.click(".msg-overflow-item[title='Regenerate from here']")
    until(page, "!state.busy && document.querySelector('.msg.ai:not(.typing) .body') && document.querySelector('.msg.ai:not(.typing) .body').textContent.includes('Answer two')")
    until(page, "!!document.querySelector('.variant-nav')")
    assert page.inner_text(".variant-count") == "2 / 2"
    assert page.evaluate("document.querySelectorAll('.msg.user').length") == 1 and len(app.requests) == 2
    assert [m["content"] for m in app.requests[1]["messages"] if m["role"] == "user"] == ["a question"]   # not twice
    page.click(".variant-btn.prev")
    assert "Answer one" in page.inner_text(".msg.ai:not(.typing) .body") and page.inner_text(".variant-count") == "1 / 2"
    page.context.close()


def test_a_failed_reply_can_be_retried(browser, app):
    app.replies = [httpx.Response(400, json={"error": {"message": "the model fell over"}}), text_chunks("Works now.")]   # 400: no retrying
    page = open_page(browser, app)
    page.fill("#input", "try this")
    page.press("#input", "Enter")
    until(page, "!state.busy && !!document.querySelector('.retry-btn')")
    page.click(".retry-btn")
    until(page, "!state.busy && document.querySelector('.msg.ai:not(.typing) .body') && document.querySelector('.msg.ai:not(.typing) .body').textContent.includes('Works now')")
    assert page.evaluate("document.querySelectorAll('.msg.user').length") == 1 and not page.evaluate("!!document.querySelector('.retry-btn')")
    page.context.close()


def test_a_message_sent_while_a_reply_runs_waits_for_it(browser, app):
    app.replies = [text_chunks("First answer."), text_chunks("Second answer.")]
    page = open_page(browser, app)
    send(page, "one")
    page.evaluate("state.busy = true")                            # as if the reply were still coming
    page.fill("#input", "two")
    page.press("#input", "Enter")
    until(page, "!!document.querySelector('.msg.user.waiting')")
    assert "Sends when this reply is done" in page.inner_text(".msg.user.waiting") and len(app.requests) == 1
    page.evaluate("state.busy = false; flushOutbox()")
    until(page, "!state.busy && [...document.querySelectorAll('.msg.ai:not(.typing) .body')].some((b) => b.textContent.includes('Second answer'))")
    assert not page.evaluate("!!document.querySelector('.msg.user.waiting')") and len(app.requests) == 2
    page.context.close()


def test_a_waiting_message_can_be_edited(browser, app):
    app.replies = [text_chunks("First answer."), text_chunks("Second answer.")]
    page = open_page(browser, app)
    send(page, "one")
    page.evaluate("state.busy = true")
    page.fill("#input", "two")
    page.press("#input", "Enter")
    until(page, "!!document.querySelector('.msg.user.waiting .wn-edit')")
    page.click(".msg.user.waiting .wn-edit")
    assert page.input_value("#input") == "two" and not page.evaluate("!!document.querySelector('.msg.user.waiting')")
    page.evaluate("state.busy = false")
    page.fill("#input", "two, changed")
    page.press("#input", "Enter")
    until(page, "!state.busy && [...document.querySelectorAll('.msg.ai:not(.typing) .body')].some((b) => b.textContent.includes('Second answer'))")
    assert [m["content"] for m in app.requests[1]["messages"] if m["role"] == "user"][-1] == "two, changed" and page.errors == []
    page.context.close()


def test_signing_in_with_a_password_from_another_device(browser, app):
    from nanokit import remote
    remote._failures.clear()
    remote.set_password("correct horse battery")
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    page = context.new_page()
    page.goto(app.url.split("#")[0])                                 # a phone: no key in the address
    until(page, "document.getElementById('login').classList.contains('show') && $('connectBtn').textContent === 'Sign in'")
    assert page.get_attribute("#key", "placeholder") == "Password" and page.evaluate("document.activeElement.id") != "key"
    page.fill("#key", "not the password")
    page.click("#connectBtn")
    until(page, "$('loginError').textContent.includes('wrong password')")
    page.fill("#key", "correct horse battery")
    page.click("#connectBtn")
    until(page, "!document.getElementById('login').classList.contains('show') && !!document.querySelector('#hero')")
    assert page.evaluate("store.get('nanocode.key')").startswith("ncd_")
    page.evaluate("openPanel('settings', 'remote')")
    until(page, "!!document.querySelector('.rm-you')")
    assert page.locator("#rmPw").count() == 0 and "can only be changed on the computer" in page.inner_text(".st-pane")
    page.on("dialog", lambda d: d.accept())
    page.click(".rm-dev [data-out]")                                 # signs itself out
    until(page, "document.getElementById('login').classList.contains('show')")
    assert remote.devices() == [] and page.evaluate("store.get('nanocode.key')") is None
    context.close()
    owner = open_page(browser, app)                                  # the computer: with the key, it can change things
    owner.evaluate("openPanel('settings', 'remote')")
    until(owner, "!!document.querySelector('#rmPwForm')")
    assert not owner.is_disabled("#rmPw") and "No device has signed in" in owner.inner_text(".st-pane")
    assert owner.errors == []
    owner.context.close()


def slow_reply(chunks, pause=0.4):
    """A streamed reply whose chunks come `pause` seconds apart (the server stays free meanwhile)."""
    async def body():
        for c in chunks:
            yield f"data: {json.dumps(c)}\n\n".encode()
            await asyncio.sleep(pause)
        yield b"data: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body())


def test_enter_during_a_reply_steers_it_and_alt_enter_waits(browser, app):
    app.replies = [slow_reply([tool_call_chunk("c1", "glob", {"pattern": "*"})], 1.5),
                   slow_reply([{"choices": [{"delta": {"content": "Steered answer."}}]}]),
                   text_chunks("Queued answer.")]
    page = open_page(browser, app)
    page.fill("#input", "start")
    page.press("#input", "Enter")
    until(page, "state.busy && !!state.run")
    page.fill("#input", "also this")
    page.press("#input", "Enter")                                      # into the reply
    until(page, "[...document.querySelectorAll('.wait-note')].some((n) => n.textContent.includes('next step'))")
    page.fill("#input", "after that")
    page.press("#input", "Alt+Enter")                                  # after it
    until(page, "[...document.querySelectorAll('.wait-note')].some((n) => n.textContent.includes('Sends when'))")
    until(page, "!state.busy && [...document.querySelectorAll('.msg.ai:not(.typing) .body')].some((b) => b.textContent.includes('Queued answer'))", 25)
    users = [m["content"] for m in app.requests[1]["messages"] if m["role"] == "user"]
    assert users == ["start", "also this"] and len(app.requests) == 3
    order = page.evaluate("[...document.querySelectorAll('#chat > .msg.user .text, #chat > .msg.ai:not(.typing) .body')].map((e) => e.textContent.trim().slice(0, 20))")
    assert order.index("also this") < order.index("Steered answer.") < order.index("after that") < order.index("Queued answer.")
    assert not page.evaluate("!!document.querySelector('.wait-note')") and page.errors == []
    page.context.close()


def test_pinned_chats_come_first_and_unread_ones_have_a_dot(browser, app):
    page = open_page(browser, app)
    for text in ("first chat", "second chat"):
        page.keyboard.press("Control+Shift+O")
        send(page, text)
    until(page, "document.querySelectorAll('#sessions .session').length === 2")
    page.evaluate("chatMenu(state.sessions.find((c) => c.title.includes('first')), 100, 100)")
    page.locator(".pop .item", has_text="Pin").first.click()
    until(page, "document.querySelector('#sessions .day').textContent === 'Pinned' && document.querySelectorAll('#sessions .session')[0].textContent.includes('first chat')")
    assert json.loads((nc.project_dir() / "pins.json").read_text()) == [page.evaluate("state.sessions.find((c) => c.pinned).id")]
    assert not page.evaluate("!!document.querySelector('#sessions .unread-dot')")
    # the first chat gets a new answer while the second one is open: it's unread until opened
    page.evaluate("readMarks.seen(state.sessions.find((c) => c.pinned).id); const m = JSON.parse(store.get('nanocode.read')); for (const k in m) if (k !== state.session) m[k] -= 100; store.set('nanocode.read', JSON.stringify(m)); renderSessions()")
    until(page, "!!document.querySelector('#sessions .session.unread .unread-dot')")
    page.evaluate("openSession(state.sessions.find((c) => c.title.includes('first')).id)")
    until(page, "!document.querySelector('#sessions .unread-dot')")
    assert page.errors == []
    page.context.close()


def test_detail_levels_and_the_context_numbers(browser, app):
    app.replies = [[tool_call_chunk("c1", "glob", {"pattern": "*"})],
                   [{"choices": [{"delta": {"content": "Done looking."}}]},
                    {"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 20, "cost": 0.001,
                                              "prompt_tokens_details": {"cached_tokens": 750}}}]]
    page = open_page(browser, app)
    send(page, "look")
    until(page, "!!document.querySelector('details.node') && !state.busy")
    assert page.is_visible("details.node") and not page.evaluate("document.querySelector('details.node').open")
    page.evaluate("setDetail(1)")
    assert not page.is_visible("details.node") and page.is_visible(".msg.ai .body")
    page.evaluate("setDetail(3)")
    assert page.evaluate("[...document.querySelectorAll('details.node')].every((d) => d.open)")
    page.reload()
    until(page, "!!document.querySelector('details.node')")
    assert page.evaluate("document.body.classList.contains('detail-3') && document.querySelector('details.node').open")
    page.evaluate("setDetail(2)")
    until(page, "!$('ctxPill').hidden")
    page.click("#ctxPill")
    until(page, "!!document.querySelector('.ctx-pop')")
    text = page.inner_text(".ctx-pop")
    assert "Cache hits" in text and "75%" in text and "1.0k in" in text
    assert page.errors == []
    page.context.close()


def test_hand_off_goes_on_in_a_new_chat(browser, app):
    app.replies = [text_chunks("First answer."), text_chunks("The goal is X; next, do Y.")]
    page = open_page(browser, app)
    send(page, "plan the work")
    old = page.evaluate("state.session")
    page.on("dialog", lambda d: d.accept("the next steps"))
    page.evaluate("handoffChat()")
    until(page, "state.session && state.session !== " + json.dumps(old) + " && !state.busy")
    assert "the next steps" in app.requests[1]["messages"][-1]["content"]
    until(page, "document.querySelector('#title').textContent.includes('(continued)')")
    assert "The goal is X; next, do Y." in page.inner_text("#chat")
    saved = json.loads((nc.sessions_dir() / f"{old}.json").read_text())
    assert saved["handed_off_to"] == page.evaluate("state.session") and page.errors == []
    page.context.close()


def test_ctrl_k_is_also_a_command_menu(browser, app):
    page = open_page(browser, app)
    send(page, "hello there")
    page.keyboard.press("Control+k")
    until(page, "!$('searchWrap').hidden && $('searchActs').querySelectorAll('.search-item').length > 0 && document.activeElement.id === 'searchInput'")
    page.keyboard.type("settings remote")
    until(page, "$('searchActs').textContent.includes('Settings: Remote')")
    page.keyboard.press("Enter")
    until(page, "!!document.querySelector('.st-tab.on') && document.querySelector('.st-tab.on').textContent.includes('Remote')")
    page.keyboard.press("Escape")
    page.keyboard.press("Control+k")
    until(page, "document.activeElement.id === 'searchInput'")
    page.keyboard.type("hello")                                       # chats still come up, below any actions
    until(page, "$('searchChats').querySelectorAll('.search-item').length > 0")
    page.keyboard.press("Escape")
    page.keyboard.press("Control+k")
    until(page, "document.activeElement.id === 'searchInput'")
    page.keyboard.type("detail answers")
    until(page, "$('searchActs').textContent.includes('Answers only')")
    page.keyboard.press("Enter")
    until(page, "document.body.classList.contains('detail-1')")
    assert page.errors == []
    page.context.close()


def test_at_mentions_suggest_files_notes_and_chats(browser, app):
    Path("plan.md").write_text("# the plan\n")
    from nanokit import notes
    note = notes.create({"title": "Plan notes", "content": "ship it"})
    page = open_page(browser, app)
    page.click("#input")
    page.keyboard.type("look at @pla")
    until(page, "!$('slash').hidden && $('slash').textContent.includes('@plan.md') && $('slash').textContent.includes('@Plan notes')")
    labels = page.evaluate("state.slash.map((c) => c.name)")
    page.keyboard.press("ArrowDown" if labels[0] != "Plan notes" else "Tab")
    if labels[0] != "Plan notes":
        for _ in range(labels.index("Plan notes") - 1):
            page.keyboard.press("ArrowDown")
        page.keyboard.press("Tab")
    assert page.input_value("#input") == f"look at @note:{note['id']} " and page.is_hidden("#slash")
    page.keyboard.type("please")
    page.keyboard.press("Enter")
    until(page, "!state.busy && document.querySelectorAll('.msg.ai:not(.typing)').length > 0")
    sent = [m["content"] for m in app.requests[-1]["messages"] if m["role"] == "user"][-1]
    assert "ship it" in sent and f'<note id="{note["id"]}">' in sent and page.errors == []
    page.context.close()


def test_the_model_asks_and_waits_for_the_answer(browser, app):
    app.replies = [[tool_call_chunk("c1", "ask_user", {"question": "Which database?", "options": ["Postgres", "SQLite"]})],
                   text_chunks("Going with SQLite."),
                   [tool_call_chunk("c2", "ask_user", {"question": "Deploy now?"})],
                   text_chunks("Not deploying, then.")]
    page = open_page(browser, app)
    page.fill("#input", "set up storage")
    page.press("#input", "Enter")
    until(page, "!!document.querySelector('.msg.question .q-opts button')")
    assert page.inner_text(".msg.question .q-text") == "Which database?" and page.evaluate("state.busy")
    until(page, "!!document.querySelector('#tools [data-panel=inbox] .cb-side:not([hidden])')")
    assert page.inner_text("#tools [data-panel=inbox] .cb-side") == "1 waiting"
    page.evaluate("openPanel('inbox')")
    page.focus("#input")
    page.keyboard.press("Escape")                                   # closes the window, doesn't stop the reply
    until(page, "$('toolWrap').hidden")
    assert page.evaluate("state.busy")
    page.click(".msg.question .q-opts button:has-text('SQLite')")
    until(page, "!state.busy && document.querySelector('.msg.question .q-done') && document.querySelector('.msg.question .q-done').textContent.includes('SQLite')")
    tool_result = [m for m in app.requests[1]["messages"] if m["role"] == "tool"][-1]["content"]
    assert tool_result == "The user answered: SQLite" and "Going with SQLite." in page.inner_text("#chat")
    page.fill("#input", "and deploy?")                              # answered from the Inbox, then declined
    page.press("#input", "Enter")
    until(page, "document.querySelectorAll('.msg.question').length === 2")
    page.evaluate("inboxCheck().then(() => openPanel('inbox'))")
    until(page, "!!document.querySelector('#toolBody .inbox-q .q-decline')")
    assert "Deploy now?" in page.inner_text("#toolBody .inbox-q")
    page.click("#toolBody .inbox-q .q-decline")
    until(page, "!state.busy && document.querySelector('#chat').textContent.includes('Not deploying, then.')")
    assert "declined" in [m for m in app.requests[3]["messages"] if m["role"] == "tool"][-1]["content"]
    until(page, "document.querySelector('#tools [data-panel=inbox] .cb-side').hidden")
    assert page.errors == []
    page.context.close()


def test_the_changes_pane_and_review_comments(browser, app):
    import subprocess
    run = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
    run("init", "-q")
    Path("app.py").write_text("a = 1\nb = 2\n")
    run("add", "-A"); run("commit", "-qm", "first")
    Path("app.py").write_text("a = 1\nb = 3\n")
    page = open_page(browser, app)
    page.evaluate("openPanel('changes')")
    until(page, "!!document.querySelector('#toolBody .ch-files .diff-add')")
    assert "app.py" in page.inner_text("#toolBody .diff-file") and "+1" in page.inner_text("#toolBody .ch-sum")
    page.click("#toolBody .diff-add")
    page.fill("#toolBody .ch-note textarea", "use a constant")
    page.click("#toolBody .ch-note .save")
    assert page.inner_text("#toolBody .ch-send") == "Send 1 comment to the chat"
    page.click("#toolBody .ch-send")
    until(page, "!state.busy && document.querySelectorAll('.msg.ai:not(.typing)').length > 0")
    sent = [m["content"] for m in app.requests[-1]["messages"] if m["role"] == "user"][-1]
    sent = sent if isinstance(sent, str) else " ".join(p.get("text", "") for p in sent)
    assert "app.py:2 (`b = 3`)" in sent and "use a constant" in sent and page.is_hidden("#toolWrap")
    assert page.errors == []
    page.context.close()


def test_session_info_and_ports(browser, app):
    import socket
    app.replies = [[tool_call_chunk("c1", "write", {"path": "notes.txt", "content": "hi\n"})], text_chunks("Wrote it.")]
    page = open_page(browser, app)
    send(page, "write notes")
    until(page, "!state.busy && document.querySelector('#chat').textContent.includes('Wrote it.')")
    Path(".nanocode/scratch", page.evaluate("state.session")).mkdir(parents=True)
    Path(".nanocode/scratch", page.evaluate("state.session"), "draft.md").write_text("x" * 2048)
    page.evaluate("openPanel('info')")
    until(page, "!!document.querySelector('#toolBody .si-tools')")
    body = page.inner_text("#toolBody")
    assert "write × 1" in body and "notes.txt" in body and "draft.md" in body and "2.0 KB" in body
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0)); listener.listen()
    port = listener.getsockname()[1]
    try:
        page.evaluate("openPanel('ports')")
        until(page, f"!!document.querySelector('#toolBody .pt-row') && document.querySelector('#toolBody').textContent.includes(':{port}')")
        row = page.locator(f"#toolBody .pt-row:has-text(':{port}')")
        assert row.locator("a").get_attribute("href") == f"http://127.0.0.1:{port}/"
    finally:
        listener.close()
    assert page.errors == []
    page.context.close()


def test_a_sub_agent_has_its_own_window(browser, app):
    Path("a.py").write_text("SECRET = 1\n")
    app.replies = [[tool_call_chunk("c1", "agent", {"task": "find SECRET", "name": "finder"})],
                   [tool_call_chunk("s1", "read", {"path": "a.py"})],
                   text_chunks("SECRET is in **a.py** line 1."),
                   text_chunks("It's in a.py.")]
    page = open_page(browser, app)
    send(page, "where is SECRET?")
    until(page, "document.querySelector('#chat').textContent.includes(\"It's in a.py.\")")
    page.click(".node .sa-watch")
    until(page, "!!document.querySelector('#toolBody .sa-step') && document.querySelector('#toolBody').textContent.includes('Its report')")
    body = page.inner_text("#toolBody")
    assert "find SECRET" in body and "read" in body and "a.py" in body and "completed" in body
    assert page.inner_text("#toolName") == "Sub-agent: finder"
    page.click("#toolBody .sa-step summary")
    assert "SECRET = 1" in page.inner_text("#toolBody .sa-step pre")
    page.keyboard.press("Escape")
    sid = page.evaluate("state.session")
    page.evaluate("newChat()")
    page.evaluate(f"openSession('{sid}')")                          # saved with the chat: there after a reload too
    until(page, "!!document.querySelector('.node .sa-watch')")
    page.click(".node .sa-watch")
    until(page, "document.querySelector('#toolBody').textContent.includes('Its report')")
    assert page.errors == []
    page.context.close()


def test_a_chat_asks_another_chat(browser, app):
    app.replies = [[tool_call_chunk("c1", "chats", {"action": "send", "chat": "new", "text": "What is 2+2?", "wait": True})],
                   text_chunks("4"),
                   text_chunks("The other chat says 4.")]
    page = open_page(browser, app)
    send(page, "ask a new chat what 2+2 is")
    until(page, "document.querySelector('#chat').textContent.includes('The other chat says 4.')")
    asked = [m for m in app.requests[1]["messages"] if m["role"] == "user"][-1]["content"]
    assert asked.startswith("A message from the chat") and "What is 2+2?" in asked
    result = [m for m in app.requests[2]["messages"] if m["role"] == "tool"][-1]["content"]
    assert result.endswith("replied:\n\n4")
    until(page, "state.sessions.length === 2")
    assert page.errors == []
    page.context.close()


def test_a_widget_shows_live_in_the_chat_with_its_versions(browser, app):
    html = ("<html><head><title>t</title></head><body><p id=n>0</p><button id=b>ask</button><div style='height:300px'></div>"
            "<script>document.getElementById('n').textContent = String(6 * 7);"
            "document.getElementById('b').onclick = () => nanocode.ask('more of this');</script></body></html>")
    app.replies = [[tool_call_chunk("c1", "widget", {"html": html, "title": "Answer"})], text_chunks("There it is."),
                   [tool_call_chunk("c2", "widget", {"html": html.replace("6 * 7", "6 * 8"), "id": "ID", "note": "bigger"})],
                   text_chunks("Changed.")]
    page = open_page(browser, app)
    send(page, "show me")
    until(page, "!!document.querySelector('.wg-card iframe')")
    frame = page.frame_locator(".wg-card iframe")
    assert frame.locator("#n").inner_text(timeout=10000) == "42"
    until(page, "parseInt(document.querySelector('.wg-card iframe').style.height) >= 300")
    assert page.inner_text(".wg-card .wg-top b") == "Answer"
    frame.locator("#b").click()
    until(page, "$('input').value === 'more of this'")
    src = page.get_attribute(".wg-card iframe", "src")
    assert page.evaluate("(u) => fetch(u).then(r => r.headers.get('content-security-policy'))", src).startswith("default-src 'none'")
    assert page.evaluate("(u) => fetch(u.slice(0, -4) + 'aaaa').then(r => r.status)", src) == 404
    wid = src.split("/")[2]
    app.replies[2] = [tool_call_chunk("c2", "widget", {"html": html.replace("6 * 7", "6 * 8"), "id": wid, "note": "bigger"})]
    page.fill("#input", "")
    send(page, "change it")
    until(page, "document.querySelectorAll('.wg-card').length === 2")
    second = page.locator(".wg-card").nth(1)
    assert page.frame_locator(".wg-card >> nth=1 >> iframe").locator("#n").inner_text(timeout=10000) == "48"
    assert second.locator(".wg-note").inner_text() == "bigger" and second.locator("select").is_visible()
    second.locator("select").select_option("1")
    until(page, "document.querySelectorAll('.wg-card iframe')[1].src.includes('/1/')")
    page.wait_for_timeout(300)
    assert page.frame_locator(".wg-card >> nth=1 >> iframe").locator("#n").inner_text(timeout=10000) == "42"
    assert page.errors == []
    page.context.close()


def test_a_document_written_together(browser, app):
    app.replies = [[tool_call_chunk("c1", "document", {"action": "create", "title": "Trip plan", "content": "# Trip\n\n- tickets\n"})],
                   text_chunks("Started it.")]
    page = open_page(browser, app)
    send(page, "start a trip plan")
    until(page, "!!document.querySelector('.node .sa-watch')")
    page.click(".node .sa-watch")
    until(page, "!!document.querySelector('#toolBody .dc-text') && $('toolBody').querySelector('.dc-text').value.includes('tickets')")
    assert page.input_value("#toolBody .dc-title") == "Trip plan"
    page.click("#toolBody .dc-text")
    page.keyboard.press("End")
    page.keyboard.type("- hotel\n")
    until(page, "!docs.dirty && !docs.saving && docs.open.rev === 2")
    from nanokit import documents
    (doc,) = documents.listing()
    assert documents.get(doc["id"])["content"] == "# Trip\n\n- tickets\n- hotel\n"
    page.locator("#toolBody .dc-text").blur()
    documents.update(doc["id"], content="# Trip\n\n- tickets\n- hotel\n- car\n", by="nanocode")   # the model, meanwhile
    until(page, "$('toolBody').querySelector('.dc-text').value.includes('car')", timeout=10)
    page.click("#toolBody .dc-seg button[data-m=read]")
    assert page.locator("#toolBody .dc-view li").count() == 3
    assert "History · 2" in page.inner_text("#toolBody .dc-hist")
    page.click("#toolBody .dc-back")
    until(page, "!!document.querySelector('#toolBody .dc-list .pick')")
    assert "the model" in page.inner_text("#toolBody .dc-list")
    assert page.errors == []
    page.context.close()


def test_a_board_drawn_together(browser, app):
    shapes = [{"id": "a", "type": "rect", "x": 0, "y": 0, "w": 180, "h": 80, "text": "Start"},
              {"id": "b", "type": "rect", "x": 320, "y": 0, "w": 180, "h": 80, "text": "End"},
              {"id": "ab", "type": "arrow", "from": "a", "to": "b"}]
    app.replies = [[tool_call_chunk("c1", "canvas", {"action": "create", "title": "Flow", "shapes": shapes})], text_chunks("Drew it.")]
    page = open_page(browser, app)
    send(page, "draw the flow")
    until(page, "!!document.querySelector('.node .sa-watch')")
    page.click(".node .sa-watch")
    until(page, "document.querySelectorAll('#toolBody .cv-world .cv-shape').length === 3")
    assert page.evaluate("$('toolWin').classList.contains('wide')")
    assert "Start" in page.evaluate("document.querySelector('#toolBody .cv-world').textContent") and page.locator("#toolBody .cv-world line[marker-end]").count() == 1
    box = page.locator("#toolBody .cv-svg").bounding_box()
    page.click("#toolBody .cv-tools button[data-t=ellipse]")
    page.mouse.move(box["x"] + 60, box["y"] + box["height"] - 120)
    page.mouse.down()
    page.mouse.move(box["x"] + 200, box["y"] + box["height"] - 40, steps=5)
    page.mouse.up()
    until(page, "!cv.dirty && !cv.saving && cv.board.rev === 2")
    from nanokit import canvas
    (listed,) = canvas.listing()
    saved = canvas.get(listed["id"])["shapes"]
    assert [s["type"] for s in saved] == ["rect", "rect", "arrow", "ellipse"] and saved[-1]["w"] > 60
    page.focus("#toolBody .cv-wrap")
    page.keyboard.press("Delete")                                   # the new ellipse is selected
    until(page, "!cv.dirty && !cv.saving && cv.board.rev === 3")
    assert len(canvas.get(listed["id"])["shapes"]) == 3
    canvas.put(listed["id"], canvas.get(listed["id"])["shapes"] + [{"type": "sticky", "x": 0, "y": 200, "text": "from the model", "color": "yellow"}], by="nanocode")
    until(page, "document.querySelector('#toolBody .cv-world').textContent.includes('from the model')", timeout=10)
    page.keyboard.press("Escape")
    until(page, "$('toolWrap').hidden")
    assert not page.evaluate("$('toolWin').classList.contains('wide')") and page.errors == []
    page.context.close()


def test_a_made_picture_shows_in_the_chat(browser, app):
    import base64
    png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    app.replies = [[tool_call_chunk("c1", "image_generate", {"prompt": "a dot", "path": "dot.png"})],
                   httpx.Response(200, json={"choices": [{"message": {"images": [{"image_url": {"url": "data:image/png;base64," + png}}]}}]}),
                   text_chunks("Here it is.")]
    page = open_page(browser, app)
    send(page, "draw a dot")
    until(page, "!!document.querySelector('.msg.sent img') && document.querySelector('.msg.sent img').naturalWidth === 1")
    assert Path("dot.png").read_bytes() == base64.b64decode(png) and page.errors == []
    page.context.close()


@pytest.mark.skipif(sys.platform == "win32", reason="terminals need a Unix pseudo-terminal")
def test_a_terminal_and_files_on_this_machine(browser, app):
    nc.st.auto_approve = True
    Path("hello.txt").write_text("first line\n")
    page = open_page(browser, app)
    page.evaluate("openPanel('machines')")
    until(page, "!!document.querySelector('#toolBody .mc-term')")
    page.click("#toolBody .mc-list .pick:first-child .mc-term")
    until(page, "!!document.querySelector('#toolBody .tm-screen')")
    page.wait_for_timeout(600)
    page.keyboard.type("echo hi-$((6*7))")
    page.keyboard.press("Enter")
    until(page, "document.querySelector('#toolBody .tm-live').textContent.includes('hi-42')", timeout=15)
    page.click("#toolClose")
    page.evaluate("openPanel('machines')")                          # it kept running: back to it, with its output
    until(page, "!!document.querySelector('#toolBody .mc-terms .pick')")
    assert "running" in page.inner_text("#toolBody .mc-terms")
    page.click("#toolBody .mc-terms .pick")
    until(page, "document.querySelector('#toolBody .tm-screen').textContent.includes('hi-42')", timeout=15)
    page.click("#toolBody .tm-end")
    until(page, "!!document.querySelector('#toolBody .mc-list') && !document.querySelector('#toolBody .mc-terms .pick')")
    page.click("#toolBody .mc-list .pick:first-child .mc-files")
    until(page, "!!document.querySelector('#toolBody .fl-list')")
    page.click("#toolBody .fl-list .pick:has-text('hello.txt')")
    until(page, "!!document.querySelector('#toolBody .fl-text')")
    assert page.input_value("#toolBody .fl-text") == "first line\n"
    page.fill("#toolBody .fl-text", "changed\n")
    page.click("#toolBody .fl-save")
    until(page, "document.querySelector('#toolBody .fl-save').disabled")
    page.wait_for_timeout(300)
    assert Path("hello.txt").read_text() == "changed\n" and page.errors == []
    page.context.close()


def test_secrets_go_in_and_never_come_back(browser, app, monkeypatch):
    monkeypatch.setenv("NANOCODE_VAULT", "file")
    page = open_page(browser, app)
    page.evaluate("openPanel('settings', 'secrets')")
    until(page, "!!document.querySelector('#vtForm')")
    page.fill("#vtName", "github_token")
    page.fill("#vtValue", "ghp_supersecret_42")
    page.fill("#vtNote", "pushing to GitHub")
    page.click("#vtForm button[type=submit]")
    until(page, "document.querySelector('#toolBody .rm-devs') && document.querySelector('#toolBody .rm-devs').textContent.includes('$GITHUB_TOKEN')")
    assert "pushing to GitHub" in page.inner_text("#toolBody .rm-devs") and "ghp_" not in page.content()
    page.once("dialog", lambda d: d.accept())
    page.click("#toolBody [data-del=GITHUB_TOKEN]")
    until(page, "!document.querySelector('#toolBody .rm-devs')")
    assert page.errors == []
    page.context.close()


def test_a_backup_from_settings(browser, app):
    nc.home_dir().mkdir(parents=True, exist_ok=True)
    (nc.home_dir() / "memory.md").write_text("likes tea\n")
    page = open_page(browser, app)
    page.evaluate("openPanel('settings', 'backups')")
    until(page, "!!document.querySelector('#bkNow')")
    assert "every day" in page.inner_text("#toolBody .st-pane")
    page.click("#bkNow")
    until(page, "!!document.querySelector('#toolBody [data-back]')")
    assert "by hand" in page.inner_text("#toolBody .rm-devs")
    from nanokit import backups
    assert len(backups.listing()) == 1 and page.errors == []
    page.context.close()


def test_an_app_on_the_home_screen_keeps_its_data(browser, app):
    html = ("<html><head></head><body><b id=n>…</b><button id=plus>+1</button><script>"
            "async function show(){document.getElementById('n').textContent = String((await nanocode.storage.get('count')) || 0);}"
            "document.getElementById('plus').onclick = async () => { const c = ((await nanocode.storage.get('count')) || 0) + 1;"
            " await nanocode.storage.set('count', c); show(); }; show();</script></body></html>")
    app.replies = [[tool_call_chunk("c1", "app", {"action": "create", "name": "Counter", "html": html, "icon": "🔢"})],
                   text_chunks("It's on your Home screen.")]
    page = open_page(browser, app)
    send(page, "make a counter app")
    until(page, "!!document.querySelector('.node .sa-watch')")
    page.click(".node .sa-watch")
    until(page, "!!document.querySelector('#toolBody .ap-frame')")
    frame = page.frame_locator("#toolBody .ap-frame")
    assert frame.locator("#n").inner_text(timeout=10000) == "0"
    frame.locator("#plus").click()
    frame.locator("#plus").click()
    page.wait_for_timeout(300)
    assert frame.locator("#n").inner_text() == "2"
    page.click("#toolBody .dc-back")
    until(page, "!!document.querySelector('#toolBody .hm-tile')")
    assert page.inner_text("#toolBody .hm-tile .hm-name") == "Counter" and page.inner_text("#toolBody .hm-tile .hm-icon") == "🔢"
    page.click("#toolBody .hm-tile")                                # opened again: the data was kept
    until(page, "!!document.querySelector('#toolBody .ap-frame')")
    page.wait_for_timeout(300)
    assert page.frame_locator("#toolBody .ap-frame").locator("#n").inner_text(timeout=10000) == "2"
    from nanokit import apps
    (a,) = apps.listing()
    assert apps.data(a["id"]) == {"count": 2} and page.errors == []
    page.context.close()


def test_inviting_someone_and_what_they_see(browser, app):
    page = open_page(browser, app)
    page.evaluate("openPanel('settings', 'remote')")
    until(page, "!!document.querySelector('#rmInvForm')")
    page.select_option("#rmInvRole", "editor")
    page.fill("#rmInvNote", "Ana")
    page.click("#rmInvForm button[type=submit]")
    until(page, "!!document.querySelector('#rmInvMade input')")
    link = page.input_value("#rmInvMade input")
    assert "#invite=nci_" in link and "Ana" in page.inner_text("#toolBody .st-pane")
    page.context.close()
    other = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
    other.errors = []
    other.on("pageerror", lambda e: other.errors.append(str(e)))
    other.goto(link)
    until(other, "document.querySelector('#login').classList.contains('show') && $('connectBtn').textContent === 'Join'")
    other.fill("#key", "Ana")
    other.click("#connectBtn")
    until(other, "!document.querySelector('#login').classList.contains('show') && document.body.classList.contains('role-editor')")
    assert "#invite" not in other.url
    assert other.evaluate("getComputedStyle(document.querySelector('#tools [data-panel=email]')).display") == "none"
    other.evaluate("openPanel('settings')")
    until(other, "!!document.querySelector('#rmLeave') || !!document.querySelector('.st-tab')")
    tabs = other.eval_on_selector_all(".st-tab", "els => els.map(e => e.textContent)")
    assert "Secrets" not in tabs and "Providers" not in tabs and "Remote" in tabs
    from nanokit import remote
    (ana,) = [d for d in remote.devices() if d["role"] == "editor"]
    remote.set_role(ana["id"], "viewer")
    other.reload()
    until(other, "document.body.classList.contains('role-viewer')")
    assert other.is_visible("#viewerNote") and not other.is_visible("#input") and other.errors == []
    other.context.close()


def test_the_layout_resizes_docks_and_is_remembered(browser, app):
    page = open_page(browser, app)
    side = lambda: page.evaluate("$('side').getBoundingClientRect().width")
    start = side()
    box = page.locator("#sideGrip").bounding_box()
    page.mouse.move(box["x"] + 3, box["y"] + 300)
    page.mouse.down()
    page.mouse.move(box["x"] + 103, box["y"] + 300, steps=5)
    page.mouse.up()
    page.wait_for_timeout(300)
    assert abs(side() - (start + 100)) < 8
    page.evaluate("openPanel('documents')")
    until(page, "!$('toolWrap').hidden")
    page.click("#toolDock")
    until(page, "document.body.classList.contains('docked')")
    page.wait_for_timeout(300)
    win = page.locator("#toolWin").bounding_box()
    assert win["x"] + win["width"] > 1270 and abs(win["width"] - 552) < 4          # on the right, its own pane
    assert page.evaluate("getComputedStyle(document.querySelector('main')).marginRight") == "560px"
    assert not page.is_visible("#toolBackdrop")
    page.click("#input")
    page.keyboard.press("Escape")                                                   # Esc in the chat leaves it
    assert page.is_visible("#toolWin")
    page.keyboard.type("still typing")
    assert page.input_value("#input") == "still typing"
    g = page.locator("#dockGrip").bounding_box()
    page.mouse.move(g["x"] + 4, g["y"] + 300)
    page.mouse.down()
    page.mouse.move(g["x"] - 96, g["y"] + 300, steps=5)
    page.mouse.up()
    page.reload()
    until(page, "!!document.querySelector('#hero') || !!document.querySelector('.msg')")
    assert abs(side() - (start + 100)) < 8 and page.evaluate("document.body.classList.contains('docked')")
    page.evaluate("openPanel('documents')")
    until(page, "!$('toolWrap').hidden")
    page.wait_for_timeout(300)
    assert abs(page.locator("#toolWin").bounding_box()["width"] - 652) < 6
    page.click("#toolDock")
    page.evaluate("closeTool()")
    page.dblclick("#sideGrip")
    page.wait_for_timeout(400)
    assert not page.evaluate("document.body.classList.contains('docked')") and abs(side() - start) < 2 and page.errors == []
    page.context.close()


def test_the_page_in_another_language(browser, app):
    app.replies = [text_chunks("Search the Notes, please: Settings")]
    page = open_page(browser, app)
    page.evaluate("openPanel('settings', 'browser')")
    until(page, "!!document.querySelector('#stLang option[value=es]')")
    names = page.eval_on_selector_all("#stLang option", "els => els.map(e => e.textContent)")
    assert "Español" in names and "Hrvatski" in names and "Deutsch" in names
    with page.expect_navigation():
        page.select_option("#stLang", "es")                          # the page loads again, in Spanish
    until(page, "document.documentElement.lang === 'es' && !!document.querySelector('#input')")
    until(page, "document.querySelector('#input').placeholder.startsWith('Escribe a nanocode')")
    nav = page.inner_text("#tools")
    assert "Notas" in nav and "Documentos" in nav and "Notes" not in nav
    send(page, "Notes")
    until(page, "document.querySelectorAll('.msg.ai').length === 1 && !document.querySelector('.msg.ai.typing')")
    page.wait_for_timeout(300)
    assert "Search the Notes, please: Settings" in page.inner_text(".msg.ai .body")      # the model's words stay
    assert page.inner_text(".msg.user .body").strip() == "Notes"
    page.evaluate("openPanel('documents')")
    until(page, "$('toolName').textContent === 'Documentos'")
    assert "Nuevo documento" in page.inner_text("#toolBody")
    page.evaluate("store.set('nanocode.lang', null)")
    page.reload()
    until(page, "!!document.querySelector('#input')")
    assert "Notes" in page.inner_text("#tools") and page.errors == []
    page.context.close()


def test_a_plugin_panel_in_the_sidebar(browser, app):
    from test_plugins import WEB_PLUGIN
    import nanokit
    from nanokit import plugins
    folder = nc.home_dir() / "plugins"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "weather.py").write_text(WEB_PLUGIN, encoding="utf-8")
    plugins.PLUGINS.clear()
    plugins.STATE["loaded"] = False
    try:
        page = open_page(browser, app)
        until(page, "!!document.querySelector('#tools [data-panel=\"pl:weather\"]')")
        page.click('#tools [data-panel="pl:weather"]')
        until(page, "!!document.querySelector('#toolBody .pl-frame')")
        frame = page.frame_locator("#toolBody .pl-frame")
        for _ in range(50):
            if frame.locator("#t").inner_text() == "Sunny in Zagreb":
                break
            page.wait_for_timeout(100)
        assert frame.locator("#t").inner_text() == "Sunny in Zagreb"
        page.evaluate("openPanel('plugins')")
        until(page, "!!document.querySelector('#toolBody [data-pl=weather]')")
        assert "1 panel" in page.inner_text("#toolBody .rm-devs")
        page.click("#toolBody [data-pl=weather]")
        until(page, "!document.querySelector('#tools [data-panel=\"pl:weather\"]')")
        until(page, "document.querySelector('#toolBody [data-pl=weather]').textContent === 'Turn on'")
        assert page.errors == []
        page.context.close()
    finally:
        nanokit.WEB_PANELS.clear()
        nanokit.WEB_APIS.clear()
        nc.TOOLS.pop("weather_now", None)
        sys.modules.pop("nanocode_plugin_global_weather", None)
        plugins.PLUGINS.clear()
        plugins.STATE["loaded"] = False


ICONS_OFF_THE_LINE = """() => {
  const out = [];
  for (const svg of document.querySelectorAll('svg.i')) {
    const el = svg.parentElement; if (!el || !el.offsetParent) continue;
    const r = svg.getBoundingClientRect(); if (!r.width) continue;
    let t = null;
    for (const n of el.childNodes) {
      if (n.nodeType === 3 && n.nodeValue.trim()) { const rg = document.createRange(); rg.selectNodeContents(n); t = rg.getClientRects()[0]; if (t) break; }
      if (n.nodeType === 1 && n !== svg && !n.querySelector('svg') && n.textContent.trim() && getComputedStyle(n).display !== 'block') {
        const rr = n.getBoundingClientRect(); if (rr.height && rr.height < 40) { t = rr; break; } }
    }
    if (!t) continue;
    const d = (r.top + r.height / 2) - (t.top + t.height / 2);
    if (Math.abs(d) >= 1.5) out.push(Math.round(d * 10) / 10 + 'px: ' + el.tagName + '.' + el.className + ' ' + el.textContent.trim().slice(0, 30));
  }
  return out;
}"""


def test_icons_sit_on_the_line_with_their_text(browser, app):
    page = open_page(browser, app)
    off = []
    def check(where):
        page.wait_for_timeout(500)
        off.extend(where + ": " + x for x in page.evaluate(ICONS_OFF_THE_LINE))
    check("the page")
    for panel in ("documents", "canvas", "home", "plugins", "inbox", "info", "changes", "machines"):
        page.evaluate(f"openPanel('{panel}')")
        check(panel)
    for tab in ("general", "remote", "secrets", "backups", "browser"):
        page.evaluate(f"openPanel('settings', '{tab}')")
        check("settings " + tab)
    assert off == [] and page.errors == []
    page.context.close()


def test_the_top_bar_and_its_menu(browser, app):
    page = open_page(browser, app)
    send(page, "hello")
    assert page.evaluate("getComputedStyle($('meta')).position") == "absolute"
    assert "msg" in page.inner_text("#msgCount")
    page.click("#moreBtn")
    box, btn = page.locator(".more-menu").bounding_box(), page.locator("#moreBtn").bounding_box()
    assert abs((box["x"] + box["width"]) - (btn["x"] + btn["width"])) <= 1 and abs(box["y"] - (btn["y"] + btn["height"] + 4)) <= 1
    assert [t.strip() for t in page.locator(".more-item").all_inner_texts()][:2] == ["Rename", "Copy chat"]
    page.keyboard.press("Escape")
    page.click("#title")                                                           # from the title: under its start
    box, title = page.locator(".more-menu").bounding_box(), page.locator("#title").bounding_box()
    assert abs(box["x"] - title["x"]) <= 1
    page.context.close()


def test_a_shared_note_page_works_under_the_strict_policy(browser, app):
    page = open_page(browser, app)
    note = page.evaluate("api('POST', '/v1/notes', {title: 'Trip', content: '- [ ] passport'})")
    token = page.evaluate(f"api('POST', '/v1/notes/{note['id']}/share', {{mode: 'view'}}).then(n => n.share.token)")
    shared = page.context.new_page()
    errors = []
    shared.on("pageerror", lambda e: errors.append(str(e)))
    shared.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    shared.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)
    shared.goto(f"http://127.0.0.1:{app.port}/n/{token}")
    until(shared, "document.body.textContent.includes('passport')")
    shared.wait_for_timeout(500)
    assert "Trip" in shared.evaluate("document.body.innerText + ' ' + [...document.querySelectorAll('input')].map(i => i.value).join(' ')")
    assert errors == []
    page.context.close()


def test_settings_has_a_tab_for_each_part(browser, app):
    page = open_page(browser, app)
    page.evaluate("store.set('nanocode.settings.tab', null)")
    page.click("#settingsBtn")
    until(page, "!!document.querySelector('#toolBody .st-tab.on')")
    tabs = [t.strip() for t in page.locator("#toolBody .st-tab").all_inner_texts()]
    assert tabs == ["General", "Providers", "Chats", "Remote", "Secrets", "Backups", "Shortcuts", "This browser"]
    assert page.locator(".st-tab.on").inner_text().strip() == "General" and page.locator("#providerBtn").count() == 1
    page.click('.st-tab[data-tab="providers"]')
    until(page, "!!document.querySelector('#provBox .card, #provBox .prov, #provBox button')")
    assert page.locator("#providerBtn").count() == 0                       # one part at a time
    shot(page, "settings-providers")
    page.click('.st-tab[data-tab="shortcuts"]')
    shot(page, "settings-shortcuts")
    assert "Search your chats" in page.inner_text(".st-pane") and page.locator(".st-keys kbd").count() >= 8
    page.keyboard.press("ArrowRight")                                       # arrows move between the tabs
    until(page, "document.querySelector('.st-tab.on').dataset.tab === 'browser'")
    assert page.locator("#forget").count() == 1
    page.keyboard.press("Escape")
    page.click("#settingsBtn")                                              # the last tab, when it opens again
    until(page, "document.querySelector('.st-tab.on') && document.querySelector('.st-tab.on').dataset.tab === 'browser'")
    page.evaluate("openPanel('settings', 'chats')")                         # or the one asked for
    until(page, "document.querySelector('.st-tab.on').dataset.tab === 'chats' && !!document.querySelector('#delAll')")
    shot(page, "settings-chats")
    assert not page.errors, page.errors
    page.context.close()


def test_ticking_a_note_s_checkbox_changes_only_that_line(browser, app):
    page = open_page(browser, app)
    note = page.evaluate("api('POST', '/v1/notes', {title: 'Trip', content: '- [ ] passport\\n- [ ] tickets'})")
    page.evaluate("api('POST', '/v1/notes', {title: 'Other', content: 'just text'})")
    page.evaluate("openPanel('notes')")
    until(page, "document.querySelectorAll('#npBody .note-card').length === 2")
    until(page, "document.querySelector('#npBody').classList.contains('still')")
    card = f"#npBody .note-card[data-id='{note['id']}']"
    page.evaluate(f"window.mark = document.querySelector(\"{card}\"); window.other = document.querySelector('#npBody .note-card:not([data-id=\"{note['id']}\"])')")
    page.click(f"{card} .nt-task[data-i='0']")
    until(page, f"document.querySelector(\"{card} .nt-progress\").textContent === '1/2'")
    assert page.evaluate(f"document.querySelector(\"{card}\") === window.mark && document.querySelector('#npBody').contains(window.other)")  # not redrawn
    assert page.evaluate(f"document.querySelector(\"{card} .nt-task[data-i='0']\").classList.contains('done')")
    shot(page, "notes-ticked")
    assert page.evaluate("[...document.querySelectorAll('#npBody .note-card')].every(c => getComputedStyle(c).animationName === 'none')")
    page.click(f"{card} .nt-task[data-i='0']")                             # and back
    until(page, f"document.querySelector(\"{card} .nt-progress\").textContent === '0/2'")
    assert page.evaluate(f"api('GET', '/v1/notes').then(r => r.data.find(n => n.id === '{note['id']}').content)") == "- [ ] passport\n- [ ] tickets"
    page.click(f"{card} .nt-task[data-i='1']")
    until(page, f"api('GET', '/v1/notes').then(r => r.data.find(n => n.id === '{note['id']}').content.includes('- [x] tickets'))")
    assert not page.errors, page.errors
    page.context.close()


def test_every_checkbox_has_the_same_look(browser, app):
    page = open_page(browser, app)
    send(page, "hello")
    look = """[...document.querySelectorAll(SEL)].filter(i => i.offsetParent).map(i => { const c = getComputedStyle(i);
      return [c.appearance, c.width, c.borderRadius, i.checked ? c.backgroundColor : ''] })"""
    red = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--red').trim()")
    page.evaluate("openPanel('settings', 'chats')")
    until(page, "document.querySelectorAll('#picks input').length > 0")
    page.click("#picks .pick")
    shot(page, "checkbox-settings")
    boxes = page.evaluate(look.replace("SEL", "'#toolBody input[type=checkbox]'"))
    assert boxes and all(b[:3] == ["none", "16px", "5px"] for b in boxes)
    assert any(b[3] for b in boxes)                                         # ticked: the accent fills it
    assert page.evaluate("getComputedStyle(document.querySelector('#picks input:checked'), '::after').transform") != "none"
    page.keyboard.press("Escape")
    page.evaluate("openTheme(); setThemeTab('customize')")
    until(page, "document.querySelectorAll('#themeWrap .check input').length > 0")
    boxes = page.evaluate(look.replace("SEL", "'#themeWrap .check input'"))
    assert boxes and all(b[:3] == ["none", "16px", "5px"] for b in boxes)
    page.keyboard.press("Escape")
    page.evaluate("applyTheme('light', true)")                              # and on a light theme
    page.evaluate("openPanel('settings', 'chats')")
    until(page, "document.querySelectorAll('#picks input').length > 0")
    page.click("#picks .pick")
    shot(page, "checkbox-light")
    assert page.evaluate("getComputedStyle(document.querySelector('#picks input:checked')).backgroundColor") != \
        page.evaluate("getComputedStyle(document.querySelector('#picks input:not(:checked)') || document.body).backgroundColor")
    assert red and not page.errors, page.errors
    page.context.close()


def test_the_line_under_a_reply_is_there_after_a_reload(browser, app):
    page = open_page(browser, app)
    send(page, "hello")
    until(page, "!!document.querySelector('.msg.ai:not(.typing) .msg-footer .metrics')")
    live = page.inner_text(".msg.ai:not(.typing) .msg-footer .metrics")
    assert "100 in · 20 out" in live and "$0.0010" in live
    page.reload()
    until(page, "!!document.querySelector('.msg.ai:not(.typing) .msg-footer')")
    assert page.inner_text(".msg.ai:not(.typing) .msg-footer .metrics") == live
    assert page.locator(".msg.ai:not(.typing) .msg-footer .msg-more-btn").count() == 1          # and its actions
    page.context.close()


def overflow(page, reply, title):
    reply.locator(".msg-more-btn").click()
    page.click(f".msg-overflow-item[title='{title}']")


def test_a_reply_can_be_edited_and_stays_edited(browser, app):
    app.replies = [text_chunks("The capital is Lyon.")]
    page = open_page(browser, app)
    send(page, "capital of France?")
    reply = page.locator(".msg.ai:not(.typing)").last
    overflow(page, reply, "Edit")
    assert page.input_value(".msg.ai.editing textarea") == "The capital is Lyon."
    page.fill(".msg.ai.editing textarea", "The capital is **Paris**.")
    page.click(".msg.ai.editing .send")
    until(page, "!document.querySelector('.msg.ai.editing')")
    assert "<b>Paris</b>" in reply.locator(".body").inner_html()
    page.reload()
    until(page, "document.querySelectorAll('.msg.ai:not(.typing)').length > 0")
    assert "Paris" in page.inner_text(".msg.ai:not(.typing) .body")
    page.context.close()


def test_regenerated_versions_are_there_after_a_reload(browser, app):
    app.replies = [text_chunks("Answer one."), text_chunks("Answer two.")]
    page = open_page(browser, app)
    send(page, "a question")
    overflow(page, page.locator(".msg.ai:not(.typing)").last, "Regenerate from here")
    until(page, "!state.busy && !!document.querySelector('.variant-nav')")
    page.reload()
    until(page, "!!document.querySelector('.variant-nav')")
    assert page.inner_text(".variant-count") == "2 / 2" and "Answer two" in page.inner_text(".msg.ai:not(.typing) .body")
    page.click(".variant-btn.prev")
    assert "Answer one" in page.inner_text(".msg.ai:not(.typing) .body")
    page.context.close()


def test_fork_from_here_leaves_the_chat_as_it_is(browser, app):
    app.replies = [text_chunks("First answer."), text_chunks("Second answer."), text_chunks("Answer in the fork.")]
    page = open_page(browser, app)
    send(page, "first question")
    send(page, "second question")
    until(page, "document.querySelectorAll('.msg.ai:not(.typing)').length === 2")
    original = page.evaluate("state.session")
    overflow(page, page.locator(".msg.ai:not(.typing)").first, "Regenerate from here")
    until(page, "!!document.querySelector('.choice-card')")
    assert [b.strip() for b in page.locator(".choice-row button").all_inner_texts()] == ["Delete and regenerate", "Fork from here", "Cancel"]
    page.click(".choice-row button:has-text('Fork from here')")
    until(page, "state.session !== " + json.dumps(original) + " && !state.busy && document.querySelectorAll('.msg.ai:not(.typing)').length === 1")
    assert page.evaluate("[...document.querySelectorAll('.msg.user .text')].map(e => e.textContent)") == ["first question"]
    assert "Answer in the fork" in page.inner_text(".msg.ai:not(.typing) .body")
    page.evaluate(f"openSession({json.dumps(original)})")                          # the original: untouched
    until(page, "document.querySelectorAll('.msg.ai:not(.typing)').length === 2")
    assert "Second answer" in page.inner_text(".msg.ai:not(.typing):last-of-type .body")
    page.context.close()


def test_deleting_in_a_long_chat_removes_the_right_message(browser, app):
    sessions = nc.sessions_dir()
    sessions.mkdir(parents=True)
    messages = []
    for i in range(200):
        messages += [{"role": "user", "content": f"question {i}"}, {"role": "assistant", "content": f"answer {i}"}]
    (sessions / "long-2.json").write_text(json.dumps({"id": "long-2", "title": "Long", "created": time.time(), "updated": time.time(),
                                                      "model": "x", "backend": "api", "messages": messages}))
    page = open_page(browser, app)
    page.on("dialog", lambda d: d.accept())
    page.evaluate("openSession('long-2')")
    until(page, "!!document.querySelector('.show-earlier')")
    page.locator(".msg.user").last.locator("[data-act='delete']").click()          # "question 199", not number 74
    until(page, "!document.body.textContent.includes('question 199')")
    turns = page.evaluate("api('GET', '/v1/sessions/long-2').then(d => d.turns.map(t => t.text))")
    assert "question 199" not in turns and "question 74" in turns and len(turns) == 398
    page.context.close()


# --- Email: the mailbox window, writing, and the model's emails in the chat (a fake IMAP/SMTP server) ---
from test_email import PASSWORD, FakeIMAP, cfg, mailbox_fixture  # noqa: E402

assert mailbox_fixture   # the `mailbox` fixture (a fake mail server), for the tests here

SHOTS = os.environ.get("NANOCODE_SHOTS")         # a folder: the tests leave screenshots there to look at


def shot(page, name):
    if SHOTS:
        page.wait_for_timeout(350)                   # windows fade in
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


def open_email(page):
    page.click('#tools [data-panel="email"]')
    until(page, "document.querySelectorAll('#mailList .mail-item').length > 0 || !document.querySelector('#mailSetup').hidden")


def test_the_mailbox_window(browser, app, mailbox):
    cfg()
    page = open_page(browser, app)
    open_email(page)
    assert page.evaluate("[...document.querySelectorAll('#mailList .mail-item')].map(c => +c.dataset.uid)") == [4, 3, 2, 1] or \
        sorted(page.evaluate("[...document.querySelectorAll('#mailList .mail-item')].map(c => +c.dataset.uid)")) == [1, 2, 3, 4]
    assert page.locator("#mailList .mail-item.unread").count() == 3 and page.locator("#mailList .mail-day").count() >= 1
    until(page, "document.querySelector('#mailBadge').textContent === '3 unread'")
    assert page.locator('#tools [data-panel="email"]').get_attribute("data-count") is None   # no count in the sidebar
    assert page.locator('#mailList .mail-item[data-uid="3"] .mail-clip').count() == 1
    shot(page, "email-list")
    page.click('#mailList .mail-item[data-uid="3"]')                   # the HTML one, with an attachment
    until(page, "!!document.querySelector('.mr-body.html')")
    assert page.evaluate("document.querySelector('.mr-body').innerHTML.includes('<b>world</b>')")
    assert page.locator(".mr-body script").count() == 0 and page.locator(".mr-att").inner_text().startswith("notes.txt")
    until(page, "!document.querySelector('.mail-item[data-uid=\"3\"]').classList.contains('unread')")
    assert "\\Seen" in FakeIMAP.flags.get(3, "")                       # opening it marks it read
    shot(page, "email-reader")
    with page.expect_download() as dl:
        page.click(".mr-att")
    assert Path(dl.value.path()).read_bytes() == b"hello from a file\r\n"
    page.keyboard.press("Escape")                                    # back to the list
    until(page, "document.querySelectorAll('#mailList .mail-item').length === 4 && !document.querySelector('.mail-item.open')")
    page.click('#mailList .mail-item[data-uid="4"] .mail-star')
    until(page, "document.querySelector('.mail-item[data-uid=\"4\"] .mail-star').classList.contains('on')")
    page.wait_for_timeout(300)
    assert "\\Flagged" in FakeIMAP.flags.get(4, "")
    page.fill("#mailSearch", "prize")                                # search
    until(page, "document.querySelectorAll('#mailList .mail-item').length === 1")
    page.fill("#mailSearch", "")
    until(page, "document.querySelectorAll('#mailList .mail-item').length === 4")
    page.click("#mailFolderBtn")                                     # another folder
    page.click("#mailFolderMenu button:has-text('Sent')")
    until(page, "document.querySelectorAll('#mailList .mail-item').length === 1")
    assert page.locator("#mailList .mail-who").inner_text() == "to ana@x.com"
    page.click("#mailFolderBtn")
    page.click("#mailFolderMenu button:has-text('Inbox')")
    until(page, "document.querySelectorAll('#mailList .mail-item').length === 4")
    page.click("#mailSelect")                                        # several at once
    page.click('#mailList .mail-item[data-uid="2"]')
    page.click("#mailBulkActs")
    page.click("#mailBulkMenu button:has-text('Move to Junk')")
    until(page, "document.querySelectorAll('#mailList .mail-item').length === 3")
    page.wait_for_timeout(300)
    assert 2 in FakeIMAP.boxes["Junk"]
    assert not page.errors, page.errors


def test_writing_replying_and_drafts(browser, app, mailbox):
    cfg()
    page = open_page(browser, app)
    open_email(page)
    page.click('#mailList .mail-item[data-uid="1"]')
    until(page, "!!document.querySelector('.mr-body.text')")
    assert "Lunch on Friday?" in page.locator(".mr-body").inner_text()
    page.click(".mr-actions [data-act='reply']")
    until(page, "!document.querySelector('#mcWrap').hidden")
    assert page.input_value("#mcTo") == "Ana <ana@x.com>" and page.input_value("#mcSubject") == "Re: Lunch?"
    assert "> Lunch on Friday?" in page.input_value("#mcBody")
    until(page, "document.activeElement.id === 'mcBody' && document.activeElement.selectionStart === 0")   # above the quote
    page.keyboard.type("Noon it is. ")
    shot(page, "email-compose")
    page.keyboard.press("Control+Enter")
    until(page, "document.querySelector('#mcWrap').hidden")
    assert len(mailbox) == 1 and mailbox[0]["In-Reply-To"] == "<a1@x>" and mailbox[0]["Subject"] == "Re: Lunch?"
    assert mailbox[0].get_content().startswith("Noon it is.")
    assert "\\Answered" in FakeIMAP.flags[1]
    page.keyboard.press("Escape")                                    # the message stays open; back to the list
    until(page, "!document.querySelector('.mail-item.open') && !!document.querySelector('.mail-item[data-uid=\"1\"] .mail-done')")
    page.click("#mailNew")                                           # a new one, saved as a draft
    page.fill("#mcTo", "bo@x.com")
    page.fill("#mcSubject", "Plans")
    page.fill("#mcBody", "Shall we?")
    page.click("#mcCaret")
    page.click("#mcDraft")
    until(page, "document.querySelector('#mcWrap').hidden")
    assert len(FakeIMAP.boxes["Drafts"]) == 1 and len(mailbox) == 1
    page.click("#mailNew")                                           # closing with text asks first
    page.fill("#mcTo", "x@y.z")
    page.fill("#mcBody", "half written")
    page.click("#mcClose")
    until(page, "!!document.querySelector('.choice-card')")
    page.click(".choice-card button:has-text('Keep writing')")
    assert not page.locator("#mcWrap").is_hidden()
    page.click("#mcClose")
    page.click(".choice-card button:has-text('Discard')")
    until(page, "document.querySelector('#mcWrap').hidden")
    assert not page.errors, page.errors


def test_setting_up_email_in_the_page(browser, app, mailbox, monkeypatch):
    monkeypatch.setattr(nc, "save_config", lambda: None)
    page = open_page(browser, app)
    open_email(page)
    assert not page.locator("#mailSetup").is_hidden() and page.locator("#mailList").is_hidden()
    shot(page, "email-setup")
    page.fill("#msAddr", "me@gmail.com")
    page.fill("#msPass", "wrong")
    page.click("#msSave")
    until(page, "document.querySelector('#msMsg').classList.contains('err')")
    assert "couldn't log in" in page.locator("#msMsg").inner_text()
    page.fill("#msPass", PASSWORD)
    page.click("#msSave")
    until(page, "document.querySelectorAll('#mailList .mail-item').length === 4")
    assert nc.st.config["email"]["imap_host"] == "imap.gmail.com"
    assert not page.errors, page.errors


def test_the_model_s_email_waits_in_the_chat(browser, app, mailbox):
    cfg()
    args = {"to": "ana@x.com", "subject": "Friday", "body": "Noon works for me.\nSee you!"}
    app.replies = [[tool_call_chunk("c1", "email_send", args)], text_chunks("It's ready for you to check.")]
    page = open_page(browser, app)
    send(page, "email ana that noon works")
    until(page, "!!document.querySelector('.mail-card')")
    assert not mailbox and page.locator(".mail-card .mk-top b").inner_text() == "Email ready to send"
    assert "Noon works for me." in page.locator(".mail-card .mk-body").inner_text()
    shot(page, "email-card")
    page.click(".mail-card .mk-row button:has-text('Send')")
    until(page, "document.querySelector('.mail-card').classList.contains('sent')")
    assert len(mailbox) == 1 and mailbox[0]["To"] == "ana@x.com" and mailbox[0]["Subject"] == "Friday"
    page.reload()                                                    # still sent after a reload: not offered again
    until(page, "!!document.querySelector('.mail-card')")
    assert page.locator(".mail-card.sent").count() == 1 and page.locator(".mail-card .mk-row button:has-text('Send')").count() == 0
    assert not page.errors, page.errors


def test_email_on_a_phone(browser, app, mailbox):
    cfg()
    page = open_page(browser, app, phone=True)
    page.click("#menu")
    open_email(page)
    until(page, "$('mailWin').getAnimations().every((a) => a.playState !== 'running')"   # it slides in:
                " && $('mailWin').getBoundingClientRect().x === 0")                       # once it's there
    box = page.locator("#mailWin").bounding_box()
    assert box["x"] == 0 and box["width"] == 390
    assert page.evaluate("document.activeElement === document.querySelector('#input')") is False
    shot(page, "email-phone")
    page.click('#mailList .mail-item[data-uid="1"]')
    until(page, "!!document.querySelector('.mr-body.text')")
    shot(page, "email-phone-reader")
    assert not page.errors, page.errors


def test_the_model_s_draft_opens_for_review(browser, app, mailbox):
    cfg()
    args = {"to": "bo@x.com", "subject": "Plans", "body": "Shall we meet on Monday?"}
    app.replies = [[tool_call_chunk("c1", "email_draft", args)], text_chunks("Saved it in Drafts.")]
    page = open_page(browser, app)
    send(page, "draft an email to bo")
    until(page, "!!document.querySelector('.mail-card')")
    assert page.locator(".mail-card .mk-top b").inner_text() == "Draft saved in Drafts" and not mailbox
    assert page.locator(".mail-card .mk-row button").all_inner_texts() == ["Edit & send"]
    page.evaluate("openMail({ folder: 'Drafts', uid: 101 })")               # the draft, reviewed in the window
    until(page, "!!document.querySelector('.mail-item.open .mr-body.text')")
    assert "Shall we meet on Monday?" in page.locator(".mr-body").inner_text()
    assert page.locator(".mr-actions [data-act='reply']").count() == 0
    assert page.locator(".mr-from").inner_text().startswith("To") and page.locator(".mail-item.open .mail-who").inner_text() == "to bo@x.com"
    shot(page, "email-draft-review")
    page.click(".mr-actions [data-act='send']")
    page.click(".choice-card button:has-text('Send')")
    until(page, "!document.querySelector('.mail-item.open')")
    page.wait_for_timeout(300)
    assert len(mailbox) == 1 and mailbox[0]["To"] == "bo@x.com" and mailbox[0]["Subject"] == "Plans"
    assert not FakeIMAP.boxes["Drafts"] and len(FakeIMAP.boxes["Trash"]) == 1    # the draft is gone
    assert not page.errors, page.errors


def test_every_background_pattern_paints_on_every_kind_of_theme(browser, app):
    """A theme with no effect color of its own (ocean's starfield, light's dots…) paints in its text color; the
    canvas effects follow the window when it grows."""
    page = open_page(browser, app)
    painted = """(() => { const c = document.querySelector('canvas[id$="-canvas"]');
      if (!c) return getComputedStyle(document.body).backgroundImage !== 'none';
      const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0;
      for (let i = 3; i < d.length; i += 4) if (d[i] > 20) n++; return n > 0; })()"""
    for theme in ["ocean", "eclipse", "light", "retrowave", "forest", "midnight"]:
        page.evaluate(f"applyTheme({theme!r}, true)")
        page.wait_for_timeout(700)
        assert page.evaluate(painted), theme
    assert page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg-effect-color').trim()") == "#ffffff"
    page.evaluate("applyTheme('ocean', true)")
    assert page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg-effect-color').trim()") == ""
    page.set_viewport_size({"width": 1700, "height": 1000})
    page.wait_for_timeout(1200)
    low_right = """(() => { const c = document.getElementById('starfield-depth-canvas'), r = devicePixelRatio;
      const d = c.getContext('2d').getImageData(1300 * r, 0, 400 * r, c.height).data; let n = 0;
      for (let i = 3; i < d.length; i += 4) if (d[i] > 20) n++; return n; })()"""
    assert page.evaluate(low_right) > 0                     # stars where the window grew to
    assert page.errors == []
    page.context.close()


def test_markdown_lists_nest_and_number_like_the_source(browser, app):
    page = open_page(browser, app)
    md = lambda s: page.evaluate("s => markdown(s)", s)
    assert md("- a\n- b\n  - c\n- d") == "<ul><li>a</li><li>b<ul><li>c</li></ul></li><li>d</li></ul>"
    assert md("3. x\n4. y").startswith('<ol start="3">')
    assert md("1. a\n\n2. b") == "<ol><li>a</li><li>b</li></ol>"
    assert 'type="checkbox" disabled checked' in md("- [x] done")
    assert md("##### five") == "<h5>five</h5>"
    assert "<del>gone</del>" in md("~~gone~~") and "<b><i>x</i></b>" in md("***x***")
    assert "__init__.py" in md("see __init__.py")
    assert "<code>npm i</code>" in md("1. Install:\n   ```bash\n   npm i\n   ```")
    page.context.close()


# --- The Cookbook: what fits, a download, serving it and using it in the chat (fake hf / llama-server) ---
from test_cookbook import fakes_fixture, free_port  # noqa: E402

assert fakes_fixture   # the `fakes` fixture, for the tests here


def test_the_cookbook(browser, app, fakes, monkeypatch):
    from nanokit import cookbook as cb
    monkeypatch.setattr(cb, "http_json", lambda url, **k: ({"siblings": [{"rfilename": "tiny-Q4_K_M.gguf", "size": 2048}]}, ""))
    page = open_page(browser, app)
    page.click('#tools [data-panel="cookbook"]')
    until(page, "document.querySelectorAll('#cbList .hw-row:not(.hw-head)').length > 5")
    assert page.locator(".cb-tab.on").inner_text() == "Download" and page.locator("#cbHw .cb-chip").count() >= 3
    page.fill("#cbFind", "qwen3-8b")
    until(page, "[...document.querySelectorAll('#cbList .hw-row:not(.hw-head) .hw-name')].every(n => n.textContent.toLowerCase().includes('qwen3-8b'))")
    page.click("#cbList .hw-row:not(.hw-head)")
    until(page, "!!document.querySelector('.hw-panel')")
    shot(page, "cookbook-fit")
    page.fill("#cbRepo", "acme/Tiny-GGUF")                          # a direct download, with its quant picked
    until(page, "!document.querySelector('#cbQuant').hidden")
    page.click("#cbGet")
    until(page, "document.querySelector('.cb-tab.on').dataset.tab === 'active'")
    until(page, "!!document.querySelector('.cb-task[data-kind=\"download\"][data-st=\"done\"]')", timeout=30)
    shot(page, "cookbook-active-download")
    page.click('.cb-tab[data-tab="launch"]')
    until(page, "[...document.querySelectorAll('.cb-model .n')].some(n => n.textContent === 'acme/Tiny-GGUF')")
    page.click(".cb-model .h:has-text('acme/Tiny-GGUF')")
    until(page, "document.querySelector('.cb-form .cmd').textContent.includes('llama-server --model')")
    port = free_port()
    page.fill('.cb-form [data-f="port"]', str(port))
    until(page, f"document.querySelector('.cb-form .cmd').textContent.includes('--port {port}')")
    shot(page, "cookbook-launch")
    page.click('.cb-form [data-a="launch"]')
    until(page, "!!document.querySelector('.cb-task[data-kind=\"serve\"][data-st=\"ready\"]')", timeout=30)
    until(page, "state.ws && state.ws.provider && state.ws.provider.startsWith('cb-')")      # it's the chat's model now
    assert nc.st.provider.startswith("cb-") and nc.st.model == "tiny-Q4_K_M"
    until(page, "document.querySelector('#tools [data-panel=\"cookbook\"] .cb-side').textContent === '1 running'")
    shot(page, "cookbook-active-serve")
    # polls patch the cards in place: the same elements stay (no entrance animation again, no flicker), an open
    # log stays open, and the buttons on them still work
    page.click('.cb-task[data-kind="serve"] .cb-task-h .cb-tname')
    page.evaluate("window.cbCard = document.querySelector('.cb-task[data-kind=\"serve\"]'); window.cbAll = document.querySelectorAll('.cb-task').length")
    for _ in range(3):
        page.evaluate("cbPoll(true)")
        page.wait_for_timeout(300)
    assert page.evaluate("document.querySelector('.cb-task[data-kind=\"serve\"]') === window.cbCard && window.cbCard.isConnected")
    assert page.evaluate("window.cbCard.classList.contains('open') && document.querySelectorAll('.cb-task').length === window.cbAll")
    page.click('.cb-task[data-kind="serve"] [data-a="stop"]')
    until(page, "!!document.querySelector('.cb-task[data-kind=\"serve\"][data-st=\"stopped\"]')")
    page.click('.cb-tab[data-tab="settings"]')                       # a server, and the token
    until(page, "!!document.querySelector('#cbAddSrv')")
    page.click("#cbAddSrv")
    page.fill('.cb-srv:last-child [data-k="name"]', "gpu box")
    page.fill('.cb-srv:last-child [data-k="host"]', "me@10.0.0.5")
    page.click('.cb-srv:last-child [data-a="save"]')
    until(page, "[...document.querySelectorAll('.cb-srv .nm')].some(n => n.textContent === 'gpu box')")
    assert [s["host"] for s in cb.load()["servers"]] == ["me@10.0.0.5"]
    page.fill("#cbTok", "hf_abcdefghijklmnop")
    page.click("#cbTokSave")
    until(page, "document.querySelector('#cbTok').placeholder.includes('Stored')")
    shot(page, "cookbook-settings")
    page.keyboard.press("Escape")
    until(page, "document.querySelector('#cookWrap').hidden")
    assert not page.errors, page.errors
