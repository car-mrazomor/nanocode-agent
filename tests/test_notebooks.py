import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from nanokit import notebooks as nb  # noqa: E402
from test_api import request, with_server  # noqa: E402


def test_notebook_files_and_the_html_that_outputs_may_have(sandbox):
    nb.create("Analysis", "print('hello')\n#---\nx = 1")
    time.sleep(0.01); nb.create("second")                   # saved later: listed first
    assert [n["name"] for n in nb.list_all()] == ["second", "Analysis"]
    cells = nb.load("Analysis")["cells"]
    assert [c["cell_type"] for c in cells] == ["markdown", "code", "code"] and "".join(cells[1]["source"]) == "print('hello')"
    # standard nbformat 4, as Jupyter writes it
    data = json.loads(nb.path_of("Analysis").read_text())
    assert data["nbformat"] == 4 and data["cells"][1]["source"] == ["print('hello')"]      # nbformat: no newline after the last line
    assert data["cells"][0]["source"] == ["# Analysis"]
    assert nc.project_dir() in nb.path_of("Analysis").parents and nb.dir_path().name == "notebooks"
    # names are checked: no paths, nothing hidden
    for bad in ("../x", "a/b", ".hidden", "", "a\\b:stream"):
        with pytest.raises(nb.NotebookError):
            nb.create(bad)
    with pytest.raises(nb.Conflict):                    # exists already
        nb.create("Analysis")
    assert nb.rename("second", "third") == "third.ipynb" and not nb.path_of("second").exists()
    nb.delete("third")
    with pytest.raises(nb.NotebookError):
        nb.load("third")
    # a save on an old copy is refused
    old = nb.load("Analysis")
    nb.save("Analysis", nb.normalize({"cells": [nb.new_cell("code", "changed")]}))
    with pytest.raises(nb.Conflict):
        nb.save("Analysis", old, expected_mtime=old and nb.file_time(nb.path_of("Analysis")) - 5)
    # what a kernel may show as HTML: tables, styles and figures stay; scripts, handlers, network don't
    clean = nb.sanitize_html('<table class="dataframe"><tr><td style="color: red" onclick="evil()">1</td></tr></table>'
                             '<script>evil()</script><img src="https://x.test/p.png" onerror="evil()">'
                             '<svg viewBox="0 0 4 4"><clipPath id="c"/><linearGradient id="g"/><script>x</script></svg>'
                             '<style>td { background: url(https://x.test) }</style><style>td { color: red }</style>'
                             '<a href="javascript:x()">y</a><img src="data:image/png;base64,AA==">')
    assert "color: red" in clean and "viewBox" in clean and "clipPath" in clean and "linearGradient" in clean
    assert "onclick" not in clean and "<script" not in clean and "x.test" not in clean and "javascript:" not in clean
    assert clean.count("<style>") == 1 and "data:image/png;base64,AA==" in clean


