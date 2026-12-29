"""Remote access (nanokit/remote.py): the sign-in password, device tokens, the limit on wrong passwords, and the
tunnels (a fake cloudflared and tailscale on the PATH)."""
import asyncio
import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nanokit import remote  # noqa: E402
from test_api import KEY, request, with_server  # noqa: E402

needs_sh = pytest.mark.skipif(os.name == "nt", reason="the fake tools are shell scripts")
PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1"


@pytest.fixture(autouse=True)
def fresh(sandbox):
    remote._failures.clear()
    remote._seen_saved.clear()
    yield


def fake_bin(tmp_path, monkeypatch, name, script):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    exe = bin_dir / name
    exe.write_text("#!/bin/sh\n" + script)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    return exe


def test_password_devices_and_signing_out():
    assert not remote.password_set()
    with pytest.raises(remote.RemoteError, match="password is off"):
        remote.login("whatever-long", PHONE, "1.2.3.4")
    with pytest.raises(remote.RemoteError, match="at least 10"):
        remote.set_password("short")
    remote.set_password("correct horse battery")
    assert remote.password_set()
    assert stat.S_IMODE(os.stat(remote.path()).st_mode) == 0o600 or os.name == "nt"
    assert "correct horse" not in remote.path().read_text()
    with pytest.raises(remote.RemoteError) as e:
        remote.login("wrong password!", PHONE, "1.2.3.4")
    assert e.value.status == 401
    signed = remote.login("correct horse battery", PHONE, "1.2.3.4")
    token, device = signed["token"], signed["device"]
    assert token.startswith("ncd_") and device["name"] == "Safari on iPhone" and "hash" not in device
    assert token not in remote.path().read_text()                     # only its hash is kept
    assert remote.device_for(token)["id"] == device["id"]
    assert remote.device_for("ncd_nope") is None and remote.device_for(KEY) is None
    other = remote.login("correct horse battery", "curl/8", "5.6.7.8")["token"]
    remote.sign_out(device["id"])
    assert remote.device_for(token) is None and remote.device_for(other)
    remote.set_password("another good password")                     # a new password signs everyone out
    assert remote.device_for(other) is None and remote.devices() == []


def test_wrong_passwords_wait():
    remote.set_password("correct horse battery")
    for _ in range(remote.TRIES):
        with pytest.raises(remote.RemoteError, match="wrong password"):
            remote.login("nope nope nope", "", "9.9.9.9")
    with pytest.raises(remote.RemoteError, match="too many") as e:
        remote.login("correct horse battery", "", "9.9.9.9")         # even the right one, for a while
    assert e.value.status == 429
    assert remote.login("correct horse battery", "", "8.8.8.8")["token"]   # someone else still can
    assert remote.wait_for("9.9.9.9", now=__import__("time").time() + remote.WINDOW + 1) == 0


def test_device_names():
    assert remote.device_name(PHONE) == "Safari on iPhone"
    assert remote.device_name("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0 Safari/537.36") == "Chrome on Mac"
    assert remote.device_name("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0") == "Firefox on Windows"
    assert remote.device_name("") == "a browser"


