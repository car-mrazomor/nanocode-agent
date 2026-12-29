"""Documents you and the model write together (nanokit/documents.py)."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from nanokit import documents as docs  # noqa: E402


def tool(**args):
    return asyncio.run(docs.tool_document(args))


def test_revisions_conflicts_and_history(sandbox):
    d = docs.create("Plan", "# Plan\n\n- one\n")
    assert d["rev"] == 1 and docs.get(d["id"])["content"] == "# Plan\n\n- one\n"
    d2 = docs.update(d["id"], content="# Plan\n\n- one\n- two\n", base_rev=1)
    assert d2["rev"] == 2
    with pytest.raises(docs.Conflict) as e:
        docs.update(d["id"], content="mine", base_rev=1)        # written on an older revision
    assert e.value.doc["rev"] == 2 and "two" in e.value.doc["content"]
    docs.update(d["id"], content="by the model", by="nanocode")
    full = docs.get(d["id"], history=True)
    # the first text, then what you had before the model's change
    assert [(h["by"], h["content"]) for h in full["history"]] == [("you", "# Plan\n\n- one\n"),
                                                                   ("you", "# Plan\n\n- one\n- two\n")]
    assert full["by"] == "nanocode" and full["rev"] == 3
    assert docs.update(d["id"], content="by the model")["rev"] == 3     # nothing changed: no new revision
    [listed] = docs.listing()
    assert listed["title"] == "Plan" and listed["words"] == 3 and "content" not in listed
    docs.remove(d["id"])
    assert docs.listing() == [] and docs.get(d["id"]) is None


def test_the_model_reads_and_edits_them(sandbox):
    assert tool(action="list") == "No documents yet."
    made = tool(action="create", title="Spec", content="Colors: red\nSize: big\n")
    doc_id = made.split("(")[1].rstrip(")")
    assert "Size: big" in tool(action="read", doc="spec")                 # by its title too
    assert "revision 2" in tool(action="edit", doc=doc_id, old="red", new="blue")
    assert docs.get(doc_id)["content"] == "Colors: blue\nSize: big\n"
    with pytest.raises(nc.ToolError, match="isn't in the document"):
        tool(action="edit", doc=doc_id, old="green", new="x")
    tool(action="rename", doc=doc_id, title="The spec")
    assert docs.get(doc_id)["title"] == "The spec" and docs.get(doc_id)["by"] == "nanocode"
    with pytest.raises(nc.ToolError, match="no document"):
        tool(action="read", doc="nope")