def test_a_notebook_runs_on_a_real_jupyter_kernel(sandbox, tmp_path):
    pytest.importorskip("jupyter_client")
    pytest.importorskip("ipykernel")

    async def test():
        nb.create("real", "x = 20\nprint('computed')\nx + 22")
        nbd = nb.load("real")
        nbd["cells"].append(nb.new_cell("code", "x * 2 + 44"))         # variables stay between cells (84)
        nbd["cells"].append(nb.new_cell("code", "1 / 0"))              # an error: reported, the kernel lives
        nbd["cells"].append(nb.new_cell("code", "import time\ntime.sleep(30)"))   # to interrupt
        nbd["cells"].append(nb.new_cell("code", "x"))                  # nothing after a restart
        nbd["cells"].append(nb.new_cell("code", "import pandas"))
        nb.save("real", nbd)
        try:
            run, _ = await nb.run_cell("real", 1)
            outs = await nb.collect(run)
            assert run.count == 1 and outs == [{"output_type": "stream", "name": "stdout", "text": "computed\n"},
                                               {"output_type": "result", "text": "42", "html": None, "image": None, "svg": None, "json": None}]
            nb.persist_outputs("real", 1, run)                   # the file keeps what Jupyter itself would save
            raw = json.loads(nb.path_of("real").read_text())["cells"][1]
            assert raw["execution_count"] == 1 and raw["outputs"] == [
                {"output_type": "stream", "name": "stdout", "text": "computed\n"},
                {"output_type": "execute_result", "execution_count": 1, "data": {"text/plain": "42"}, "metadata": {}}], raw
            assert nb.page_outputs(raw["outputs"]) == outs              # and the page sees it as it saw it live
            run2, _ = await nb.run_cell("real", 2)
            assert [o["text"] for o in await nb.collect(run2) if o["output_type"] == "result"] == ["84"]
            run3, _ = await nb.run_cell("real", 3)
            outs3 = await nb.collect(run3)
            assert outs3[0]["output_type"] == "error" and outs3[0]["ename"] == "ZeroDivisionError" and "division by zero" in outs3[0]["evalue"]
            assert nb.kernel("real").info()["state"] == "idle"
            # interrupt a cell that's asleep
            run4, _ = await nb.run_cell("real", 4)
            await asyncio.sleep(1.5)
            await nb.kernel("real").interrupt()
            outs4 = await nb.collect(run4)
            assert outs4 and outs4[0]["output_type"] == "error" and outs4[0]["ename"] == "KeyboardInterrupt"
            # a restart forgets, and the kernel is a new one
            await nb.kernel("real").restart()
            run5, _ = await nb.run_cell("real", 5)
            outs5 = await nb.collect(run5)
            assert outs5[0]["output_type"] == "error" and "x" in outs5[0]["evalue"] and "not defined" in outs5[0]["evalue"]
            # rich outputs are kept: a picture as a data: URL, HTML cleaned of scripts
            nbd = nb.load("real")                                   # 0 markdown, 1-6 code: the last is pandas' import
            nbd["cells"].append(nb.new_cell("code", "import pandas as pd\npd.DataFrame({'a': [1, 2]})"))
            nbd["cells"].append(nb.new_cell("code", "from IPython.display import HTML, display\n"
                                                   "display(HTML('<table><tr><td style=\"color:red\">1</td></tr></table>"
                                                   "<script>evil()</script><img src=\"https://x.test/p.png\">'))"))
            nbd["cells"].append(nb.new_cell("code", "import matplotlib.pyplot as plt\nplt.plot([1, 2, 3])"))   # shown, as in Jupyter
            nbd["cells"].append(nb.new_cell("code", "import sys, time\nfor i in range(3):\n    print(i, flush=True); time.sleep(0.3)\n"
                                                   "print('oops', file=sys.stderr)"))
            nb.save("real", nbd)
            run10, _ = await nb.run_cell("real", 10)                # every print comes, as it's printed
            chunks = []
            while (item := await run10.queue.get()) is not None:
                chunks.append(item)
            assert len([c for c in chunks if c["name"] == "stdout"]) >= 2, chunks
            assert "".join(c["text"] for c in chunks if c["name"] == "stdout") == "0\n1\n2\n"
            assert run10.outputs == [{"output_type": "stream", "name": "stdout", "text": "0\n1\n2\n"},
                                     {"output_type": "stream", "name": "stderr", "text": "oops\n"}]
            run7, _ = await nb.run_cell("real", 7)                 # a DataFrame: an HTML table
            outs7 = await nb.collect(run7)
            run8, _ = await nb.run_cell("real", 8)
            html_out = next((o["html"] for o in await nb.collect(run8) if o.get("html")), "")
            assert "<td" in html_out and "color:red" in html_out and "<script" not in html_out and "x.test" not in html_out
            run9, _ = await nb.run_cell("real", 9)                 # a picture: a plot shows under its cell, as in Jupyter
            outs9 = await nb.collect(run9)
            has_mpl = not any(o["output_type"] == "error" and "No module named 'matplotlib'" in o["evalue"] for o in outs9)
            assert has_mpl or "No module named" in " ".join(o.get("evalue", "") for o in outs9), outs9   # only where it's installed
            if has_mpl:
                assert outs9[-1]["output_type"] == "display" and outs9[-1]["image"].startswith("data:image/png;base64,"), outs9
                assert outs9[0]["output_type"] == "result" and outs9[0]["image"] is None     # the lines it returns: text
                nb.persist_outputs("real", 9, run9)
                saved = nb.load("real")["cells"][9]
                assert saved["outputs"][-1]["output_type"] == "display_data" and "image/png" in saved["outputs"][-1]["data"]
                assert nb.page_outputs(saved["outputs"])[-1]["image"].startswith("data:image/png;base64,")
            for i, r in ((7, run7), (10, run10), (3, run3), (4, run4)):
                nb.persist_outputs("real", i, r)
            try:                                                    # Jupyter's own check of the file, where it's installed
                import nbformat
            except ImportError:
                pass
            else:
                nbformat.validate(nbformat.read(str(nb.path_of("real")), as_version=4))
            if not any(o["output_type"] == "error" and "No module named 'pandas'" in o["evalue"] for o in outs7):   # only where it's installed
                table = next(o["html"] for o in outs7 if o.get("html"))
                assert "dataframe" in table and "<script" not in table
        finally:
            await nb.shutdown_all()
    asyncio.run(test())