def test_signing_in_over_http_and_what_a_device_may_change():
    async def test(port, api):
        status, _, body = await request(port, "GET", "/health", key=None)
        assert json.loads(body)["login"] is False
        assert (await request(port, "POST", "/v1/login", {"password": "x" * 12}, key=None))[0] == 404
        status, _, body = await request(port, "POST", "/v1/remote/password", {"password": "short"})
        assert status == 400 and "at least" in body
        status, _, body = await request(port, "POST", "/v1/remote/password", {"password": "correct horse battery"})
        assert status == 200 and json.loads(body)["password_set"] is True
        assert json.loads((await request(port, "GET", "/health", key=None))[2])["login"] is True
        status, _, body = await request(port, "POST", "/v1/login", {"password": "wrong one here"}, key=None,
                                        headers={"User-Agent": PHONE})
        assert status == 401
        status, _, body = await request(port, "POST", "/v1/login", {"password": "correct horse battery"}, key=None,
                                        headers={"User-Agent": PHONE})
        token = json.loads(body)["token"]
        assert (await request(port, "GET", "/v1/capabilities", key=token))[0] == 200     # works like the key
        status, _, body = await request(port, "GET", "/v1/remote", key=token)
        seen = json.loads(body)
        assert seen["signed_in_with"] == "password" and seen["this_device"] == seen["devices"][0]["id"]
        assert seen["devices"][0]["name"] == "Safari on iPhone" and seen["devices"][0]["address"] == "127.0.0.1"
        for path, data in (("password", {"password": "a new password here"}), ("tunnel", {"kind": "custom", "url": "https://x.example"})):
            assert (await request(port, "POST", "/v1/remote/" + path, data, key=token))[0] == 403
        assert json.loads((await request(port, "GET", "/v1/remote"))[2])["signed_in_with"] == "key"
        status, _, _ = await request(port, "POST", f"/v1/remote/devices/{seen['this_device']}/sign-out", {}, key=token)
        assert status == 200
        assert (await request(port, "GET", "/v1/capabilities", key=token))[0] == 401      # signed out
        # behind a tunnel on this machine: the address it forwards for is the one counted
        for _ in range(remote.TRIES):
            await request(port, "POST", "/v1/login", {"password": "wrong again!!"}, key=None, headers={"CF-Connecting-IP": "203.0.113.7"})
        assert (await request(port, "POST", "/v1/login", {"password": "correct horse battery"}, key=None,
                              headers={"CF-Connecting-IP": "203.0.113.7"}))[0] == 429
        assert (await request(port, "POST", "/v1/login", {"password": "correct horse battery"}, key=None,
                              headers={"CF-Connecting-IP": "203.0.113.8"}))[0] == 200
    with_server(test)


def test_invite_links_and_roles():
    made = remote.invite("editor", "Ana")
    assert made["code"].startswith(remote.INVITE_PREFIX) and [i["id"] for i in remote.invites()] == [made["id"]]
    with pytest.raises(remote.RemoteError, match="name"):
        remote.join(made["code"], "  ")
    joined = remote.join(made["code"], "Ana  Lopez")
    assert joined["device"]["name"] == "Ana Lopez" and joined["device"]["role"] == "editor"
    with pytest.raises(remote.RemoteError, match="doesn't work"):          # once only
        remote.join(made["code"], "Bob")
    assert remote.invites() == []
    with pytest.raises(remote.RemoteError):
        remote.invite("owner")
    device = remote.device_for(joined["token"])
    assert remote.role_of(device) == "editor" and remote.role_of(None) == "owner"
    remote.set_role(device["id"], "viewer")
    assert remote.role_of(remote.device_for(joined["token"])) == "viewer"
    remote.set_password("correct horse battery")                            # people you invited stay signed in
    remote.sign_out_all()
    assert remote.device_for(joined["token"]) is not None
    other = remote.invite("viewer")
    remote.revoke_invite(other["id"])
    with pytest.raises(remote.RemoteError):
        remote.join(other["code"], "Cy")


def test_what_invited_people_may_do_over_http():
    async def test(port, api):
        status, _, body = await request(port, "POST", "/v1/remote/invites", {"role": "editor", "note": "Ana"})
        code = json.loads(body)["code"]
        assert (await request(port, "POST", "/v1/join", {"code": "nci_wrong", "name": "X"}, key=None))[0] == 401
        status, _, body = await request(port, "POST", "/v1/join", {"code": code, "name": "Ana"}, key=None)
        ana = json.loads(body)["token"]
        me = json.loads((await request(port, "GET", "/v1/me", key=ana))[2])
        assert me["role"] == "editor" and me["name"] == "Ana"
        assert json.loads((await request(port, "GET", "/v1/me"))[2])["role"] == "owner"
        for method, path in (("GET", "/v1/vault"), ("GET", "/v1/backups"), ("GET", "/v1/machines"), ("GET", "/v1/providers"),
                             ("POST", "/v1/remote/invites"), ("DELETE", "/v1/sessions/abc"), ("POST", "/v1/sessions/delete")):
            assert (await request(port, method, path, {} if method == "POST" else None, key=ana))[0] == 403, path
        assert (await request(port, "GET", "/v1/documents", key=ana))[0] == 200
        status, _, body = await request(port, "POST", "/v1/documents", {"title": "Plan"}, key=ana)
        assert status == 200
        seen = json.loads((await request(port, "GET", "/v1/remote", key=ana))[2])
        assert seen["role"] == "editor" and len(seen["devices"]) == 1 and seen["invites"] == [] and seen["tunnel"]["url"] is None
        status, _, body = await request(port, "POST", "/v1/remote/invites", {"role": "viewer"})
        status, _, body = await request(port, "POST", "/v1/join", {"code": json.loads(body)["code"], "name": "Vic"}, key=None)
        vic = json.loads(body)
        assert (await request(port, "GET", "/v1/sessions", key=vic["token"]))[0] == 200
        assert (await request(port, "POST", "/v1/documents", {"title": "No"}, key=vic["token"]))[0] == 403
        assert (await request(port, "POST", "/v1/runs", {"input": "hi"}, key=vic["token"]))[0] == 403
        status, _, _ = await request(port, "POST", f"/v1/remote/devices/{vic['device']['id']}/role", {"role": "editor"})
        assert status == 200 and json.loads((await request(port, "GET", "/v1/me", key=vic["token"]))[2])["role"] == "editor"
        assert (await request(port, "POST", f"/v1/remote/devices/{vic['device']['id']}/sign-out", {}, key=vic["token"]))[0] == 200
        assert (await request(port, "GET", "/v1/me", key=vic["token"]))[0] == 401
    with_server(test)


