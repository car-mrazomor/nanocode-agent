# Web app

nanocode has a chat page for the browser, with the themes and animated backgrounds of a chat app. It runs on your machine and works in the project folder you start it in.

```sh
cd your-project
nanocode web                  # starts the server on 127.0.0.1:8765 and opens the page
nanocode web --port 9000      # another port
nanocode web --no-open        # don't open the browser
nanocode web --tunnel cloudflared   # also reach it from your phone (or --tunnel tailscale)
```

`nanocode web` opens the page already connected (the key is passed in the address's `#` part, which never leaves the browser). The page is also served by `nanocode serve` at its root, e.g. `http://127.0.0.1:8765/`: open it, paste the API key once (it's printed when the server starts, and kept in `~/.nanocode/config.json` under `"api"`), and the browser remembers it.

## What it does

A sidebar with every nanocode feature, and the chat next to it:

- **Chats:** this project's saved chats; click one to continue it. The `⋯` menu (or a right-click) forks a chat, downloads it as Markdown or JSON, or deletes it. **New chat** is `Ctrl+Shift+O`.
- **Temporary chat** (the eye button under the welcome screen, or `Ctrl+Alt+I`): a chat that's never saved or listed, with no memory or skills (the model can't save to them or look up past chats either). An eye mark at the top left shows it's on; click it to end the chat. Starting a new chat, opening another one or reloading the page ends it too, and the server forgets it
- **Search and do** (`Ctrl+K` / `⌘K`): a search box over the page. Every chat in this folder that mentions your words shows as you type, with the matching part. Above them, what you can do: open any panel or Settings tab, new or temporary chat, hand off, compact, rename, fork, export or pin the chat, Plan or Build, the model, the theme, how much of a chat shows (↑ ↓ and Enter pick one).
- **Pinned chats and unread ones:** **Pin** in a chat's `⋯` menu keeps it at the top of the list, under *Pinned*. A chat with an answer you haven't seen yet (it was answered while you were in another chat) has a red dot until you open it (kept in this browser).
- **While a reply is being written:** **Enter** sends your message into it: the model reads it at its next step (after the tools it's running), and the bubble shows where it came in. **Alt+Enter** sends it after the reply instead ("Sends when this reply is done · Cancel"). A message sent into a reply that ends first goes as the next one. Not on the Claude subscription, where Enter waits too.
- **@ mentions:** type `@` in the box for files of the project, your notes, other chats of this folder and custom agents (↑ ↓, Tab or Enter picks one). A note or a chat mentioned goes with your message (a long chat is cut to its last part); `@agent-name` runs that agent.
- **Questions from the model:** when it can't go on well without you (a choice, a missing detail), the model asks in the chat, with choices or room for your answer, and its reply waits. Answer, or **Decline** (it goes on with its best guess). The **Inbox** in the sidebar lists every question waiting in any chat (with "1 waiting" beside it) and the chats with answers you haven't read.
- **Detail** (the chat's `⌄` menu, or `⌘K`): *Answers only* hides the tool steps, *Normal* shows each one as a line, *Every step opened* opens them all. Kept in this browser.
- **Sub-agents in their own window:** a sub-agent's step in the chat (`agent`, or one of your custom agents) has **Watch**: a window with its task, every step it takes (click one for its output) as it works, and its report. They're kept with the chat, so they're there when you open it again; the window lists the chat's other sub-agents too.
- **Chats talking to each other:** ask the model to hand work to, ask, or tell another chat something ("ask a new chat to review this", "tell the chat about the API that the schema changed"). It lists this folder's chats, reads one, or sends one a message: a chat that's answering gets it in its running reply; an idle one answers it (in a new chat, with `new`), and the sender can wait for that answer. The other chat shows who wrote, so you can follow both in the list.
- **A scratch folder per chat:** every saved chat has its own folder, `.nanocode/scratch/<chat id>/`, for the model's scratch work (notes, downloads, experiments) away from the project; Session Info lists what's in it.
- **Hand off** (the chat's `⌄` menu, the context popup, `/handoff [focus]`): a new chat that starts from a summary of this one, when the context is full or the work moves on. The old chat stays as it was. The context popup (the ring at the top) also shows the tokens in and out and how much of the input came from the provider's cache.
- **Settings**: the gear at the bottom of the sidebar, beside the key, always there (and at the bottom of the narrow rail).
- **Tools**, each opening in a window over the chat (like Theme: drag it by its title, close it with ✕, Esc or a click beside it; clicking another tool in the sidebar switches to it), with its terminal output and buttons for the usual actions:

| Page | What you can do there |
|---|---|
| Notes | Your notes, docked beside the chat (like Google Keep): colored cards, checklists you tick on the card, pinned notes on top, an archive, cards or a list, search. A note opens in its own window and saves as you type; **Checklist** turns lines into items, **Remind** sets a reminder (once, or every day / weekday / week / month / year: a toast and a notification while the page is open, and a dot on Notes). **Picture** adds pictures (or paste / drop them), **Draw** opens a drawing pad (pens, sizes, eraser, undo; a picture can be drawn on too), **History** shows the earlier versions (yours, the model's, a shared link's) and puts one back, **Share** makes a link that opens the note without your API key, to view or to edit, until you turn it off (it works for whoever can reach this nanocode server). Drag a card to move it (on a phone: press and hold, then drag). If the model or another tab changed a note while you typed, your text is kept and theirs is in its history. **Select** sends notes to the chat (they go with your next message), archives or deletes them. The model reads and changes them too: “add milk to my shopping list”. They're kept in `~/.nanocode/notes.json` (pictures in `~/.nanocode/notes-files/`), the same for every project |
| Email | Your mailbox in a window beside the chat (like Odysseus's): folders, unread and starred, search, emails grouped by day; an email opens in its place with its attachments, **Reply**, **Reply all**, **Forward**, **AI reply** and more; write, send and save drafts. The model's emails wait in the chat as cards you **Send**, **Edit** or **Discard**. Set it up right there with your address and an app password. See [Email](email.md#in-the-web-app) |
| Cookbook | Open models on this machine and your servers over SSH (like Odysseus's): the hardware, every model ranked by how it fits (memory, speed, score), downloads from Hugging Face or Ollama, serving with llama.cpp, Ollama, vLLM or MLX, and a served model in the model picker, with live progress, logs and fixes when something fails. See [Cookbook](cookbook.md) |
| Notebooks | The project's Python notebooks, listed beside the chat (like Notes, with a button of its own): real Jupyter underneath (standard `.ipynb` files in the project's `.nanocode/notebooks/`, so Jupyter, VS Code and others open them too), in the app's own look and theme. One opens in place of the chat (**← Chat** goes back). Code cells with syntax colors; text cells in Markdown (double-click to edit). **Shift+Enter** runs a cell and goes on to the next, **Ctrl+Enter** runs it, **Alt+Enter** runs it and adds one below; Tab indents and a new line keeps the indent. Prints show as they come, then results, tables (pandas), charts (matplotlib: click one to see it large) and errors with their traceback. **Run all** stops at the first error; ■ stops the cell that's running, ↺ restarts the kernel (its variables are forgotten), ⏻ shuts it down. A kernel stays running between visits (your variables too) until nanocode stops, or until it's been unused for an hour: then it's shut down to give its memory back (`"notebooks": {"idle_minutes": 60}` in the config; `0`: never), and the next run starts a new one; the page tells you, and **Run all** brings the variables back. The code and outputs are always in the file. Changes save as you type. The **Python** button picks the Python that runs them: the project's virtual environment (`.venv`, `venv`, `env`) when it has one, else nanocode's own; the first time, **Set up** installs `jupyter_client` and `ipykernel` with pip. Away from typing, ↑ ↓ choose a cell, Enter edits it, A / B add one above / below. The model reads, changes and runs them too (“make a notebook that charts data.csv”), and an open notebook shows what it did. Running code needs a server that allows commands, as the model's bash tool does |
| Changes | What changed in the project, as git sees it: every file's diff with line numbers, new files included, since the last commit or since the branch left another one (what a pull request would show). Click a line to leave a comment; **Send N comments to the chat** asks the model to address them all. It reads the changes again after each reply |
| Session Info | The open chat: its id, when it started, where its file is, its model, context, tokens, cache hits and cost, the tools it used and the files it changed, the chat it was handed off from or to, and its scratch folder (also in the chat's `⌄` menu) |
| Ports | Programs listening on this machine: the ones started in this project first (a dev server the model ran), with **Open ↗**, then the rest of the machine's. Read again every few seconds while open. A port open only to this machine can't be opened from another device |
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
| Settings | Delete chats (pick several, or all), reach it from other devices (**Remote**: a sign-in password, signed-in devices, a tunnel; see [Remote access](remote.md)), what this server runs, and its providers: switch to one, save or remove an API key, change an address or a local model's context size (Ollama, llama.cpp, LocalAI, LM Studio, custom APIs), add your own OpenAI-compatible provider |
| Help | Every command |

Above the chat: its title, how many messages, what it has cost, and a **context ring** (how full the chat's context window is; click it for the numbers, the **Auto compact** switch and a **Compact** button). The ⌄ next to it (or a click on the title) has **Rename**, **Copy chat** (as Markdown), **Fork**, **Recap**, **Export** Markdown or JSON, and **Delete chat**.

The menu button at the top left closes the sidebar to a narrow **icon rail** (search, new chat, every tool, settings at the bottom) and opens it again; the page remembers which you left it in. Clicking **Chats** or **Tools** folds that section away. On a phone the sidebar slides over the chat instead.

While a reply is on its way, a small line with a wave says what's happening: "Processing request · 1.2s" until the first word (then "Waiting for first token", "Model pre-filling context" for slow models), and "Thinking" between steps. A tool call opens with a click; an edit (or a write) shows its change there as a diff, folded until you open it: the file, `+added −removed`, and the lines in green and red.

Under a reply: its tokens and cost, then copy, delete and `···` (the two you used last are shown; the rest are under `···`): **Edit** (change the reply's text; the model sees your version from the next message on), **Regenerate from here** (the question again; the old answer is kept with the chat, `‹ 1/2 ›` beside the model's name switches between them), **Rewrite shorter**, **Explain simpler**, **Fork conversation** (a new chat up to this reply). Under your messages: edit, delete, **Resend** and copy. When regenerating or resending would delete later messages, it asks first, and **Fork from here** leaves this chat as it is and goes on in a copy. A reply that failed has **Retry**. All of it is there again when a chat is opened again.

What you're writing is kept for each chat in the browser: a reload or a closed tab doesn't lose it. A message sent while nanocode can't be reached waits (faded, "Waiting for the connection") and is sent when it's back. When nanocode is updated, a note at the bottom says to reload the page (or, if the server wasn't restarted yet, to restart it). An error in the page shows a short note and goes to nanocode's error log. A long chat opens with its last 150 entries, and **Show earlier messages** at the top shows the rest.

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

On `127.0.0.1` (the default) edits and commands are allowed, as with `nanocode serve`; dangerous commands are always refused. Anyone who has the key can use nanocode as you, so don't share it. With `"api": {"permissions": "read-only"}` the page can still chat, search, and show every page, but commands that change things (undo, memory notes, installing skills, permission rules…) are refused. To use it from your phone or another device, set a sign-in password and an address in Settings → Remote: see [Remote access](remote.md).
