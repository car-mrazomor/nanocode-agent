# Tools

These are the tools the model can call. They work the same on every provider and model, because nanocode runs them itself.

## Files and code

| Tool | What it does | Asks? |
|---|---|---|
| `read` | Read a file with line numbers (`offset`, `limit` for big files) | no |
| `write` | Create or overwrite a file | yes, with a diff |
| `edit` | Replace exact text in a file | yes, with a diff |
| `glob` | Find files by pattern, newest first | no |
| `grep` | Search file contents by regex (uses ripgrep when installed) | no |
| `bash` | Run a command in the project folder | yes |
| `shell` | Background shells: `start`, `read`, `send`, `stop`, `list` ([more](shells.md)) | yes, to start |

`read`, `glob` and `grep` skip `.git`, `node_modules` and binary files.

- **Several read-only calls at once** (`read`, `grep`, `glob`, web, read-only MCP tools) run in parallel; their output is shown in order.
- **Stale edits are refused.** If a file changed on disk after the model last read it (you edited it, a formatter or a command rewrote it), `edit` and `write` refuse and the model reads it again first, so your change isn't undone.
- **Stuck models are stopped.** The same call with the same arguments a third time, with nothing changed in between, isn't run; the model is told to try something else.
- **Long turns fit.** When one task's tool output grows past the context, older results are shortened (the newest stay whole), and before a new message a chat near the limit is summarized (`auto_compact`).

## Planning and agents

| Tool | What it does |
|---|---|
| `todo` | The plan for a multi-step task, shown as a checklist ([more](agents.md)) |
| `agent` | Hand a subtask to a sub-agent with a fresh context |
| `document` | Markdown documents shared with the user (the web app's Documents): `list`, `read`, `create`, `write`, `edit` (exact text → new), `rename` |
| `canvas` | Whiteboards shared with the user (the web app's Canvas): `list`, `read`, `create`, `add`, `update`, `remove` shapes (boxes, ellipses, sticky notes, text, arrows joining shapes, lines) |
| `image_generate` | Make a picture from a description, optionally from pictures in the project; saved in the project (this chat's scratch folder by default) and shown in the web app. Through OpenRouter (`google/gemini-2.5-flash-image`) or OpenAI (`gpt-image-1`); `"images": {"provider", "model"}` in the config picks another |
| `classify` | Sort many items (a list, a file's lines, a CSV column) into labels with a model, in parallel batches: the counts, every item's label, and a CSV in the scratch folder. `"classify_model"` in the config sets a cheaper model for it |
| `app` | Build an app for the web app's Home screen: `create`, `update` (each change a version), `list`, `read`, `data`. One HTML page, sandboxed, with `nanocode.storage` to keep its data |
| `widget` | Show a small live HTML page in the web app's chat (a chart, a calculator, a form); with `id`, a new version of one. Sandboxed: no access to the machine or nanocode |
| `chats` | This folder's other chats: `list`, `read` one, `send` one a message (into its running reply, or a new reply, waited for with `wait`; `new` for a new chat). In the web app and `nanocode serve` |
| `ask_user` | Ask you a question (with choices, or room for your own answer) and wait for it: in the chat and the web app's Inbox. In the terminal the model asks in its reply instead |

## Memory and skills

| Tool | What it does |
|---|---|
| `remember` | Save a lasting fact or lesson to memory (global memory asks first) |
| `skill` | Load a skill's full instructions |
| `save_skill` | Save a reusable procedure as a skill (asks first) |

See [Memory, skills and learning](memory-and-skills.md).

## Web

| Tool | What it does | Asks? |
|---|---|---|
| `web_search` | Search the web through your browser | yes (`a` allows for the session) |
| `web_fetch` | Read a page as plain text, JavaScript included | yes |
| `browser_open` | Open a page in a real browser that stays open, and show it with numbered elements | yes |
| `browser_snapshot`, `browser_click`, `browser_type`, `browser_scroll` | Read the page, click, fill in fields, scroll | no |
| `browser_screenshot` | Save a PNG of the page in `.nanocode/images` | no |
| `browser_eval` | Run JavaScript in the page | yes |
| `browser_close` | Close the browser | no |

See [Web search](web.md) and [Browser](browser.md).

## Email

Only available after `nanocode email`. See [Email](email.md).

| Tool | What it does | Asks? |
|---|---|---|
| `email_list` | Recent emails in a folder | no |
| `email_search` | Search by words, sender or subject | no |
| `email_read` | Read one email (doesn't mark it read) | no |
| `email_folders` | List folders | no |
| `email_draft` | Save a draft (nothing is sent) | yes |
| `email_send` | Send an email | **always**, even in Auto mode (in the web app it sends nothing: the email waits in the chat for your Send) |
| `email_tag` | Mark read/unread, star, tag, move | yes |

## MCP and REA

| Tool | What it does |
|---|---|
| `<server>.<tool>` | Tools from your MCP servers, offered directly when a server has 20 tools or fewer |
| `mcp_search`, `mcp_schema`, `mcp_call` | Find, inspect and run tools of bigger MCP servers |
| `rea_search`, `rea_schema`, `rea_call` | Same for REA's ~230 reverse-engineering tools |

See [MCP](mcp.md) and [REA](rea.md).

## Read-only tools

Tools that don't change anything (`read`, `glob`, `grep`, `skill`, `todo`, `web_search`, `web_fetch`, the email read tools, the search and schema tools for MCP and REA, MCP tools their server marks read-only, and `agent` unless `agent_edits` is on) are marked read-only. On the Claude subscription this lets several of them run in parallel.
