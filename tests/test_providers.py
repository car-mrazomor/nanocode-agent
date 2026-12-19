import asyncio
import json

import httpx
import pytest

import nanocode as nc
from nanokit import providers
from test_nanocode import mock_http, plain, run, sse

KEY_VARS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "DEEPSEEK_API_KEY",
            "GROQ_API_KEY", "MISTRAL_API_KEY", "XAI_API_KEY", "TOGETHER_API_KEY", "FIREWORKS_API_KEY",
            "LMSTUDIO_API_KEY", "LOCALAI_API_KEY", "LLAMA_API_KEY", "CUSTOM_API_KEY")


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for var in KEY_VARS:
        monkeypatch.delenv(var, raising=False)
    for api in nc.API_PROVIDERS.values():
        api._models.clear()
        api._served_ctx.clear()


def test_providers_are_registered():
    for name in ("openai", "anthropic", "gemini", "deepseek", "groq", "mistral", "xai", "together", "fireworks",
                 "lmstudio", "localai", "llamacpp", "custom"):
        assert nc.PROVIDERS[name][0] == "api" and name in nc.API_PROVIDERS
    assert list(nc.PROVIDERS)[:3] == ["claude", "openrouter", "ollama"]


def test_openai_turn_uses_its_url_key_and_fields(sandbox, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    nc.st.config = {"provider": "openai", "think": "high"}
    assert nc.apply_config() is None and nc.st.model == "gpt-5.6-sol"
    requests = []

    def handler(req):
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": []})
        requests.append((str(req.url), req.headers.get("authorization"), json.loads(req.content)))
        return sse([{"choices": [{"delta": {"content": "Hi."}}]},
                    {"choices": [], "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0}}])

    mock_http(monkeypatch, handler)
    run(nc.send("hello"))
    url, auth, body = requests[0]
    assert url == "https://api.openai.com/v1/chat/completions" and auth == "Bearer sk-test"
    assert "usage" not in body and "reasoning" not in body and "max_tokens" not in body
    assert body["max_completion_tokens"] == 16000 and body["reasoning_effort"] == "high"
    assert body["stream_options"] == {"include_usage": True}
    assert nc.st.usage["cost"] == pytest.approx(4.0)
    assert "Hi." in plain(nc.st.output)


def test_rejected_reasoning_is_dropped(sandbox, monkeypatch):
    nc.st.config = {"provider": "xai", "api_keys": {"xai": "k"}, "think": "low",
                    "providers": {"xai": {"reasoning": True}}}
    assert nc.apply_config() is None
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": {"message": "reasoning_effort is not supported"}})
        return sse([{"choices": [{"delta": {"content": "ok"}}]}])

    mock_http(monkeypatch, handler)
    run(nc.send("hi"))
    assert "reasoning_effort" in bodies[0] and "reasoning_effort" not in bodies[1]
    assert ("api", "grok-4.7") in nc.st.no_think
    assert "cost unknown" not in plain(nc.st.output)   # grok-4.7 has a price


def test_anthropic_headers_and_unknown_cost(sandbox, monkeypatch):
    nc.st.config = {"provider": "anthropic", "api_keys": {"anthropic": "sk-ant"},
                    "models": {"anthropic": "claude-new-model"}}
    assert nc.apply_config() is None
    seen = {}

    def handler(req):
        seen.update(url=str(req.url), key=req.headers.get("x-api-key"), version=req.headers.get("anthropic-version"))
        return sse([{"choices": [{"delta": {"content": "Hello"}}]},
                    {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 2}}])

    mock_http(monkeypatch, handler)
    run(nc.send("hi"))
    assert seen == {"url": "https://api.anthropic.com/v1/chat/completions", "key": "sk-ant", "version": "2023-06-01"}
    assert "cost unknown" in plain(nc.st.output)


def test_auth_error_names_the_provider(sandbox, monkeypatch):
    nc.st.config = {"provider": "groq", "api_keys": {"groq": "bad"}}
    assert nc.apply_config() is None
    mock_http(monkeypatch, lambda req: httpx.Response(401, json={"error": {"message": "Invalid API Key"}}))
    run(nc.run_input("hi"))
    assert "Groq rejected the API key" in nc.st.last_error and "/provider key groq" in nc.st.last_error


def test_custom_provider_and_model_list(sandbox, monkeypatch):
    nc.st.config = {"provider": "custom", "providers": {"custom": {
        "base_url": "http://box:8000/v1/", "api_key": "c", "models": ["my-model"]}}}
    monkeypatch.setattr(nc.httpx, "get", lambda url, **kw: httpx.Response(
        200, json={"data": [{"id": "other"}, {"id": "text-embedding-3"}]}, request=httpx.Request("GET", url)))
    assert nc.apply_config() is None and nc.st.model == "my-model"
    assert list(nc.model_choices()) == ["my-model", "other"]
    assert nc.API_PROVIDERS["custom"].url() == "http://box:8000/v1/chat/completions"
    nc.st.config["providers"]["custom"]["base_url"] = ""
    assert "base_url" in nc.apply_config()


def test_gemini_lists_models_without_prefix(sandbox, monkeypatch):
    nc.st.config = {"api_keys": {"gemini": "g"}}
    calls = []

    def get(url, **kw):
        calls.append((url, kw["headers"]))
        return httpx.Response(200, json={"data": [{"id": "models/gemini-9"}]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(nc.httpx, "get", get)
    models = nc.API_PROVIDERS["gemini"].models()
    assert "gemini-9" in models and models["gemini-4-argon"] == "$2 / $10"
    assert calls[0][0].startswith("https://generativelanguage.googleapis.com/v1beta/openai/models")
    nc.API_PROVIDERS["gemini"].models()
    assert len(calls) == 1   # cached


def test_lmstudio_needs_no_key(sandbox, monkeypatch):
    nc.st.config = {"provider": "lmstudio"}

    def down(url, **kw):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(nc.httpx, "get", down)
    assert "isn't running" in nc.apply_config()
    nc.API_PROVIDERS["lmstudio"]._models.clear()
    monkeypatch.setattr(nc.httpx, "get", lambda url, **kw: httpx.Response(
        200, json={"data": [{"id": "qwen3-coder"}]}, request=httpx.Request("GET", url)))
    assert nc.apply_config() is None and nc.st.model == "qwen3-coder"
    assert nc.fmt_cost(0) == "free (local)"
    assert "authorization" not in {k.lower() for k in nc.API_PROVIDERS["lmstudio"].headers()}


def test_provider_key_command_and_switch(sandbox, monkeypatch):
    nc.st.config = {"provider": "openrouter", "openrouter_api_key": "k"}
    assert nc.apply_config() is None
    nc.st.messages = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    run(nc.run_input("/provider openai"))
    assert nc.st.provider == "openrouter" and "no API key" in plain(nc.st.output)
    run(nc.run_input("/provider key openai sk-abcdefghijklmnop"))
    assert nc.load_config()["api_keys"] == {"openai": "sk-abcdefghijklmnop"}
    assert "sk-abcdefghijklmnop" not in plain(nc.st.output)
    run(nc.run_input("/provider openai"))
    assert nc.st.provider == "openai" and nc.st.backend == "api" and len(nc.st.messages) == 2
    run(nc.run_input("/provider"))
    screen = plain(nc.st.output)
    assert "● openai" in screen and "deepseek" in screen and "lmstudio" in screen
    run(nc.run_input("/provider key openrouter sk-or-new"))
    assert nc.load_config()["openrouter_api_key"] == "sk-or-new"
    run(nc.run_input("/provider key nope x"))
    assert "usage: /provider key" in plain(nc.st.output)


def test_setup_wizard_more_providers(sandbox, monkeypatch):
    answers = iter(["7", "deepseek", "", "1"])   # More providers (after llama.cpp, LocalAI, LM Studio) → DeepSeek → first model → ask first
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(nc.getpass, "getpass", lambda prompt="": "sk-deep")
    monkeypatch.setattr(nc.httpx, "get", lambda url, **kw: httpx.Response(
        200, json={"data": [{"id": "deepseek-chat"}]}, request=httpx.Request("GET", url)))
    monkeypatch.setattr(nc, "rea_runtime", lambda: None)
    nc.setup_wizard()
    cfg = json.loads(nc.config_file().read_text())
    assert cfg["provider"] == "deepseek" and cfg["models"]["deepseek"] == "deepseek-chat"
    assert cfg["api_keys"] == {"deepseek": "sk-deep"}


def test_compare_with_a_provider_prefix(sandbox, monkeypatch):
    nc.st.config = {"api_keys": {"mistral": "m"}}
    seen = []

    def handler(req):
        seen.append((str(req.url), json.loads(req.content)))
        return sse([{"choices": [{"delta": {"content": "answer"}}]}])

    mock_http(monkeypatch, handler)
    result = run(nc.compare_one("mistral:mistral-large-latest", "hi"))
    assert result["error"] is None and result["text"] == "answer"
    assert seen[0][0] == "https://api.mistral.ai/v1/chat/completions"
    assert "stream_options" not in seen[0][1] and seen[0][1]["model"] == "mistral-large-latest"


def test_status_never_touches_the_network(sandbox, monkeypatch):
    nc.st.config = {"provider": "lmstudio"}

    def no_network(url, **kw):
        raise AssertionError("status() went to the network")
    monkeypatch.setattr(nc.httpx, "get", no_network)
    api = nc.API_PROVIDERS["lmstudio"]
    assert api.status() is None or "no model" in api.status()      # nothing known yet: no complaint
    api._store((api.base(), api.key()), [], False)
    assert "isn't running" in api.status()


def test_models_in_the_event_loop_dont_block_and_are_cached(sandbox, monkeypatch):
    import threading
    nc.st.config = {"api_keys": {"gemini": "g"}}
    calls, loop_thread = [], []

    def get(url, **kw):
        calls.append(threading.get_ident())
        return httpx.Response(200, json={"data": [{"id": "gemini-9"}]}, request=httpx.Request("GET", url))
    monkeypatch.setattr(nc.httpx, "get", get)
    api = nc.API_PROVIDERS["gemini"]

    async def go():
        loop_thread.append(threading.get_ident())
        first = api.models()                   # answers at once from the known models
        await asyncio.sleep(0.05)
        while api._fetching and not all(t.done() for t in api._fetching.values()):
            await asyncio.sleep(0.01)
        return first, api.models(), await api.models_async()
    first, second, third = run(go())
    assert "gemini-9" not in first and "gemini-4-argon" in first
    assert "gemini-9" in second and second == third and len(calls) == 1
    assert calls[0] != loop_thread[0]          # fetched in a thread, not on the event loop
    entry = api._models[(api.base(), api.key())]
    api._models[(api.base(), api.key())] = (entry[0] - providers.CACHE_SECONDS - 1, *entry[1:])
    api.models()                               # stale, outside a loop: asked again
    assert len(calls) == 2


def test_localai_runs_local_models_with_no_key(sandbox, monkeypatch):
    nc.st.config = {"provider": "localai"}
    api = nc.API_PROVIDERS["localai"]

    def down(url, **kw):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(nc.httpx, "get", down)
    problem = nc.apply_config()
    assert "LocalAI isn't running at http://localhost:8080/v1" in problem and "local-ai run" in problem
    api._models.clear()
    monkeypatch.setattr(nc.httpx, "get", lambda url, **kw: httpx.Response(
        200, json={"data": [{"id": "qwen3-coder-30b"}, {"id": "nomic-embed-text"}]}, request=httpx.Request("GET", url)))
    assert nc.apply_config() is None and nc.st.model == "qwen3-coder-30b"
    assert list(api.models()) == ["qwen3-coder-30b"]                  # embedding models aren't chat models
    assert api.models()["qwen3-coder-30b"] == "local" and nc.fmt_cost(0) == "free (local)"
    assert "authorization" not in {k.lower() for k in api.headers()}
    monkeypatch.setenv("LOCALAI_API_KEY", "lai-secret")
    assert api.headers()["Authorization"] == "Bearer lai-secret"      # when LocalAI is started with API keys
    monkeypatch.delenv("LOCALAI_API_KEY")
    bodies = []

    def handler(req):
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen3-coder-30b"}]})
        bodies.append((str(req.url), json.loads(req.content)))
        return sse([{"choices": [{"delta": {"content": "Done."}}]}])

    mock_http(monkeypatch, handler)
    run(nc.send("hello"))
    url, body = bodies[0]
    assert url == "http://localhost:8080/v1/chat/completions" and body["model"] == "qwen3-coder-30b"
    assert body["max_tokens"] == 4096                                  # a quarter of the default 16384 context
    assert "Done." in plain(nc.st.output)


def test_a_local_model_gets_a_context_that_fits_it(sandbox, monkeypatch):
    monkeypatch.setattr(nc.httpx, "get", lambda url, **kw: httpx.Response(
        200, json={"data": [{"id": "m"}]}, request=httpx.Request("GET", url)))
    nc.st.config = {"provider": "localai"}
    assert nc.apply_config() is None
    assert nc.local_context() == 16384
    small = nc.context_budget("")
    assert small < 16384 - 4608                                        # the reply (4096) and a margin are kept free
    nc.st.config = {"provider": "localai", "providers": {"localai": {"context_tokens": 32768}}}
    assert nc.apply_config() is None and nc.local_context() == 32768
    assert nc.context_budget("") > small
    nc.st.config = {"provider": "openai", "api_keys": {"openai": "k"}}
    assert nc.apply_config() is None and nc.local_context() is None    # cloud APIs keep the global context


def test_local_context_is_set_from_the_web_app(sandbox, monkeypatch):
    monkeypatch.setattr(nc.httpx, "get", lambda url, **kw: httpx.Response(
        200, json={"data": [{"id": "m"}]}, request=httpx.Request("GET", url)))
    nc.st.config = {"provider": "localai"}
    nc.apply_config()
    info = providers.describe_provider("localai")
    assert info["local"] and info["context_tokens"] == 16384 and info["takes_base_url"] and not info["needs_key"]
    providers.update_provider("localai", {"context_tokens": "24576", "base_url": "http://gpu-box:8080/v1"})
    saved = nc.load_config()["providers"]["localai"]
    assert saved == {"context_tokens": 24576, "base_url": "http://gpu-box:8080/v1"}
    assert nc.API_PROVIDERS["localai"].url() == "http://gpu-box:8080/v1/chat/completions"
    with pytest.raises(ValueError, match="number of tokens"):
        providers.update_provider("localai", {"context_tokens": "lots"})
    with pytest.raises(ValueError, match="between 1024"):
        providers.update_provider("localai", {"context_tokens": "100"})
    providers.update_provider("localai", {"context_tokens": "", "base_url": ""})   # back to the defaults
    assert "providers" not in nc.load_config()
    providers.update_provider("ollama", {"context_tokens": "12288"})
    assert nc.load_config()["ollama_num_ctx"] == 12288 and providers.describe_provider("ollama")["context_tokens"] == 12288
    providers.update_provider("openai", {"context_tokens": "999999"})            # not a local one: ignored
    assert "openai" not in (nc.load_config().get("providers") or {})


def test_web_provider_list_says_when_localai_is_down(sandbox, monkeypatch):
    from api import server
    monkeypatch.setattr(server, "nc", nc)
    nc.st.config = {"provider": "openrouter", "openrouter_api_key": "k"}
    nc.apply_config()

    def down(url, **kw):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(nc.httpx, "get", down)
    listed = run(server.api_providers())
    rows = {p["id"]: p for p in listed["data"]}
    ids = [p["id"] for p in listed["data"]]
    assert ids[:6] == ["claude", "openrouter", "ollama", "llamacpp", "localai", "lmstudio"]   # the local ones together
    assert not rows["localai"]["ready"] and "isn't running" in rows["localai"]["problem"]
    assert rows["localai"]["local"] and rows["localai"]["context_tokens"] == 16384


def test_setup_offers_localai_next_to_ollama(sandbox, monkeypatch):
    answers = iter(["5", "1", "32768", "1"])   # LocalAI → its first model → context → ask first
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(nc.httpx, "get", lambda url, **kw: httpx.Response(
        200, json={"data": [{"id": "qwen3-coder-30b"}]}, request=httpx.Request("GET", url)))
    monkeypatch.setattr(nc, "rea_runtime", lambda: None)
    nc.setup_wizard()
    cfg = json.loads(nc.config_file().read_text())
    assert cfg["provider"] == "localai" and cfg["models"]["localai"] == "qwen3-coder-30b"
    assert cfg["providers"] == {"localai": {"context_tokens": 32768}}


def llama_server(ctx=None, seen=None):
    """A fake llama-server: its model at /v1/models, the context it was started with at /props."""
    def get(url, **kw):
        if seen is not None:
            seen.append((url, (kw.get("headers") or {}).get("Authorization")))
        if url.endswith("/props"):
            if ctx is None:
                return httpx.Response(404, request=httpx.Request("GET", url))
            return httpx.Response(200, json={"default_generation_settings": {"n_ctx": ctx}}, request=httpx.Request("GET", url))
        return httpx.Response(200, json={"data": [{"id": "qwen3-coder-30b-q4_k_m.gguf"}]}, request=httpx.Request("GET", url))
    return get


def test_llamacpp_serves_a_local_model_sized_to_what_it_was_started_with(sandbox, monkeypatch):
    api = nc.API_PROVIDERS["llamacpp"]
    nc.st.config = {"provider": "llamacpp"}

    def down(url, **kw):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(nc.httpx, "get", down)
    problem = nc.apply_config()
    assert "llama.cpp isn't running at http://localhost:8080/v1" in problem and "llama-server -m" in problem
    api._models.clear()
    seen = []
    monkeypatch.setattr(nc.httpx, "get", llama_server(32768, seen))
    assert nc.apply_config() is None and nc.st.model == "qwen3-coder-30b-q4_k_m.gguf"
    assert ("http://localhost:8080/props", None) in seen                 # at the server's root, not under /v1
    assert api.context_tokens() == 32768 and nc.local_context() == 32768  # what llama-server says, not 16384
    assert api.models()["qwen3-coder-30b-q4_k_m.gguf"] == "local" and nc.fmt_cost(0) == "free (local)"
    nc.st.config = {"provider": "llamacpp", "providers": {"llamacpp": {"context_tokens": 8192}}}
    assert nc.apply_config() is None and api.context_tokens() == 8192    # a size you set wins
    monkeypatch.setenv("LLAMA_API_KEY", "llama-secret")                 # llama-server --api-key / LLAMA_API_KEY
    assert api.headers()["Authorization"] == "Bearer llama-secret"


def test_llamacpp_without_props_falls_back_to_the_default_context(sandbox, monkeypatch):
    monkeypatch.setattr(nc.httpx, "get", llama_server(None))
    nc.st.config = {"provider": "llamacpp"}
    assert nc.apply_config() is None and nc.local_context() == 16384


def test_llamacpp_context_from_the_web_app(sandbox, monkeypatch):
    monkeypatch.setattr(nc.httpx, "get", llama_server(65536))
    nc.st.config = {"provider": "llamacpp"}
    nc.apply_config()
    info = providers.describe_provider("llamacpp")
    assert info["local"] and info["context_tokens"] == 65536 and info["takes_base_url"] and not info["needs_key"]
    providers.update_provider("llamacpp", {"context_tokens": "65536"})   # the server's own: followed, not saved
    assert "providers" not in nc.load_config()
    providers.update_provider("llamacpp", {"context_tokens": "16384", "base_url": "http://gpu-box:8080/v1"})
    assert nc.load_config()["providers"]["llamacpp"] == {"context_tokens": 16384, "base_url": "http://gpu-box:8080/v1"}
    assert nc.API_PROVIDERS["llamacpp"].url() == "http://gpu-box:8080/v1/chat/completions"
