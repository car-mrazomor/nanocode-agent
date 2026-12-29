"""@ mentions (nanokit/mentions.py): what the web app suggests, and notes and chats put into a message."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from nanokit import mentions, notes  # noqa: E402


def test_suggestions_mix_files_notes_chats_and_agents(sandbox):
    Path("src").mkdir()
    Path("src/report.py").write_text("print(1)\n")
    Path("README.md").write_text("hi\n")
    note = notes.create({"title": "Report ideas", "content": "- [ ] charts"})
    nc.st.session = {"id": "20260101-000000-aaaa", "title": "Write the report", "created": 1}
    nc.st.messages = [{"role": "user", "content": "write the report"}, {"role": "assistant", "content": "Sure."}]
    nc.save_session()
    agents = Path(".nanocode/agents")
    agents.mkdir(parents=True)
    (agents / "reporter.md").write_text("---\ndescription: writes reports\n---\nYou write reports.\n")
    found = mentions.suggest("report")
    kinds = {f["kind"]: f for f in found}
    assert set(kinds) == {"file", "note", "chat", "agent"}
    assert kinds["file"]["insert"] == "@src/report.py" and kinds["note"]["insert"] == f"@note:{note['id']}"
    assert kinds["chat"]["insert"] == "@chat:20260101-000000-aaaa" and kinds["agent"]["insert"] == "@reporter"
    assert found[0]["kind"] == "agent"                      # an agent's name first, as it does something
    assert [f["label"] for f in mentions.suggest("readme")] == ["README.md"]
    assert mentions.suggest("") and all(f["kind"] != "nothing" for f in mentions.suggest(""))


def test_a_mentioned_note_and_chat_go_with_the_message(sandbox):
    note = notes.create({"title": "Shopping", "content": "- [ ] milk\n- [x] bread"})
    nc.st.session = {"id": "20260101-000000-bbbb", "title": "Old chat", "created": 1}
    nc.st.messages = [{"role": "user", "content": "the deadline is friday"}, {"role": "assistant", "content": "Noted."}]
    nc.save_session()
    text = nc.expand_mentions(f"see @note:{note['id']} and @chat:20260101-000000-bbbb and @chat:nope")
    assert text.startswith("see @note:")
    assert f'<note id="{note["id"]}">' in text and "milk" in text
    assert '<chat id="20260101-000000-bbbb" title="Old chat">' in text and "User: the deadline is friday" in text
    assert "Assistant: Noted." in text and text.count("<chat ") == 1
    assert json.loads(json.dumps(text))                     # plain text, nothing odd