@needs_sh
def test_a_tunnel_needs_a_password_then_gives_an_address(tmp_path, monkeypatch):
    fake_bin(tmp_path, monkeypatch, "cloudflared", """
echo "INF Requesting new quick Tunnel on trycloudflare.com..." >&2
echo "INF |  https://brave-otter-lake.trycloudflare.com  |" >&2
echo "$@" > "$0.args"
exec sleep 60
""")

    async def test(port, api):
        api.port = port
        status, _, body = await request(port, "POST", "/v1/remote/tunnel", {"kind": "cloudflared"})
        assert status == 400 and "password first" in body
        await request(port, "POST", "/v1/remote/password", {"password": "correct horse battery"})
        status, _, body = await request(port, "POST", "/v1/remote/tunnel", {"kind": "cloudflared"})
        tunnel = json.loads(body)["tunnel"]
        assert status == 200 and tunnel["status"] == "on" and tunnel["url"] == "https://brave-otter-lake.trycloudflare.com"
        assert f"--url http://127.0.0.1:{port}" in (tmp_path / "bin" / "cloudflared.args").read_text()
        assert remote.remembered_tunnel() == ("cloudflared", None)        # started again with the server
        proc = api.tunnel.proc
        status, _, body = await request(port, "POST", "/v1/remote/tunnel", {"kind": "off"})
        assert json.loads(body)["tunnel"]["status"] == "off" and proc.returncode is not None
        assert remote.remembered_tunnel() == (None, None)
        status, _, body = await request(port, "POST", "/v1/remote/tunnel", {"kind": "custom", "url": "nope"})
        assert json.loads(body)["tunnel"]["status"] == "failed"
        status, _, body = await request(port, "POST", "/v1/remote/tunnel", {"kind": "custom", "url": "https://nc.example.com/"})
        assert json.loads(body)["tunnel"]["url"] == "https://nc.example.com"
        await api.tunnel.stop()
    with_server(test)


@needs_sh
def test_a_tunnel_that_fails_says_why(tmp_path, monkeypatch):
    fake_bin(tmp_path, monkeypatch, "cloudflared", 'echo "ERR failed to request quick Tunnel: 429 Too Many Requests" >&2; exit 1\n')
    tunnel = remote.Tunnel()
    info = asyncio.run(tunnel.start("cloudflared", 1234, remember=False))
    assert info["status"] == "failed" and "429 Too Many Requests" in info["error"]
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    info = asyncio.run(remote.Tunnel().start("cloudflared", 1234, remember=False))
    assert "isn't installed" in info["error"]


@needs_sh
def test_tailscale_serves_on_the_tailnet(tmp_path, monkeypatch):
    log = tmp_path / "ts.log"
    fake_bin(tmp_path, monkeypatch, "tailscale", f"""
echo "$@" >> {log}
case "$1" in
  status) echo '{{"Self": {{"DNSName": "laptop.tail1234.ts.net."}}}}' ;;
  serve) echo "Available within your tailnet:" ;;
esac
""")

    async def go():
        t = remote.Tunnel()
        info = await t.start("tailscale", 8765, remember=False)
        assert info["status"] == "on" and info["url"] == "https://laptop.tail1234.ts.net"
        await t.stop(remember=False)
    asyncio.run(go())
    assert log.read_text().splitlines() == ["status --json", "serve --bg 8765", "serve --https=443 off"]
