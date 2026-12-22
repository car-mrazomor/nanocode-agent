"""The Cookbook (nanokit/cookbook.py): hardware, ranking, and real downloads and serves on this machine, with fake
`hf` and `llama-server` programs in the sandbox's ~/.local/bin (first on the runners' PATH)."""
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from nanokit import cookbook as cb  # noqa: E402
from test_api import request, with_server  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the Cookbook runs bash on Linux and macOS")

FAKE_HF = r'''#!/usr/bin/env python3
import os, sys, time
args = sys.argv[1:]
repo = args[1]
inc = args[args.index("--include") + 1] if "--include" in args else ""
if "missing" in repo:
    print("404 Client Error: Repository Not Found for url"); sys.exit(1)
hub = os.path.expanduser("~/.cache/huggingface/hub")
base = os.path.join(hub, "models--" + repo.replace("/", "--"))
snap = os.path.join(base, "snapshots", "abc123")
os.makedirs(snap, exist_ok=True); os.makedirs(os.path.join(base, "blobs"), exist_ok=True)
for p in (10, 55, 100):
    print(f"model.gguf: {p}%|#####| 5.00M/10.0M [00:01<00:01, 12.3MB/s]", flush=True); time.sleep(0.1)
name = (inc.replace("*", "") or "model-Q4_K_M.gguf")
if not name.endswith(".gguf"): name = name + ".gguf"
blob = os.path.join(base, "blobs", "b1")
open(blob, "wb").write(b"G" * 2048)
os.symlink(blob, os.path.join(snap, os.path.basename(name)))
print(snap)
'''

FAKE_LLAMA = r'''#!/usr/bin/env python3
import http.server, json, socketserver, sys
a = sys.argv[1:]
import os
port, key, alias = int(a[a.index("--port") + 1]), os.environ["LLAMA_API_KEY"], a[a.index("--alias") + 1]
assert "--api-key" not in a
if "boom" in a[a.index("--model") + 1]:
    print("ggml_backend_cuda_buffer_type_alloc_buffer: allocating 9999 MiB failed: out of memory", flush=True); sys.exit(1)
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer " + key:
            self.send_response(401); self.end_headers(); return
        body = json.dumps({"data": [{"id": alias}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
class S(http.server.HTTPServer):
    def server_bind(self):   # no getfqdn(): its reverse DNS lookup stalls on macOS CI runners
        socketserver.TCPServer.server_bind(self); self.server_name, self.server_port = "127.0.0.1", port
s = S(("127.0.0.1", port), H)
print("main: server is listening on http://127.0.0.1:%d" % port, flush=True)
s.serve_forever()
'''


@pytest.fixture(name="fakes")
def fakes_fixture(monkeypatch):
    for v in ("HF_HOME", "HUGGINGFACE_HUB_CACHE", "HF_HUB_CACHE"):
        monkeypatch.delenv(v, raising=False)
    bin_ = Path.home() / ".local" / "bin"
    bin_.mkdir(parents=True)
    for name, text in (("hf", FAKE_HF), ("llama-server", FAKE_LLAMA)):
        p = bin_ / name
        p.write_text(text.replace("#!/usr/bin/env python3", "#!" + sys.executable))
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(nc, "save_config", lambda: None)
    cb._hw_cache.clear()
    yield bin_
    for t in cb.load()["tasks"]:                     # nothing left running
        if t["status"] in ("running", "starting", "ready"):
            try:
                cb.stop(t["id"])
            except Exception:
                pass


def until(fn, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.3)
    state = [{k: t.get(k) for k in ("id", "kind", "status", "diagnosis", "log")} for t in cb.load()["tasks"]]
    raise AssertionError("timed out; tasks: " + json.dumps(state, indent=1)[-4000:])


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


MAC = "os=Darwin\narch=arm64\nram_b=68719476736\ncpu=Apple M3 Max\ncores=16\nwired_mb=0\ngpu_cores=40\nhas=llama-server\nhas=brew\nhome=/Users/x\n"
NVIDIA = ("os=Linux\narch=x86_64\nram_kb=131072000\navail_kb=120000000\ncpu=AMD EPYC\ncores=32\n"
          "nvidia=0, NVIDIA GeForce RTX 4090, 24564\nnvidia=1, NVIDIA GeForce RTX 4090, 24564\nhas=vllm\nhas=python3\nhome=/home/x\n")
