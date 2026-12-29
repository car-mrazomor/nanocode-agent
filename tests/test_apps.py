"""Apps on the Home screen (nanokit/apps.py): built by the model, versions, their own data."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from nanokit import apps  # noqa: E402


def tool(**args):
    return asyncio.run(apps.tool_app(args))


def test_the_model_builds_and_changes_an_app(sandbox):
    assert tool(action="list") == "No apps yet."
    said = tool(action="create", name="Habits", html="<html><head></head><body>v1</body></html>", icon="✅", description="daily habits")
    app_id = said.split("(")[1].split(")")[0]
    m = apps.meta(app_id)
    assert (m["name"], m["icon"], m["versions"][-1]["n"]) == ("Habits", "✅", 1) and m["color"] in apps.COLORS
    tool(action="update", id=app_id, html="<html><head></head><body>v2</body></html>", note="streaks")
    tool(action="update", id=app_id, name="My habits")
    m = apps.meta(app_id)
    assert m["name"] == "My habits" and [v["n"] for v in m["versions"]] == [1, 2] and "v2" in tool(action="read", id=app_id)
    apps.go_back(app_id, 1)
    assert "v1" in apps.source(app_id) and apps.meta(app_id)["versions"][-1]["note"] == "back to version 1"
    page = apps.page(app_id, apps.token(app_id))
    assert "nanocode={storage" in page and page.index("<script>") < page.index("v1")
    assert apps.page(app_id, "nope") is None
    with pytest.raises(nc.ToolError, match="no app"):
        tool(action="update", id="a_0000000000", html="x")


def test_an_app_keeps_its_data(sandbox):
    m = apps.save("<p>hi</p>", "Counter")
    assert apps.store(m["id"], "get", "n") is None
    apps.store(m["id"], "set", "n", 3)
    apps.store(m["id"], "set", "list", [1, {"a": 2}])
    assert apps.store(m["id"], "all") == {"n": 3, "list": [1, {"a": 2}]}
    apps.store(m["id"], "remove", "n")
    assert apps.data(m["id"]) == {"list": [1, {"a": 2}]} and '"list"' in tool(action="data", id=m["id"])
    other = apps.save("<p>two</p>", "Two")
    assert [a["id"] for a in apps.listing()] == [m["id"], other["id"]]
    apps.set_order([other["id"], m["id"]])
    assert [a["id"] for a in apps.listing()] == [other["id"], m["id"]]
    apps.remove(m["id"])
    assert [a["id"] for a in apps.listing()] == [other["id"]]