def test_the_notebook_api_and_the_models_tool(sandbox):
    pytest.importorskip("jupyter_client")
    pytest.importorskip("ipykernel")

    async def test(port, api):
        nc.st.auto_approve = True
        listed = json.loads((await request(port, "GET", "/v1/notebooks"))[2])
        assert listed["data"] == []
        status, _, body = await request(port, "POST", "/v1/notebooks", {"name": "Charts", "source": "y = 5\ny + 1"})
        assert status == 200, body
        view = json.loads((await request(port, "GET", "/v1/notebooks/Charts"))[2])
        assert [c["cell_type"] for c in view["cells"]] == ["markdown", "code"] and view["kernel"]["state"] == "off"
        assert view["python"]["ipykernel"] and view["jupyter_client"]
        assert (await request(port, "POST", "/v1/notebooks", {"name": "../escape"}))[0] == 400
        assert (await request(port, "POST", "/v1/notebooks", {"name": "Charts"}))[0] == 409
        assert (await request(port, "GET", "/v1/notebooks/none"))[0] == 400
        # saving: an unchanged cell keeps its outputs, a changed one loses them
        cells = view["cells"]
        await request(port, "PUT", "/v1/notebooks/Charts", {"cells": cells, "mtime": view["mtime"] - 5})
        status, _, body = await request(port, "PUT", "/v1/notebooks/Charts", {"cells": [{"cell_type": "code", "source": "y = 5\ny + 1", "id": cells[1]["id"]},
                                                                                          {"cell_type": "markdown", "source": "# text"}]})
        assert status == 200 and len(json.loads(body)["cells"]) == 2
        # a run is an event stream
        status, headers, text = await request(port, "POST", "/v1/notebooks/Charts/run", {})   # read until the stream ends
        assert status == 200 and headers["content-type"].startswith("text/event-stream"), text
        kinds = [line[7:] for line in text.splitlines() if line.startswith("event: ")]
        assert kinds[0] == "run.started" and "cell.started" in kinds and "cell.done" in kinds and kinds[-1] == "run.completed"
        done = json.loads(next(line[6:] for line in text.splitlines() if line.startswith("data: ") and '"cell.done"' in line))
        assert done["index"] == 0 and done["execution_count"] == 1 and done["outputs"][-1]["text"] == "6"
        assert json.loads((await request(port, "GET", "/v1/notebooks/Charts"))[2])["kernel"]["state"] == "idle"
        saved = nb.load("Charts")["cells"][0]
        assert saved["execution_count"] == 1 and saved["outputs"][-1]["data"]["text/plain"] == "6"    # the file has the output (as nbformat)
        assert await nb.reap_idle(time.monotonic() + 10 ** 6) == ["Charts"]     # unused for long: shut down
        status, _, text = await request(port, "POST", "/v1/notebooks/Charts/run", {"cells": [0]})
        started = json.loads(next(line[6:] for line in text.splitlines() if line.startswith("data: ") and "run.started" in line))
        assert "shut down after 60 minutes unused" in started["note"], started
        status, _, view = await request(port, "POST", "/v1/notebooks/Charts/shutdown", {})
        assert status == 200 and json.loads(view)["kernel"]["state"] == "off" and "Charts.ipynb" not in nb.KERNELS
        assert (await request(port, "POST", "/v1/notebooks/Charts/restart", {}))[0] == 200
        assert (await request(port, "POST", "/v1/notebooks/Charts/interrupt", {}))[0] == 200
        # the model's tool
        async def run(**a):
            return await nc.TOOLS["notebook"]["fn"](a)
        assert "Charts.ipynb (2 cells)" in await run(action="list")
        shown = await run(action="read", notebook="Charts")
        assert "--- cell 0 [code #1] ---" in shown and "y + 1" in shown
        await run(action="create", notebook="Model made", source="2 + 2")
        assert ">>> 4" in await run(action="run", notebook="model made", all=True)
        edited = await run(action="edit", notebook="Model made", cells=[{"cell_type": "markdown", "source": "# Title"},
                                                                  {"cell_type": "code", "source": "7 * 6"}])
        assert "saved Model made.ipynb with 2 cells" in edited
        assert (await run(action="run", notebook="Model made", cells=[1])).endswith(">>> 42")
        assert "isn't a code cell" in str(await _error(run, action="run", notebook="Model made", cells=[0]))
        assert (await request(port, "POST", "/v1/notebooks/Model%20made/rename", {"name": "Renamed"}))[0] == 200
        assert [n["name"] for n in json.loads((await request(port, "GET", "/v1/notebooks"))[2])["data"]] == ["Renamed", "Charts"]
        await run(action="delete", notebook="Renamed")
        assert [n["name"] for n in json.loads((await request(port, "GET", "/v1/notebooks"))[2])["data"]] == ["Charts"]
        # read-only: look, don't touch
        nc.st.auto_approve = False
        assert (await request(port, "POST", "/v1/notebooks", {"name": "x"}))[0] == 400
        assert (await request(port, "GET", "/v1/notebooks/Charts"))[0] == 200
        await nb.shutdown_all()
    with_server(test)