CPU = "os=Linux\narch=x86_64\nram_kb=16384000\navail_kb=12000000\ncpu=Intel\ncores=8\nhome=/home/x\n"


def test_hardware_is_read_from_each_kind_of_machine():
    mac = cb.parse_probe(MAC)
    assert mac["backend"] == "metal" and mac["unified_memory"] and mac["total_ram_gb"] == 64
    assert mac["gpus"][0]["vram_gb"] == 48 and mac["gpu_cores"] == 40 and "llama-server" in mac["tools"]
    gpu = cb.parse_probe(NVIDIA)
    assert gpu["backend"] == "cuda" and len(gpu["gpus"]) == 2 and gpu["gpu_groups"][0]["count"] == 2
    assert gpu["gpu_groups"][0]["vram_each"] == 24.0 and round(gpu["available_ram_gb"]) == 114
    cpu = cb.parse_probe(CPU)
    assert cpu["backend"] == "cpu_x86" and not cpu["gpus"] and cpu["available_ram_gb"] == 11.4
    bad = cb.parse_probe("os=Linux\nnvidia=NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver\n")
    assert "couldn't communicate" in bad["gpu_error"]


def test_models_are_ranked_for_the_hardware():
    mac, gpu, cpu = cb.parse_probe(MAC), cb.parse_probe(NVIDIA), cb.parse_probe(CPU)
    rows = cb.rank(mac, ctx=32768)
    engines = {r["engine"] for r in rows}
    assert "vllm" not in engines and {"llama.cpp", "mlx", "ollama"} <= engines      # vLLM needs Linux and a GPU
    by = {r["id"]: r for r in rows}
    small, huge = by["Qwen/Qwen3-8B-GGUF"], by["ggml-org/gpt-oss-120b-GGUF"]
    assert small["fit"] in ("perfect", "good") and small["run_mode"] == "gpu" and small["tps"] > 10
    assert small["required_gb"] == round(cb.estimate_memory_gb(8.2, None, "Q4_K_M", 32768), 1)
    assert huge["fit"] == "too_tight" and huge["score"] == 0
    assert rows[0]["score"] >= rows[1]["score"]
    assert all(r["fit"] != "too_tight" for r in cb.rank(mac, fit_only=True))
    assert {r["engine"] for r in cb.rank(gpu)} >= {"vllm", "llama.cpp"} and "mlx" not in {r["engine"] for r in cb.rank(gpu)}
    q32 = {r["id"]: r for r in cb.rank(gpu, gpus=2)}["Qwen/Qwen3-32B"]       # BF16 32B: 66 GB, not on 2 x 24 GB
    assert q32["fit"] == "too_tight"
    awq = {r["id"]: r for r in cb.rank(gpu, gpus=2)}["Qwen/Qwen2.5-Coder-32B-Instruct-AWQ"]
    assert awq["run_mode"] == "gpu" and awq["quant"] == "AWQ-4bit"
    cpu_rows = {r["id"]: r for r in cb.rank(cpu)}
    assert cpu_rows["qwen3:8b"]["run_mode"] == "cpu_only" and cpu_rows["qwen3:8b"]["tps"] < 15
    assert [r["id"] for r in cb.rank(mac, search="qwen3-coder", engine="llama.cpp")] == ["unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF"]
    assert {r["id"] for r in cb.rank(mac, search="coder 30b", engine="llama.cpp")} == {      # 30b: within 5B
        "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF", "Qwen/Qwen2.5-Coder-32B-Instruct-GGUF"}
    what_if = cb.rank(cpu, manual={"gpus": 1, "vram": 80, "backend": "cuda", "name": "H100"})
    assert {r["id"]: r for r in what_if}["Qwen/Qwen3-32B-GGUF"]["run_mode"] == "gpu"


