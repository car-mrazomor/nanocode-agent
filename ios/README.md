# nanocode for iOS

A native SwiftUI app (no web view) for any nanocode agent: on this Mac, on your network, or on a server.
It talks to `nanocode serve`'s HTTP API directly and draws the web app's design point for point: all 19 themes and
your terminal's themes, the 11 background effects, bubbles, tool timeline, composer, sidebar, tool pages.

## Run it

```sh
brew install xcodegen          # once
cd ios && xcodegen             # makes Nanocode.xcodeproj
open Nanocode.xcodeproj        # pick an iPhone, Run
```

On the computer, start nanocode so the phone can reach it:

```sh
nanocode serve --host 0.0.0.0  # prints the API key (also in ~/.nanocode/config.json, under "api")
```

In the app: Add server → the address (`192.168.1.20:8765`) and the key. Keys live in the Keychain.
A link `nanocode://add?url=http://192.168.1.20:8765&key=…` fills the form.

## Layout

- `Model/`: servers, Keychain, the API client (`Client.swift`, SSE with reconnect).
- `Design/`: themes and derived colors (`Theme.swift`), background effects, icons
  (`Icons.generated.swift` comes from the web page: `python3 tools/gen_icons.py`).
- `Chat/`: the chat state (`ChatModel.swift`), markdown/highlight/ANSI/diff (`TextKit.swift`), bubbles and tool nodes.
- `Views/`: launcher, main screen and sidebar, composer, windows (Theme, tool pages, Settings, Search, Context).

## Debug launch (simulator)

Debug builds read `NANOCODE_DEV_URL` + `NANOCODE_DEV_KEY` (connect at once), `NANOCODE_DEV_THEME`,
`NANOCODE_DEV_SESSION`, `NANOCODE_DEV_OPEN` (`side`, `theme`, `tool.<id>`) and `NANOCODE_DEV_SEND` (add `NANOCODE_DEV_TEMP=1` to send it in a temporary chat).
Pass them with `SIMCTL_CHILD_` in front to `xcrun simctl launch`.
