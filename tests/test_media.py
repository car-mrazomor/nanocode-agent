"""image_generate and classify (nanokit/media.py), with the model's answers mocked."""
import asyncio
import base64
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from nanokit import media  # noqa: E402
from test_nanocode import mock_http, sse  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def test_a_picture_through_openrouter(sandbox, monkeypatch):
    nc.st.backend, nc.st.openrouter_key, nc.st.provider = "api", "k", "openrouter"
    nc.st.session = {"id": "20260101-000000-eeee", "title": "x"}
    Path("ref.png").write_bytes(PNG)
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        if sent[-1]["model"] == "some/text-model":
            return httpx.Response(200, json={"choices": [{"message": {"content": "I can't draw"}}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "", "images": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(PNG).decode()}}]}}]})
    mock_http(monkeypatch, handler)
    said = asyncio.run(media.image_generate({"prompt": "A red fox, flat style", "images": ["ref.png"]}))
    assert sent[0]["model"] == media.OPENROUTER_IMAGE_MODEL and sent[0]["modalities"] == ["image", "text"]
    assert sent[0]["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    saved = next(Path(".nanocode/scratch/20260101-000000-eeee").glob("a-red-fox-flat-style-*.png"))
    assert saved.read_bytes() == PNG and "made a picture with google/gemini-2.5-flash-image" in said
    nc.st.config["images"] = {"model": "some/text-model"}
    with pytest.raises(nc.ToolError, match="answered without a picture: I can't draw"):
        asyncio.run(media.image_generate({"prompt": "x", "path": "out.png"}))


def test_no_picture_without_a_key(sandbox):
    nc.st.openrouter_key = None
    with pytest.raises(nc.ToolError, match="needs an OpenRouter key"):
        asyncio.run(media.image_generate({"prompt": "x"}))


def test_classify_in_parallel_batches(sandbox, monkeypatch):
    nc.st.backend, nc.st.model, nc.st.openrouter_key, nc.st.provider = "api", "m", "k", "openrouter"
    nc.st.session = {"id": "20260101-000000-ffff", "title": "x"}
    monkeypatch.setattr(media, "BATCH", 3)

    def handler(req):
        body = json.loads(req.content)
        listed = body["messages"][-1]["content"].split("\n")[1:]
        labels = ["good" if "love" in line else "bad" for line in listed]
        if "broken" in body["messages"][-1]["content"]:
            labels = labels[:-1]                                   # a batch the model got wrong
        return sse([{"choices": [{"delta": {"content": json.dumps(labels)}}]},
                    {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.001}}])
    mock_http(monkeypatch, handler)
    Path("reviews.csv").write_text("id,text\n1,I love it\n2,meh\n3,love love\n4,awful\n5,broken thing\n")
    out = asyncio.run(media.classify({"file": "reviews.csv", "column": "text", "labels": ["good", "bad"]}))
    assert "Labelled 5 items" in out and "- good: 2" in out and "- bad: 1" in out and "1 batch(es) failed" in out
    csv_file = next(Path(".nanocode/scratch/20260101-000000-ffff").glob("classified-*.csv"))
    rows = csv_file.read_text().splitlines()
    assert rows[0] == "item,label" and rows[1] == "I love it,good" and rows[5] == "broken thing,?"
    with pytest.raises(nc.ToolError, match="two labels"):
        asyncio.run(media.classify({"items": ["a"], "labels": ["x"]}))