def test_model_names_quant_and_gguf_files(monkeypatch):
    assert cb.params_from_name("Qwen/Qwen3-30B-A3B-GGUF") == (30.0, 3.0) and cb.params_from_name("gemma3:27b")[0] == 27
    assert cb.model_format("mlx-community/Qwen3-8B-4bit") == "mlx" and cb.native_quant("mlx-community/Qwen3-8B-4bit", "mlx") == "mlx-4bit"
    assert cb.check_repo("https://huggingface.co/Qwen/Qwen3-8B-GGUF/blob/main/x.gguf") == "Qwen/Qwen3-8B-GGUF"
    assert cb.check_repo("qwen3") == "qwen3:latest" and cb.check_repo("qwen3:8b") == "qwen3:8b"
    for bad in ("a/b; rm -rf /", "$(x)", "a b/c"):
        with pytest.raises(cb.CookbookError):
            cb.check_repo(bad)
    sib = [{"rfilename": "Qwen3-8B-Q8_0.gguf", "size": 8_700_000_000}, {"rfilename": "Qwen3-8B-Q4_K_M.gguf", "size": 5_000_000_000},
           {"rfilename": "big/Qwen3-8B-BF16-00001-of-00002.gguf", "size": 9e9}, {"rfilename": "big/Qwen3-8B-BF16-00002-of-00002.gguf", "size": 7e9},
           {"rfilename": "mmproj-F16.gguf", "size": 1e9}, {"rfilename": "README.md"}]
    monkeypatch.setattr(cb, "http_json", lambda url, **k: ({"siblings": sib}, ""))
    files = cb.gguf_files("Qwen/Qwen3-8B-GGUF")
    assert [f["quant"] for f in files] == ["Q4_K_M", "Q8_0", "BF16"]
    assert files[2]["include"] == "big/Qwen3-8B-BF16-*-of-*.gguf" and len(files[2]["files"]) == 2 and files[2]["size_gb"] == 16


def test_the_catalog_refreshes_from_hugging_face(monkeypatch):
    calls = []

    def fake(url, **k):
        calls.append(url)
        if "owner=Qwen" in url:
            return ([{"items": [{"type": "model", "id": "Qwen/Qwen9-14B", "numParameters": 14.2e9, "pipeline_tag": "text-generation",
                                 "downloads": 5, "lastModified": "2026-11-30T00:00:00"},
                                {"type": "model", "id": "Qwen/Qwen9-Embedding-4B", "numParameters": 4e9},
                                {"type": "dataset", "id": "Qwen/data"}]}], "")
        return [], ""
    monkeypatch.setattr(cb, "http_json", fake)
    assert cb.refresh_catalog()["count"] == 1
    new = [m for m in cb.catalog() if m["id"] == "Qwen/Qwen9-14B"][0]
    assert new["params_b"] == 14.2 and new["format"] == "safetensors" and new["quant"] == "BF16" and new["updated"] == "2026-11-30"
    n = len(calls)
    cb.refresh_catalog()                               # fresh for a day
    assert len(calls) == n


def test_download_serve_register_and_stop_on_this_machine(fakes):
    task = cb.download({"server": "local", "repo": "acme/Tiny-GGUF", "include": "*Q4_K_M*.gguf"})
    assert task["status"] == "running" and task["name"] == "Tiny-GGUF · Q4_K_M"
    with pytest.raises(cb.CookbookError):
        cb.download({"server": "local", "repo": "acme/Tiny-GGUF", "include": "*Q4_K_M*.gguf"})     # once at a time
    done = until(lambda: [t for t in cb.tasks() if t["id"] == task["id"] and t["status"] == "done"])[0]
    assert done["progress"] == 100 and done["speed"] == "12.3MB/s"
    models = {m["repo"]: m for m in cb.cached("local")}
    tiny = models["acme/Tiny-GGUF"]
    assert tiny["engines"] == ["llama.cpp"] and tiny["gguf"][0]["name"] == "Q4_K_M.gguf" and tiny["size"] == 2048
    port = free_port()
    preview = cb.serve({"server": "local", "engine": "llama.cpp", "file": tiny["gguf"][0]["path"], "port": port, "ctx": 8192, "dry_run": True})
    assert "llama-server --model" in preview["command"] and "--api-key" not in preview["command"] and "-c 8192" in preview["command"]
    s = cb.serve({"server": "local", "engine": "llama.cpp", "file": tiny["gguf"][0]["path"], "port": port, "ctx": 8192})
    assert s["status"] == "starting" and "key" not in s and s["base_url"] == f"http://127.0.0.1:{port}/v1"
    with pytest.raises(cb.CookbookError):
        cb.serve({"server": "local", "engine": "llama.cpp", "file": tiny["gguf"][0]["path"], "port": port})   # the port is taken
    ready = until(lambda: [t for t in cb.tasks() if t["id"] == s["id"] and t["status"] == "ready"])[0]
    pid = ready["provider"]
    assert ready["reachable"] and pid in nc.PROVIDERS and nc.st.config["providers"][pid]["models"] == ["Q4_K_M"]
    assert nc.st.config["providers"][pid]["base_url"] == f"http://127.0.0.1:{port}/v1"
    key = nc.st.config["providers"][pid]["api_key"]
    assert cb.probe(ready["base_url"], key) and not cb.probe(ready["base_url"], "wrong")   # served with its own key
    assert cb.stop(s["id"])["stopped"]
    assert pid not in nc.PROVIDERS and not cb.probe(ready["base_url"], key)
    assert [t["status"] for t in cb.tasks() if t["id"] == s["id"]] == ["stopped"]
    assert cb.remove(s["id"])["removed"] and not [t for t in cb.load()["tasks"] if t["id"] == s["id"]]


