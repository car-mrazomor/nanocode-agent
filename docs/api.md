# HTTP API

`nanocode serve` turns nanocode into an **OpenAI-compatible API**, like [hermes-agent](https://github.com/NousResearch/hermes-agent)'s API server. Anything that talks to OpenAI (curl, the `openai` SDK, Open WebUI, LobeChat, LibreChat, your own scripts) can then use nanocode as a "model", with all its tools: reading and editing code, commands, web search, MCP, memory and skills.

The code lives in [`api/server.py`](../api/server.py), separate from `nanocode.py`.

## Start it

```sh
cd your-project
nanocode serve                      # http://127.0.0.1:8765/v1
nanocode serve --port 9000          # another port
nanocode serve --host 0.0.0.0       # reachable from other machines (careful: see Security)
```

It uses your normal provider, model and settings, and works in the folder you start it in. The first start makes an API key and saves it in `~/.nanocode/config.json` under `"api"`.

```sh
curl http://127.0.0.1:8765/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"model": "nanocode", "messages": [{"role": "user", "content": "What does this project do?"}]}'
```

With the OpenAI Python SDK:

```python
from openai import OpenAI
client = OpenAI(base_url="http://127.0.0.1:8765/v1", api_key=KEY)
reply = client.chat.completions.create(model="nanocode", messages=[{"role": "user", "content": "Run the tests"}])
print(reply.choices[0].message.content)
```

## Endpoints

| Method | Path | What it does |
|---|---|---|
| `POST` | `/v1/chat/completions` | OpenAI Chat Completions. Stateless: send the whole conversation each time. `"stream": true` for SSE |
| `POST` | `/v1/responses` | OpenAI Responses API, with stored conversations (`previous_response_id`, `conversation`). `"stream": true` for SSE |
| `GET`, `DELETE` | `/v1/responses/{id}` | Read or delete a stored response |
| `POST` | `/v1/runs` | Start a turn in the background; returns a `run_id` right away |
| `GET` | `/v1/runs/{id}` | The run's status, output and usage |
| `GET` | `/v1/runs/{id}/events` | SSE: every event so far, then live ones, until the run ends |
| `POST` | `/v1/runs/{id}/stop` | Stop a run |
| `POST` | `/v1/runs/{id}/steer` | Send `{"text"}` into a running turn: the model reads it at its next step (a `steered` event says when). `409` once the turn is over, or on the Claude subscription |
| `GET` · `POST` | `/v1/inbox` · `/v1/inbox/{id}/answer` · `/v1/inbox/{id}/decline` | The model's questions waiting for an answer (`ask_user`), in every chat (`id`, `session_id`, `title`, `question`, `options`, `created`); answer one (`{"answer"}`) or decline it. A run streams `question` and `question.closed` events |
| `GET` | `/v1/changes?base=` | The project's git diff, since the last commit (untracked files as added) or since it left `base`: `files` (`path`, `old_path`, `status`, `additions`, `deletions`, `binary`, `hunks` of `lines` with `t`, `old`, `new`, `text`), `branch`, `branches`. `400` outside a git repository |
| `GET` | `/v1/sessions/{id}/info` | A chat's details: what `/context` gives, plus `title`, `file`, `created`, `first_message`, `last_message`, `tools` (name → times used), `files_changed`, `commands`, `scratch` and `scratch_files`, `linked` (`handed_off_from`, `handed_off_to`), `running` |
| `GET` | `/v1/sessions/{id}/agents` · `/v1/sessions/{id}/agents/{agent id}` | A chat's sub-agents (`id`, `call_id`, `label`, `task`, `status`, `steps`, `started`, `ended`, `report`, `error`), and one with its `messages`. A run streams `agent.started`, `agent.step` and `agent.done` |
| `GET` · `POST` · `PUT` · `DELETE` | `/v1/documents` · `/v1/documents/{id}` | Documents written with the model: list them (`id`, `title`, `rev`, `by`, `updated`, `words`, `snippet`), make one (`{"title", "content"}`), read one (with `content` and `history`), change it (`{"content", "title", "rev"}`: `409` with `document` as it is now if `rev` isn't the saved one), delete it. A run streams `document.changed` when the model changes one |
| `GET` · `POST` · `PUT` · `DELETE` | `/v1/canvas` · `/v1/canvas/{id}` | Whiteboards: list them, make one (`{"title", "shapes"}`), read one (`shapes`: `id`, `type`, `x`, `y`, `w`, `h`, `text`, `color`, `from`, `to`, `points`), replace its shapes (`{"shapes", "title", "rev"}`: `409` with `board` if `rev` isn't the saved one), delete it. A run streams `canvas.changed` |
| `GET` · `POST` | `/v1/plugins` · `/v1/plugins/panels/{id}` · `/v1/plugins/call/{name}` · `/v1/plugins/trust` · `/v1/plugins/{name}/on` · `/off` | Plugins (`name`, `scope`, `status`, `error`, what each added) and their web `panels`; a panel's signed link (`/p/{id}/{token}/`); call a plugin's `@web_api` (`{"data"}` → `{"value"}`); trust the project's plugins, turn one on or off (the owner only) |
| `GET` · `POST` · `PUT` · `DELETE` | `/v1/apps` · `/v1/apps/{id}` · `/v1/apps/order` · `/v1/apps/{id}/back` · `/v1/apps/{id}/data` | Home screen apps (`id`, `name`, `icon`, `color`, `description`, `versions`, `url`: its page at `/a/{id}/{token}/`, a signed link like a widget's); keep a widget's version as an app (`{"widget", "version"}`); rename it or change its icon; order the tiles (`{"ids"}`); go back to a version; delete it; its data (`{"op": "get" \| "set" \| "remove" \| "all", "key", "value"}`) |
| `GET` | `/v1/widgets/{id}` | A widget the model made: `title`, `session_id`, `versions` (`n`, `time`, `note`, `url`: its page at `/w/{id}/{n}/{token}`, a signed link that needs no key and opens only that version, served with a strict policy of its own) |
| `GET` · `POST` · `DELETE` | `/v1/backups` · `/v1/backups/{name}` · `/v1/backups/{name}/restore` | Backups (`name`, `size`, `made`, `note`, `files`), with `every_hours`, `keep` and the `folder`; make one; download one (a zip); delete one; put one back (the API key only: `403` for a signed-in device) |
| `GET` · `POST` · `DELETE` | `/v1/vault` · `/v1/vault/{name}` | Secrets: their `name`, `note`, `where`, `length`, `updated` (never the values) and the `backend`; save one (`{"name", "value", "note"}`); delete one |
| `GET` | `/v1/machines` | This machine and the Cookbook's SSH servers (`id`, `name`, `host`), and the open `terminals` |
| `GET` · `PUT` · `POST` | `/v1/machines/{id}/files?path=` · `/v1/machines/{id}/file?path=[&raw=1]` · `/v1/machines/{id}/file` · `/v1/machines/{id}/mkdir` | A folder's `items` (`name`, `dir`, `size`, `mtime`), a file (`text`, or `binary: true`; `raw=1` downloads it), write one (`{"path", "text"}` or `{"path", "base64"}`), make a folder (`{"path"}`) |
| `POST` · `GET` · `DELETE` | `/v1/terminals` · `/v1/terminals/{id}/stream?after=` · `/v1/terminals/{id}/input` · `/v1/terminals/{id}/resize` · `/v1/terminals/{id}` | Open a terminal (`{"machine", "cols", "rows"}`), stream its output as server-sent events (`d`: base64 bytes, `end`: the byte count so far; `after` replays from there; an `end` event when it exits), type into it (`{"data"}`), resize it, end it |
| `GET` | `/v1/ports` | TCP ports listening on this machine (`port`, `addresses`, `pid`, `command`, `cwd`, `here`: started in this project, `local_only`, `nanocode`: this server), this project's first. macOS and Linux |
| `GET` | `/v1/mentions?q=` | What `@q` could mean: files, notes (`@note:<id>`), chats (`@chat:<id>`) and custom agents, each with `kind`, `label`, `insert` |
| `POST` | `/v1/sessions/{id}/pin` | Pin a chat to the top of the list, `{"pinned": false}` to unpin; `/v1/sessions` marks pinned ones `"pinned": true` |
| `GET` | `/v1/models` | Lists `nanocode` (for apps that need a model list) |
| `GET` | `/v1/capabilities` | What this server supports, for apps that check first |
| `GET` | `/v1/tools`, `/v1/skills` | nanocode's tools and your skills |
| `GET` | `/v1/sessions` | This folder's saved chats (id, title, dates, model), newest first |
| `GET` | `/v1/sessions/{id}` | One saved chat: its turns (your messages, replies, tool calls and results), on every provider, and `run` when a turn is still running in it (follow it with `/v1/runs/{id}/events`) |
| `GET` | `/v1/sessions/{id}/export?format=md` | A chat as Markdown (or `json`): `{"filename", "content"}` |
| `POST` | `/v1/sessions/{id}/fork` | A copy of a chat under a new id, to try another direction; `{"before": n}` copies only what came before your message n (from 0), `{"through": n}` up to that message's reply |
| `DELETE` | `/v1/sessions/{id}` | Delete a chat (`409` while a reply is being written in it) |
| `POST` | `/v1/sessions/delete` | Delete several: `{"ids": [...]}`, or every chat in the folder: `{"all": true}` |
| `GET` | `/v1/files/{id}` | A file the model sent you (`send_file`) |
| `GET` | `/v1/search?q=words` | This folder's chats that mention the words, best first, with the matching part |
| `GET` | `/v1/workspace` | The model and the models to pick from, thinking level, mode, themes, and the commands a client may run |
| `GET` | `/v1/providers` | Every provider nanocode can run on: which one is in use, each one's model, and why another can't be used yet. With each one's key as its first and last characters only (`key`, and `key_source`: `config` or `env`), its `base_url`, and what can be set on it (`takes_key`, `takes_base_url`, `user_added`). Keys are never sent whole |
| `POST` | `/v1/providers/{name}` | Save a provider's settings: `{"api_key": "…"}` (`""` removes the saved key), `{"base_url": "…"}` (Ollama, llama.cpp, LocalAI, LM Studio, custom ones), `{"context_tokens": 32768}` (local ones; `""` goes back to the default), `{"models": ["a", "b"]}` and `{"label": "…"}` (ones you added). Saved to the config. Refused (`400`) on a read-only API |
| `POST` | `/v1/providers` | Add an OpenAI-compatible provider: `{"id": "my-proxy", "label": "My proxy", "base_url": "https://…/v1", "api_key": "…", "models": ["big-model"]}` (`id` and `base_url` are needed) |
| `GET` | `/v1/sessions/{id}/context` | How full a chat's context window is (an estimate: about 4 characters a token): `used_tokens`, `context_length`, `percent`, `model`, `messages`, `cost`, and auto compact (`auto_compact`, whether it applies here, and the `auto_compact_at` percent) |
| `POST` | `/v1/sessions/{id}/remove` | Remove your message number `message` (counted from 0) and its reply, or with `"following": true` everything from it on (to edit it: then send the new text); with `"keep_reply": true` its reply is kept as an earlier version of the next reply (regenerate: a reply's `variants`). `409` while the chat is answering |
| `POST` | `/v1/sessions/{id}/edit-reply` | Rewrite a reply: `{"message": n, "part": p, "text": "…"}`, reply number p (from 0: a reply in steps has several) after your message n. The model gets the new text from the next message on (on the Claude subscription, a new conversation starts with the chat as it is now) |
| `GET` · `POST` | `/v1/notes` | Your notes (`?archived=1` for the archive): each note with `title`, `content` (Markdown; `- [ ]` lines are its checklist, also given as `items`), `color`, `pinned`, `archived`, `due_date`, `repeat`. POST adds one |
| `PUT` · `DELETE` | `/v1/notes/{id}` | Change a note (any of those fields; with `base_updated_at`, `409` if it changed since) or delete it |
| `POST` · `GET` | `/v1/notes/files` · `/v1/notes/files/{name}` | Upload a picture or drawing for a note (`{"data": "data:image/png;base64,…"}` → its `name`, then put it in the note's `images`), and get it |
| `GET` · `POST` | `/v1/notes/{id}/versions` · `/v1/notes/{id}/versions/{vid}` · `…/{vid}/restore` | A note's earlier versions (`source`: you, model, shared link, restore), one of them, and putting one back. A `PUT` with `"keep_version": true` keeps the note as it was as a version even inside a burst of typing |
| `POST` · `DELETE` | `/v1/notes/{id}/share` | A link to the note (`{"mode": "view"}` or `"edit"`): it opens `/n/<token>` without the API key, only that note (`/n/<token>/data`, its pictures; with edit: `PUT /n/<token>` and `POST /n/<token>/toggle`). DELETE turns the link off |
| `POST` | `/v1/notes/{id}/toggle` · `/v1/notes/{id}/fired` | Tick a checklist item (`{"index": n, "done": true}`); a reminder went off (a repeating one moves on to its next time) |
| `GET` · `POST` | `/v1/notebooks` | The project's Python notebooks (`.nanocode/notebooks/*.ipynb`, standard Jupyter files): `name`, `cells`, `updated`, `kernel` (`off`, `starting`, `idle`, `busy`, `dead`). POST makes one: `{"name": "…", "source": "…"}` (cells of the source split at `#---` lines) |
| `GET` · `PUT` · `DELETE` | `/v1/notebooks/{name}` | A notebook: its `cells` (outputs as `stream`, `result`, `display` with `html`/`svg` cleaned of scripts and outside links, `image` as a `data:` URL, `text`, `json`; or `error`), `mtime`, the `python` it runs on, `jupyter_client` (installed or not) and its `kernel`. PUT saves `{"cells": [{"id", "cell_type", "source"}], "mtime"}` (cells keep their outputs by `id`; `409` if the file changed since `mtime`). The file keeps outputs as Jupyter does |
| `POST` | `/v1/notebooks/{name}/run` | SSE: runs `{"cells": [indices]}` (default: every code cell) on the notebook's Jupyter kernel: `run.started`, then for each cell `cell.started`, `output` (each output as it comes; a stream's next text is sent on its own, to add to the last one), `cell.done` (its outputs, `execution_count`, the file's `mtime`), then `run.completed`. Stops at a cell that fails, as Jupyter does. Outputs are saved into the file |
| `POST` | `/v1/notebooks/{name}/interrupt` · `…/restart` · `…/shutdown` · `…/rename` | Stop the cell that's running, start the kernel afresh (its variables are gone), stop the kernel, rename (`{"name": "…"}`). A kernel unused for `notebooks.idle_minutes` (default 60) is shut down by itself; the next run's `run.started` then has a `note` saying so |
| `GET` · `POST` | `/v1/notebooks/pythons` · `/v1/notebooks/python` | The Pythons notebooks can run on (the project's virtual environments, nanocode's own) with `ipykernel` installed or not; choose one: `{"path": "…"}` (one of those listed, or `"nanocode"`). Running kernels stop |
| `POST` | `/v1/notebooks/setup` | Installs what notebooks need with pip: `jupyter_client` into nanocode's Python, `ipykernel` into `{"python": "…"}` (else the notebooks' Python). Running, changing, setting up and choosing need edits and commands allowed (refused with `400` on a read-only API): the code runs on this machine |
| `GET` | `/v1/cookbook/hardware?server=local` · `/v1/cookbook/fit?server&ctx&gpus&quant&use&engine&q&fit_only&sort` | The [Cookbook](cookbook.md): a machine's hardware, and every model ranked for it (`fit`, `run_mode`, `required_gb`, `tps`, `score`, `engine`); `refresh=1` gets the newest models from Hugging Face first. `/v1/cookbook/search?q=` searches Hugging Face, `/v1/cookbook/gguf?repo=` lists a repo's GGUF quants |
| `GET` | `/v1/cookbook/cached` · `/dependencies` · `/tasks` · `/tasks/{id}/log` · `/settings` | What's downloaded on a server, what's installed there, every download/serve/install with its status, progress, log and diagnosis, and the settings (the token only masked) |
| `POST` | `/v1/cookbook/download` · `/serve` · `/install` · `/tasks/{id}/stop` · `/tasks/{id}/remove` | Start a download (`{"server", "repo", "include", "then_serve"}`), serve a model (`{"server", "engine", "file" or "model", "port", "ctx", …}`; `"dry_run": true` only returns the command), install an engine, stop or forget a task. A served model that answers is added as a provider |
| `POST` | `/v1/cookbook/settings` · `/servers` · `/servers/{id}/test` · `/servers/{id}/trust` · `/servers/{id}/delete` · `/key` | The Hugging Face token, servers (`{"name", "host": "user@address", "port", "env"}`), testing SSH (a server not trusted yet answers `{"needs_trust": true, "fingerprint"}`; `trust` with `{"fingerprint"}` adds its host key if it's still that one), making an SSH key. Everything that runs or changes something needs edits allowed (`400` on a read-only API) |
| `GET` · `POST` | `/v1/email/settings` | Whether email is set up, the address and servers (never the password). POST connects it: `{"address", "password"}` (servers filled in for Gmail, iCloud, Outlook, Yahoo, Fastmail; else `imap_host`, `smtp_host`, `imap_port`, `smtp_port`, `user`); it logs in first and saves only if that works |
| `GET` | `/v1/email/folders` | The folders: `name`, `kind` (`inbox`, `sent`, `drafts`, `junk`, `trash`, `archive`, `all`, or `""`), `total`, `unread` |
| `GET` | `/v1/email?folder=INBOX&q=&unread=1&limit=50` | A folder's emails, newest first (or the ones matching `q`): `uid`, `from` (`name`, `address`), `to`, `subject`, `date` (seconds since 1970), `snippet`, `unread`, `starred`, `answered`, `draft`, `has_attachment` |
| `GET` | `/v1/email/{folder}/{uid}` · `…/{uid}/attachments/{n}` | One email: `from`, `to`, `cc`, `subject`, `date`, `message_id`, `text`, `html` (cleaned of scripts and active content), `attachments` (`n`, `name`, `mime`, `size`), flags. Reading it doesn't mark it read. An attachment downloads as a file |
| `POST` | `/v1/email/send` · `/v1/email/draft` | Send an email, or save it to Drafts: `{"to", "cc", "subject", "body", "reply_to": {"uid", "folder"}}` (a reply is threaded, gets `Re:` if it has no subject, and marks the original answered) |
| `POST` | `/v1/email/tag` | `{"uids": [...], "folder", "add": ["read", "starred", "a-tag"], "remove": [...], "move_to": "archive"}`. Sending, drafts, settings and changes need edits allowed (`400` on a read-only API); an email error (not set up, can't log in, no such email) is a `400` with what went wrong |
| `GET` | `/v1/runs/{id}/events?after=N` | The run's events from number N on (after a dropped connection: the ones the client didn't get). Every event stream sends a `: ping` comment after 15 s of quiet |
| `GET` | `/v1/images/{name}` · `/v1/uploads/{name}` | A picture or a file sent with a message (a chat's turns name them), to show it again |
| `POST` | `/v1/sessions/{id}/rename` | A chat's new title: `{"title": "..."}` |
| `POST` | `/v1/context` | Auto compact on or off for the server: `{"auto_compact": false}` (saved to the config; refused on a read-only API) |
| `DELETE` | `/v1/providers/{name}` | Remove a provider you added (not the one in use; built-in ones can only lose their key) |
| `POST` | `/v1/provider` | Switch the server to another provider, for every client: `{"provider": "ollama", "model": "qwen3"}` (the model is optional). What `/provider` does in the terminal. `409` while a reply is being written; refused (`400`) on a read-only API |
| `GET` | `/` | The [web app](web-ui.md) (no key needed for the page; it asks for the key) |
| `GET` | `/health`, `/v1/health` | Liveness check (no key needed); `"login": true` when other devices can sign in with a password |
| `POST` | `/v1/login` · `GET`, `POST` `/v1/remote/…` | Signing in with a password (a device token, used like the key), signed-in devices, invite links and roles (`/v1/join`, `/v1/me`), and the tunnel: see [Remote access](remote.md#api) |

### Chat completions

Standard request and response. `system` messages are added as extra instructions on top of nanocode's own prompt, so the agent keeps its tools and memory. The reply's text is the agent's answer after it has finished all its tool calls.

- **Streaming:** normal `chat.completion.chunk` events, plus `event: nanocode.tool.progress` when a tool starts (`{"tool": "read", "arguments": {...}}`), and `[DONE]` at the end.
- **Continuing a session instead of resending history:** every reply has an `X-Nanocode-Session-Id` header. Send it back as a request header and only your new message is sent; nanocode continues that chat.

### Responses

```json
{"input": "What files are in src/?", "instructions": "Be brief.", "conversation": "my-project"}
```

- `input`: a string, or a list of messages.
- **Multi-turn:** `previous_response_id` continues from a stored response; `conversation` (a name you choose) always continues the latest response in it.
- **Output** lists the tools nanocode ran as `function_call` and `function_call_output` items (already done, for showing in a UI), then the `message`.
- `store: false` skips storing. The last 100 responses are kept in `.nanocode/api.json`, so they survive restarts.
- **Streaming:** `response.created`, `response.output_text.delta`, `response.output_item.added` / `.done` for tools, and `response.completed`.

### Runs

For dashboards and scripts that start work and check on it later:

```sh
curl -X POST .../v1/runs -d '{"input": "fix the failing test", "session_id": "ci-fix"}'   # → {"run_id": "run_…"}
curl -N .../v1/runs/run_…/events                                                      # live events
curl .../v1/runs/run_…                                                                # status and output
```

Events: `run.started`, `delta` (reply text), `tool.started`, `tool.completed`, `usage`, then `run.completed`, `run.failed` or `run.cancelled`.

- `"mode": "plan"` (or `"build"`) sets the mode before the turn: in plan mode the model only reads and plans.
- `"temporary": true` (on a chat's first turn) makes it a temporary chat: never saved or listed in `/v1/sessions`, no memory or skills in its prompt, and no `remember`, `skill`, `save_skill` or `session_search` tools. It lives in the server's memory while it's open; `DELETE /v1/sessions/{id}` ends it (and a server restart does).
- `"command": true` runs `input` as a slash command, as if typed in the terminal: `{"input": "/stats", "command": true}`. What it prints comes as `output` events (with the terminal's colors as ANSI codes); a command that starts a turn (`/compact`, a skill) also streams it as usual. `/undo`, `/redo` and `/rollback <n>` need `"confirmed": true`, meaning you asked the person first. Commands that need a terminal or change the server (`/tab`, `/editor`, `/provider`, `/update`, `/auto`…) are refused with `400` (the provider is switched with `POST /v1/provider`); `GET /v1/workspace` lists the ones you can run. With a read-only API, only commands that change nothing are allowed.

## Files from the model

When nanocode runs as a server, the model has a `send_file` tool: it gives you a file or a picture (a chart it drew, a PDF, a CSV, a zip). The file is copied to the project's `.nanocode/outbox/`, so you get what was sent even if the original changes.

- While the turn runs, a `file` event comes: `{"id", "name", "mime", "size", "caption", "url": "/v1/files/<id>"}`.
- `GET /v1/files/<id>` returns the file (the key is needed). Pictures come `inline`, other files as an `attachment`.
- In a saved chat, the tool's result names it: `sent to the user: <name> (<size>) [file:<id>:<type>]`, so an app can show it again.
- Up to 50 MB per file. It only reads, so it works on a read-only server too.

Links need nothing special: the model writes them in its reply as Markdown.

## Files

Any other file goes in the same message as an `input_file` part (OpenAI's shape; `{"type": "file", "file": {...}}` works too):

```json
{"type": "input_file", "filename": "report.pdf", "file_data": "data:application/pdf;base64,..."}
```

It's saved in the project's `.nanocode/uploads/`. A text file's content is attached to the message (like `@file` in the terminal); any other file is named in the message so the model opens it with its tools. Up to 25 MB each.

## Images

Send images as base64 in the last user message, the same way as with OpenAI:

```python
client.chat.completions.create(model="nanocode", messages=[{"role": "user", "content": [
    {"type": "text", "text": "What's wrong in this screenshot?"},
    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
]}])
```

From a file with curl (`-d @-` because base64 is too long for the command line):

```sh
jq -n --rawfile img <(base64 -i shot.png | tr -d '\n') '{model: "nanocode", messages: [{role: "user", content: [
  {type: "text", text: "What is wrong here?"},
  {type: "image_url", image_url: {url: ("data:image/png;base64," + $img)}}]}]}' |
curl http://127.0.0.1:8765/v1/chat/completions -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" -d @-
```

- `/v1/responses` and `/v1/runs` take `{"type": "input_image", "image_url": "data:..."}` too.
- PNG, JPEG, WebP and GIF, up to 20 MB each. The type is read from the bytes, so `image/png` on a JPEG is fine; plain base64 without the `data:` prefix works too.
- Image URLs (`https://...`) aren't downloaded: send base64.
- The model has to see images: a vision model on OpenRouter, a vision model in Ollama (`qwen2.5vl`, `llava`, `gemma3`), or Claude.
- Images are saved in `.nanocode/images/` and the session keeps their names, so a continued chat still has them.

## Sessions

Every API conversation is a normal saved nanocode chat in `.nanocode/sessions/`, so you can open it later in the app with `/resume`. A `session_id` you choose (runs, or the `X-Nanocode-Session-Id` header) names it, and later requests with the same id continue it.

Each chat (`session_id`) runs on its own, as the terminal's tabs do: **different chats are answered at the same time**, and requests to the **same chat run one after another** (a second one waits until the first is done). Up to 20 can wait; more get `429`. Up to 12 chats stay open between turns (on the Claude subscription, a connection each); the least recently used are saved and closed, and opened again when they're used. `GET /v1/sessions` marks the chats being answered (`"running": true`), including a new chat whose first reply is still being written. The model, the provider and the thinking level are the server's, shared by every chat; switching the provider waits until no chat is being answered. If a client disconnects (or times out) before its turn is done, the turn is stopped, so a retry doesn't run the same edits twice. (A client that closes its sending side right after the request counts as disconnected, so keep the connection open until the answer arrives; all common HTTP clients do.)

## Permissions

There's nobody to ask, so the API decides up front:

| `"api": {"permissions": ...}` | Edits and commands |
|---|---|
| `"auto"` (default on `127.0.0.1`) | allowed |
| `"read-only"` (default with any other `--host`) | denied; the agent can read, search and answer |

Listening beyond this machine, edits and commands stay off until you allow them: start it with `nanocode serve --host 0.0.0.0 --yes`, or set `"permissions": "auto"`. When something is refused, the model is told why (so it can tell you), and the web app shows "read-only".

Either way, **dangerous commands** (`rm -rf /`, `git push --force`, …) are always denied over the API, and **the model never sends email**: its `email_send` sends nothing and tells it the email waits for the user (the web app shows it as a card to send, edit or discard; a client sends it with `POST /v1/email/send`).

## Settings

| Where | Host | Port | Key |
|---|---|---|---|
| Flags | `--host` | `--port` | |
| Environment | `NANOCODE_API_HOST` | `NANOCODE_API_PORT` | `NANOCODE_API_KEY` |
| `~/.nanocode/config.json` | `"api": {"host": ...}` | `"api": {"port": ...}` | `"api": {"key": ...}` |
| Default | `127.0.0.1` | `8765` | made on first start |

Flags win over environment variables, which win over the config.

## Security

- **The key is always required** (except `/health`), even on `127.0.0.1`. Anyone with it can make nanocode edit files and run commands in that folder.
- It listens on `127.0.0.1` by default: only this machine. With `--host 0.0.0.0` it warns you; put it behind HTTPS (nginx, Caddy, a tunnel) if it's reachable from the internet. For the web app from your phone, [Remote access](remote.md) sets up a password and a tunnel for you, and the server stays on `127.0.0.1`.
- Use `"permissions": "read-only"` when you only need answers.
- There's no browser CORS: apps like Open WebUI connect server to server, which is what you want.

## Not supported (yet)

- File uploads, and image URLs (send images as base64)
- Choosing the model per request: the server uses the model you set in nanocode
- Running several turns at the same time
