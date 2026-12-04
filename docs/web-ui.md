# Web app

nanocode has a chat page for the browser, with the themes and animated backgrounds of a chat app. It runs on your machine and works in the project folder you start it in.

```sh
cd your-project
nanocode web                  # starts the server on 127.0.0.1:8765 and opens the page
nanocode web --port 9000      # another port
nanocode web --no-open        # don't open the browser
```

`nanocode web` opens the page already connected (the key is passed in the address's `#` part, which never leaves the browser). The page is also served by `nanocode serve` at its root, e.g. `http://127.0.0.1:8765/`: open it, paste the API key once (it's printed when the server starts, and kept in `~/.nanocode/config.json` under `"api"`), and the browser remembers it.

## What it does

A sidebar with every nanocode feature, and the chat next to it:

- **Chats:** this project's saved chats; click one to continue it. The `⋯` menu (or a right-click) forks a chat, downloads it as Markdown or JSON, or deletes it. **New chat** is `Ctrl+Shift+O`.
- **Search** (`Ctrl+K`): every chat in this folder that mentions your words, with the matching part.
- **Tools**, each opening in a window over the chat (like Theme: drag it by its title, close it with ✕, Esc or a click beside it; clicking another tool in the sidebar switches to it), with its terminal output and buttons for the usual actions:

| Page | What you can do there |
|---|---|
| Memory | See what nanocode remembers; add a note |
| Skills | List skills, search the skills hub, install one |
| Agents | List custom agents, create one |
| Commands | Your custom slash commands and every built-in one |
| Tasks | Scheduled prompts: add, pause, resume, remove, run now |
| Checkpoints | Every turn's file changes: undo, redo, restore to before a turn |
| Stats | Usage for this project, all projects, or this chat |
| MCP | Servers and their tools; add one, turn tools on or off |
| Permissions | Allow, ask or deny rules |
| Environment | Where commands run: here, Docker, SSH, Apptainer |
| Hooks, Plugins | What's set up; trust this project's plugins |
| Theme | A window over the chat. **Themes**: 19 presets, nanocode's own themes, and the ones you save. **Customize**: every color (or a whole palette generated from one accent), font, density, frosted glass, and the background effect (pattern, color, intensity, size, speed). Themes import and export as JSON; all of it is kept in this browser |
| Settings | Delete chats (pick several, or all), what this server runs, and its providers: switch to one, save or remove an API key, change an address (Ollama, LM Studio, custom APIs), add your own OpenAI-compatible provider |
| Help | Every command |

Above the chat: its title, how many messages, what it has cost, and a **context ring** (how full the chat's context window is; click it for the numbers, the **Auto compact** switch and a **Compact** button). The ⌄ next to it (or a click on the title) has **Rename**, **Copy chat** (as Markdown), **Fork**, **Recap**, **Export** Markdown or JSON, and **Delete chat**.

The menu button at the top left closes the sidebar to a narrow **icon rail** (search, new chat, every tool, settings at the bottom) and opens it again; the page remembers which you left it in. Clicking **Chats** or **Tools** folds that section away. On a phone the sidebar slides over the chat instead.

In the message box:

- **`/` opens the command menu**: the same commands as in the terminal (`/compact`, `/init`, `/recap`, `/undo`, `/rollback`, `/think`, your skills and custom commands…), with ↑ ↓ and Tab. Their output shows in the chat, colored as in the terminal. `# note` saves to memory.
- **Model picker** and **thinking level**, at the bottom right. The picker also lists the **providers**: click one and the server switches to it, with its default model, and the chat goes on with it. A provider that isn't ready yet (no key, Ollama not running) is greyed out and says why. It needs a server that allows edits and commands (`nanocode serve --yes`), and it waits for a reply that is being written. Settings has the same picker, and a **Providers** list where keys are added (shown afterwards only as their first and last characters) and new providers are made; changes are saved to the config, so the terminal sees them too.
- **Build / Plan**: in plan mode the model only reads and plans (`Shift+Tab` switches, as in the terminal).
- **Files and images:** attach, paste or drop them. Images go to the model as images. Any other file is saved in the project's `.nanocode/uploads/`: a text file (code, CSV, logs…) is attached like `@file` in the terminal, and anything else (PDF, zip, spreadsheet) is there for the model to open with its tools. Up to 25 MB each. A **long paste** (over 1,500 characters or 25 lines) becomes a text file the same way, shown as a "Pasted text" chip with its line count, so the box and the chat stay short; click the chip to put the text back in the box.
- **Pictures and files from the model:** ask for a chart, a PDF or a zip and it sends it (`send_file`). Pictures show in the chat (click for full size), other files have a Download button.
- The reply streams with Markdown (code blocks have a copy button); each tool call is a line you can click open; **Stop** (or Esc) stops the turn.
- **Bubbles** (Theme → Customize → Bubbles, the same in every theme): for your messages and for the replies, the background, border, name and time, corner rounding and padding; plus the width, the text size, the tokens and cost line, the copy button and a shadow. Start from Bubbles, Compact, Minimal (plain replies) or Flat (like the terminal), then change anything on its own. Tokens and cost after each reply, and a browser notification when a reply finishes in a background tab.

**Several chats at once:** while a reply is being written you can start a new chat or open another one, and send there too. The first one goes on on the server: its chat blinks in the sidebar ("answering…"), opening it shows the reply where it is, and when it finishes you get a notice.

**Your messages:** each has **Edit** (change it and send it again, with the same attachments; the replies after it are replaced) and **Delete** (the message and its reply). On the Claude subscription the chat then goes on in a new Claude conversation, which gets the chat as it is now. Files you attached, a long paste too, open again with a click (📎), and every picture in the chat, yours or the model's, opens in a **gallery** (← → to go through them, Esc to close). A text file the model sends has **Open** besides Download.

**When the connection drops** (Wi-Fi, a laptop that slept, a phone changing networks) the reply goes on on the server, and the page reconnects and picks it up where it was, without repeating anything. While nanocode can't be reached, a banner says so and the page catches up when it's back; a message that couldn't be sent goes back to the box with its attachments. If the server was restarted in the middle of a reply, the page says the reply was interrupted and shows the chat as it was saved.

Reloading the page (or opening it on another device) keeps everything: every chat shows its whole history, on every provider, and a reply that's still being written is picked up where it is.

`/undo`, `/redo` and `/rollback` ask you first in the page. Commands that need a terminal (tabs, the editor, `/terminal-setup`) or change the server itself (`/update`, `/auto`) aren't offered; the provider is switched from the model picker.

The page is one file (`nanokit/web/index.html`), with no outside scripts or fonts: it uses Fira Code when it's installed on the machine, otherwise the system's monospace font. It uses the HTTP API like any other client (see [HTTP API](api.md)).

## Install it as an app

The page is a Progressive Web App. In Chrome or Edge, click the install icon in the address bar (or menu → Install nanocode); on iOS Safari, Share → Add to Home Screen. It then opens in its own window like a desktop app. The server still has to be running (`nanocode web --no-open` or `nanocode serve`).

## Safety

On `127.0.0.1` (the default) edits and commands are allowed, as with `nanocode serve`; dangerous commands are always refused. Anyone who has the key can use nanocode as you, so don't share it. With `"api": {"permissions": "read-only"}` the page can still chat, search, and show every page, but commands that change things (undo, memory notes, installing skills, permission rules…) are refused. To reach it from another device, see the [HTTP API's security notes](api.md).