def test_run_downloads_then_serves_and_failures_are_explained(fakes):
    port = free_port()
    task = cb.download({"server": "local", "repo": "acme/Small-GGUF", "include": "*Q8_0*.gguf",
                        "then_serve": {"engine": "llama.cpp", "port": port, "ctx": 4096}})
    until(lambda: [t for t in cb.tasks() if t["kind"] == "serve" and t["status"] == "ready"], timeout=30)
    assert [t for t in cb.load()["tasks"] if t["id"] == task["id"]][0].get("then_serve") is None
    bad = cb.download({"server": "local", "repo": "acme/missing-model"})
    err = until(lambda: [t for t in cb.tasks() if t["id"] == bad["id"] and t["status"] == "error"])[0]
    assert err["diagnosis"]["message"] == "There's no such model on Hugging Face."
    boom = Path.home() / "boom.gguf"
    boom.write_bytes(b"x")
    s = cb.serve({"server": "local", "engine": "llama.cpp", "file": str(boom), "port": free_port()})
    err = until(lambda: [t for t in cb.tasks() if t["id"] == s["id"] and t["status"] == "error"])[0]
    assert err["diagnosis"]["fix"] == "less_ctx" and "out of memory" in err["log"]


def test_commands_for_each_engine_and_servers_over_ssh(fakes, monkeypatch):
    remote = cb.save_server({"name": "gpu box", "host": "me@10.0.0.5", "port": 2222, "env": "~/venvs/llm"})
    assert remote["id"].startswith("srv-") and remote["env"] == "$HOME/venvs/llm"
    srv = cb.server(remote["id"])
    f = cb.serve_fields({"engine": "vllm", "model": "Qwen/Qwen3-8B", "ctx": 32768, "tp": 2, "gpus": "0,1"}, cb.load(), srv)
    cmd = cb.serve_command(srv, f, "KEY")
    assert cmd.startswith("CUDA_VISIBLE_DEVICES=0,1 ") and "vllm serve Qwen/Qwen3-8B --host 0.0.0.0" in cmd
    assert "--tensor-parallel-size 2" in cmd and "--max-model-len 32768" in cmd and "--tool-call-parser hermes" in cmd
    mlx = cb.serve_command(cb.server("local"), cb.serve_fields({"engine": "mlx", "model": "mlx-community/Qwen3-8B-4bit"}, cb.load(), cb.server("local")), "K")
    assert mlx.startswith("python3 -m mlx_lm.server --model mlx-community/Qwen3-8B-4bit --host 127.0.0.1")
    ollama = cb.serve_fields({"engine": "ollama", "model": "qwen3:8b", "ctx": 16384}, cb.load(), srv)
    assert cb.serve_command(srv, ollama, "") == "OLLAMA_HOST=0.0.0.0:11434 OLLAMA_CONTEXT_LENGTH=16384 ollama serve"
    evil = cb.serve_fields({"engine": "llama.cpp", "file": "/m/a'; rm -rf ~ #.gguf", "extra": "--n-cpu-moe 4 $(reboot)"}, cb.load(), srv)
    line = cb.serve_command(srv, evil, "K")
    assert "'/m/a'\"'\"'; rm -rf ~ #.gguf'" in line and "'$(reboot)'" in line             # quoted, never run
    for bad in ("me@host;ls", "-oProxyCommand=x", "a b"):
        with pytest.raises(cb.CookbookError):
            cb.save_server({"host": bad})
    seen = []

    def fake_run(args, input=None, **kw):
        seen.append((args, input))
        return subprocess.CompletedProcess(args, 0, "nanocode-ok Linux\n", "")
    monkeypatch.setattr(cb.subprocess, "run", fake_run)
    assert cb.test_server(remote["id"]) == {"ok": True, "os": "Linux"}
    args, script = seen[-1]
    assert args[:1] == ["ssh"] and "BatchMode=yes" in args and args[-4:] == ["2222", "me@10.0.0.5", "bash", "-s"]
    assert '. \'$HOME/venvs/llm/bin/activate\'' in script or "venvs/llm/bin/activate" in script
    assert 'RUN="$HOME/.nanocode-cookbook"' in script
    monkeypatch.setattr(cb.subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 255, "", "Permission denied (publickey)."))
    with pytest.raises(cb.CookbookError, match="Permission denied"):
        cb.test_server(remote["id"])
    assert cb.delete_server(remote["id"])["removed"] and len(cb.servers()) == 1


