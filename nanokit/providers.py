"""More providers: OpenAI, Anthropic, Gemini, DeepSeek, Groq, Mistral, xAI, Together, Fireworks, llama.cpp,
LM Studio, LocalAI and any other OpenAI-compatible API ("custom"). They all run in the core's OpenRouter loop (backend
"api"); each one here says where to send the request, with which key, which fields it takes, what its models are and cost."""
import asyncio
import getpass
import os
import re
import sys
import time

import httpx

import nanocode as nc
from nanokit import command

# Price per 1M tokens (input, output) in USD, for the models we know. Others show "cost unknown".
PRICES = {
    "gpt-5.6-sol": (4, 20), "gpt-5.6-terra": (2, 12), "gpt-5.6-luna": (0.20, 1.20),
    "claude-opus-5-5": (4, 20), "claude-sonnet-5-5": (2, 10), "claude-haiku-5-5": (0.10, 0.50),
    "gemini-4-argon": (2, 10), "gemini-3.8-flash": (0.83, 4.12),
    "deepseek-v4-pro": (0.67, 1.33), "deepseek-v4.1-flash": (0.05, 0.57),
    "grok-4.7": (2, 6),
    "glm-5.3": (1.4, 4.4), "glm-5.3-flash": (0.15, 0.50), "glm-5.3-flashx": (0.37, 1.25),
}
CACHE_SECONDS = 600   # a provider's model list is asked for again after this long
LOCAL_CONTEXT = 16384  # tokens a local model is assumed to run with ("context_tokens" changes it). nanocode's
#                        instructions and tools take ~4.5k of it, so less leaves little room for the chat
SKIP_MODELS = ("embed", "tts", "whisper", "dall-e", "image", "audio", "moderation", "realtime", "transcribe",
               "rerank", "guard", "ocr")


