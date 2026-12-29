"""Whiteboards you and the model draw on (nanokit/canvas.py)."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from nanokit import canvas  # noqa: E402


def tool(**args):
    return asyncio.run(canvas.tool_canvas(args))


def test_the_model_draws_and_changes_a_board(sandbox):
    assert tool(action="list") == "No boards yet."
    made = tool(action="create", title="Flow", shapes=[
        {"id": "a", "type": "rect", "x": 0, "y": 0, "w": 180, "h": 80, "text": "Start"},
        {"id": "b", "type": "ellipse", "x": 300, "y": 0, "text": "End", "color": "green"},
        {"type": "arrow", "from": "a", "to": "b"}])
    board_id = made.split("(")[1].split(")")[0]
    text = tool(action="read", board="flow")
    assert "a · rect · at 0,0 · size 180x80: 'Start'" in text and "green" in text and "from a to b" in text
    tool(action="add", board=board_id, shapes=[{"id": "a", "type": "sticky", "x": 0, "y": 200, "text": "note"}])
    shapes = canvas.get(board_id)["shapes"]
    assert len(shapes) == 4 and shapes[-1]["id"] != "a" and shapes[-1]["w"] == 160     # a taken id gets a new one
    tool(action="update", board=board_id, shapes=[{"id": "a", "text": "Begin", "color": "nope"}])
    a = canvas.get(board_id)["shapes"][0]
    assert (a["text"], a["color"], a["w"]) == ("Begin", "default", 180)
    with pytest.raises(nc.ToolError, match="no shape"):
        tool(action="update", board=board_id, shapes=[{"id": "zzz", "x": 1}])
    with pytest.raises(nc.ToolError, match="type is one of"):
        tool(action="add", board=board_id, shapes=[{"type": "star"}])
    tool(action="remove", board=board_id, ids=["b"])
    board = canvas.get(board_id)
    assert [s["id"] for s in board["shapes"]][:1] == ["a"] and len(board["shapes"]) == 3
    assert board["by"] == "nanocode" and board["rev"] == 4


def test_a_change_on_an_older_revision_is_refused(sandbox):
    b = canvas.create("B")
    canvas.put(b["id"], [{"type": "rect"}], base_rev=1)
    with pytest.raises(canvas.Conflict):
        canvas.put(b["id"], [], base_rev=1)
    assert canvas.listing()[0]["shapes"] == 1
    canvas.remove(b["id"])
    assert canvas.listing() == []