def test_settings_keep_the_token_private(fakes):
    with pytest.raises(cb.CookbookError):
        cb.set_settings({"hf_token": "nope"})
    out = cb.set_settings({"hf_token": "hf_abcdefghijklmnop"})
    assert out["hf_token"] is True and out["hf_token_masked"] == "hf_…mnop" and "abcdefghijk" not in json.dumps(out)
    assert oct(cb.state_path().stat().st_mode & 0o777) == "0o600"


def test_the_cookbook_api(fakes):
    async def test(port, api):
        status, _, body = await request(port, "GET", "/v1/cookbook/hardware")
        hw = json.loads(body)
        assert status == 200 and hw["os"] in ("Darwin", "Linux") and hw["total_ram_gb"] > 0
        status, _, body = await request(port, "GET", "/v1/cookbook/fit?ctx=8192&q=qwen3")
        data = json.loads(body)
        assert status == 200 and data["models"] and all("qwen3" in m["id"].lower() for m in data["models"])
        status, _, body = await request(port, "POST", "/v1/cookbook/serve", {"engine": "ollama", "model": "qwen3:8b", "dry_run": True})
        assert status == 200 and "ollama serve" in json.loads(body)["command"]
        assert (await request(port, "POST", "/v1/cookbook/download", {"repo": "a b"}))[0] == 400
        status, _, body = await request(port, "GET", "/v1/cookbook/tasks")
        assert status == 200 and json.loads(body)["tasks"] == []
        nc.st.auto_approve = False                    # read-only: it can look, not run
        assert (await request(port, "POST", "/v1/cookbook/download", {"repo": "acme/x"}))[0] == 400
        assert (await request(port, "GET", "/v1/cookbook/settings"))[0] == 200

    with_server(test)


def test_a_servers_venv_under_home_is_really_used(fakes):
    venv = Path.home() / "venvs" / "my llm"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "activate").write_text('export COOKBOOK_VENV_ON=yes\n')
    for given in ("~/venvs/my llm", "$HOME/venvs/my llm"):
        srv = dict(cb.LOCAL, env=given.replace("~/", "$HOME/"))
        assert cb.run(srv, 'echo "on=$COOKBOOK_VENV_ON"')[1].strip().endswith("on=yes")
    assert cb.sh_path("$HOME/a b") == '"$HOME"/\'a b\'' and cb.sh_path("/x/$(reboot)") == "'/x/$(reboot)'"


def test_installs_go_into_a_venv_never_the_system_python(fakes):
    assert "break-system-packages" not in cb.install_body("hf", {"tools": [], "os": "Linux", "backend": "cpu_x86"})
    assert "break-system-packages" not in cb.download_body("acme/x", "", "")
    code, out = cb.run(cb.server("local"), cb.PIP + 'pip_i --help >/dev/null && echo "venv=$VIRTUAL_ENV"', timeout=120)
    assert code == 0 and f"venv={cb.venv_dir_local()}" in out and (cb.venv_dir_local() / "bin" / "activate").exists()
    assert str(cb.venv_dir_local()) in cb.run(cb.server("local"), 'echo "$VIRTUAL_ENV"')[1]   # used from then on


