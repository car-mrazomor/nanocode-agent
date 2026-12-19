# Cookbook

Run open models on your own machines: the one nanocode runs on, and your servers over SSH. In the [web app](web-ui.md), **Cookbook** in the sidebar opens it in a window over the chat (drag it by its title; Esc closes it). It looks at a machine's hardware, ranks the models that fit, downloads them, serves them, and puts a served model in the model picker.

Engines: **llama.cpp** (GGUF models, on CPU, NVIDIA, AMD and Apple), **Ollama**, **vLLM** (NVIDIA or AMD GPUs on Linux) and **MLX** (Apple Silicon). Linux and macOS machines. Text models only.

## Tabs

- **Download** (the first one you see):
  - **Direct download**: a Hugging Face repo (`org/model`), its link, or an Ollama model (`qwen3:8b`). For a GGUF repo, pick the quant (Q4_K_M, Q8_0…; split files go together).
  - **Scan / Download**: the machine's hardware as chips (GPU, VRAM, free and total RAM, cores, CUDA/ROCm/Metal/CPU; click the GPU or RAM chip to leave it out), and every model ranked for it. The columns: **Fit** (perfect, good, marginal, too tight), the model, the memory it needs, its size, quant, context, the expected speed in tokens a second, the score and the engine. Click a column to sort by it. Filter by what it's for (general, coding, reasoning, pictures), the engine, the quant, the context (8k to 128k), RAM only or how many GPUs, and **● fits** for only the ones that fit. Search narrows the list (`qwen coder`, `30b`); **Hugging Face** searches all of it. **Rescan** looks at the hardware again; **Update list** gets the newest models from Hugging Face's model makers (once a day on its own). A model that's downloaded already is dimmed with a green dot. Click a model for **Download & run** (download, then serve it and switch the chat to it), **Download**, or **Configure**.
- **Launch**: the models already on the server (Hugging Face's cache and Ollama's). Open one to serve it: the engine, the GGUF file (and a vision projector if there is one), port (by default the first one from 8081 that no program on that machine uses; 8080 is left for LocalAI and a llama-server of your own), context, GPU or CPU, the KV cache type, which GPUs, for vLLM the tensor-parallel GPUs, memory share and tool-call parser, the name in the picker, extra arguments, and **Use it in the chat when it's ready**. The command it will run is shown as you change things.
- **Active** (there while something is): downloads, serves and installs, grouped by server. Each shows its progress (`45% · 12MB/s`, the time left), uptime, address and log (click a card to see it). ■ stops it; `⋯` has **Use in the chat**, **Launch again**, **Change & relaunch**, **Copy the command**, **Copy the log** and **Remove**. When something fails, it says why (out of memory, the port is taken, the engine isn't installed, a gated model, a context too large…) with a button that fixes it where it can: retry with half the context, on the next port, with `--trust-remote-code`, or open Dependencies or Settings. A dot on Cookbook in the sidebar shows something is running (red: something failed).
- **Dependencies**: what's installed on the server (the Hugging Face downloader, llama.cpp, Ollama, vLLM, MLX), with **Install**: pip for the Python ones, into the server's venv if you set one, else into the Cookbook's own (`~/.nanocode-cookbook/venv` on a server, `~/.nanocode/cookbook/venv` here), never the system Python, Homebrew on a Mac, and llama.cpp built from source on Linux (with CUDA or ROCm when there's that GPU). Ollama on Linux needs sudo, so it gives you the command to run.
- **Settings**: your Hugging Face token (for gated models; it's shown only as its first and last characters), your servers, and this machine's SSH key.

## When a model is served

When it answers, it's added to nanocode as a provider (`cb-<name>-<server>-<port>`) with its address and model, and the chat switches to it (if you left **Use it in the chat** on). It's in the model picker from then on, on every page and in the terminal. It's a local model, like [LocalAI's](providers.md#local-llamacpp-localai-and-lm-studio): free, and the chat is trimmed to the context it was started with. Stopping it takes it out again (unless the chat is using it: then it stays until you switch). When nanocode's server starts, it looks at what was running, so a model that stopped while nanocode was closed leaves the picker.

Stopping a task stops everything it started (it runs in its own process group).

llama.cpp and vLLM are started with a key nanocode makes for them, so only nanocode can use them. The key (and your Hugging Face token) goes to the task in a file only you can read, which it deletes once read: it's never in a script, a command line or `ps`. On this machine they listen on `127.0.0.1` only; on a server, on its network (`0.0.0.0`), so nanocode can reach them. MLX and Ollama have no key: on a server the page warns you that they're open to the network.

## Servers

Add one in Settings: a name, `user@address`, the SSH port, and optionally a Python venv to use there. It uses SSH with a key (no passwords): **Test** checks it. The first time, Test shows the server's host key fingerprint: check it against the server's own (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on it) before you trust it. Nothing runs on a server until its key is trusted, and if the key changes later, the Cookbook stops and says so. A venv like `~/venvs/llm` works. A server that doesn't answer isn't asked again for 30 seconds, so the page stays quick. If you don't have a key, **Make a key** makes one, and the page shows the `ssh-copy-id` command to put it on the server.

Downloads and servers run detached on their machine (with `nohup`), so they keep going when nanocode or the page closes; the page catches up when it's back. Their logs are in `~/.nanocode/cookbook/run` here and `~/.nanocode-cookbook` on a server. Models go to the usual Hugging Face cache (`~/.cache/huggingface`, or `HF_HOME`), so other tools find them too. A failed download is tried again (up to 10 times, 30 seconds apart), except when the model doesn't exist or needs a token.

## How it ranks

As Odysseus does (an adaptation of llmfit): the memory a model needs is its weights at the quant (bytes per parameter) plus its KV cache for the context (`8e-6 × parameters × context` GB) plus 0.5 GB. If that doesn't fit, it tries half the context, down to 1k. It runs on the GPU if it fits there, partly in RAM if not (llama.cpp and Ollama), or on the CPU without a GPU. GGUF models count one GPU's memory (vLLM shares the model across GPUs). The speed comes from the GPU's memory bandwidth (a table of common GPUs and Apple chips). The score weighs quality (size, family, quant), speed, fit and context, differently for general, coding and reasoning use. Everything is an estimate.

The model list is a built-in set of good models (Qwen3, Qwen3-Coder, Qwen2.5-Coder, gpt-oss, Gemma 3, Devstral, Mistral Small, Llama 3.1, DeepSeek-R1, Phi-4, GLM-4.5-Air, for each engine), plus what **Update list** found (kept in `~/.nanocode/cookbook/catalog.json`).

The Cookbook's state (servers, tasks, the token) is in `~/.nanocode/cookbook.json`, readable only by you. On a read-only server the page can look at hardware and models but not start or change anything.
