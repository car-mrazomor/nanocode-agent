# More providers

Besides the Claude subscription, OpenRouter and Ollama, nanocode can talk directly to any OpenAI-compatible API: cloud ones with your own key (you pay the provider directly), and local ones (llama.cpp, LocalAI, LM Studio) for free.

| Provider | Name | Key (config or environment) | Default model |
|---|---|---|---|
| OpenAI | `openai` | `OPENAI_API_KEY` | `gpt-5.6-sol` |
| Anthropic API | `anthropic` | `ANTHROPIC_API_KEY` | `claude-sonnet-5-5` |
| Google Gemini | `gemini` | `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | `gemini-4-argon` |
| DeepSeek | `deepseek` | `DEEPSEEK_API_KEY` | `deepseek-chat` |
| Groq | `groq` | `GROQ_API_KEY` | `openai/gpt-oss-120b` |
| Mistral | `mistral` | `MISTRAL_API_KEY` | `mistral-large-latest` |
| xAI | `xai` | `XAI_API_KEY` | `grok-4.7` |
| Together AI | `together` | `TOGETHER_API_KEY` | `Qwen/Qwen3-Coder-480B-A35B-Instruct-FP8` |
| Fireworks AI | `fireworks` | `FIREWORKS_API_KEY` | `accounts/fireworks/models/kimi-k2-instruct` |
| llama.cpp | `llamacpp` | none (local, `http://localhost:8080/v1`); `LLAMA_API_KEY` if you started `llama-server` with `--api-key` | the model it has loaded |
| LocalAI | `localai` | none (local, `http://localhost:8080/v1`); `LOCALAI_API_KEY` if you started it with keys | the first model it has |
| LM Studio | `lmstudio` | none (local, `http://localhost:1234/v1`) | the first loaded model |
| Any other API | `custom` | in the config | the first in its `models` |

The Anthropic API is not the same as the Claude subscription. It uses an API key and is billed per token, through Anthropic's OpenAI-compatible endpoint.

## Setting one up

```sh
nanocode setup                       # pick "More providers", then the provider, key and model
```

Or while nanocode is running:

```sh
/provider key openai sk-...          # saves the key in ~/.nanocode/config.json
/provider openai                     # switches (the chat continues)
/provider                            # lists every provider and what each one still needs
/model                               # the provider's models, from its own model list
```

The model list is asked from the provider in the background and kept for 10 minutes, so `/model` never waits for the network (the first time, it may show only the known models; open it again a moment later for the full list). `/provider` doesn't go to the network either: for llama.cpp, LocalAI and LM Studio it says they aren't running only when the last look at their models failed. (The web app's provider list does ask them, briefly, so it can show which local servers are up.)

Keys are saved under `"api_keys"`. A key in the environment (`OPENAI_API_KEY`…) works too. If both are set, the saved key is used.

## Local: llama.cpp, LocalAI and LM Studio

They run models on your machine and serve them through an OpenAI-compatible API. nanocode lists them next to Ollama in `nanocode setup`, and needs no key.

```sh
llama-server -m model.gguf --port 8080 -c 32768 --jinja   # llama.cpp (--jinja: tool calls)
local-ai run                     # or LocalAI (docker run -p 8080:8080 localai/localai)
nanocode setup                   # pick it, a model it has, and the context size the model runs with
```

- **Models** come from the server's own list (`GET /v1/models`). Embedding, speech and image models are left out.
- **The context size** (`context_tokens`, default 16384) is the context the model is loaded with. nanocode trims the chat to fit it and caps each reply at a quarter of it, so a small local model doesn't overflow. Its instructions and tools take about 4.5k tokens: 16k or more works best. The web app's context meter uses it too. **llama.cpp** reports the context it was started with (`GET /props`), so nanocode follows `-c` on its own; a size you set wins.
- **Another address**, like a GPU box on your network: `"base_url"`, or Settings → Providers → Edit in the web app.
- **When it isn't running**, `/provider`, the web app and `nanocode doctor` say so and how to start it.

```json
"providers": {"localai": {"base_url": "http://gpu-box:8080/v1", "context_tokens": 32768}}
```

## Your own API (custom)

Any server that speaks the OpenAI chat completions API works, for example vLLM, LiteLLM, llama.cpp's server or a company proxy:

```json
"provider": "custom",
"providers": {
  "custom": {
    "base_url": "http://gpu-box:8000/v1",
    "api_key": "optional",
    "models": ["qwen3-coder"]
  }
}
```

The same `"providers"` entry can also change a built-in provider, for example to send OpenAI requests through a proxy (`"providers": {"openai": {"base_url": "..."}}`):

| Key | What it does |
|---|---|
| `base_url` | The API's address, up to `/v1` (nanocode adds `/chat/completions` and `/models`) |
| `api_key` | The key (instead of `"api_keys"` or the environment) |
| `models` | Models to list in `/model`, besides the ones the API reports |
| `headers` | Extra HTTP headers |
| `vision` | `false` for a model that can't see images (they're sent as a note with where they're saved), `true` to send them. Z.AI's GLM models are text-only except the `…v` ones; any other model that refuses an image is remembered and gets the note from then on |

### More than one of your own

An entry under `"providers"` with a name that isn't a built-in provider is a provider of its own, used like any other (`/provider my-proxy`, the web page's picker). It needs a `base_url`; `label` is the name shown:

```json
"providers": {
  "my-proxy": {"label": "My proxy", "base_url": "https://llm.example.com/v1", "api_key": "…", "models": ["big-model"]}
}
```

The web page's **Settings → Providers** adds, edits and removes these, and saves any provider's key, without editing the file.
| `max_tokens` | A cap on the reply length, if the API rejects 16000 |
| `reasoning` | `true` to send the `/think` level as `reasoning_effort` |
| `context_tokens` | llama.cpp, LocalAI and LM Studio: the context the model runs with (default: what llama-server says, else 16384) |

## Thinking and cost

- `/think` is sent as `reasoning_effort` to OpenAI, Gemini and Groq. If a model rejects it, nanocode sends the request again without it.
- The cost after each reply comes from a small price table. Models not in it show **cost unknown**. llama.cpp, LocalAI and LM Studio show **free (local)**.
- `/compare` takes these providers too: `/compare openai:gpt-5.6-luna, gemini:gemini-3.8-flash`.
