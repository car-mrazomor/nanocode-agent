import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from nanokit import notes  # noqa: E402
from test_api import request, with_server  # noqa: E402


def test_notes_are_made_changed_ticked_and_deleted_over_the_api(sandbox):
    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/notes", {"title": "Shopping", "content": "- [ ] milk\n- [ ] eggs",
                                                                    "color": "yellow"})
        assert status == 200, body
        shop = json.loads(body)
        assert shop["total"] == 2 and shop["done"] == 0 and [i["text"] for i in shop["items"]] == ["milk", "eggs"]
        idea = json.loads((await request(port, "POST", "/v1/notes", {"title": "Idea", "content": "a robot icon"}))[2])
        assert (await request(port, "POST", "/v1/notes", {"title": " ", "content": ""}))[0] == 400
        assert (await request(port, "POST", "/v1/notes", {"title": "x", "color": "pink"}))[0] == 400
        # newest first; a pinned note on top
        listed = [n["title"] for n in json.loads((await request(port, "GET", "/v1/notes"))[2])["data"]]
        assert listed == ["Idea", "Shopping"]
        await request(port, "PUT", f"/v1/notes/{shop['id']}", {"pinned": True})
        assert [n["title"] for n in json.loads((await request(port, "GET", "/v1/notes"))[2])["data"]] == ["Shopping", "Idea"]
        # tick an item: the body's "- [ ]" becomes "- [x]"
        status, _, body = await request(port, "POST", f"/v1/notes/{shop['id']}/toggle", {"index": 1, "done": True})
        assert status == 200 and json.loads(body)["content"] == "- [ ] milk\n- [x] eggs" and json.loads(body)["done"] == 1
        assert (await request(port, "POST", f"/v1/notes/{shop['id']}/toggle", {"index": 7}))[0] == 400
        # a change made on an older copy is refused: someone (another tab, the model) changed it since
        old = idea["updated_at"]
        assert (await request(port, "PUT", f"/v1/notes/{idea['id']}", {"content": "newer", "base_updated_at": old}))[0] == 200
        status, _, body = await request(port, "PUT", f"/v1/notes/{idea['id']}", {"content": "stale", "base_updated_at": old})
        assert status == 409 and "changed elsewhere" in body
        # archive, then the archive alone; delete
        await request(port, "PUT", f"/v1/notes/{idea['id']}", {"archived": True})
        assert [n["title"] for n in json.loads((await request(port, "GET", "/v1/notes?archived=1"))[2])["data"]] == ["Idea"]
        assert (await request(port, "DELETE", f"/v1/notes/{idea['id']}"))[0] == 200
        assert (await request(port, "GET", f"/v1/notes/{idea['id']}"))[0] == 404
        assert json.loads(notes.notes_file().read_text())["notes"][0]["title"] == "Shopping"
    with_server(test)


def test_a_repeating_reminder_moves_on_when_it_goes_off(sandbox):
    from datetime import datetime, timezone
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    assert notes.next_due("2026-12-04T09:00:00+00:00", "daily", now) == "2026-12-05T09:00:00+00:00"
    assert notes.next_due("2026-12-04T09:00:00+00:00", "weekdays", now) == "2026-12-07T09:00:00+00:00"   # Fri -> Mon
    assert notes.next_due("2026-12-04T09:00:00+00:00", "weekly", now) == "2026-12-11T09:00:00+00:00"
    assert notes.next_due("2026-01-31T09:00:00+00:00", "monthly", now) == "2026-12-31T09:00:00+00:00"
    assert notes.next_due("2025-02-28T09:00:00+00:00", "yearly", now) == "2027-02-28T09:00:00+00:00"
    assert notes.next_due("2026-12-04T09:00:00+00:00", "none", now) is None
    once = notes.create({"title": "call mum", "due_date": "2026-12-04T09:00:00+00:00"})
    daily = notes.create({"title": "stretch", "due_date": "2020-01-01T08:00:00+00:00", "repeat": "daily"})
    assert notes.reminder_fired(once["id"])["due_date"] == once["due_date"]          # once: stays, shown as past
    moved = notes.reminder_fired(daily["id"])["due_date"]
    assert moved > datetime.now(timezone.utc).isoformat()[:10] and moved.endswith("08:00:00+00:00")
    assert notes.clean({"repeat": "daily"})["repeat"] == "none"                       # no reminder, no repeat


def test_the_model_uses_the_notes_tool(sandbox):
    run = lambda **a: asyncio.run(nc.TOOLS["notes"]["fn"](a))   # noqa: E731
    assert run(action="list") == "no notes yet"
    assert "added" in run(action="add", title="Shopping list", content="- [ ] milk")
    assert "- [ ] bread" in run(action="append", note="shopping", content="- [ ] bread")   # by title, any case
    out = run(action="check", note="Shopping list", item="bread")
    assert "- [x] bread" in out and "1. [x] bread" in out
    assert "0. [ ] milk" in run(action="read", note="shopping list")
    assert "1/2 done" in run(action="list")
    assert "milk" in run(action="search", query="milk")
    try:
        run(action="read", note="nope")
        raise AssertionError("expected an error")
    except nc.ToolError as e:
        assert "no note" in str(e)
    assert "notes" in nc.READ_ONLY_TOOLS


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40


