"""The vault (nanokit/vault.py): secrets the model's commands use as $NAME, never shown to the model."""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from nanokit import vault  # noqa: E402


@pytest.fixture
def file_vault(sandbox, monkeypatch):
    monkeypatch.setenv("NANOCODE_VAULT", "file")           # never the real keychain in tests
    vault._cache.clear()
    yield
    vault._cache.clear()


def test_a_secret_is_used_but_never_seen(file_vault):
    vault.put("api_token", "s3cr3t-value-123", "the test API")
    listed = vault.listing()
    assert listed[0]["name"] == "API_TOKEN" and listed[0]["note"] == "the test API" and "s3cr3t" not in json.dumps(listed)
    assert (nc.home_dir() / "vault.json").stat().st_mode & 0o777 == 0o600 or os.name == "nt"
    assert "$API_TOKEN: the test API" in nc.build_system_prompt()
    nc.st.auto_approve = True
    command = ('echo "token is $API_TOKEN"; echo ${#API_TOKEN}' if os.name != "nt" else   # Windows: whatever the shell
               f'"{sys.executable}" -c "import os; t = os.environ[\'API_TOKEN\']; print(\'token is \' + t); print(len(t))"')
    text, is_error = asyncio.run(nc.run_tool("bash", {"command": command}))
    assert "token is [secret API_TOKEN]" in text and "16" in text and "s3cr3t" not in text
    vault.remove("API_TOKEN")
    assert vault.listing() == [] and "Secrets" not in nc.build_system_prompt()
    command = 'echo "[$API_TOKEN]"' if os.name != "nt" else \
        f'"{sys.executable}" -c "import os; print(\'[\' + os.environ.get(\'API_TOKEN\', \'\') + \']\')"'
    text, _ = asyncio.run(nc.run_tool("bash", {"command": command}))
    assert "[]" in text


def test_names_the_system_uses_are_refused(file_vault):
    for bad in ("PATH", "1ABC", "has space", "NANOCODE_KEY", ""):
        with pytest.raises(vault.VaultError):
            vault.put(bad, "x")
    with pytest.raises(vault.VaultError):
        vault.put("GOOD", "")
    with pytest.raises(KeyError):
        vault.remove("NOPE")
