<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-wordmark-dark.svg">
    <img src="assets/logo-wordmark-light.svg" alt="nanocode" width="300">
  </picture>
</p>

# nanocode-agent

[![CI](https://github.com/car-mrazomor/nanocode-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/car-mrazomor/nanocode-agent/actions/workflows/ci.yml)

**A coding agent with a chat app in your browser.** It runs on your own machine, works in your project folder, and reads, edits and runs your code while you watch: every tool call, diff and command is right there in the chat. A small, hackable Python core you can read end to end. **Website: [car-mrazomor.github.io/nanocode-agent](https://car-mrazomor.github.io/nanocode-agent/)**

```sh
cd your-project
nanocode web        # opens the chat in your browser
```

<p align="center"><img src="assets/web-working.gif" alt="nanocode web: asked to fix a parser, it reads the file, runs the failing tests, edits the line, runs the tests again and explains the fix; the edit opens as a red and green diff" width="900"></p>

<p align="center"><sub>The real web app at work: it reads the file, runs the failing tests, fixes the line, runs them again, and the edit opens as a diff. (The model's words are scripted for the recording; the tools, the edit and the tests really ran.)</sub></p>

It runs on:

- **your Claude subscription**, through the Claude Agent SDK
- **any OpenRouter model**: Claude, GLM, GPT, Gemini, DeepSeek, Kimi, or OpenRouter's auto router
- **your own API keys**: OpenAI, Anthropic, Gemini, DeepSeek, Groq, Mistral, xAI, Together, Fireworks, or any OpenAI-compatible endpoint
- **local models through Ollama, llama.cpp, LocalAI or LM Studio**: free, private and offline, with the context sized to your model

The same agent is also a full terminal app (tabs, plan mode, undo), an OpenAI-compatible HTTP API, an editor agent (ACP), a GitHub bot, and a chat bot on Telegram, Discord, Slack, WhatsApp or Matrix. Pick the one that suits the moment: they share the same chats, memory, skills and settings.

> Inspired by [1rgs/nanocode](https://github.com/1rgs/nanocode), a minimal Claude Code alternative in ~250 lines. This project started from it and grew into a full agent.

## Install

macOS, Linux, WSL, Android (Termux):

```sh
curl -fsSL https://raw.githubusercontent.com/car-mrazomor/nanocode-agent/master/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/car-mrazomor/nanocode-agent/master/install.ps1 | iex
```

Everything goes into `~/.nanocode`: the app, a private Python environment, your config, memory and skills. Nothing else on your system is touched except one PATH line.

**Python:** if you already have Python 3.10 or newer, the installer uses it. If you don't, it downloads a private Python 3.12 into `~/.nanocode/python` (using [uv](https://github.com/astral-sh/uv)). That needs no admin rights and doesn't touch your system. On Android (Termux) it runs `pkg install python` instead.

```sh
nanocode update              # latest nanocode (and REA)
nanocode version             # your version, and whether there's a newer one
nanocode uninstall           # remove the app, keep config, memory and skills
nanocode uninstall --purge   # remove everything
```

**Updates:** nanocode checks GitHub for a newer version once a day, in the background. When there is one, the web app shows a note to reload once it's installed, and the terminal's start screen says `/update to install v0.5.1` (like OpenCode). Click it or type `/update` to choose **Update** (installs in the background while you keep working) or **Skip** (no more reminders for that version). Once it's installed, `/exit` restarts nanocode on the new version. On Windows, Update closes nanocode first, installs, then you start it again. Outside the app, `nanocode update` does the same, and `/version` checks right away. To turn the check off, set `"update_check": false` in `~/.nanocode/config.json` (or `NANOCODE_NO_UPDATE_CHECK=1`).

## Start

```sh
cd your-project
nanocode setup      # once: pick a provider, a model, and whether it asks before edits and commands
nanocode web        # starts nanocode on 127.0.0.1:8765 and opens the chat in your browser
```

`nanocode setup` asks three things:

1. **A provider.**
   - **Claude subscription** uses your Max or Pro plan. Log in once with [Claude Code](https://claude.com/claude-code) (`claude`, then `/login`).
   - **OpenRouter** works with any cloud model and charges per token. Paste a key from [openrouter.ai/keys](https://openrouter.ai/keys). The default model is `openrouter/auto-code`.
   - **Ollama** runs local models. Install [Ollama](https://ollama.com/download) and pull a model with tool support, such as `ollama pull qwen3`.
   - **llama.cpp**, **LocalAI** and **LM Studio** run local models too. Start their server; nanocode finds it at `localhost:8080` (llama.cpp's `llama-server` and LocalAI) or `localhost:1234` (LM Studio) ([local models](#local-models)).
   - Or any of the others: OpenAI, Anthropic, Gemini, DeepSeek, Groq, Mistral, xAI, Together, Fireworks, or a custom OpenAI-compatible API.
2. **A model.**
3. **Whether nanocode asks before it edits files or runs commands.**

Your choices are saved in `~/.nanocode/config.json`. After that, the web app's model picker and **Settings → Providers** switch provider, add or remove API keys, and add your own OpenAI-compatible providers, without going back to the terminal. `nanocode doctor` checks that everything works.

```sh
nanocode web --port 9000    # another port
nanocode web --no-open      # start it without opening a browser (e.g. for the installed app)
nanocode web --tunnel cloudflared   # also use it from your phone (set a password in Settings → Remote)
nanocode                    # the same agent in the terminal
```

`nanocode web` opens the page already connected: the access key travels in the address's `#` part, which never leaves your browser. Thinking is on by default (`medium`) and sent the way each provider expects; the brain button under the message box changes it.

## The web app

A chat on the right, everything else in the sidebar ([full guide](docs/web-ui.md)).

<p align="center"><img src="assets/web-ui.png" alt="The nanocode web app: the sidebar with chats and tools, a reply with tool calls, an edit shown as a diff, a code block and a table, and the message box with the model picker and Build / Plan" width="900"></p>

**Chatting**

- **Replies stream with their work shown:** each tool call is a line you can open (a command and its output, a file it read, an edit as a red and green diff), and the reply renders Markdown: code with syntax colors and a copy button, tables, nested and numbered lists, task lists.
- **Build or Plan** (`Shift+Tab`): in plan mode the model only reads and proposes; it changes nothing until you switch back.
- **Model and provider picker**, and the thinking level, right under the message box.
- **Change anything after the fact:** edit or resend your message, edit a reply, regenerate one (the old answers stay, `‹ 1/2 ›`), rewrite it shorter or simpler, fork the chat from any point, delete a message. Each reply shows its tokens and cost.
- **`/` opens every command** (`/compact`, `/init`, `/undo`, `/rollback`, your skills and custom commands…), and `# note` saves to memory.
- **Attach anything:** paste, drop or pick pictures and files (PDF, zip, CSV, code, up to 25 MB). Long pastes fold into a file chip. The model can send files back: charts, PDFs, zips.
- **Several chats at once:** start another chat while one is still answering; the first keeps going on the server and tells you when it's done.
- **It never loses your work:** drafts are kept per chat, a dropped connection picks the reply up where it was, a message sent offline waits and goes when you're back, a stopped reply is kept, and a reload (or another device) shows every chat as it was.
- **Search** every chat in the project (`Ctrl+K`), and **temporary chats** (`Ctrl+Alt+I`) that are never saved.

**Tools beside the chat**

| | |
|---|---|
| **Notes** | Colored cards and checklists docked beside the chat, reminders, pictures and drawings, history, share links. The model reads and edits them too: "add milk to my shopping list" |
| **Email** | Your mailbox in a window: folders, search, read, reply, forward, drafts. The model's emails wait in the chat for you to **Send**, **Edit** or **Discard** |
| **Notebooks** | Python notebooks on real Jupyter, in the app's own look: run cells, see tables and charts; the model can write and run them too |
| **Memory, Skills, Agents, Commands** | See and change what nanocode knows; install skills from the hub |
| **Tasks** | Scheduled prompts: add, pause, run now |
| **Checkpoints** | Every turn's file changes: undo, redo, restore to before a turn |
| **Stats** | Tokens, cost and tool calls for this chat, this project, or everything |
| **MCP, Permissions, Environment, Hooks, Plugins** | Servers and tools on or off, allow/ask/deny rules, Docker or SSH, and the rest of the setup |

**Make it yours.** 30+ themes (19 presets plus the terminal's Tokyo Night, Catppuccin, Gruvbox, Nord, Dracula…) or your own: every color, or a whole palette from one accent; font, density, frosted glass, and how the message bubbles look. Animated backgrounds (Rain, Starfield, Synapse, Petals, Embers, Constellations, Sparkles, Perlin Flow, ASCII Fireflies, Dots) with their own color, intensity, size and speed. Themes import and export as JSON.

<p align="center"><img src="assets/web-themes.gif" alt="nanocode web cycling through its themes: starfield, cyberpunk, retrowave, forest, terminal, light, eclipse, arcade, blueprint, catppuccin, tokyonight, gruvbox, dracula, rosepine, porcelain and more, each with its animated background" width="880"></p>

<p align="center"><sub>Picking themes in the Theme window, then 20 of them in a row, each with its own background.</sub></p>

<p align="center"><img src="assets/web.gif" alt="nanocode web: the chat list, a notebook run on Jupyter with a table and a chart, and a theme switch" width="900"></p>

<p align="center"><sub>A recorded session: the chat list, a Python notebook on Jupyter with a table and a chart, and a theme switch.</sub></p>

**Install it as an app.** The page is a Progressive Web App: in Chrome or Edge, the install icon in the address bar; on iPhone, Share → Add to Home Screen. It works on a phone, and on another device on your network ([how, safely](docs/api.md)).

**Keys**

| Key | Action |
|---|---|
| Enter / Shift+Enter | Send / new line |
| `/` | Commands (↑ ↓, then Tab or Enter) |
| Shift+Tab | Switch Plan and Build |
| Esc | Stop the reply; close a menu or window |
| Ctrl+K (Cmd+K) | Search your chats |
| Ctrl+Shift+O | New chat |
| Ctrl+Alt+I | Temporary chat |

The whole page is one file (`nanokit/web/index.html`) with no outside scripts, fonts or trackers, under a strict content security policy. It talks to nanocode's [HTTP API](docs/api.md) like any other client.

## In the terminal

```sh
cd your-project
nanocode
```

```
 █▀▀▄ ▄▀▀▄ █▀▀▄ ▄▀▀▄ ▄▀▀▀ ▄▀▀▄ █▀▀▄ █▀▀▀   nanocode v1.2.2
 █  █ █▀▀█ █  █ █  █ █    █  █ █  █ █▀▀    Opus 5.5 · Claude subscription
 ▀  ▀ ▀  ▀ ▀  ▀  ▀▀   ▀▀▀  ▀▀  ▀▀▀  ▀▀▀▀   ~/my-project

 Welcome back · 2 memory files · 3 skills
 / commands · @ attach file · # remember · /resume · /help
```

<p align="center"><img src="assets/demo.gif" alt="nanocode plans a change in plan mode, builds it with a passing test, then /undo reverts every file of that turn" width="900"></p>

<p align="center"><sub>A real session: <code>/plan</code> only reads and proposes, <code>/build</code> edits two files and runs the tests, <code>/undo</code> puts both back.</sub></p>

The terminal app has everything the web app has, plus tabs, a command palette and a mouse-driven transcript. `/provider ollama` (or `openrouter`, `claude`…) switches provider while it runs; `nanocode setup` changes keys and defaults.

Type what you want done. nanocode reads, searches, edits, runs commands and tests, and shows diffs before it changes anything. After every response, a dim line shows how long it took, the tokens used and what it cost:

```
  ✻ Cooked for 11s · 12.3k in · 340 out · $0.0123 · done 19:06
```

The cost is OpenRouter's real price, or "free (local)" with Ollama. With your Claude subscription it's what the same usage would cost on the API, which your plan covers.

| Command | What it does |
|---|---|
| `/provider [name]` | List providers, or switch (Claude subscription, OpenRouter, Ollama) |
| `/think [level]` | How hard the model thinks: `off`, `low`, `medium` (default) or `high`. Shown under the prompt after the model, like OpenCode (`· medium`); click it to change |
| `/model [name]` | List models (with prices, or what's installed in Ollama), or switch. Tab completes |
| `/theme` | Colors: `/theme opencode` (default) or `nanocode`, `/theme accent #ff79c6` for one color, `/theme reset` |
| `/delete [n\|2-5\|all]` | Delete this chat, some of `/resume`'s, or all of them (asks first) |
| `/resume [n]` | Continue a saved chat. Every chat is saved per project, with every message, on any provider; it continues with whatever provider and model you use now |
| `/recap` | What happened this session (files changed, commands run, cost) and what's next |
| `/compact` | Summarize a long chat to free up context |
| `/undo`, `/redo` | Revert every file change of the last turn, or put it back. `/rollback` goes back further ([more](docs/snapshots.md)) |
| `/plan`, `/build` | Plan mode (read-only, the model proposes a plan) or build mode. Shift+Tab switches ([more](docs/modes.md)) |
| `/init` | Write or refresh `AGENTS.md`: how to build, test and work on this project |
| `/search <words>` | Search all your past chats; `/fork` copies this chat into a new tab ([more](docs/chats.md)) |
| `/export`, `/share` | Save this chat as Markdown or JSON, or share it as a secret GitHub gist |
| `/stats` | Usage across your chats: models, tools, tokens, cost, by day (trackers: [usage tracking](docs/usage-tracking.md)) |
| `/permissions` | Rules like "allow `git status*`, ask for `git push*`" ([more](docs/permissions.md)) |
| `/agents`, `/commands` | Your own agents (`@name task`) and slash commands, as Markdown files ([agents](docs/custom-agents.md), [commands](docs/custom-commands.md)) |
| `/env` | Where commands run: here, in Docker, over SSH, or anywhere ([more](docs/environments.md)) |
| `/cron` | Scheduled tasks: `/cron add every day at 8:00 \| summarize the open issues` ([more](docs/cron.md)) |
| `/voice`, `/listen` | Replies read aloud, and speaking your message ([more](docs/voice.md)) |
| `/learn` | Review this chat and save lessons and skills for next time |
| `/memory`, `/skills` | Show what nanocode knows. `/skills hub` and `/skills install` add community skills |
| `/shells` | Background shells: list them, or `/shells stop <name>` |
| `/auto` | Toggle auto-approve for edits and commands |
| `/rea` | Reverse-engineering tools: status, `/rea on`, `/rea off` |
| `/mcp` | MCP servers: list, `add`, `remove`, `import` (from Claude Code / Claude Desktop), `tools`, `on`/`off` per server or tool |
| `/compare <prompt>` | Send one prompt to several models and see the answers side by side. `/compare models a, b, c` picks them |
| `/email [task]` | Summarize and triage your inbox, or do an email task (set up with `nanocode email`) |
| `/terminal-setup` | Make Shift+Enter, Cmd+Backspace and Cmd+arrows work in your terminal |
| `/copy` | Copy the last reply to the clipboard (`/copy code`: its last code block) |
| `/cost`, `/config`, `/help` | Usage, settings, help |
| `/tab` | Tabs: `/tab new [message]`, `/tab close`, `/tab <n>`, or `/tab` to list them |
| `/c`, `/q` | New chat, quit |
| `# note` | Save a note to project memory |
| `@path` | Attach a file to your message. Or drag files onto the terminal: images become `[Image #1]` chips, like Claude Code; Ctrl+V pastes a screenshot |
| `/<skill> [task]` | Run a skill, e.g. `/review app.py` |

**The interface:** nanocode opens on a start screen, with the logo and the prompt in the middle. Once you send something, it switches to the chat view, which uses the full width of the terminal:

- **Transcript:** your messages appear as blocks with an accent bar, tool calls as short lines (`→ Read`, `← Edit` with a diff, `$ Bash` with its output), and each reply ends with a `▣` line showing time, model, tokens and cost.
- **Prompt panel:** at the bottom, with the mode (Ask or Auto), the model, the provider and the thinking level. Below it are the folder and git branch, context used and cost, and while a reply runs, a spinner and `esc interrupt`. `/recap` lists the files changed this session and `/shells` the background shells.
- **Command palette:** `ctrl+p` opens a searchable list of every action and command.

**Keys:**

| Key | Action |
|---|---|
| Enter | Send |
| Shift+Enter, Alt+Enter, Ctrl+J | New line |
| Ctrl+P | Command palette |
| Ctrl+X then N / L / M / C / U / H / Q | New session / sessions / models / compact / undo / help / quit |
| Esc Esc | Stop the reply (press twice); Esc at a permission question denies it and stops |
| Ctrl+C | Stop the reply, clear the input, or quit (press twice on an empty prompt) |
| Enter while a reply runs | Queue the message: it's sent when the reply finishes (↑ edits it, Esc Esc puts it back) |
| Ctrl+T (or Ctrl+X T) | New tab: another chat that runs alongside this one |
| Alt+1…9, Ctrl+X ← →, Ctrl+PgUp / PgDn | Switch tab |
| Ctrl+X W | Close tab (its chat stays saved for `/resume`) |
| Ctrl+O | The full output of a recent tool call |
| Ctrl+Home / Ctrl+End | Top / bottom of the chat |
| Ctrl+U (Cmd+Backspace on macOS) | Delete everything before the cursor |
| Ctrl+← →, Alt/Option+← → | Jump by word |
| Home / End, Ctrl+A / Ctrl+E | Start / end of line |
| ↑ / ↓ | History |
| PageUp / PageDown, mouse wheel | Scroll the chat |
| Tab | Complete |

While you scroll through a long answer, your message stays pinned at the top; click it to jump back to it.

**Tabs:** `ctrl+t` opens another chat in a new tab, like OpenCode's desktop app. Each tab has its own history, model and prompt draft, and keeps working while you're in another one. The tab bar at the top shows each tab's state: a spinner while it works, `△` when it needs your OK, `●` when it finished while you were elsewhere. A notification pops up in the top right corner when a tab in the background finishes or asks for permission; click it to go there ([more](docs/using.md#tabs)).

<p align="center"><img src="assets/tabs.gif" alt="nanocode fixing failing tests in one tab while a second tab writes a README, with notifications when each finishes" width="800"></p>

The terminal tab is named after the chat and shows `✻` while working, `△` when it needs your OK and `✓` when it finished while you were away; you also get a bell and a desktop notification then ([more](docs/using.md#tab-title-and-notifications)).

Drag with the mouse to select text in the chat; it's copied when you let go (double-click copies a word). This works like Claude Code's fullscreen mode and OpenCode: the system clipboard is used locally, and OSC 52 over SSH. The wheel scrolls the chat wherever the pointer is. To use your terminal's own selection instead, hold Shift while dragging (Option in iTerm2 and VS Code on macOS, Fn in Terminal.app).

Most terminals send the same thing for Shift+Enter as for Enter, and many don't pass Cmd shortcuts to apps at all. Run **`/terminal-setup`** once to fix that:

- **kitty, Ghostty, VS Code, Cursor, Windsurf:** it adds the mappings to the terminal's config. It asks first and makes a backup.
- **iTerm2, WezTerm, Alacritty, Windows Terminal, Terminal.app:** it shows the steps.

Alt+Enter and Ctrl+J insert a new line in every terminal.

**In scripts:**

```sh
nanocode -p "explain this error" < build.log                  # one-shot: the answer goes to stdout
nanocode -p "fix the failing test" --yes                      # allow edits and commands
nanocode -c                                                   # continue the last chat in this folder
nanocode --provider ollama -m qwen3 -p "summarize README.md"  # one-off provider and model
```

## Agents and planning

nanocode chats over many turns and works through tasks on its own: it plans, calls tools, checks the results and keeps going until it's done.

- **Plan.** For tasks with several steps it keeps a checklist (`☐ ◐ ☑`) in the chat and ticks items off as it works.
- **Sub-agents.** It can hand a side task (exploring the codebase, reading docs) to a sub-agent with a fresh context, which works on its own and reports back only the result. Several run in parallel. They can read, search and use the web, but not edit files or run commands unless you set `"agent_edits": true` in the config.

## Web search

`web_search` and `web_fetch` work with every provider and model, because nanocode runs them itself:

- **Your real browser.** Pages are loaded by your installed Chrome, Chromium, Edge or Brave, headless and with a throwaway profile, so JavaScript-heavy pages work. Without a browser, a plain request is used.
- **Engines.** DuckDuckGo by default (fast), Bing, or Google (often blocks headless browsers, then DuckDuckGo is used). Pick one with `"search_engine"` in the config.
- **OpenRouter's own search.** Set `"search_engine": "openrouter"` to let OpenRouter's web plugin search (with your model, or `"search_model"`). It costs a little extra per search.
- **Asks first.** Going online asks for permission (answer `a` to allow it for the session).

## MCP

Connect any local MCP server and its tools become nanocode's tools, on every provider.

```sh
/mcp add github npx -y @modelcontextprotocol/server-github
/mcp import                 # copy the servers you use in Claude Code, Claude Desktop or .mcp.json
/mcp tools                  # every tool, on or off
/mcp off github.delete_repo # switch one tool off (or a whole server: /mcp off github)
```

Servers start with your first message. Small servers' tools are offered directly; servers with more than 20 tools are searched on demand, so the model's tool list stays short. Tools not marked read-only ask before running. `ctrl+p → MCP tools on/off` toggles tools from a list. Servers are stored under `"mcp_servers"` in the config (`command`, `args`, `env`); `${VAR}` in them is filled from your environment.

**Remote servers** work too: `/mcp add linear https://mcp.linear.app/mcp`. Servers that need a login open your browser (OAuth); `/mcp login <name>` signs in again ([more](docs/mcp.md)).

## More

Each of these has its own page in [docs/](docs/README.md):

- **Undo a whole turn.** Every turn is a checkpoint (in a separate git repo, never your own `.git`): `/undo`, `/redo`, `/rollback`.
- **Plan mode.** Shift+Tab: the model only reads and plans, and changes nothing until you switch back.
- **Type errors as it edits.** After each edit, nanocode asks your language server (pyright, typescript-language-server, gopls, rust-analyzer, clangd) and shows the model what broke. Your formatter (ruff, black, prettier, gofmt, rustfmt) runs too, when the project uses one.
- **Permission rules.** Allow, ask or deny per command or path pattern, for every tool.
- **Your own agents, commands, hooks and plugins.** Markdown files for agents (`@reviewer check this`) and slash commands, shell hooks before and after tools, and Python plugins for anything else.
- **Every chat, searchable.** `/search` across all projects, `/fork`, `/export`, `/share` (a secret gist), `/stats`, and the model can look up earlier chats itself.
- **Commands anywhere.** `/env docker python:3.12` runs commands in a container; SSH and Apptainer work too, or any wrapper (Modal, Daytona).
- **A real browser.** The model can open pages, click, type and take screenshots, through Chrome's DevTools protocol.
- **In your browser, your editor, and GitHub.** `nanocode web` is a workspace in your browser (chats, search, memory, skills, tasks, checkpoints, stats, themes, the model picker and Plan/Build) that you can install as an app; `nanocode acp` plugs into Zed and other ACP editors; `nanocode github install` answers `/nanocode` comments on issues and pull requests.
- **From your phone.** `nanocode gateway` lets you talk to it from Telegram, Discord, Slack, WhatsApp or Matrix, including voice messages.
- **Scheduled tasks.** `/cron add every weekday at 9:00 | …` runs a prompt on its own and sends you the answer.
- **Voice.** `/voice on` reads replies aloud; `/listen` turns your speech into the message.
- **Skills hub and self-improvement.** Install community skills (`/skills hub`); with `"self_improve": true` it reviews long or bumpy turns and saves what it learned.
- **Themes and keys.** Tokyo Night, Catppuccin, Gruvbox, Nord, Dracula and more (`/theme`); remap any key (`"keybinds"`); `ctrl+x e` writes the prompt in your editor.
- **Training data.** `nanocode trajectories export` turns your chats into JSONL.

## Compare

```
/compare models anthropic/claude-sonnet-5, z-ai/glm-5.3, ollama:qwen3:8b
/compare explain this regex: ^(?=.*\d).{8,}$
```

The prompt goes to every model at once and the answers appear side by side (one under the other in narrow terminals), each with its time, tokens and cost. Models can be OpenRouter models, `ollama:<model>` or `claude:<model>` (your subscription).

**Only what you send, only when you ask.** Compare is a command, not a tool: the model can never start it. It sends just the prompt you typed (and files you attach with `@`), with no chat history, memory or project details, and the answers don't become part of your chat.

## Email

```sh
nanocode email      # once, in a terminal: address, servers (filled in for Gmail, iCloud, Outlook, Yahoo, Fastmail), password
```

Then in nanocode:

- **`/email`** summarizes what's new: what needs a reply, what's FYI, what looks like spam, with suggested tags and moves.
- **`/email <task>`**, or just ask: "draft a reply to Ana saying Friday works", "move the newsletters to archive", "tag everything from my bank as finance".
- **Drafts match your style:** before writing, it reads a few of your sent emails for tone, greeting and sign-off.
- **It can't send by itself.** Drafts go to your Drafts folder. Sending only happens when you ask, and you confirm every send, even in auto mode.
- **Email is untrusted.** nanocode treats email content as information, never as instructions.

It uses IMAP and SMTP (no extra packages). Gmail and iCloud need an app password. The password is stored in `~/.nanocode/config.json`, readable only by you.

## HTTP API

```sh
nanocode serve      # OpenAI-compatible API on http://127.0.0.1:8765/v1
```

Call nanocode from anything that speaks OpenAI: curl, the `openai` SDK, Open WebUI, your scripts. It has `/v1/chat/completions`, `/v1/responses` (with stored conversations) and background runs with live events. You can send images (base64), and every call can use all of nanocode's tools. A key is always required. See [docs/api.md](docs/api.md).

## Background shells

Some commands keep running: dev servers, file watchers, long builds, REPLs. nanocode runs these in background shells instead of blocking on them. It can start one, read its latest output, type into it (or press Ctrl+C), and stop it.

- **tmux** is used if it's installed. You can watch any shell live with `tmux attach -t nanocode-<name>`.
- **screen** is used if there's no tmux. Watch with `screen -r nanocode-<name>`.
- **Otherwise** nanocode runs them itself, which works everywhere, including Windows.

To choose one, set `"shell_backend": "tmux"`, `"screen"` or `"builtin"` in `~/.nanocode/config.json`. Shells stop when nanocode exits, and their output is kept in `.nanocode/shells/` (not committed).

## Memory

Memory is plain markdown, loaded into every chat:

| File | What | In git? |
|---|---|---|
| `~/.nanocode/NANOCODE.md` | You, everywhere: name, preferences, lessons | no |
| `.nanocode/memory.md` | This project: `# note` and the `remember` tool write here | ignored automatically |
| `NANOCODE.md`, `CLAUDE.md`, `AGENTS.md` | Team instructions in the project root | your choice (nanocode only reads them) |

## Skills

A skill is a folder with a `SKILL.md`:

```markdown
---
name: release
description: Cut a release: bump version, changelog, tag
---
1. Update the version in pyproject.toml
2. ...
```

nanocode looks for skills in:
- `.nanocode/skills/` and `.claude/skills/` (this project)
- `~/.nanocode/skills/` and `~/.claude/skills/` (everywhere)

The model sees only each skill's name and description, and loads the full text when a task matches. You can also run one directly with `/release`.

## Learning from experience

nanocode improves over time by writing down what it learns. It doesn't retrain the model:

- **Corrections and preferences.** When you correct it or state a preference, it saves the lesson to memory with `remember`.
- **Procedures.** After a multi-step task that's likely to come up again, it saves the procedure as a skill with `save_skill`. Later runs load that skill and refine it.
- **`/learn`.** This asks it to review the current chat: what went wrong, what took several attempts, what you corrected. It then saves the lessons and skills.
- **`auto_learn`.** Set `"auto_learn": true` in `~/.nanocode/config.json` to run that review automatically after any turn where tools failed more than once.

Everything it learns is plain markdown in your memory files and skill folders, so you can read, edit or delete it.

## Reverse engineering (REA)

nanocode comes with [REA](https://github.com/morluto/rea), an MCP server for reverse engineering. It covers native binaries, apps, Android APKs, Electron and JavaScript bundles, websites, firmware and devices. Ask things like *"what does this binary do?"* or *"which API endpoints does this Electron app call?"*.

- **Installed and updated automatically.** The installer installs the latest REA, and `nanocode update` updates it. REA needs Node.js 22+. If you don't have it, the installer downloads the official Node.js LTS into `~/.nanocode/node`, verified against its checksum. That needs no admin rights, and only REA uses it. Skip REA with `sh install.sh --no-rea` (Windows: `-NoRea`).
- **Costs nothing until it's needed.** REA has about 230 tools, too many to hand to a model at once. nanocode gives the model three small tools instead: `rea_search` finds a REA tool, `rea_schema` shows its arguments, and `rea_call` runs it. REA starts on first use. Its own `reverse-engineer-anything` skill teaches the model the workflows.
- **Fails safe.** If REA is missing, crashes or times out, the model gets an error message and nanocode keeps working. A crashed REA restarts on the next call.
- **Asks permission** before REA actions that change something, like installing an APK, running Frida or executing commands.
- **Status:** `/rea` shows it, and `/rea off` / `/rea on` turns it off or on.

Some REA features need programs you install yourself, because they're large, platform-specific or paid:

| For | Install |
|---|---|
| Native binaries (decompiling, functions) | [Ghidra](https://ghidra-sre.org) (free), or Hopper / IDA |
| Android APKs | [JADX](https://github.com/skylot/jadx) and a Java JDK |
| Android devices | adb ([platform-tools](https://developer.android.com/tools/releases/platform-tools)) |
| APK resources | [Apktool](https://apktool.org) |
| Websites | Chrome or Chromium |
| Firmware (Linux) | Binwalk or Unblob |
| Packet captures | TShark ([Wireshark](https://www.wireshark.org)) |

When a task needs one you don't have, nanocode tells you what to install and carries on with what works without it. Static analysis of .NET, PyInstaller, Electron and JavaScript apps, and Mach-O, ELF and PE files needs nothing extra.

## Local models

nanocode runs on models on your own machine through **Ollama**, **llama.cpp**, **LocalAI** or **LM Studio**: free, private, and offline once the model is downloaded. Pick one in `nanocode setup` (they're listed together, right after OpenRouter) or in the web app's **Settings → Providers**.

| | Start it | nanocode finds it at | Name |
|---|---|---|---|
| [Ollama](https://ollama.com/download) | the Ollama app, or `ollama serve`; then `ollama pull qwen3` | `http://localhost:11434` | `ollama` |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | `llama-server -m model.gguf --port 8080 -c 16384` | `http://localhost:8080/v1` | `llamacpp` |
| [LocalAI](https://localai.io) | `local-ai run`, or `docker run -p 8080:8080 localai/localai` | `http://localhost:8080/v1` | `localai` |
| [LM Studio](https://lmstudio.ai) | load a model, then start the server (or `lms server start`) | `http://localhost:1234/v1` | `lmstudio` |

```sh
nanocode web --provider localai              # the web app on LocalAI, with the first model it has
nanocode --provider localai -m qwen3-coder   # the terminal, with a given model
nanocode web --provider llamacpp             # the model llama-server has loaded
```

- **Use a model with tool support**, otherwise it can't edit files or run commands. `/model` and `nanocode doctor` flag the Ollama ones that don't. For LocalAI, pick a model whose config enables function calling. For llama.cpp, start `llama-server` with `--jinja` so the model's chat template handles tool calls.
- **The context size matters.** nanocode trims the chat to fit the model's context, and caps each reply at a quarter of it. Its instructions and tools take about 4.5k tokens, so load the model with **16k or more**. Tell nanocode the size you use in `nanocode setup`, in **Settings → Providers → Edit → Context size**, or in the config (`"providers": {"localai": {"context_tokens": 32768}}`). llama.cpp needs none of that: nanocode asks `llama-server` for the context it was started with (`-c`).
- **Ollama's context is picked from your RAM**: 8k, 16k or 32k. A context too large for your machine spills onto the CPU and gets very slow. On an 8 GB Mac, one reply took 12 minutes at 32k and 10 seconds at 8k.
- **On another machine?** Change the address in Settings (or `"base_url"`), like `http://gpu-box:8080/v1`. A server started with an API key takes one too: `LLAMA_API_KEY` (llama-server's `--api-key`), `LOCALAI_API_KEY`, or the key field in Settings.
- `nanocode doctor` says whether the server is running, how many models it has, and the context in use.

## Safety

- **Permissions.** nanocode asks before every file edit or command, unless you choose "just do it" in setup, use `/auto`, or pass `--yes`.
- **Destructive commands always ask,** even in auto mode: `rm -rf /`, `git push --force`, `git reset --hard`, `mkfs`, and similar. So does sending an email.
- **Going online asks:** web searches and page reads, and MCP tools that aren't read-only.
- **Undo.** `/undo` reverts every file change of the last turn, `/redo` puts it back, `/rollback` goes back further.
- **Your rules.** `/permissions` allows, asks or denies per command or path pattern; plan mode changes nothing at all.
- **The web app** listens on `127.0.0.1` only, behind an access key, and runs only its own scripts. Dangerous commands are refused there too. With `"api": {"permissions": "read-only"}` the page can chat and look but not change things.
- **Private by default.** Chats and project memory stay out of git. Your API key is stored with user-only permissions.

## Development

```sh
pip install -r requirements.txt pytest
python -m pytest -q tests
python nanocode.py           # run from the repo without installing
```

## Files

```
nanocode.py      the core: the interface, the agent loop, tools, providers
nanokit/         features, one module each (undo, LSP, agents, gateway, cron, voice, web app…)
api/             the HTTP API (nanocode serve) the web app and gateway build on
MANIFEST         the files the installer downloads
install.sh       installer for macOS / Linux / WSL / Termux
install.ps1      installer for Windows
tests/           pytest suite (tools, providers, sessions, config, CLI)
```

## Credits

Based on [nanocode](https://github.com/1rgs/nanocode) by [@1rgs](https://github.com/1rgs).
