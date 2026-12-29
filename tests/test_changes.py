"""The Changes pane's diff (nanokit/changes.py): files, hunks and line numbers from git."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nanokit import changes  # noqa: E402


def git(*args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


def test_not_a_repository(sandbox):
    with pytest.raises(changes.ChangesError, match="isn't a git repository"):
        changes.changes()


def test_the_changes_since_the_last_commit_and_since_a_branch(sandbox):
    git("init", "-q", "-b", "main")
    Path("app.py").write_text("a = 1\nb = 2\nc = 3\n")
    Path("old.txt").write_text("bye\n")
    Path("logo.bin").write_bytes(b"\0\1\2")
    git("add", "-A"); git("commit", "-qm", "first")
    git("checkout", "-qb", "feature")
    Path("app.py").write_text("a = 1\nb = 20\nc = 3\nd = 4\n")
    Path("old.txt").unlink()
    Path("new.md").write_text("# new\nhello\n")
    Path(".nanocode").mkdir(); Path(".nanocode/x.json").write_text("{}")
    got = changes.changes()
    files = {f["path"]: f for f in got["files"]}
    assert set(files) == {"app.py", "old.txt", "new.md"} and got["branch"] == "feature"
    app = files["app.py"]
    assert (app["status"], app["additions"], app["deletions"]) == ("modified", 2, 1)
    lines = app["hunks"][0]["lines"]
    assert {"t": "-", "old": 2, "new": None, "text": "b = 2"} in lines and {"t": "+", "old": None, "new": 2, "text": "b = 20"} in lines
    assert {"t": "+", "old": None, "new": 4, "text": "d = 4"} in lines
    assert files["old.txt"]["status"] == "deleted" and files["new.md"]["untracked"] and files["new.md"]["additions"] == 2
    assert "main" in got["branches"] and (got["additions"], got["deletions"]) == (4, 2)
    git("add", "-A"); git("commit", "-qm", "second")
    assert changes.changes()["files"] == []
    since = {f["path"] for f in changes.changes("main")["files"]}
    assert since == {"app.py", "old.txt", "new.md"}
    with pytest.raises(changes.ChangesError):
        changes.changes("--output=x")
    with pytest.raises(changes.ChangesError, match="shares history"):
        changes.changes("nope")


def test_a_renamed_file(sandbox):
    git("init", "-q")
    Path("a.txt").write_text("one\ntwo\nthree\nfour\n")
    git("add", "-A"); git("commit", "-qm", "first")
    git("mv", "a.txt", "b.txt")
    (f,) = changes.changes()["files"]
    assert (f["status"], f["old_path"], f["path"]) == ("renamed", "a.txt", "b.txt")