def test_secrets_never_land_in_a_script_or_command_line(fakes):
    cb.set_settings({"hf_token": "hf_SECRETtoken12345"})
    task = cb.download({"server": "local", "repo": "acme/Tiny-GGUF", "include": "*Q4_K_M*.gguf"})
    until(lambda: [t for t in cb.tasks() if t["id"] == task["id"] and t["status"] == "done"])
    run_dir = cb.run_dir_local()
    assert "hf_SECRET" not in (run_dir / f"{task['id']}.sh").read_text()
    assert not (run_dir / f"{task['id']}.env").exists()                   # read once, then deleted
    path = [g for m in cb.cached() if m["repo"] == "acme/Tiny-GGUF" for g in m["gguf"]][0]["path"]
    s = cb.serve({"server": "local", "engine": "llama.cpp", "file": path, "port": free_port()})
    ready = until(lambda: [t for t in cb.tasks() if t["id"] == s["id"] and t["status"] == "ready"])[0]
    key = nc.st.config["providers"][ready["provider"]]["api_key"]
    assert key not in (run_dir / f"{s['id']}.sh").read_text() and key not in ready["command"]
    ps = subprocess.run(["ps", "-axww", "-o", "command"], capture_output=True, text=True).stdout
    assert key not in ps                                                  # the fake server also refuses --api-key


def test_a_served_model_is_local_and_sized_to_its_context(fakes):
    task = cb.download({"server": "local", "repo": "acme/Ctx-GGUF", "include": "*Q4_K_M*.gguf",
                        "then_serve": {"engine": "llama.cpp", "ctx": 12288}})
    ready = until(lambda: [t for t in cb.tasks() if t["kind"] == "serve" and t["status"] == "ready"], timeout=30)[0]
    settings = nc.st.config["providers"][ready["provider"]]
    assert settings["local"] is True and settings["context_tokens"] == 12288
    api = nc.API_PROVIDERS[ready["provider"]]
    assert api.local and api.context_tokens() == 12288 and api.models()[ready["served_name"]] == "local"
    assert 8081 <= ready["port"] <= 8130                                  # no port given: a free one from 8081
    assert task["id"]


def test_ports_another_program_uses_are_left_alone(fakes, monkeypatch):
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    taken = s.getsockname()[1]
    try:
        assert cb.ports_in_use(cb.server("local"), [taken, free_port()]) == {taken}
        with pytest.raises(cb.CookbookError, match=f"port {taken} is taken .* use \\d+"):
            cb.serve({"server": "local", "engine": "llama.cpp", "file": "/m/x.gguf", "port": taken})
    finally:
        s.close()
    monkeypatch.setattr(cb, "ports_in_use", lambda srv, ports: {8081, 8082})
    assert cb.pick_port(cb.load(), cb.server("local")) == 8083


def test_stop_ends_everything_the_task_started(fakes):
    tid = cb.new_id("serve")
    cb.start(cb.server("local"), tid, "(sleep 31415 &) ; sleep 31416 & wait")
    alive = lambda: subprocess.run(["pgrep", "-f", "sleep 3141[56]"], capture_output=True, text=True).stdout.split()  # noqa: E731
    until(lambda: len(alive()) == 2)
    cb.run(cb.server("local"), cb.STOP.replace("{id}", tid), timeout=30)
    until(lambda: not alive(), timeout=10)


def test_status_checks_dont_pile_up_or_wait_on_a_dead_server(fakes, monkeypatch):
    remote = cb.save_server({"host": "me@10.9.9.9"})
    with cb._lock:
        st = cb.load()
        st["tasks"].append({"id": "serve-dead", "kind": "serve", "server": remote["id"], "status": "ready", "name": "x"})
        cb.save(st)
    calls = []

    def unreachable(srv, script, timeout=30):
        calls.append(srv["id"])
        raise cb.CookbookError("can't reach me@10.9.9.9 over SSH: timed out")
    monkeypatch.setattr(cb, "run", unreachable)
    cb._down.clear()
    for _ in range(3):
        t = [x for x in cb.tasks() if x["id"] == "serve-dead"][0]
        assert "can't reach" in t["unreachable"]
    assert calls == [remote["id"]]                                        # asked once in 30 s, not every poll
    with cb._refreshing:                                                  # a check already running: no second one
        cb._down.clear()
        cb.tasks()
    assert calls == [remote["id"]]
    with cb._lock:
        st = cb.load()
        st["tasks"] = [x for x in st["tasks"] if x["id"] != "serve-dead"]
        cb.save(st)


def test_a_model_that_stopped_while_closed_leaves_the_picker_on_start(fakes):
    task = {"id": "serve-gone", "kind": "serve", "server": "local", "status": "ready", "served_name": "gone",
            "port": free_port(), "base_url": "http://127.0.0.1:1/v1", "key": "k", "fields": {"ctx": 8192}, "name": "gone"}
    pid, err = cb.register(task)
    assert pid in nc.PROVIDERS and not err
    with cb._lock:
        st = cb.load()
        st["tasks"].append(dict(task, provider=pid))
        cb.save(st)
    cb.check_on_start()
    assert pid not in nc.PROVIDERS and [t["status"] for t in cb.load()["tasks"] if t["id"] == "serve-gone"] == ["error"]


