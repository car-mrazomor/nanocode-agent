"""Backups (nanokit/backups.py): nanocode's data in a zip, and put back."""
import asyncio
import json
import os
import sys
import time
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from nanokit import backups  # noqa: E402


def test_a_backup_holds_the_data_and_puts_it_back(sandbox):
    home, project = nc.home_dir(), nc.project_dir()
    home.mkdir(parents=True, exist_ok=True)
    (home / "memory.md").write_text("likes tea\n")
    (home / "venv").mkdir()
    (home / "venv" / "big.bin").write_bytes(b"x" * 1000)
    (home / "vault.json").write_text('{"T": "secret"}')
    nc.ensure_project_dir()
    (project / "documents").mkdir()
    (project / "documents" / "d_1.md").write_text("# plan\n")
    (project / "snapshots").mkdir()
    (project / "snapshots" / "objects").write_text("git stuff")
    made = backups.make("by hand")
    path = backups.folder() / made["name"]
    if os.name != "nt":                                # Windows has no owner-only mode bits
        assert path.stat().st_mode & 0o777 == 0o600
    names = zipfile.ZipFile(path).namelist()
    assert "home/memory.md" in names and "project/documents/d_1.md" in names and "backup.json" in names
    assert not any(n.startswith(("home/venv", "home/vault.json", "project/snapshots", "home/backups")) for n in names)
    (home / "memory.md").write_text("likes coffee\n")
    (project / "documents" / "d_1.md").unlink()
    done = backups.restore(made["name"])
    assert (home / "memory.md").read_text() == "likes tea\n" and (project / "documents" / "d_1.md").read_text() == "# plan\n"
    before = backups.folder() / done["backup_before"]
    assert "likes coffee" in zipfile.ZipFile(before).read("home/memory.md").decode()
    assert [b["note"] for b in backups.listing()][0].startswith("before putting back")
    with pytest.raises(KeyError):
        backups.restore("../../etc/passwd")


def test_old_ones_go_and_automatic_ones_come_when_due(sandbox, monkeypatch):
    nc.st.config["backups"] = {"every_hours": 24, "keep": 2}
    nc.home_dir().mkdir(parents=True, exist_ok=True)
    (nc.home_dir() / "memory.md").write_text("x\n")
    assert backups.due() and backups.auto() is not None and not backups.due()
    for i in range(3):
        monkeypatch.setattr(time, "strftime", lambda f, i=i: f"2026010{i}-000000")
        backups.make("by hand")
    assert len(backups.listing()) == 2
    nc.st.config["backups"] = {"every_hours": 0}
    assert not backups.due()


def test_the_backup_command(sandbox):
    nc.home_dir().mkdir(parents=True, exist_ok=True)
    asyncio.run(backups.cmd_backup(""))
    assert len(backups.listing()) == 1
    assert json.loads(zipfile.ZipFile(backups.folder() / backups.listing()[0]["name"]).read("backup.json"))["note"] == "by hand"