def test_pictures_versions_and_shared_links(sandbox, monkeypatch):
    import base64
    monkeypatch.setattr(notes, "VERSION_GAP", 300)

    async def test(port, api):
        # a picture (or a drawing) goes with a note; anything else is refused
        status, _, body = await request(port, "POST", "/v1/notes/files", {"data": "data:image/png;base64," + base64.b64encode(PNG).decode()})
        assert status == 200, body
        pic = json.loads(body)["name"]
        assert (await request(port, "POST", "/v1/notes/files", {"data": base64.b64encode(b"<script>").decode()}))[0] == 400
        note = json.loads((await request(port, "POST", "/v1/notes", {"title": "Trip", "content": "- [ ] tickets", "images": [pic]}))[2])
        assert note["images"] == [pic]
        status, headers, data = await request(port, "GET", f"/v1/notes/files/{pic}", as_bytes=True)
        assert status == 200 and data == PNG and headers["content-type"] == "image/png"
        assert (await request(port, "GET", "/v1/notes/files/../notes.json"))[0] == 404
        assert (await request(port, "POST", "/v1/notes", {"title": "x", "images": ["0123456789abcdef0123.png"]}))[0] == 400
        # versions: a burst of typing is one; the model's change is its own; restore puts one back
        for text in ("- [ ] tickets\n- [ ] hotel", "- [ ] tickets\n- [ ] hotel\n- [ ] car"):
            await request(port, "PUT", f"/v1/notes/{note['id']}", {"content": text})
        await asyncio.to_thread(notes.update, note["id"], {"content": "- [x] tickets"}, None, "model")
        listed = json.loads((await request(port, "GET", f"/v1/notes/{note['id']}/versions"))[2])["data"]
        assert [v["source"] for v in listed] == ["model", "you"] and listed[1]["preview"] == "- [ ] tickets"
        status, _, body = await request(port, "POST", f"/v1/notes/{note['id']}/versions/{listed[1]['id']}/restore", {})
        assert status == 200 and json.loads(body)["content"] == "- [ ] tickets" and json.loads(body)["versions"] == 3
        # removing the picture deletes its file only once no version has it either
        await request(port, "PUT", f"/v1/notes/{note['id']}", {"images": []})
        assert notes.file_path(pic) is not None                 # an earlier version still shows it
        # a link to view: the note and its picture, no key; no changes
        status, _, body = await request(port, "POST", f"/v1/notes/{note['id']}/share", {"mode": "view"})
        token = json.loads(body)["share"]["token"]
        assert status == 200 and len(token) >= 30
        status, headers, page = await request(port, "GET", f"/n/{token}", key=None)
        assert status == 200 and "Shared note" in page and "default-src 'none'" in headers["content-security-policy"]
        shared = json.loads((await request(port, "GET", f"/n/{token}/data", key=None))[2])
        assert shared["title"] == "Trip" and "share" not in shared and "versions" not in shared and shared["mode"] == "view"
        assert (await request(port, "PUT", f"/n/{token}", {"content": "hacked"}, key=None))[0] == 403
        assert (await request(port, "POST", f"/n/{token}/toggle", {"index": 0}, key=None))[0] == 403
        assert (await request(port, "GET", "/v1/notes", key=None))[0] == 401      # the link opens nothing else
        other = json.loads((await request(port, "POST", "/v1/notes/files", {"data": base64.b64encode(PNG + b"2").decode()}))[2])["name"]
        assert (await request(port, "GET", f"/n/{token}/files/{other}", key=None))[0] == 404   # not this note's
        # a link to edit
        await request(port, "POST", f"/v1/notes/{note['id']}/share", {"mode": "edit"})
        assert json.loads((await request(port, "GET", f"/n/{token}/data", key=None))[2])["mode"] == "edit"   # same link
        status, _, body = await request(port, "POST", f"/n/{token}/toggle", {"index": 0, "done": True}, key=None)
        assert status == 200 and json.loads(body)["content"] == "- [x] tickets"
        status, _, body = await request(port, "PUT", f"/n/{token}", {"content": "- [x] tickets\n- [ ] passport"}, key=None)
        assert status == 200
        assert json.loads((await request(port, "GET", f"/v1/notes/{note['id']}/versions"))[2])["data"][0]["source"] == "shared link"
        # turned off: the link is dead
        await request(port, "DELETE", f"/v1/notes/{note['id']}/share")
        assert (await request(port, "GET", f"/n/{token}/data", key=None))[0] == 404
        assert (await request(port, "GET", f"/n/{token}", key=None))[0] == 404
        assert (await request(port, "GET", "/n/short/data", key=None))[0] == 404
        # deleting the note removes the files nothing has any more
        assert (await request(port, "DELETE", f"/v1/notes/{note['id']}"))[0] == 200
        assert notes.file_path(pic) is None and notes.file_path(other) is None
    with_server(test)


def test_saving_over_someone_elses_change_keeps_theirs_as_a_version(sandbox):
    """Two of your tabs typing in one burst share one version, but a save made on top of the other's change (after a
    conflict) keeps that change in the history."""
    note = notes.create({"title": "t", "content": "one"})
    notes.update(note["id"], {"content": "two"})                       # tab 1
    notes.update(note["id"], {"content": "three"})                     # same burst: no new version
    assert [v["content"] for v in notes.load()[0]["versions"]] == ["one"]
    notes.update(note["id"], {"content": "mine"}, keep_version=True)   # tab 2, after its 409
    assert [v["content"] for v in notes.load()[0]["versions"]] == ["one", "three"]