async def _error(fn, **kwargs):
    try:
        await fn(**kwargs)
    except nc.ToolError as e:
        return e
    raise AssertionError("expected an error")


def test_only_a_python_nanocode_found_can_be_chosen(sandbox):
    venv = nc.project_dir().parent / ".venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").write_text("#!/bin/sh\n")
    assert nb.choose_python(str(venv / "python")) == str(venv / "python")
    assert nb.python_for() == (venv / "python", "project")
    for bad in ("/bin/sh", "/tmp/evil", str(venv / "pip")):
        with pytest.raises(nb.NotebookError):
            nb.choose_python(bad)
    assert nb.choose_python("nanocode") == "nanocode" and nb.python_for()[1] == "nanocode"


def test_a_notebook_runs_in_the_project_folder(sandbox):
    pytest.importorskip("jupyter_client")
    pytest.importorskip("ipykernel")
    (sandbox / "data.csv").write_text("a,b\n1,2\n")

    async def test():
        nb.create("where", "import os\nprint(os.getcwd())\nprint(open('data.csv').read().splitlines()[1])")
        try:
            run, _ = await nb.run_cell("where", 1)
            text = "".join(o.get("text", "") for o in await nb.collect(run))
            assert text.splitlines() == [str(sandbox.resolve()), "1,2"], text
        finally:
            await nb.shutdown_all()
    asyncio.run(test())


def test_setup_installs_into_a_listed_python_only(sandbox, monkeypatch):
    installed = []

    async def fake_pip(python, package):
        installed.append((str(python), package))
        return True, "ok"
    monkeypatch.setattr(nb, "pip", fake_pip)
    monkeypatch.setattr(nb, "has_jupyter_client", lambda: False)
    monkeypatch.setattr(nb, "probe", lambda python, timeout=20: ((str(python), "ipykernel") in installed, "3.12.1"))   # there once installed
    venv = nc.project_dir().parent / ".venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").write_text("#!/bin/sh\n")

    out = asyncio.run(nb.setup())                                  # no Python named: the notebooks' own (the project's venv)
    assert out["python"] == str(venv / "python") and installed == [(sys.executable, "jupyter_client"), (str(venv / "python"), "ipykernel")]
    installed.clear()
    asyncio.run(nb.setup("nanocode"))
    assert installed[-1] == (sys.executable, "ipykernel")
    with pytest.raises(nb.NotebookError):
        asyncio.run(nb.setup("/bin/sh"))


def test_a_kernel_unused_for_a_while_is_shut_down(sandbox):
    pytest.importorskip("jupyter_client")
    pytest.importorskip("ipykernel")

    async def test():
        nb.create("idle", "import time\nv = 7")
        nb.create("busy", "import time\ntime.sleep(3)")
        try:
            run, _ = await nb.run_cell("idle", 1)
            await nb.collect(run)
            k = nb.KERNELS["idle.ipynb"]
            assert nb._reaper is not None and not nb._reaper.done()      # the check runs while kernels do
            assert await nb.reap_idle() == []                             # just used: kept
            nc.st.config["notebooks"] = {"idle_minutes": 0}               # 0: never
            assert await nb.reap_idle(time.monotonic() + 10 ** 6) == []
            nc.st.config["notebooks"] = {"idle_minutes": 5}
            busy, _ = await nb.run_cell("busy", 1)                        # running: never stopped, however long ago it began
            await asyncio.sleep(1)
            assert await nb.reap_idle(time.monotonic() + 301) == ["idle"]
            assert "idle.ipynb" not in nb.KERNELS and k.km is None and "busy.ipynb" in nb.KERNELS
            await nb.collect(busy)
            # the next run gets a new kernel, and is told once that the old one's variables are gone
            out = await nc.TOOLS["notebook"]["fn"]({"action": "run", "notebook": "idle", "cells": [1]})
            assert out.startswith("[its kernel was shut down after 5 minutes unused") and "variables from before are gone" in out
            assert nb.stopped_note("idle") is None
            assert "kernel was shut down" not in await nc.TOOLS["notebook"]["fn"]({"action": "run", "notebook": "idle", "cells": [1]})
        finally:
            nc.st.config.pop("notebooks", None)
            await nb.shutdown_all()
    nc.st.auto_approve = True
    asyncio.run(test())
