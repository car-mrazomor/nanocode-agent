# Plugins

A plugin is a Python file that adds to nanocode: slash commands, tools for the model, hooks, command line commands. It uses the same small API as nanocode's own feature modules (see `nanokit/__init__.py`).

| Where | Loaded |
|---|---|
| `~/.nanocode/plugins/*.py` | Always: they're yours |
| `.nanocode/plugins/*.py` | Once you trust them (see below) |

```python
# ~/.nanocode/plugins/hello.py
import nanocode as nc
from nanokit import command, on, cli


@command("/hello", "say hello")
async def hello(arg):
    nc.out(f"hello {arg or 'world'}")


@nc.tool("word_count", "Count the words in a file.", {"path": {"type": "string"}}, ["path"])
async def word_count(args):
    return str(len(nc.read_text(nc.resolve(args["path"])).split()))


@on("turn_end")
def done(text, error):
    return None


@cli("hello", "say hello from the command line")
def hello_cli(argv):
    print("hello", *argv)
    return 0
```

- Plugins load when nanocode starts (with `nanocode -p`, on the first message). A plugin that fails is skipped; `/plugins` shows each plugin and the error of any that failed.
- `nanocode plugin <name> [args]` runs a plugin's `@cli` command (here `nanocode plugin hello`).
- Every hook in `nanokit.EVENTS` is available to `@on`, except `startup` (plugins load during it).
- Files whose name starts with `_` are skipped, so helpers can live next to plugins.

## Trusting project plugins

A project's plugins are code from whoever wrote the repository, so nanocode asks before running them: when you open a project that has some, a dialog asks whether to trust and load them. Your answer is remembered by each file's hash (`trusted_plugins` in the config): an unchanged plugin loads without asking, and a changed one asks again. If you said no, `/plugins trust` loads them later.

## Panels in the web app

A plugin can add a panel to the web app's sidebar, and the functions its page calls:

```python
from nanokit import web_panel, web_api

@web_panel("weather", "Weather", "Today's weather", icon="globe")
def page():                                    # called each time it opens (may be async)
    return """<html><head></head><body><b id="t">…</b><script>
      nanocode.call("forecast", {city: "Zagreb"}).then(r => document.getElementById("t").textContent = r.text);
    </script></body></html>"""

@web_api("forecast")
async def forecast(data):                      # what nanocode.call("forecast", data) returns (JSON)
    return {"text": "Sunny in " + data["city"]}
```

- The page runs sandboxed, like the apps on Home: it reaches nothing but `nanocode.call(name, data)` (your `@web_api` functions, which run in nanocode with your permissions) and `nanocode.ask(text)` (puts text in the message box). Scripts and styles go inline, or come from https CDNs.
- `icon` is one of the page's icons (`globe`, `chart`, `file`, `bot`, …); an unknown one shows as a puzzle piece.
- People you invited as editors can open panels and use their calls; viewers can open them, but their calls are refused.

## The Plugins panel

The web app's **Plugins** panel lists every plugin with what it added (commands, tools, panels, calls) or the error it failed with. **Turn off** takes its panels and calls away at once, and its commands and tools after a restart (`"disabled_plugins"` in the config); **Turn on** loads it again. **Trust this project's plugins** shows when the project has some waiting. **Make a plugin** asks the model to write one. Under `nanocode serve`, plugins load when the server starts.