class Provider:
    """An OpenAI-compatible chat completions API. The config can change any of it:
    "providers": {"<name>": {"base_url", "api_key", "models": [...], "headers": {...}, "max_tokens", "reasoning",
    "context_tokens"}}"""

    def __init__(self, name, label, desc, base_url, env=(), default=None, models=(), keys_url="",
                 needs_key=True, reasoning=False, max_tokens="max_tokens", usage_option=True, local=False, vision=None,
                 start="", props=False):
        self.name, self.label, self.desc, self.base_url = name, label, desc, base_url
        self.env, self.default, self.known = tuple(env), default, list(models)
        self.keys_url, self.needs_key, self.reasoning, self.local = keys_url, needs_key, reasoning, local
        self.max_tokens = max_tokens      # "max_tokens", "max_completion_tokens", a cap (int), or None: not sent
        self.usage_option = usage_option  # sends stream_options.include_usage (Mistral rejects unknown fields)
        self.vision = vision              # model name -> whether it takes images; None: assume it does (or learn)
        self.start = start                # local ones: how to start its server, for "isn't running"
        self.props = props                # llama-server: GET /props says the context it was started with (-c)
        self._served_ctx = {}             # (url, key) -> that context, from the last look at its models
        self._models = {}                 # (url, key) -> (when, {model: description}, reachable: True/False/None)
        self._fetching = {}               # (url, key) -> the background task asking the API

    def sees_images(self, model):
        """Whether a model takes images ("vision": true/false in the provider's config wins)."""
        configured = self.settings().get("vision")
        if isinstance(configured, bool):
            return configured
        return True if self.vision is None else bool(self.vision(model or ""))

    def settings(self):
        value = (nc.st.config.get("providers") or {}).get(self.name)
        return value if isinstance(value, dict) else {}

    def context_tokens(self):
        """The context a local model runs with ("context_tokens" in its settings, else what its server says it was
        started with (llama.cpp), else LOCAL_CONTEXT): the chat is trimmed to fit it. None for cloud APIs, which use
        the global "context_tokens"."""
        if not self.local:
            return None
        value = self.settings().get("context_tokens")
        default = self.served_context() or LOCAL_CONTEXT
        try:
            return max(1024, int(value)) if value not in (None, "") else default
        except (TypeError, ValueError):
            return default

    def served_context(self):
        """The context its server reported (llama-server's /props), or None."""
        return self._served_ctx.get((self.base(), self.key())) if self.props else None

    def fetch_context(self, timeout=3):
        """llama-server's context, from GET /props (at the server's root, not under /v1), or None."""
        root = re.sub(r"/v1$", "", self.base())
        try:
            resp = httpx.get(root + "/props", headers={**nc.client_headers(), **self.headers(require=False)},
                             timeout=timeout)
            data = resp.json() if resp.status_code == 200 else {}
            n = (data.get("default_generation_settings") or {}).get("n_ctx") or data.get("n_ctx")
            return int(n) if isinstance(n, int) and n >= 1024 else None
        except Exception:
            return None

    def base(self):
        return (self.settings().get("base_url") or self.base_url or "").rstrip("/")

    def url(self):
        return self.base() + "/chat/completions"

    def key(self):
        keys = nc.st.config.get("api_keys") or {}
        return self.settings().get("api_key") or keys.get(self.name) or \
            next((os.environ[v] for v in self.env if os.environ.get(v)), None)

    def headers(self, require=True):
        key = self.key()
        if not key and self.needs_key and require:
            raise RuntimeError(f"no {self.label} API key: /provider key {self.name} <key>" +
                               (f" (or set {self.env[0]})" if self.env else ""))
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        if self.name == "anthropic" and key:
            headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
        headers.update(self.settings().get("headers") or {})
        return headers

    def prepare(self, payload, reasoning):
        """The OpenRouter request made fit for this API: no OpenRouter-only fields, its own thinking setting."""
        wanted = payload.get("max_tokens") or 16000
        payload = {k: v for k, v in payload.items() if k not in ("usage", "reasoning", "max_tokens")}
        style = self.settings().get("max_tokens", self.max_tokens)
        if style == "max_completion_tokens":
            payload["max_completion_tokens"] = wanted
        elif style == "max_tokens":
            payload["max_tokens"] = wanted
        elif isinstance(style, int) and style > 0:
            payload["max_tokens"] = min(wanted, style)
        if self.local and payload.get("max_tokens"):  # a reply fits in what the chat leaves of a small context
            payload["max_tokens"] = min(payload["max_tokens"], max(256, self.context_tokens() // 4))
        if self.usage_option:
            payload["stream_options"] = {"include_usage": True}
        if self.settings().get("reasoning", self.reasoning) and reasoning and reasoning.get("effort"):
            payload["reasoning_effort"] = reasoning["effort"]   # dropped if the model rejects it (no_think)
        return payload

    def cost(self, model, usage):
        if usage.get("cost"):
            return usage["cost"]
        price = PRICES.get(model)
        if not price:
            return 0
        return ((usage.get("prompt_tokens") or 0) * price[0] + (usage.get("completion_tokens") or 0) * price[1]) / 1e6

    def cost_note(self, model):
        return "free (local)" if self.local else None if model in PRICES else "cost unknown"

    def error(self, status, message):
        if status in (401, 403):
            return f"{self.label} rejected the API key ({message}). Save a new one: /provider key {self.name} <key>"
        if status == 402:
            return f"{self.label}: out of credits ({message})"
        if status == 404 and "model" in message.lower():
            return f"{self.label}: {message}. Pick another model with /model"
        return f"{self.label} {status}: {message}"

    def fetch_models(self, timeout=3):
        """The API's own list (GET /models), or [] when it has none or can't be reached."""
        resp = httpx.get(self.base() + "/models", headers={**nc.client_headers(), **self.headers(require=False)},
                         timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        items = data.get("data") if isinstance(data, dict) else data
        names = []
        for item in items or []:
            name = item.get("id") if isinstance(item, dict) else item
            if isinstance(name, str) and not any(word in name.lower() for word in SKIP_MODELS):
                names.append(name.removeprefix("models/"))
        return names

    def _ask(self, timeout=3):
        """(model names from the API, reachable): True / False, or None when there was nothing to ask. Blocks."""
        if not self.base() or (self.needs_key and not self.key()):
            return [], None
        try:
            names = self.fetch_models(timeout=timeout)
        except Exception:
            return [], False
        if self.props:
            ctx = self.fetch_context(timeout=timeout)
            cache = (self.base(), self.key())
            if ctx:
                self._served_ctx[cache] = ctx
            else:
                self._served_ctx.pop(cache, None)
        return names, True

    def _store(self, cache, fetched, reachable):
        names = list(dict.fromkeys(self.known + list(self.settings().get("models") or []) + sorted(fetched)))
        self._models[cache] = (time.monotonic(), {name: self.describe(name) for name in names[:80]}, reachable)
        return self._models[cache][1]

    def _fresh(self, cache):
        entry = self._models.get(cache)
        return entry if entry and time.monotonic() - entry[0] < CACHE_SECONDS else None

    def models(self):
        """{model: description}, cached for 10 minutes. Inside the event loop (the app) it never waits for the
        network: it answers from the cache (or the known models) and refreshes in a thread."""
        cache = (self.base(), self.key())
        entry = self._fresh(cache)
        if entry:
            return entry[1]
        try:
            asyncio.get_running_loop()
        except RuntimeError:                   # no event loop (startup, `nanocode setup`): ask right away
            return self._store(cache, *self._ask())
        task = self._fetching.get(cache)
        if task is None or task.done():
            async def refresh():
                self._store(cache, *await asyncio.to_thread(self._ask))
            self._fetching[cache] = asyncio.ensure_future(refresh())
        stale = self._models.get(cache)
        if stale:
            return stale[1]
        names = list(dict.fromkeys(self.known + list(self.settings().get("models") or [])))
        return {name: self.describe(name) for name in names[:80]}

    async def models_async(self):
        """models() for async code: waits for the list, in a thread, without blocking the event loop."""
        cache = (self.base(), self.key())
        entry = self._fresh(cache)
        if entry:
            return entry[1]
        return self._store(cache, *await asyncio.to_thread(self._ask))

    def describe(self, name):
        if self.local:
            return "local"
        price = PRICES.get(name)
        return f"${price[0]:g} / ${price[1]:g}" if price else ""

    def default_model(self):
        configured = list(self.settings().get("models") or [])
        if self.default or configured:
            return self.default or configured[0]
        return next(iter(self.models()), None)   # LM Studio: the first model it has

    def status(self):
        """Why it can't be used now, or None."""
        if not self.base():
            return f'no base_url: set "providers": {{"{self.name}": {{"base_url": "https://…/v1"}}}} in the config'
        if self.needs_key and not self.key():
            return f"no API key yet: /provider key {self.name} <key>" + (f" (or set {self.env[0]})" if self.env else "")
        if self.local:                         # no network here: what the last look at its models found
            entry = self._models.get((self.base(), self.key()))
            if entry and entry[2] is False:
                return f"{self.label} isn't running at {self.base()} ({self.start or 'start its local server'})"
        if nc.st.provider == self.name and not nc.st.model:
            return f"no model: load one in {self.label}, or pick one with /model <name>"
        return None

    def probe(self, timeout=1):
        """A local one: asks its server for its models now, unless that was done in the last 10 minutes, so status()
        can say whether it's running. Blocks for up to `timeout`: call it off the event loop."""
        cache = (self.base(), self.key())
        if self.local and not self._fresh(cache):
            self._store(cache, *self._ask(timeout=timeout))

    def setup(self, models, current):
        """`nanocode setup`: the key (and base URL) and the model."""
        settings = nc.st.config.setdefault("providers", {}).setdefault(self.name, {}) if self.name == "custom" \
            else None
        if settings is not None:
            settings["base_url"] = nc.ask("Base URL (ends in /v1 for most APIs)", settings.get("base_url", "")).rstrip("/")
        if not self.needs_key:
            print(f"\n  {nc.DIM}{self.desc}. No key needed.{nc.RESET}")
        elif next((v for v in self.env if os.environ.get(v)), None) and not self.settings().get("api_key"):
            print(f"\n  {nc.DIM}Using {next(v for v in self.env if os.environ.get(v))} from your environment.{nc.RESET}")
        else:
            saved = self.key() or ""
            keep = f" {nc.DIM}[keep {saved[:8]}…{saved[-4:]}]{nc.RESET}" if saved else ""
            if self.keys_url:
                print(f"\n  {nc.DIM}Get a key at {self.keys_url}{nc.RESET}")
            try:
                key = getpass.getpass(f"  {self.label} API key{keep}: ").strip()
            except (KeyboardInterrupt, EOFError):
                print()
                sys.exit(130)
            if key and settings is not None:
                settings["api_key"] = key
            elif key:
                nc.st.config.setdefault("api_keys", {})[self.name] = key
            elif not saved and self.name != "custom":
                print(f"  {nc.YELLOW}No key saved. Add it later: /provider key {self.name} <key>{nc.RESET}")
        choices = self.models()
        default = current if current else self.default_model()
        if choices:
            models[self.name] = nc.pick("Model (or type any model name)", [(k, k, v) for k, v in choices.items()],
                                        default)
        else:
            models[self.name] = nc.ask("Model name", default or "")
        if settings is not None and models[self.name] and models[self.name] not in settings.setdefault("models", []):
            settings["models"].append(models[self.name])
        if self.local:
            size = nc.ask("Context size the model runs with, in tokens (the chat is trimmed to fit)",
                          str(self.context_tokens()))
            own = nc.st.config.setdefault("providers", {}).setdefault(self.name, {})
            if size.isdigit() and int(size) >= 1024 and int(size) != (self.served_context() or LOCAL_CONTEXT):
                own["context_tokens"] = int(size)
            else:
                own.pop("context_tokens", None)
            if not own:
                nc.st.config["providers"].pop(self.name)


PROVIDER_LIST = [
    # local first: shown next to Ollama in `nanocode setup` and the web app
    Provider("llamacpp", "llama.cpp", "a model served by llama-server, free and private", "http://localhost:8080/v1",
             ["LLAMA_API_KEY"], needs_key=False, max_tokens=4096, local=True, props=True,
             start="start it: llama-server -m model.gguf --port 8080 -c 16384"),
    Provider("localai", "LocalAI", "local models in LocalAI, free and private", "http://localhost:8080/v1",
             ["LOCALAI_API_KEY"], needs_key=False, max_tokens=4096, local=True,
             start="start it: local-ai run, or docker run -p 8080:8080 localai/localai"),
    Provider("lmstudio", "LM Studio", "local models in LM Studio, free and private", "http://localhost:1234/v1",
             ["LMSTUDIO_API_KEY"], needs_key=False, max_tokens=None, local=True,
             start="open LM Studio and start its server, or run: lms server start"),
    Provider("openai", "OpenAI", "GPT models with your OpenAI key, pay per token", "https://api.openai.com/v1",
             ["OPENAI_API_KEY"], "gpt-5.6-sol", ["gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna"],
             "https://platform.openai.com/api-keys", reasoning=True, max_tokens="max_completion_tokens"),
    Provider("anthropic", "Anthropic API", "Claude models with an API key, pay per token",
             "https://api.anthropic.com/v1", ["ANTHROPIC_API_KEY"], "claude-sonnet-5-5",
             ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"], "https://console.anthropic.com/settings/keys"),
    Provider("gemini", "Google Gemini", "Gemini models with a Google AI Studio key",
             "https://generativelanguage.googleapis.com/v1beta/openai", ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
             "gemini-4-argon", ["gemini-4-argon", "gemini-3.8-flash"], "https://aistudio.google.com/apikey",
             reasoning=True, max_tokens=None),
    Provider("deepseek", "DeepSeek", "DeepSeek models, low prices", "https://api.deepseek.com/v1",
             ["DEEPSEEK_API_KEY"], "deepseek-chat", ["deepseek-chat", "deepseek-reasoner"],
             "https://platform.deepseek.com/api_keys", max_tokens=8192),
    Provider("groq", "Groq", "open models on very fast hardware", "https://api.groq.com/openai/v1",
             ["GROQ_API_KEY"], "openai/gpt-oss-120b", ["openai/gpt-oss-120b", "moonshotai/kimi-k2-instruct"],
             "https://console.groq.com/keys", reasoning=True, max_tokens=None),
    Provider("mistral", "Mistral", "Mistral and Devstral models", "https://api.mistral.ai/v1",
             ["MISTRAL_API_KEY"], "mistral-large-latest", ["mistral-large-latest", "devstral-medium-latest"],
             "https://console.mistral.ai/api-keys", max_tokens=None, usage_option=False),
    Provider("xai", "xAI", "Grok models", "https://api.x.ai/v1", ["XAI_API_KEY"], "grok-4.7", ["grok-4.7"],
             "https://console.x.ai", max_tokens=None),
    Provider("together", "Together AI", "open models (Qwen, Kimi, Llama, DeepSeek…)", "https://api.together.xyz/v1",
             ["TOGETHER_API_KEY"], "Qwen/Qwen3-Coder-480B-A35B-Instruct-FP8", [],
             "https://api.together.ai/settings/api-keys", max_tokens=None),
    Provider("fireworks", "Fireworks AI", "open models, fast", "https://api.fireworks.ai/inference/v1",
             ["FIREWORKS_API_KEY"], "accounts/fireworks/models/kimi-k2-instruct", [],
             "https://fireworks.ai/account/api-keys", max_tokens=8192),
    Provider("custom", "Custom API", "any OpenAI-compatible API (vLLM, LiteLLM, a proxy…)", "",
             ["CUSTOM_API_KEY"], needs_key=False, max_tokens=None),
    Provider("zai", "Z.AI", "GLM models on the GLM Coding Plan, pay per month", "https://api.z.ai/api/coding/paas/v4",
             ["ZAI_API_KEY"], "glm-5.4", ["glm-5.4", "glm-5.3", "glm-5.3-flash"], "https://z.ai/manage-apikey/apikey-list",
             reasoning=True, max_tokens=None,
             vision=lambda model: bool(re.search(r"\dv\b|\dv[-.]|vision", model.lower()))),   # GLM-xV sees; the rest is text
]

for _p in PROVIDER_LIST:
    nc.PROVIDERS.setdefault(_p.name, ("api", _p.label, _p.desc))
    nc.API_PROVIDERS.setdefault(_p.name, _p)
    if _p.default:
        nc.DEFAULT_MODELS.setdefault(_p.name, _p.default)


def mask(key):
    return f"{key[:6]}…{key[-4:]}" if len(key) > 12 else "set"


# --- Providers the user adds (the web page's Settings, or by hand in the config) ---
# "providers": {"<name>": {"label", "base_url", "api_key", "models": [...], "headers"}} with a name that isn't one of
# the built-in ones is another OpenAI-compatible API, like "custom", under its own name.
BUILT_IN = set(nc.PROVIDERS) | {p.name for p in PROVIDER_LIST}
USER_ADDED = set()


def sync_user_providers():
    """Makes the providers in the config's "providers" that nanocode doesn't know into providers, and forgets the
    ones removed from it. Called before the provider is picked (apply_config) and when they're listed."""
    configured = nc.st.config.get("providers") if isinstance(nc.st.config.get("providers"), dict) else {}
    wanted = {name: value for name, value in configured.items()
              if name not in BUILT_IN and isinstance(value, dict) and value.get("base_url")}
    for name in USER_ADDED - set(wanted):
        nc.PROVIDERS.pop(name, None)
        nc.API_PROVIDERS.pop(name, None)
        USER_ADDED.discard(name)
    for name, value in wanted.items():
        label = str(value.get("label") or name)
        desc = str(value.get("description") or value.get("base_url"))
        current = nc.API_PROVIDERS.get(name)
        local = value.get("local") is True               # a model you run yourself (the Cookbook's): sized like LocalAI
        # a local one is told the reply's length (capped to fit its context); some servers stop early without it
        # (mlx_lm.server at 512 tokens)
        max_tokens = "max_tokens" if local else None
        if current is None:
            nc.API_PROVIDERS[name] = Provider(name, label, desc, "", needs_key=False, max_tokens=max_tokens, local=local)
        else:
            current.label, current.desc, current.local, current.max_tokens = label, desc, local, max_tokens
        nc.PROVIDERS[name] = ("api", label, desc)
        USER_ADDED.add(name)


nc.sync_providers = sync_user_providers


def key_source(name):
    """Where a provider's key comes from: "config", "env" (an environment variable, which wins over nothing here
    and can't be changed from the page), or None. With the masked key."""
    if name == "openrouter":
        if nc.st.config.get("openrouter_api_key"):
            return "config", mask(nc.st.config["openrouter_api_key"])
        if os.environ.get("OPENROUTER_API_KEY"):
            return "env", mask(os.environ["OPENROUTER_API_KEY"])
        return None, None
    api = nc.API_PROVIDERS.get(name)
    if api is None:
        return None, None
    saved = api.settings().get("api_key") or (nc.st.config.get("api_keys") or {}).get(name)
    if saved:
        return "config", mask(saved)
    env = next((v for v in api.env if os.environ.get(v)), None)
    return ("env", mask(os.environ[env])) if env else (None, None)


def describe_provider(name):
    """What the web page's Settings shows of a provider: never the key itself."""
    source, masked = key_source(name)
    info = {"key": masked, "key_source": source, "user_added": name in USER_ADDED}
    if name == "ollama":
        info.update(base_url=nc.st.config.get("ollama_url") or nc.OLLAMA_DEFAULT_URL, takes_key=False,
                    takes_base_url=True, local=True,
                    context_tokens=int(nc.st.config.get("ollama_num_ctx") or nc.default_num_ctx()))
    elif name == "openrouter":
        info.update(takes_key=True, takes_base_url=False, keys_url="https://openrouter.ai/keys")
    elif name in nc.API_PROVIDERS:
        api = nc.API_PROVIDERS[name]
        info.update(base_url=api.base(), takes_key=True, needs_key=api.needs_key, keys_url=api.keys_url,
                    takes_base_url=name == "custom" or name in USER_ADDED or api.local,
                    models_list=list(api.settings().get("models") or []), local=api.local)
        if api.local:
            info["context_tokens"] = api.context_tokens()
    else:
        info.update(takes_key=False, takes_base_url=False)
    return info


def clean_name(name):
    name = str(name or "").strip().lower()
    if not name or len(name) > 32 or not all(c.isalnum() or c in "-_" for c in name) or not name[0].isalnum():
        raise ValueError("the name is letters, digits, - and _ (up to 32), like my-proxy")
    return name


def check_url(url):
    url = str(url or "").strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise ValueError("the base URL starts with http:// or https://, like https://api.example.com/v1")
    return url


def check_context(value):
    """A context size from the page: a whole number of tokens, 1024 or more ("" or None: the default)."""
    if value in (None, ""):
        return None
    try:
        tokens = int(str(value).strip().replace("_", "").replace(",", ""))
    except ValueError:
        raise ValueError("the context size is a number of tokens, like 8192") from None
    if not 1024 <= tokens <= 10_000_000:
        raise ValueError("the context size is between 1024 and 10,000,000 tokens")
    return tokens


def update_provider(name, data, create=False):
    """Saves what the page sent for a provider: "api_key" ("" removes the saved key), "base_url", "label",
    "models" (a list or a comma-separated string), "context_tokens" (local ones; "" goes back to the default).
    create=True adds a new one. Raises ValueError with what's wrong."""
    if create:
        name = clean_name(name)
        if name in nc.PROVIDERS:
            raise ValueError(f"there's already a provider named {name}")
        if not data.get("base_url"):
            raise ValueError("a new provider needs its base URL (where its OpenAI-compatible API is)")
    elif name not in nc.PROVIDERS:
        raise ValueError(f"unknown provider '{name}'")
    if name == "claude":
        raise ValueError("the Claude subscription uses your Claude login: there's nothing to set here")
    config = nc.st.config
    if name == "ollama":
        if "base_url" in data:
            config["ollama_url"] = check_url(data["base_url"])
            if nc.st.provider == "ollama" and not os.environ.get("OLLAMA_HOST"):
                nc.st.ollama_url = config["ollama_url"]
        if "context_tokens" in data:
            tokens = check_context(data["context_tokens"])
            if tokens:
                config["ollama_num_ctx"] = tokens
            else:
                config.pop("ollama_num_ctx", None)
            if nc.st.provider == "ollama":
                nc.st.num_ctx = tokens or nc.default_num_ctx()
        nc.save_config()
        return
    if name == "openrouter":
        if "api_key" in data:
            key = str(data["api_key"] or "").strip()
            if key:
                config["openrouter_api_key"] = key
            else:
                config.pop("openrouter_api_key", None)
            if nc.st.provider == "openrouter":
                nc.st.openrouter_key = key or os.environ.get("OPENROUTER_API_KEY")
        nc.save_config()
        return
    user = create or name in USER_ADDED
    providers = config.setdefault("providers", {})
    settings = providers.get(name) if isinstance(providers.get(name), dict) else {}
    settings = dict(settings)
    if "base_url" in data and (user or name == "custom" or nc.API_PROVIDERS[name].local):
        url = str(data["base_url"] or "").strip()
        if url:
            settings["base_url"] = check_url(url)
        elif user:
            raise ValueError("a provider you added needs its base URL")
        else:
            settings.pop("base_url", None)           # back to the built-in address
    if user and "local" in data:
        if data["local"] is True:
            settings["local"] = True
        else:
            settings.pop("local", None)
    local = settings.get("local") is True if user else bool(nc.API_PROVIDERS.get(name) and nc.API_PROVIDERS[name].local)
    if "context_tokens" in data and local:
        tokens = check_context(data["context_tokens"])
        api = nc.API_PROVIDERS.get(name)
        default = (api.served_context() if api is not None and not user else None) or LOCAL_CONTEXT
        if tokens and tokens != default:              # the server's own (llama.cpp) or 16384: not saved, followed
            settings["context_tokens"] = tokens
        else:
            settings.pop("context_tokens", None)
    if user and data.get("label") is not None:
        settings["label"] = str(data["label"]).strip()[:40] or name
    if "models" in data:
        models = data["models"]
        if isinstance(models, str):
            models = models.split(",")
        settings["models"] = [str(m).strip() for m in models or [] if str(m).strip()][:50]
        if not settings["models"]:
            settings.pop("models")
    if "api_key" in data:                            # "" removes the saved key
        key = str(data["api_key"] or "").strip()
        keys = dict(config.get("api_keys") or {})
        settings.pop("api_key", None)
        keys.pop(name, None)
        if key and (user or name == "custom"):
            settings["api_key"] = key
        elif key:
            keys[name] = key
        if keys:
            config["api_keys"] = keys
        else:
            config.pop("api_keys", None)
    if settings:
        providers[name] = settings
    else:
        providers.pop(name, None)
    if not providers:
        config.pop("providers", None)
    if name in nc.API_PROVIDERS:
        nc.API_PROVIDERS[name]._models.clear()
    sync_user_providers()
    nc.save_config()
    return name


def remove_provider(name):
    """Removes a provider the user added (not a built-in one: those can only lose their key)."""
    if name not in USER_ADDED:
        raise ValueError("only providers you added can be removed; a built-in one can have its key removed instead")
    if nc.st.provider == name:
        raise ValueError("it's the provider in use: switch to another one first")
    nc.st.config.get("providers", {}).pop(name, None)
    if not nc.st.config.get("providers"):
        nc.st.config.pop("providers", None)
    nc.st.config.get("models", {}).pop(name, None)
    sync_user_providers()
    nc.save_config()


@command("/provider", "list providers, or switch: /provider <name> · save a key: /provider key <name> <key>")
async def provider_command(arg):
    words = arg.split()
    if words[:1] != ["key"]:
        await nc.cmd_provider(arg)
        return
    if len(words) < 2 or (words[1] not in nc.API_PROVIDERS and words[1] != "openrouter"):
        names = ", ".join(["openrouter", *nc.API_PROVIDERS])
        nc.out(f"{nc.DIM}usage: /provider key <name> <key>  (names: {names}){nc.RESET}\n")
        return
    name = words[1]
    if len(words) == 2:
        api = nc.API_PROVIDERS.get(name)
        key = api.key() if api else (nc.st.config.get("openrouter_api_key") or os.environ.get("OPENROUTER_API_KEY"))
        nc.out(f"{nc.DIM}{name} key: {mask(key) if key else 'none'}{nc.RESET}\n")
        return
    key = words[2]
    if name == "openrouter":
        nc.st.config["openrouter_api_key"] = key
        if nc.st.provider == "openrouter":
            nc.st.openrouter_key = key
    else:
        nc.st.config.setdefault("api_keys", {})[name] = key
        nc.API_PROVIDERS[name]._models.clear()
    nc.save_config()
    nc.out(f"{nc.GREEN}⏺ Saved the {nc.PROVIDERS[name][1]} key{nc.RESET} {nc.DIM}({mask(key)}) · "
           f"switch to it: /provider {name}{nc.RESET}\n")