def test_a_new_servers_host_key_is_confirmed_before_its_trusted(fakes, monkeypatch):
    remote = cb.save_server({"host": "me@10.0.0.7"})
    assert "StrictHostKeyChecking=yes" in cb.ssh_args(cb.server(remote["id"]))
    answers = {"out": "Host key verification failed.", "code": 255}
    monkeypatch.setattr(cb.subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(
        args, answers["code"], "", answers["out"]) if args[0] == "ssh" else subprocess.CompletedProcess(args, 0, "", ""))
    line = "10.0.0.7 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample"
    monkeypatch.setattr(cb, "host_keys", lambda srv: [(line, "ssh-ed25519", "SHA256:abc")])
    r = cb.test_server(remote["id"])
    assert r["needs_trust"] and r["fingerprint"] == "SHA256:abc" and not r["ok"]
    with pytest.raises(cb.CookbookError, match="isn't trusted yet"):
        cb.cached(remote["id"])                                           # nothing runs there until it's trusted
    with pytest.raises(cb.CookbookError, match="isn't the one you saw"):
        cb.trust_server(remote["id"], "SHA256:evil")
    answers.update(out="nanocode-ok Linux\n", code=0)
    assert cb.trust_server(remote["id"], "SHA256:abc") == {"ok": True, "os": "Linux"}
    known = Path.home() / ".ssh" / "known_hosts"
    assert line in known.read_text() and oct(known.stat().st_mode & 0o777) == "0o600"
    answers.update(out="@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@", code=255)
    with pytest.raises(cb.CookbookError, match="CHANGED"):
        cb.test_server(remote["id"])


def test_each_engine_serves_what_its_server_can_really_run(fakes):
    local = cb.server("local")
    # llama.cpp on the GPU: no -ngl 999, so llama-server fits the model to the free memory (forcing every layer onto
    # the GPU ran an 8 GB Mac out of it: "Compute error"); an older llama-server without --fit still gets it
    gpu = cb.serve_fields({"engine": "llama.cpp", "file": "/m/q-Q4_K_M.gguf", "ctx": 32768}, cb.load(), local)
    assert "-ngl" not in cb.serve_command(local, gpu, "K")
    assert "-ngl 0" in cb.serve_command(local, dict(gpu, cpu=True), "K")
    assert 'grep -q -- "--fit"' in cb.LLAMA_NGL
    # Ollama: the context asked for is a copy of the model made with that num_ctx (its OpenAI API can't be told,
    # and a running Ollama ignores OLLAMA_CONTEXT_LENGTH)
    ollama = cb.serve_fields({"engine": "ollama", "model": "qwen3:8b", "ctx": 16384, "port": 11500}, cb.load(), local)
    assert ollama["served_name"] == "qwen3:8b-ctx16k"
    body = cb.ollama_body(ollama, cb.serve_command(local, ollama, ""), "serve-t")
    assert "export OLLAMA_HOST=127.0.0.1:11500" in body and "PARAMETER num_ctx" in body and "ollama create qwen3:8b-ctx16k" in body
    assert cb.ollama_model_name("llama3", 8192) == "llama3:latest-ctx8k" and cb.ollama_model_name("qwen3:8b", 0) == "qwen3:8b"
    # MLX: mlx_lm.server loads whatever model a request names, so the name in the picker is the repo
    mlx = cb.serve_fields({"engine": "mlx", "model": "mlx-community/Qwen3-0.6B-4bit"}, cb.load(), local)
    assert mlx["served_name"] == "mlx-community/Qwen3-0.6B-4bit"
    # a provider's name fits in 32 characters, however long the model's is
    pid, err = cb.register({"served_name": "Qwen3-Coder-30B-A3B-Instruct-UD-Q4_K_XL", "server": "local", "port": 8123,
                            "base_url": "http://127.0.0.1:8123/v1", "fields": {"ctx": 8192}})
    assert not err and len(pid) <= 32 and pid.endswith("-8123") and pid in nc.PROVIDERS
    assert nc.API_PROVIDERS[pid].max_tokens == "max_tokens"               # mlx_lm stops at 512 tokens without it
