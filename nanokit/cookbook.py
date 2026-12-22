"""The Cookbook: open models on your own machines (this one, and servers over SSH). It looks at a machine's hardware,
ranks the models that fit it (memory, speed, quality), downloads them from Hugging Face or Ollama, serves them with
llama.cpp, Ollama, vLLM or MLX, and adds a served model to nanocode as a provider, ready in the model picker.

Downloads and servers run detached on the machine they're for (they survive nanocode restarting): a small runner
script with its log and pid files in ~/.nanocode/cookbook/run (on a server: ~/.nanocode-cookbook). Everything that
runs there is a bash script sent over stdin (`bash -s`, or `ssh host bash -s`), with every value quoted.
The page uses it through /v1/cookbook (api/server.py)."""
from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

import nanocode as nc

ENGINES = ("llama.cpp", "ollama", "vllm", "mlx")
ENGINE_LABEL = {"llama.cpp": "llama.cpp", "ollama": "Ollama", "vllm": "vLLM", "mlx": "MLX"}
_lock = threading.RLock()


class CookbookError(ValueError):
    """Something the page should tell the user."""


class UntrustedHost(CookbookError):
    """A server whose SSH host key isn't in known_hosts (or changed)."""


# --- state: ~/.nanocode/cookbook.json (servers, tasks, the Hugging Face token) ---

def state_path():
    return nc.home_dir() / "cookbook.json"


def run_dir_local():
    return nc.home_dir() / "cookbook" / "run"


def load():
    try:
        data = json.loads(state_path().read_text())
    except (OSError, ValueError):
        data = {}
    data.setdefault("servers", [])
    data.setdefault("tasks", [])
    data.setdefault("hf_token", "")
    return data


def save(data):
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # the token is in there
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


LOCAL = {"id": "local", "name": "This machine", "host": "", "port": 22, "env": ""}


def servers(data=None):
    data = data or load()
    return [dict(LOCAL)] + [s for s in data["servers"] if isinstance(s, dict) and s.get("id")]


def server(sid, data=None):
    for s in servers(data):
        if s["id"] == (sid or "local"):
            return s
    raise CookbookError(f"no server '{sid}'")


HOST_RE = re.compile(r"^(?:[A-Za-z0-9._-]+@)?[A-Za-z0-9][A-Za-z0-9.:-]*$")


def check_host(host):
    host = str(host or "").strip()
    if not HOST_RE.match(host) or len(host) > 200:
        raise CookbookError("the host is user@address (like me@192.168.1.20) or an address")
    return host


def address_of(srv):
    """Where the machine is reached from here: localhost, or the SSH host without the user."""
    if not srv.get("host"):
        return "127.0.0.1"
    addr = srv["host"].split("@")[-1]
    return f"[{addr}]" if ":" in addr and not addr.startswith("[") else addr


# --- running scripts on a machine ---

def ssh_args(srv, timeout=8):
    # a server's host key must be in known_hosts already: Test in Settings shows its fingerprint and trusts it
    args = ["ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={timeout}", "-o", "StrictHostKeyChecking=yes"]
    if int(srv.get("port") or 22) != 22:
        args += ["-p", str(int(srv["port"]))]
    return args + [srv["host"], "bash", "-s"]


def sh_path(path):
    """A path for bash: quoted, but a leading ~/ or $HOME/ still expands ("$HOME"/'venvs/llm')."""
    path = str(path)
    if path.startswith("~/"):
        path = "$HOME/" + path[2:]
    if path.startswith("$HOME/"):
        return '"$HOME"/' + shlex.quote(path[6:])
    return shlex.quote(path)


def venv_dir_local():
    return nc.home_dir() / "cookbook" / "venv"


def preamble(srv):
    """What every script starts with: a PATH that finds user-installed tools, a Python environment (the server's
    own venv if it has one set, else the Cookbook's: never the system Python), and RUN, where runners keep logs."""
    local = not srv.get("host")
    run = shlex.quote(str(run_dir_local())) if local else '"$HOME/.nanocode-cookbook"'
    venv = shlex.quote(str(venv_dir_local())) if local else '"$HOME/.nanocode-cookbook/venv"'
    lines = ['export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$HOME/.nanocode-cookbook/bin:$PATH"',
             f"RUN={run}", 'mkdir -p "$RUN" && chmod 700 "$RUN"', "unset VIRTUAL_ENV"]
    env = str(srv.get("env") or "").strip()
    if env:
        act = env if env.endswith("/activate") else env.rstrip("/") + "/bin/activate"
        lines.append(f"export VENV={sh_path(act[:-len('/bin/activate')] if act.endswith('/bin/activate') else env)}")
        lines.append(f"[ -f {sh_path(act)} ] && . {sh_path(act)} || true")
    else:
        lines.append(f"export VENV={venv}")
        lines.append('[ -f "$VENV/bin/activate" ] && . "$VENV/bin/activate" || true')
    return "\n".join(lines) + "\n"


# pip into the venv (made the first time it's needed), never the system's Python
PIP = '''pip_i() {
  if [ -z "${VIRTUAL_ENV:-}" ]; then
    echo "Making a Python environment for the Cookbook in $VENV"
    python3 -m venv "$VENV" || { echo "python3 -m venv failed: install Python's venv module (like: sudo apt install python3-venv)"; return 1; }
    . "$VENV/bin/activate"
  fi
  python3 -m pip install -q -U "$@"
}
'''


def run(srv, script, timeout=30):
    """Runs a bash script on the server: (exit code, output). Never raises for the script's own failure."""
    full = preamble(srv) + script
    args = ["bash", "-s"] if not srv.get("host") else ssh_args(srv)
    try:
        p = subprocess.run(args, input=full, capture_output=True, text=True, timeout=timeout, start_new_session=True)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s"
    except OSError as e:
        return 127, str(e)
    out = (p.stdout or "") + (p.stderr or "")
    if srv.get("host") and p.returncode == 255:
        if re.search(r"REMOTE HOST IDENTIFICATION HAS CHANGED|Host key for .* has changed", out):
            raise UntrustedHost(f"{srv['name']}'s SSH host key has CHANGED since it was trusted. If you didn't reinstall "
                                f"it, someone may be in between. If you did: ssh-keygen -R {ssh_target(srv)[0]}, then Test it again")
        if re.search(r"Host key verification failed|No \S+ host key is known", out):
            raise UntrustedHost(f"{srv['name']}'s SSH host key isn't trusted yet: Test it in Cookbook → Settings to check "
                                "its fingerprint and trust it")
        raise CookbookError(f"can't reach {srv['host']} over SSH: {out.strip()[-300:] or 'connection failed'}")
    return p.returncode, out


# --- hardware ---

PROBE = r'''
echo "os=$(uname -s)"; echo "arch=$(uname -m)"
if [ -r /proc/meminfo ]; then
  echo "ram_kb=$(awk '/MemTotal/{print $2}' /proc/meminfo)"; echo "avail_kb=$(awk '/MemAvailable/{print $2}' /proc/meminfo)"
  echo "cpu=$(awk -F: '/model name/{print $2; exit}' /proc/cpuinfo | sed 's/^ *//')"; echo "cores=$(nproc 2>/dev/null)"
else
  echo "ram_b=$(sysctl -n hw.memsize 2>/dev/null)"; echo "cpu=$(sysctl -n machdep.cpu.brand_string 2>/dev/null)"
  echo "cores=$(sysctl -n hw.ncpu 2>/dev/null)"; echo "wired_mb=$(sysctl -n iogpu.wired_limit_mb 2>/dev/null)"
  if [ "$(uname -s)" = Darwin ]; then
    echo "gpu_cores=$(system_profiler SPDisplaysDataType 2>/dev/null | awk -F': ' '/Total Number of Cores/{print $2; exit}')"
  fi
fi
if command -v nvidia-smi >/dev/null 2>&1; then
  nvidia-smi --query-gpu=index,name,memory.total --format=csv,noheader,nounits 2>&1 | sed 's/^/nvidia=/'
fi
for c in /sys/class/drm/card[0-9]*; do
  [ -f "$c/device/vendor" ] && [ "$(cat "$c/device/vendor")" = 0x1002 ] || continue
  v=$(cat "$c/device/mem_info_vram_total" 2>/dev/null || echo 0); n=$(cat "$c/device/product_name" 2>/dev/null || echo "AMD GPU")
  echo "amd=$n,$v"
done
for t in llama-server ollama vllm hf huggingface-cli python3 git cmake brew nvcc; do command -v "$t" >/dev/null 2>&1 && echo "has=$t"; done
python3 -c "import mlx_lm" >/dev/null 2>&1 && echo "has=mlx_lm"
python3 -c "import vllm" >/dev/null 2>&1 && echo "has=vllm"
python3 -c "import huggingface_hub" >/dev/null 2>&1 && echo "has=huggingface_hub"
curl -s -m 2 http://127.0.0.1:11434/api/version >/dev/null 2>&1 && echo "has=ollama_running"
echo "home=$HOME"
'''


def parse_probe(out):
    v, nvidia, amd, has = {}, [], [], set()
    for line in out.splitlines():
        k, _, val = line.partition("=")
        if k == "nvidia":
            parts = [x.strip() for x in val.split(",")]
            if len(parts) >= 3 and parts[0].isdigit():
                mem = parts[2]
                nvidia.append({"index": int(parts[0]), "name": parts[1], "vram_gb": round(int(mem) / 1024, 1) if mem.isdigit() else None})
            elif val.strip():
                v["gpu_error"] = val.strip()[:200]
        elif k == "amd":
            name, _, mem = val.rpartition(",")
            amd.append({"index": len(amd), "name": name or "AMD GPU", "vram_gb": round(int(mem) / 2**30, 1) if mem.isdigit() else 0})
        elif k == "has":
            has.add(val.strip())
        elif k:
            v[k] = val.strip()
    num = lambda x: int(x) if str(x or "").isdigit() else 0   # noqa: E731
    ram = num(v.get("ram_kb")) / 2**20 if v.get("ram_kb") else num(v.get("ram_b")) / 2**30
    avail = num(v.get("avail_kb")) / 2**20 if v.get("avail_kb") else ram * 0.7
    hw = {"os": v.get("os", ""), "arch": v.get("arch", ""), "cpu_name": v.get("cpu", ""), "cpu_cores": num(v.get("cores")),
          "total_ram_gb": round(ram, 1), "available_ram_gb": round(avail, 1), "gpus": [], "unified_memory": False,
          "gpu_error": v.get("gpu_error", ""), "tools": sorted(has), "home": v.get("home", "")}
    if hw["os"] == "Darwin" and hw["arch"] == "arm64":
        frac = 0.67 if ram <= 16 else 0.75 if ram <= 64 else 0.80
        vram = num(v.get("wired_mb")) / 1024 or ram * frac
        name = re.sub(r"\s+", " ", hw["cpu_name"] or "Apple Silicon")
        hw.update(backend="metal", unified_memory=True, gpu_cores=num(v.get("gpu_cores")),
                  gpus=[{"index": 0, "name": name, "vram_gb": round(vram, 1)}])
    elif nvidia:
        for g in nvidia:
            if g["vram_gb"] is None:                 # GB10 / DGX Spark: the GPU shares system memory
                g["vram_gb"] = round(ram, 1)
                hw["unified_memory"] = True
        hw.update(backend="cuda", gpus=nvidia)
    elif amd:
        hw.update(backend="rocm", gpus=amd)
    else:
        hw["backend"] = "cpu_arm" if hw["arch"] in ("arm64", "aarch64") else "cpu_x86"
    groups = {}
    for g in hw["gpus"]:
        key = (g["name"], round(g["vram_gb"]))
        groups.setdefault(key, {"name": g["name"], "vram_each": g["vram_gb"], "count": 0, "indices": []})
        groups[key]["count"] += 1
        groups[key]["indices"].append(g["index"])
    hw["gpu_groups"] = sorted(groups.values(), key=lambda x: -x["vram_each"] * x["count"])
    hw["gpu_vram_gb"] = round(sum(g["vram_gb"] for g in hw["gpus"]), 1)
    return hw


_hw_cache = {}


def hardware(sid="local", fresh=False):
    """What the server has (cached a day; fresh=True looks again)."""
    srv = server(sid)
    hit = _hw_cache.get(sid)
    if hit and not fresh and time.time() - hit[0] < 86400:
        return hit[1]
    code, out = run(srv, PROBE, timeout=40)
    hw = parse_probe(out)
    if not hw["os"]:
        raise CookbookError(f"couldn't look at {srv['name']}'s hardware: {out.strip()[-300:]}")
    if hw["os"] not in ("Linux", "Darwin"):
        raise CookbookError(f"{srv['name']} runs {hw['os']}: the Cookbook works with Linux and macOS")
    hw["server"] = sid
    hw["probed_at"] = time.time()
    _hw_cache[sid] = (time.time(), hw)
    return hw


# --- the models: a built-in list, Hugging Face collections (refreshed daily), searches ---
# (id, params B, active B for MoE or None, context, use: general|coding|reasoning|multimodal)

BUILTIN = [
    # llama.cpp (GGUF)
    ("Qwen/Qwen3-4B-GGUF", 4, None, 32768, "general"), ("Qwen/Qwen3-8B-GGUF", 8.2, None, 32768, "general"),
    ("Qwen/Qwen3-14B-GGUF", 14.8, None, 32768, "general"), ("Qwen/Qwen3-32B-GGUF", 32.8, None, 32768, "reasoning"),
    ("Qwen/Qwen3-30B-A3B-GGUF", 30.5, 3.3, 32768, "general"), ("unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF", 30.5, 3.3, 262144, "coding"),
    ("Qwen/Qwen2.5-Coder-7B-Instruct-GGUF", 7.6, None, 32768, "coding"), ("Qwen/Qwen2.5-Coder-14B-Instruct-GGUF", 14.7, None, 32768, "coding"),
    ("Qwen/Qwen2.5-Coder-32B-Instruct-GGUF", 32.8, None, 32768, "coding"), ("ggml-org/gpt-oss-20b-GGUF", 21, 3.6, 131072, "reasoning"),
    ("ggml-org/gpt-oss-120b-GGUF", 117, 5.1, 131072, "reasoning"), ("unsloth/gemma-3-4b-it-GGUF", 4.3, None, 131072, "multimodal"),
    ("unsloth/gemma-3-12b-it-GGUF", 12.2, None, 131072, "multimodal"), ("unsloth/gemma-3-27b-it-GGUF", 27.4, None, 131072, "multimodal"),
    ("unsloth/Devstral-Small-2507-GGUF", 23.6, None, 131072, "coding"), ("unsloth/Mistral-Small-3.2-24B-Instruct-2506-GGUF", 24, None, 131072, "general"),
    ("bartowski/Meta-Llama-3.1-8B-Instruct-GGUF", 8, None, 131072, "general"), ("unsloth/DeepSeek-R1-0528-Qwen3-8B-GGUF", 8.2, None, 131072, "reasoning"),
    ("microsoft/phi-4-gguf", 14.7, None, 16384, "general"), ("unsloth/GLM-4.5-Air-GGUF", 110, 12, 131072, "coding"),
    # MLX (Apple Silicon)
    ("mlx-community/Qwen3-8B-4bit", 8.2, None, 32768, "general"), ("mlx-community/Qwen3-14B-4bit", 14.8, None, 32768, "general"),
    ("mlx-community/Qwen3-30B-A3B-4bit", 30.5, 3.3, 32768, "general"),
    ("mlx-community/Qwen3-Coder-30B-A3B-Instruct-4bit", 30.5, 3.3, 262144, "coding"), ("mlx-community/gemma-3-12b-it-4bit", 12.2, None, 131072, "multimodal"),
    # vLLM (Hugging Face weights)
    ("Qwen/Qwen3-8B", 8.2, None, 32768, "general"), ("Qwen/Qwen3-32B", 32.8, None, 32768, "reasoning"),
    ("Qwen/Qwen3-30B-A3B", 30.5, 3.3, 32768, "general"), ("Qwen/Qwen3-Coder-30B-A3B-Instruct", 30.5, 3.3, 262144, "coding"),
    ("Qwen/Qwen2.5-Coder-32B-Instruct-AWQ", 32.8, None, 32768, "coding"), ("openai/gpt-oss-20b", 21, 3.6, 131072, "reasoning"),
    ("openai/gpt-oss-120b", 117, 5.1, 131072, "reasoning"), ("meta-llama/Llama-3.1-8B-Instruct", 8, None, 131072, "general"),
    ("mistralai/Devstral-Small-2507", 23.6, None, 131072, "coding"), ("google/gemma-3-27b-it", 27.4, None, 131072, "multimodal"),
    # Ollama
    ("qwen3:8b", 8.2, None, 40960, "general"), ("qwen3:14b", 14.8, None, 40960, "general"), ("qwen3:30b", 30.5, 3.3, 40960, "general"),
    ("qwen3:32b", 32.8, None, 40960, "reasoning"), ("qwen3-coder:30b", 30.5, 3.3, 262144, "coding"),
    ("qwen2.5-coder:7b", 7.6, None, 32768, "coding"), ("qwen2.5-coder:14b", 14.7, None, 32768, "coding"),
    ("qwen2.5-coder:32b", 32.8, None, 32768, "coding"), ("gpt-oss:20b", 21, 3.6, 131072, "reasoning"), ("gpt-oss:120b", 117, 5.1, 131072, "reasoning"),
    ("gemma3:4b", 4.3, None, 131072, "multimodal"), ("gemma3:12b", 12.2, None, 131072, "multimodal"), ("gemma3:27b", 27.4, None, 131072, "multimodal"),
    ("llama3.1:8b", 8, None, 131072, "general"), ("deepseek-r1:8b", 8.2, None, 131072, "reasoning"), ("deepseek-r1:14b", 14.8, None, 131072, "reasoning"),
    ("deepseek-r1:32b", 32.8, None, 131072, "reasoning"), ("devstral:24b", 23.6, None, 131072, "coding"),
    ("mistral-small3.2:24b", 24, None, 131072, "general"), ("phi4:14b", 14.7, None, 16384, "general"),
]

HF_OWNERS = ("Qwen", "ggml-org", "unsloth", "mlx-community", "openai", "google", "meta-llama", "mistralai", "deepseek-ai",
             "microsoft", "zai-org", "moonshotai", "NousResearch")
SKIP_PIPELINES = {"time-series-forecasting", "zero-shot-image-classification", "image-classification", "image-feature-extraction",
                  "text-to-image", "image-to-video", "text-to-video", "text-to-speech", "automatic-speech-recognition", "feature-extraction",
                  "sentence-similarity", "image-to-image"}


def http_json(url, timeout=20, token=None):
    """GET a JSON document (Hugging Face's API). Tests replace this."""
    headers = {"User-Agent": "nanocode-cookbook/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = nc.httpx.get(url, headers=headers, timeout=timeout, follow_redirects=True)
    r.raise_for_status()
    return r.json(), r.headers.get("link", "")


def model_format(mid):
    if ":" in mid and "/" not in mid:
        return "ollama"
    if re.search(r"gguf", mid, re.I):
        return "gguf"
    if mid.lower().startswith("mlx-community/") or re.search(r"[-_]mlx\b|\bmlx[-_]", mid, re.I):
        return "mlx"
    return "safetensors"


def native_quant(mid, fmt):
    """The quantization a repo comes in (None: GGUF repos hold several; the pick is made when ranking)."""
    low = mid.lower()
    if fmt == "ollama":
        return "Q4_K_M"
    if fmt == "gguf":
        return None
    for pat, q in ((r"mxfp4", "MXFP4"), (r"nvfp4", "NVFP4"), (r"\bfp4\b", "FP4"), (r"awq", "AWQ-4bit"), (r"gptq.*int8", "GPTQ-Int8"),
                   (r"gptq", "GPTQ-Int4"), (r"fp8", "FP8"), (r"[-_]3bit", "mlx-3bit"), (r"[-_]4bit", "mlx-4bit"),
                   (r"[-_]5bit", "mlx-5bit"), (r"[-_]6bit", "mlx-6bit"), (r"[-_]8bit", "mlx-8bit")):
        if re.search(pat, low):
            return q
    if fmt == "mlx":
        return "mlx-bf16"
    if "gpt-oss" in low:
        return "MXFP4"
    return "BF16"


def params_from_name(mid):
    """(total B, active B or None) from a name like Qwen3-30B-A3B or gemma3:27b."""
    name = mid.split("/")[-1]
    total = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)\s*([bmt])(?![a-z])", name, re.I) or re.search(r"(\d+(?:\.\d+)?)([bmt])\b", name, re.I)
    active = re.search(r"[-_]a(\d+(?:\.\d+)?)b\b", name, re.I)
    if not total:
        return None, None
    n = float(total[1]) * {"b": 1, "m": 0.001, "t": 1000}[total[2].lower()]
    return n, float(active[1]) if active else None


def use_of(mid, pipeline=""):
    low = mid.lower()
    if "coder" in low or "devstral" in low or "codestral" in low:
        return "coding"
    if re.search(r"r1|reason|thinking|qwq|gpt-oss", low):
        return "reasoning"
    if pipeline in ("image-text-to-text",) or re.search(r"\bvl\b|-vl-|vision|gemma-3|gemma3", low):
        return "multimodal"
    return "general"


def entry(mid, params=None, active=None, ctx=None, use=None, downloads=0, updated="", source="built-in"):
    fmt = model_format(mid)
    if params is None:
        params, active = params_from_name(mid)
    return {"id": mid, "name": mid.split("/")[-1], "provider": mid.split("/")[0] if "/" in mid else "ollama", "format": fmt,
            "params_b": params, "active_b": active, "moe": bool(active), "context": ctx or (131072 if "gpt-oss" in mid else 32768),
            "use_case": use or use_of(mid), "quant": native_quant(mid, fmt), "downloads": downloads, "updated": updated, "source": source}


def catalog_path():
    return nc.home_dir() / "cookbook" / "catalog.json"


def catalog():
    """The built-in list, plus what the last refresh found on Hugging Face."""
    rows = {e[0]: entry(*e) for e in BUILTIN}
    try:
        for r in json.loads(catalog_path().read_text()).get("models", []):
            if isinstance(r, dict) and r.get("id") and r["id"] not in rows and r.get("params_b"):
                rows[r["id"]] = r
    except (OSError, ValueError):
        pass
    return list(rows.values())


def refresh_catalog(force=False):
    """Hugging Face's collections from model makers (a day at most between looks): {count, fetched_at}."""
    path = catalog_path()
    try:
        old = json.loads(path.read_text())
        if not force and time.time() - old.get("fetched_at", 0) < 86400:
            return {"count": len(old.get("models", [])), "fetched_at": old["fetched_at"]}
    except (OSError, ValueError):
        pass
    found, errors = {}, []
    for owner in HF_OWNERS:
        url = f"https://huggingface.co/api/collections?owner={owner}&limit=100&expand=true"
        for _ in range(5):
            try:
                data, link = http_json(url)
            except Exception as e:                    # one maker failing doesn't stop the rest
                errors.append(f"{owner}: {e}")
                break
            for col in data if isinstance(data, list) else []:
                for it in col.get("items") or []:
                    if it.get("type") != "model" or not it.get("id") or it.get("pipeline_tag") in SKIP_PIPELINES:
                        continue
                    mid = it["id"]
                    if re.search(r"lora|adapter|embed|rerank|guard|reward|-base$|eagle|draft", mid, re.I):
                        continue
                    params, active = params_from_name(mid)
                    if it.get("numParameters"):
                        params = it["numParameters"] / 1e9
                    if not params:
                        continue
                    found[mid] = entry(mid, round(params, 1), active, None, use_of(mid, it.get("pipeline_tag", "")),
                                       it.get("downloads") or 0, it.get("lastModified", "")[:10], "hugging face")
            nxt = re.search(r'<([^>]+)>;\s*rel="next"', link or "")
            if not nxt:
                break
            url = nxt[1]
    if not found and errors:
        raise CookbookError("couldn't reach Hugging Face: " + errors[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"source": "hf collections", "fetched_at": time.time(), "count": len(found), "models": list(found.values())}))
    return {"count": len(found), "fetched_at": time.time()}


def search_hf(query, limit=40):
    """Hugging Face's models matching the words (most downloaded first), as catalog rows."""
    q = re.sub(r"[^\w .:/-]", "", str(query or ""))[:80]
    if not q.strip():
        return []
    url = (f"https://huggingface.co/api/models?search={urllib.parse.quote(q)}&limit={limit}&sort=downloads&direction=-1"
           "&expand[]=safetensors&expand[]=gguf&expand[]=downloads&expand[]=pipeline_tag&expand[]=lastModified")
    data, _ = http_json(url, token=load().get("hf_token") or None)
    rows = []
    for it in data if isinstance(data, list) else []:
        mid = it.get("id") or it.get("modelId")
        if not mid or it.get("pipeline_tag") in SKIP_PIPELINES:
            continue
        params, active = params_from_name(mid)
        total = ((it.get("safetensors") or {}).get("total") or (it.get("gguf") or {}).get("total"))
        if total:
            params = total / 1e9
        ctx = (it.get("gguf") or {}).get("context_length")
        if params:
            rows.append(entry(mid, round(params, 2), active, ctx, use_of(mid, it.get("pipeline_tag", "")),
                              it.get("downloads") or 0, (it.get("lastModified") or "")[:10], "search"))
    return rows


# --- fitting a model to the hardware (the math of llmfit, as Odysseus uses it) ---

QUANT_BPP = {"F32": 4.0, "F16": 2.0, "BF16": 2.0, "mlx-bf16": 2.0, "FP8": 1.0, "INT8": 1.0, "GPTQ-Int8": 1.0, "mlx-8bit": 1.0,
             "FP4": 0.5, "NVFP4": 0.5, "MXFP4": 0.53, "AWQ-4bit": 0.5, "GPTQ-Int4": 0.5, "Q8_0": 1.05, "Q6_K": 0.80,
             "Q5_K_M": 0.68, "Q4_K_M": 0.58, "Q4_0": 0.58, "Q3_K_M": 0.48, "Q2_K": 0.37, "mlx-3bit": 0.42,
             "mlx-4bit": 0.55, "mlx-5bit": 0.65, "mlx-6bit": 0.75}
QUANT_BYTES = {"Q8_0": 1.0, "Q6_K": 0.75, "Q5_K_M": 0.63, "Q4_K_M": 0.5, "Q4_0": 0.5, "Q3_K_M": 0.42, "Q2_K": 0.32,
               "BF16": 2.0, "F16": 2.0, "mlx-bf16": 2.0, "FP8": 1.0, "mlx-8bit": 1.0, "GPTQ-Int8": 1.0}
QUANT_SPEED = {"Q2_K": 1.35, "Q3_K_M": 1.25, "Q4_K_M": 1.15, "Q4_0": 1.15, "Q5_K_M": 1.0, "Q6_K": 0.9, "Q8_0": 0.8,
               "BF16": 0.6, "F16": 0.6, "mlx-bf16": 0.6}
QUANT_PENALTY = {"Q2_K": -12, "Q3_K_M": -8, "Q4_K_M": -5, "Q4_0": -5, "Q5_K_M": -2, "Q6_K": -1, "AWQ-4bit": -4, "GPTQ-Int4": -4,
                 "FP4": -3, "NVFP4": -3, "MXFP4": -2, "mlx-3bit": -8, "mlx-4bit": -5, "mlx-5bit": -2, "mlx-6bit": -1}
BANDWIDTH = {"5090": 1792, "4090": 1008, "4080": 717, "4070 ti": 504, "4070": 504, "4060 ti": 288, "4060": 272, "3090": 936,
             "3080": 760, "3070": 448, "3060": 360, "h200": 4800, "h100": 2039, "a100": 1555, "l40s": 864, "l40": 864, "a6000": 768,
             "a40": 696, "a10": 600, "l4": 300, "t4": 320, "v100": 900, "gb10": 273, "7900 xtx": 960, "7900 xt": 800, "mi300x": 5300,
             "mi250": 3277, "m4 max": 546, "m4 pro": 273, "m4": 120, "m3 ultra": 819, "m3 max": 400, "m3 pro": 150, "m3": 100,
             "m2 ultra": 800, "m2 max": 400, "m2 pro": 200, "m2": 100, "m1 ultra": 800, "m1 max": 400, "m1 pro": 200, "m1": 68}
FALLBACK_K = {"cuda": 220, "rocm": 180, "metal": 150, "cpu_x86": 70, "cpu_arm": 90}
SPEED_TARGET = {"general": 40, "coding": 40, "multimodal": 40, "chat": 40, "reasoning": 25}
WEIGHTS = {"general": (.45, .30, .15, .10), "coding": (.50, .20, .15, .15), "reasoning": (.55, .15, .15, .15),
           "multimodal": (.45, .30, .15, .10)}
CTX_TARGET = {"general": 4096, "coding": 8192, "reasoning": 8192, "multimodal": 4096}


def estimate_memory_gb(params_b, active_b, quant, ctx):
    """Weights, the KV cache for ctx tokens, and runtime overhead."""
    return params_b * QUANT_BPP.get(quant, 0.58) + 0.000008 * (active_b or params_b) * ctx + 0.5


def bandwidth(name):
    low = (name or "").lower()
    for key in sorted(BANDWIDTH, key=len, reverse=True):
        if key in low:
            return BANDWIDTH[key]
    return 0


def estimate_speed(m, quant, mode, hw, required, vram):
    active = m["active_b"] or m["params_b"]
    bw = bandwidth(hw["gpus"][0]["name"]) if hw["gpus"] else 0
    if bw and mode in ("gpu", "cpu_offload"):
        model_gb = active * QUANT_BYTES.get(quant, 0.5)
        if mode == "gpu":
            tps = bw / max(model_gb, 0.1) * 0.55
        else:
            frac = (required - vram) / required if required else 0.5
            eff = 1 / (frac / 55 + (1 - frac) / bw)
            tps = eff / max(model_gb, 0.1) * 0.55
        return tps * (0.8 if m["moe"] else 1)
    backend = hw["backend"] if mode != "cpu_only" else ("cpu_arm" if hw["backend"] in ("cpu_arm", "metal") else "cpu_x86")
    return FALLBACK_K.get(backend, 70) / max(active, 0.1) * QUANT_SPEED.get(quant, 1.0)


def quality(m, quant):
    p, name = m["params_b"], m["id"].lower()
    base = 30 if p < 1 else 45 if p < 3 else 60 if p < 7 else 75 if p < 10 else 82 if p < 20 else 89 if p < 40 else 95
    base += 2 if "qwen" in name else 3 if "deepseek" in name else 2 if "llama" in name else 1 if ("mistral" in name or "gemma" in name) else 0
    base += 4 if "qwen3" in name else 2 if "qwen2.5" in name else 0
    base += QUANT_PENALTY.get(quant, 0)
    return max(0, min(100, base))


def fit_level(required, budget, mode, unified, vram):
    if mode == "gpu" and not unified:
        level = "perfect" if vram >= required * 1.5 else "good" if vram >= required * 1.2 else "marginal"
    else:
        ratio = required / budget if budget else 9
        level = "perfect" if ratio <= .5 else "good" if ratio <= .78 else "marginal"
        if mode == "cpu_offload" and level == "perfect":
            level = "good"
    if level == "marginal" and required <= budget * .78:
        level = "good"
    return level


def engine_for(m, hw):
    fmt = m["format"]
    if fmt == "ollama":
        return "ollama"
    if fmt == "gguf":
        return "llama.cpp"
    if fmt == "mlx":
        return "mlx"
    return "vllm"


def servable(m, hw):
    """Engines that run on this hardware: MLX on Apple Silicon only, vLLM on NVIDIA/AMD Linux only."""
    e = engine_for(m, hw)
    if e == "mlx":
        return hw["backend"] == "metal"
    if e == "vllm":
        return hw["backend"] in ("cuda", "rocm") and hw["os"] == "Linux"
    return True


def rank(hw, models=None, gpus=None, ctx=32768, quant="", use_case="general", search="", fit_only=False,
         engine="", ignore_gpu=False, ignore_ram=False, manual=None, sort="score", limit=300):
    """Every model, how it fits: [{model…, fit, run_mode, required_gb, quant, ctx, tps, score, engine}], best first.
    gpus: how many of the biggest group's GPUs to use (0: memory only; None: all of them)."""
    hw = dict(hw)
    if manual:                                       # what-if: these numbers instead of what was found
        n, each, ram = int(manual.get("gpus") or 0), float(manual.get("vram") or 0), float(manual.get("ram") or 0)
        backend = manual.get("backend") or ("cuda" if n else "cpu_x86")
        hw.update(gpus=[{"index": i, "name": manual.get("name") or "GPU", "vram_gb": each} for i in range(n)],
                  backend=backend, unified_memory=backend == "metal")
        hw["gpu_groups"] = [{"name": manual.get("name") or "GPU", "vram_each": each, "count": n, "indices": list(range(n))}] if n else []
        if ram:
            hw["total_ram_gb"] = hw["available_ram_gb"] = ram
    group = (hw.get("gpu_groups") or [None])[0]
    count = 0 if ignore_gpu or not group else group["count"] if gpus is None else max(0, min(int(gpus), group["count"]))
    vram_each = group["vram_each"] if group else 0
    vram = vram_each * count
    avail = 0 if ignore_ram else hw["available_ram_gb"]
    total = 0 if ignore_ram else hw["total_ram_gb"]
    unified = hw.get("unified_memory") or hw["backend"] == "metal"
    words = [w for w in re.split(r"\s+", (search or "").lower()) if w]
    out = []
    for m in models if models is not None else catalog():
        if not m.get("params_b") or not servable(m, hw):
            continue
        eng = engine_for(m, hw)
        if engine and eng != engine:
            continue
        if words and not all(w in (m["id"] + " " + m["use_case"] + " " + eng).lower() or _num_match(w, m) for w in words):
            continue
        q = m["quant"] or quant or "Q4_K_M"
        if quant and m["quant"] and m["format"] != "ollama" and QUANT_BPP.get(m["quant"], 0) and \
                abs(QUANT_BPP.get(m["quant"], 0) - QUANT_BPP.get(quant, 0)) > .2:
            continue                                  # pre-quantized at another width
        # GGUF and Ollama run on one GPU's memory (layers split across GPUs is slower; vLLM shards across them)
        eff_vram = vram_each if (eng in ("llama.cpp", "ollama") and count) else vram
        mode, req, c = None, 0, min(ctx, m["context"] or ctx)
        while c >= 1024:
            req = estimate_memory_gb(m["params_b"], m["active_b"], q, c)
            if eff_vram > 0 and req <= eff_vram:
                mode = "gpu"
            elif eff_vram > 0 and req <= avail and eng in ("llama.cpp", "ollama"):
                mode = "cpu_offload"
            elif eff_vram <= 0 and req <= avail and eng in ("llama.cpp", "ollama"):
                mode = "cpu_only"
            if mode:
                break
            c //= 2
        if not mode:
            c = min(ctx, m["context"] or ctx)
            req = estimate_memory_gb(m["params_b"], m["active_b"], q, c)
            row = dict(m, engine=eng, quant=q, ctx=c, required_gb=round(req, 1), run_mode="no_fit", fit="too_tight", tps=0, score=0)
            if not fit_only:
                out.append(row)
            continue
        budget = max(total, avail, eff_vram) if unified else (eff_vram if mode == "gpu" else avail)
        level = fit_level(req, budget, mode, unified, eff_vram)
        tps = estimate_speed(m, q, mode, hw, req, eff_vram)
        uc = m["use_case"] if m["use_case"] in WEIGHTS else "general"
        qual = min(100, quality(m, q) + (6 if uc == use_case and use_case != "general" else 0))
        speed = min(100, tps / SPEED_TARGET.get(uc, 40) * 100)
        ratio = req / budget if budget else 1
        fit = 60 + ratio / .5 * 40 if ratio <= .5 else 100 if ratio <= .8 else 70 if ratio <= .9 else 50
        context = 100 if c >= CTX_TARGET[uc] else 70 if c >= CTX_TARGET[uc] / 2 else 30
        w = WEIGHTS[uc]
        score = qual * w[0] + speed * w[1] + fit * w[2] + context * w[3]
        out.append(dict(m, engine=eng, quant=q, ctx=c, required_gb=round(req, 1), run_mode=mode, fit=level,
                        tps=round(tps, 1), score=round(score, 1)))
    keys = {"score": lambda r: r["score"], "speed": lambda r: r["tps"], "vram": lambda r: r["required_gb"],
            "params": lambda r: r["params_b"], "context": lambda r: r["ctx"], "newest": lambda r: r.get("updated") or ""}
    out.sort(key=keys.get(sort, keys["score"]), reverse=True)
    return out[:limit]


def _num_match(word, m):
    n = re.fullmatch(r"(\d+(?:\.\d+)?)b", word)
    return bool(n) and abs(float(n[1]) - m["params_b"]) <= max(5, m["params_b"] * .08)


# --- GGUF files in a repo ---

def gguf_files(repo):
    """The repo's GGUF quants: [{quant, include, files, size_gb}] (split files together; projectors left out)."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo or ""):
        raise CookbookError("give a Hugging Face repo like org/model-GGUF")
    data, _ = http_json(f"https://huggingface.co/api/models/{repo}?blobs=true", token=load().get("hf_token") or None)
    groups = {}
    for s in data.get("siblings") or []:
        name = s.get("rfilename", "")
        if not name.lower().endswith(".gguf") or "mmproj" in name.lower():
            continue
        base = re.sub(r"-\d{5}-of-\d{5}(?=\.gguf$)", "", name)
        q = re.search(r"(IQ\d_[A-Z0-9_]+|Q\d_K_[SML]|Q\d_K|Q\d_\d|Q\d_K_XL|BF16|F16|F32|MXFP4|UD-[A-Z0-9_]+)", name, re.I)
        g = groups.setdefault(base, {"quant": q[1].upper() if q else Path(base).stem, "files": [], "size_gb": 0})
        g["files"].append(name)
        g["size_gb"] += (s.get("size") or 0) / 1e9
    out = []
    for base, g in groups.items():
        include = base if len(g["files"]) == 1 else re.sub(r"\.gguf$", "-*-of-*.gguf", base)
        out.append({"quant": g["quant"], "include": include, "files": sorted(g["files"]), "size_gb": round(g["size_gb"], 2)})
    order = ["Q4_K_M", "Q4_K_S", "IQ4_XS", "MXFP4", "Q5_K_M", "Q6_K", "Q8_0", "Q3_K_M", "BF16", "F16"]
    out.sort(key=lambda g: (order.index(g["quant"]) if g["quant"] in order else 50, g["size_gb"]))
    return out


# --- tasks: downloads, serves, installs; each a runner on its machine ---

def runner(task_id, body, done_word=None):
    """The runner script's text: runs body in the background, keeps its pid, says how it ended."""
    tail = f'[ $code -eq 0 ] && echo "{done_word}" || echo "FAILED (exit $code)"' if done_word else ":"
    return f'''#!/bin/bash
cd "$HOME"
echo $$ > "$RUN/{task_id}.pid"
if [ -f "$RUN/{task_id}.env" ]; then . "$RUN/{task_id}.env"; rm -f "$RUN/{task_id}.env"; fi
set -m   # the task gets its own process group, so stopping it stops everything it started
(
{body}
) &
child=$!
echo $child > "$RUN/{task_id}.child"
wait $child
code=$?
echo ""
{tail}
echo "=== Process exited with code $code ==="
'''


def start(srv, task_id, body, done_word=None, env=None):
    """Starts a runner detached on the server (it outlives this connection and nanocode). env: secrets (tokens,
    keys) for it, written to a file only the user can read; the runner reads it and deletes it, so they're never
    in a script, a command line or `ps`."""
    script = runner(task_id, body, done_word)
    secret = "".join(f"export {k}={q(v)}\n" for k, v in (env or {}).items() if v)
    launch = ((f"(umask 077; cat > \"$RUN/{task_id}.env\" <<'NANOCODE_ENV'\n{secret}NANOCODE_ENV\n)\n" if secret else "")
              + f"cat > \"$RUN/{task_id}.sh\" <<'NANOCODE_RUNNER'\n{script}NANOCODE_RUNNER\n"
              f"chmod +x \"$RUN/{task_id}.sh\"\n"
              f"RUN=\"$RUN\" nohup bash \"$RUN/{task_id}.sh\" > \"$RUN/{task_id}.log\" 2>&1 < /dev/null &\n"
              "sleep 0.3; echo started\n")
    code, out = run(srv, launch, timeout=30)
    if "started" not in out:
        raise CookbookError(f"couldn't start it on {srv['name']}: {out.strip()[-300:]}")


def new_id(kind):
    return f"{kind}-{secrets.token_hex(4)}"


def q(s):
    return shlex.quote(str(s))


HF_ENV = '''export HF_HUB_ENABLE_HF_TRANSFER=0
if ! command -v hf >/dev/null 2>&1 && ! command -v huggingface-cli >/dev/null 2>&1; then
  echo "Installing the Hugging Face downloader (huggingface_hub)..."
  pip_i "huggingface_hub[cli]" || exit 1
fi
HFCLI=hf; command -v hf >/dev/null 2>&1 || HFCLI="huggingface-cli"
'''


def download_body(repo, include, token):
    if model_format(repo) == "ollama":               # Ollama pulls through its server: one is started if none runs
        return ('command -v ollama >/dev/null 2>&1 || { echo "ollama isn\'t installed (Dependencies: Ollama)"; exit 127; }\n'
                'srv=""\n'
                'if ! curl -s -m 2 http://127.0.0.1:11434/api/version >/dev/null; then\n'
                '  echo "Starting Ollama for the download"; ollama serve > /dev/null 2>&1 & srv=$!\n'
                '  for i in $(seq 60); do curl -s -m 2 http://127.0.0.1:11434/api/version >/dev/null && break; sleep 1; done\n'
                'fi\n'
                f'ollama pull {q(repo)} < /dev/null; code=$?\n'
                '[ -n "$srv" ] && kill $srv 2>/dev/null\n'
                'exit $code')
    inc = f" --include {q(include)}" if include else ""
    return PIP + HF_ENV + f'''n=0; code=1; last=$(mktemp)
while [ $n -lt 10 ]; do
  n=$((n+1)); $HFCLI download {q(repo)}{inc} < /dev/null 2>&1 | tee "$last"; code=${{PIPESTATUS[0]}}
  [ $code -eq 0 ] && break
  if grep -qiE "Repository ?Not ?Found|404 Client Error|401 Client Error|403 Client Error|gated repo|GatedRepoError" "$last"; then break; fi
  echo "Download attempt $n failed (exit $code), trying again in 30s..."; sleep 30
done
rm -f "$last"
exit $code'''


def check_repo(repo):
    repo = str(repo or "").strip()
    m = re.match(r"^https?://(?:huggingface\.co|hf\.co)/([\w.-]+/[\w.-]+)", repo)
    if m:
        repo = m[1]
    repo = re.sub(r"^(hf://|hf\.co/)", "", repo)
    if re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or re.fullmatch(r"[\w.-]+(:[\w.-]+)?", repo) and ":" in repo:
        return repo
    if re.fullmatch(r"[\w.-]+", repo):               # an Ollama name without a tag
        return repo + ":latest"
    raise CookbookError("give a Hugging Face repo (org/model), its link, or an Ollama model (qwen3:8b)")


def download(data):
    """Starts a download: {"server", "repo", "include"?, "then_serve"?}."""
    st = load()
    srv = server(data.get("server"), st)
    repo = check_repo(data.get("repo"))
    include = str(data.get("include") or "").strip()
    if include and not re.fullmatch(r"[\w.*/ -]+\.gguf|[\w.*/-]+", include):
        raise CookbookError("that file pattern has characters it can't have")
    for t in st["tasks"]:
        if t["kind"] == "download" and t["server"] == srv["id"] and t["repo"] == repo and t.get("include", "") == include \
                and t["status"] in ("running", "starting"):
            raise CookbookError("it's being downloaded already")
    tid = new_id("download")
    task = {"id": tid, "kind": "download", "server": srv["id"], "repo": repo, "include": include, "status": "running",
            "started": time.time(), "name": repo.split("/")[-1] + (f" · {_quant_of(include)}" if include else ""),
            "then_serve": data.get("then_serve") if isinstance(data.get("then_serve"), dict) else None}
    start(srv, tid, download_body(repo, include, st.get("hf_token")), "DOWNLOAD_OK", env={"HF_TOKEN": st.get("hf_token")})
    with _lock:
        st = load()
        st["tasks"].append(task)
        save(st)
    return task


def _quant_of(include):
    m = re.search(r"(IQ\d_[A-Z0-9_]+|Q\d_K_[SML]|Q\d_K|Q\d_\d|BF16|F16|MXFP4)", include or "", re.I)
    return m[1].upper() if m else ""


# --- what's on a machine already ---

SCAN = r'''
python3 - <<'PYEOF'
import json, os, re, urllib.request
roots = []
for v in ("HUGGINGFACE_HUB_CACHE", "HF_HUB_CACHE"):
    if os.environ.get(v): roots.append(os.environ[v])
if os.environ.get("HF_HOME"): roots.append(os.path.join(os.environ["HF_HOME"], "hub"))
roots.append(os.path.expanduser("~/.cache/huggingface/hub"))
out, seen = [], set()
for root in roots:
    if not os.path.isdir(root) or root in seen: continue
    seen.add(root)
    for d in sorted(os.listdir(root)):
        if not d.startswith("models--"): continue
        repo = d[8:].replace("--", "/", 1)
        base = os.path.join(root, d)
        size, incomplete = 0, False
        for dp, _, files in os.walk(os.path.join(base, "blobs")):
            for f in files:
                if f.endswith(".incomplete"): incomplete = True
                try: size += os.path.getsize(os.path.join(dp, f))
                except OSError: pass
        snap, ggufs, config = os.path.join(base, "snapshots"), [], False
        path = ""
        if os.path.isdir(snap):
            for rev in os.listdir(snap):
                for dp, _, files in os.walk(os.path.join(snap, rev)):
                    for f in files:
                        full = os.path.join(dp, f)
                        if f.lower().endswith(".gguf"):
                            try: s = os.path.getsize(full)
                            except OSError: s = 0
                            ggufs.append({"name": f, "path": full, "size": s, "mmproj": "mmproj" in f.lower()})
                        if f == "config.json": config = True; path = os.path.join(snap, rev)
        out.append({"repo": repo, "size": size, "incomplete": incomplete, "gguf": ggufs, "has_config": config,
                    "path": path, "kind": "hf"})
try:
    tags = json.load(urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2)).get("models", [])
    for t in tags:
        out.append({"repo": t.get("name"), "size": t.get("size", 0), "incomplete": False, "gguf": [], "kind": "ollama",
                    "params": (t.get("details") or {}).get("parameter_size", ""), "quant": (t.get("details") or {}).get("quantization_level", "")})
except Exception:
    pass
print("SCAN=" + json.dumps(out))
PYEOF
'''


def cached(sid="local"):
    """The models already downloaded on the server: Hugging Face's cache and Ollama's."""
    srv = server(sid)
    code, out = run(srv, SCAN, timeout=60)
    m = re.search(r"^SCAN=(.*)$", out, re.M)
    if not m:
        raise CookbookError(f"couldn't look at {srv['name']}'s models: {out.strip()[-300:]}")
    rows = []
    for r in json.loads(m[1]):
        if r["kind"] == "ollama":
            r["engines"] = ["ollama"]
        else:
            fmt = model_format(r["repo"]) if not r["gguf"] else "gguf"
            if r["gguf"]:
                r["engines"] = ["llama.cpp"]
            elif fmt == "mlx":
                r["engines"] = ["mlx"]
            elif r["has_config"]:
                r["engines"] = ["vllm", "mlx"]
            else:
                continue
        r["gguf"] = sorted(r["gguf"], key=lambda g: g["name"])
        rows.append(r)
    return rows


# --- serving ---

TOOL_PARSERS = (("qwen3-coder", "qwen3_coder"), ("qwen", "hermes"), ("gpt-oss", "openai"), ("llama-3", "llama3_json"),
                ("llama3", "llama3_json"), ("mistral", "mistral"), ("devstral", "mistral"), ("deepseek", "deepseek_v3"),
                ("glm", "glm45"), ("kimi", "kimi_k2"), ("hermes", "hermes"), ("gemma", "pythonic"))


def tool_parser(name):
    low = name.lower()
    return next((p for k, p in TOOL_PARSERS if k in low), "hermes")


def used_ports(st, sid):
    return {t.get("port") for t in st["tasks"] if t["kind"] == "serve" and t["server"] == sid and t["status"] in ("running", "ready", "starting")}


def free_port(st, sid, start=8081):
    used = used_ports(st, sid)
    p = start
    while p in used:
        p += 1
    return p


PORTS = 'for p in {ports}; do (exec 3<>/dev/tcp/127.0.0.1/$p) 2>/dev/null && echo "used=$p"; done; echo ports-checked'


def ports_in_use(srv, ports):
    """Which of these ports something listens on, on the machine (any program, not only the Cookbook's)."""
    code, out = run(srv, PORTS.replace("{ports}", " ".join(str(int(p)) for p in ports)), timeout=20)
    if "ports-checked" not in out:
        return set()                                 # couldn't tell: the engine says so if it's taken
    return {int(x) for x in re.findall(r"^used=(\d+)$", out, re.M)}


def pick_port(st, srv, wanted=None):
    """wanted, if nothing listens there; else (no port asked for) the first free one from 8081 (8080 is LocalAI's and llama-server's own default)."""
    if wanted:
        if wanted in ports_in_use(srv, [wanted]):
            free = pick_port(st, srv)
            raise CookbookError(f"port {wanted} is taken on {srv['name']} by another program: use {free}")
        return wanted
    mine = used_ports(st, srv["id"])
    candidates = [p for p in range(8081, 8131) if p not in mine]
    busy = ports_in_use(srv, candidates)
    return next((p for p in candidates if p not in busy), candidates[0])


def serve_command(srv, f, key):
    """The command line for an engine (each value quoted). f: the form's fields."""
    eng = f["engine"]
    host = "127.0.0.1" if not srv.get("host") else "0.0.0.0"
    port, ctx = int(f["port"]), int(f.get("ctx") or 0)
    extra = " ".join(q(a) for a in shlex.split(str(f.get("extra") or "")))
    name = f["served_name"]
    if eng == "llama.cpp":
        # its key: LLAMA_API_KEY, from the runner's private file. On the GPU there's no -ngl: llama-server fits the
        # layers (and, with no -c, the context) to the memory that's free. -ngl 999 turns that off, and a model that
        # doesn't fit then fails on its first request ("Compute error"). An older llama-server, without --fit, is
        # given -ngl 999 by the runner ($NGL in serve()).
        parts = ["llama-server", "--model", q(f["file"]), "--host", host, "--port", str(port), "--jinja", "--alias", q(name)]
        if f.get("cpu"):
            parts += ["-ngl", "0"]
        if ctx:
            parts += ["-c", str(ctx)]
        if not f.get("cpu"):
            parts += ["--flash-attn", "auto"]
        if f.get("kv") in ("q8_0", "q4_0"):
            parts += ["--cache-type-k", f["kv"], "--cache-type-v", f["kv"]]
        if f.get("mmproj"):
            parts += ["--mmproj", q(f["mmproj"])]
        gpus = f.get("gpus")
    elif eng == "vllm":
        parts = ["vllm", "serve", q(f["model"]), "--host", host, "--port", str(port), "--served-model-name", q(name),
                 "--gpu-memory-utilization", str(float(f.get("gpu_mem") or 0.9)),   # its key: VLLM_API_KEY
                 "--tensor-parallel-size", str(int(f.get("tp") or 1))]
        if ctx:
            parts += ["--max-model-len", str(ctx)]
        if f.get("tools", True):
            parts += ["--enable-auto-tool-choice", "--tool-call-parser", q(f.get("tool_parser") or tool_parser(f["model"]))]
        gpus = f.get("gpus")
    elif eng == "mlx":
        parts = ["python3", "-m", "mlx_lm.server", "--model", q(f["model"]), "--host", host, "--port", str(port)]
        gpus = None
    elif eng == "ollama":
        env = f"OLLAMA_HOST={host}:{port}" + (f" OLLAMA_CONTEXT_LENGTH={ctx}" if ctx else "")
        return f"{env} ollama serve" + (f" {extra}" if extra else "")
    else:
        raise CookbookError(f"unknown engine '{eng}'")
    cmd = " ".join(parts) + (f" {extra}" if extra else "")
    if gpus and re.fullmatch(r"[\d,]+", str(gpus)):
        cmd = f"CUDA_VISIBLE_DEVICES={gpus} HIP_VISIBLE_DEVICES={gpus} " + cmd
    return cmd


def serve_fields(data, st, srv):
    eng = str(data.get("engine") or "")
    if eng not in ENGINES:
        raise CookbookError("pick an engine: llama.cpp, Ollama, vLLM or MLX")
    f = {"engine": eng, "model": str(data.get("model") or "").strip(), "file": str(data.get("file") or "").strip(),
         "mmproj": str(data.get("mmproj") or "").strip(), "extra": str(data.get("extra") or "")[:500],
         "cpu": bool(data.get("cpu")), "kv": str(data.get("kv") or ""), "tools": data.get("tools", True) is not False,
         "tool_parser": re.sub(r"[^\w-]", "", str(data.get("tool_parser") or "")), "gpus": str(data.get("gpus") or ""),
         "tp": int(data.get("tp") or 1), "gpu_mem": min(0.98, max(0.3, float(data.get("gpu_mem") or 0.9)))}
    try:
        f["ctx"] = max(0, min(1_048_576, int(data.get("ctx") or 0)))
        f["port"] = int(data.get("port") or (11434 if eng == "ollama" else free_port(st, srv["id"])))
    except ValueError:
        raise CookbookError("the port and context are numbers") from None
    if not 1024 <= f["port"] <= 65535:
        raise CookbookError("the port is a number from 1024 to 65535")
    if eng == "llama.cpp" and not f["file"].lower().endswith(".gguf"):
        raise CookbookError("pick the GGUF file to serve")
    if eng in ("vllm", "mlx") and not f["model"]:
        raise CookbookError("which model? (a Hugging Face repo, or its folder)")
    if eng == "ollama" and not f["model"]:
        raise CookbookError("which Ollama model?")
    try:
        shlex.split(f["extra"])
    except ValueError:
        raise CookbookError("the extra arguments have an unclosed quote") from None
    base = (f["model"] or Path(f["file"]).name).split("/")[-1]
    base = re.sub(r"(-\d{5}-of-\d{5})?\.gguf$", "", base)
    f["served_name"] = re.sub(r"[^\w.:-]", "-", str(data.get("served_name") or base))[:80] or "model"
    if eng == "ollama":
        f["served_name"] = ollama_model_name(f["model"], f["ctx"])
    if eng == "mlx":                                  # mlx_lm.server loads whatever model a request names: it's the repo
        f["served_name"] = f["model"]
    return f


# a llama-server that can't fit a model to memory by itself (no --fit) puts every layer on the GPU, as before it could
LLAMA_NGL = 'NGL=""; llama-server --help 2>&1 | grep -q -- "--fit" || NGL="-ngl 999"\n'


def ollama_model_name(model, ctx):
    """The Ollama model that's served: the one asked for or, when a context is asked for, a copy of it made with
    that num_ctx (qwen3:8b-ctx16k). Ollama's OpenAI API can't be told the context, and an Ollama that's running
    already ignores OLLAMA_CONTEXT_LENGTH. The copy shares the weights, so it takes no space."""
    if not ctx:
        return model
    name = model if ":" in model.rsplit("/", 1)[-1] else model + ":latest"
    size = f"{ctx // 1024}k" if ctx % 1024 == 0 else str(ctx)
    return re.sub(r"-ctx\w+$", "", name) + f"-ctx{size}"


def ollama_body(f, cmd, tid):
    """Ollama: one server for every model. It's started if it isn't running on the port, the model is pulled if
    it isn't there, and the copy with the context asked for is made. Ready only after all that."""
    port, model, served, ctx = f["port"], q(f["model"]), q(f["served_name"]), int(f.get("ctx") or 0)
    api = f"http://127.0.0.1:{port}"
    make = ""
    if f["served_name"] != f["model"]:
        make = (f"printf 'FROM %s\\nPARAMETER num_ctx %s\\n' {model} {ctx} > \"$RUN/{tid}.Modelfile\"\n"
                f"ollama create {served} -f \"$RUN/{tid}.Modelfile\" < /dev/null 2>&1 | tail -n 2\n"
                f"[ ${{PIPESTATUS[0]}} -eq 0 ] || fail \"couldn't make {f['served_name']} with a {ctx} context\"\n"
                f"rm -f \"$RUN/{tid}.Modelfile\"\n")
    return (f'command -v ollama >/dev/null 2>&1 || {{ echo "ollama isn\'t installed (Dependencies: Ollama)"; exit 127; }}\n'
            f"export OLLAMA_HOST=127.0.0.1:{port}\n"
            'srv=""\n'
            'fail() { echo "$1"; [ -n "$srv" ] && kill $srv 2>/dev/null; exit 1; }\n'
            f"if curl -s -m 2 {api}/api/version >/dev/null; then\n"
            f'  echo "Ollama is running already on port {port}"\n'
            "else\n"
            f'  echo "Starting Ollama on port {port}"\n'
            f"  {cmd} &\n"
            "  srv=$!\n"
            f"  for i in $(seq 60); do curl -s -m 2 {api}/api/version >/dev/null && break; kill -0 $srv 2>/dev/null || exit 1; sleep 1; done\n"
            "fi\n"
            f"ollama show {model} >/dev/null 2>&1 || ollama pull {model} < /dev/null || fail \"couldn't pull {f['model']}\"\n"
            f'{make}echo "Ollama API ready on port {port}"\n'
            'if [ -n "$srv" ]; then wait $srv; else exec sleep 2147483647; fi')


def serve(data):
    """Starts serving a model: {"server", "engine", "model" | "file", "port"?, "ctx"?, …}; dry_run: only the command."""
    st = load()
    srv = server(data.get("server"), st)
    f = serve_fields(data, st, srv)
    if data.get("dry_run"):
        return {"command": serve_command(srv, f, "<key>")}
    for t in st["tasks"]:
        if t["kind"] == "serve" and t["server"] == srv["id"] and t.get("port") == f["port"] and t["status"] in ("running", "ready", "starting") \
                and not (f["engine"] == t.get("engine") == "ollama"):   # one Ollama serves every model
            raise CookbookError(f"port {f['port']} is in use by {t['name']}: stop it, or pick another port")
    if f["engine"] != "ollama":                        # Ollama may be running already: its body handles that
        f["port"] = pick_port(st, srv, int(data["port"]) if data.get("port") else None)
    key = "nc-" + secrets.token_urlsafe(18)
    cmd = serve_command(srv, f, key)
    tid = new_id("serve")
    body = cmd
    if f["engine"] == "ollama":
        body = ollama_body(f, cmd, tid)
    elif f["engine"] == "llama.cpp":
        gpu_layers = "" if f.get("cpu") or re.search(r"(^|\s)(-ngl|--n-gpu-layers|--gpu-layers)\b", f["extra"]) else LLAMA_NGL
        body = ('command -v llama-server >/dev/null 2>&1 || { echo "llama-server isn\'t installed (Dependencies: llama.cpp)"; exit 127; }\n'
                + gpu_layers + (cmd.replace("llama-server ", "llama-server $NGL ", 1) if gpu_layers else cmd))
    elif f["engine"] == "vllm":
        body = ('command -v vllm >/dev/null 2>&1 || { echo "vllm isn\'t installed (Dependencies: vLLM)"; exit 127; }\n' + cmd)
    elif f["engine"] == "mlx":
        body = ('python3 -c "import mlx_lm" 2>/dev/null || { echo "mlx_lm isn\'t installed (Dependencies: MLX)"; exit 127; }\n' + cmd)
    task = {"id": tid, "kind": "serve", "server": srv["id"], "engine": f["engine"], "model": f["model"] or f["file"],
            "name": f["served_name"] + (f" · {_quant_of(f['file'])}" if _quant_of(f["file"]) and _quant_of(f["file"]) not in f["served_name"].upper() else ""),
            "served_name": f["served_name"], "port": f["port"], "key": key if f["engine"] in ("llama.cpp", "vllm") else "",
            "base_url": f"http://{address_of(srv) if srv.get('host') else '127.0.0.1'}:{f['port']}/v1",
            "command": serve_command(srv, f, "<key>"), "fields": {k: v for k, v in f.items()}, "status": "starting",
            "started": time.time(), "use": bool(data.get("use"))}
    secrets_ = {"llama.cpp": {"LLAMA_API_KEY": key}, "vllm": {"VLLM_API_KEY": key, "HF_TOKEN": st.get("hf_token")}}
    start(srv, tid, body, env=secrets_.get(f["engine"]))
    with _lock:
        st = load()
        st["tasks"].append(task)
        save(st)
    return public_task(task)


# --- installing what's needed ---

def install_body(what, hw):
    pip = PIP
    if what == "hf":
        return pip + 'pip_i "huggingface_hub[cli]" hf_transfer'
    if what == "vllm":
        if hw["os"] != "Linux" or hw["backend"] not in ("cuda", "rocm"):
            raise CookbookError("vLLM runs on Linux with an NVIDIA or AMD GPU")
        return pip + "pip_i vllm"
    if what == "mlx":
        if hw["backend"] != "metal":
            raise CookbookError("MLX runs on Apple Silicon Macs")
        return pip + "pip_i mlx-lm"
    if what == "llama.cpp":
        if "brew" in hw["tools"]:
            return "brew install llama.cpp"
        flags = "-DGGML_CUDA=ON" if hw["backend"] == "cuda" else "-DGGML_HIP=ON" if hw["backend"] == "rocm" else ""
        return f'''for t in git cmake; do command -v $t >/dev/null || {{ echo "$t isn't installed: install git, cmake and a C++ compiler first"; exit 1; }}; done
D="$HOME/.nanocode-cookbook/llama.cpp"
[ -d "$D/.git" ] && git -C "$D" pull --ff-only || git clone --depth 1 https://github.com/ggml-org/llama.cpp "$D"
cmake -S "$D" -B "$D/build" -DCMAKE_BUILD_TYPE=Release {flags} && cmake --build "$D/build" --config Release -j --target llama-server
mkdir -p "$HOME/.nanocode-cookbook/bin" && ln -sf "$D/build/bin/llama-server" "$HOME/.nanocode-cookbook/bin/llama-server"
echo "llama-server is in ~/.nanocode-cookbook/bin"'''
    if what == "ollama":
        if "brew" in hw["tools"]:
            return "brew install ollama"
        raise CookbookError("Ollama installs with sudo on Linux: run  curl -fsSL https://ollama.com/install.sh | sh  on the server")
    raise CookbookError(f"nothing to install called '{what}'")


def install(data):
    st = load()
    srv = server(data.get("server"), st)
    what = str(data.get("what") or "")
    body = install_body(what, hardware(srv["id"]))
    tid = new_id("install")
    task = {"id": tid, "kind": "install", "server": srv["id"], "name": f"Installing {ENGINE_LABEL.get(what, 'the Hugging Face downloader' if what == 'hf' else what)}",
            "what": what, "status": "running", "started": time.time()}
    start(srv, tid, body, "INSTALL_OK")
    with _lock:
        st = load()
        st["tasks"].append(task)
        save(st)
    _hw_cache.pop(srv["id"], None)
    return public_task(task)


def dependencies(sid="local", fresh=False):
    hw = hardware(sid, fresh)
    tools = set(hw["tools"])
    rows = [{"id": "hf", "name": "Hugging Face downloader", "desc": "hf download: gets models from Hugging Face",
             "ok": bool(tools & {"hf", "huggingface-cli"}), "can": True},
            {"id": "llama.cpp", "name": "llama.cpp", "desc": "llama-server: GGUF models on CPU, NVIDIA, AMD and Apple",
             "ok": "llama-server" in tools, "can": True},
            {"id": "ollama", "name": "Ollama", "desc": "Ollama's models, pulled by name" + (" (running)" if "ollama_running" in tools else ""),
             "ok": "ollama" in tools, "can": "brew" in tools,
             "hint": "" if "brew" in tools else "curl -fsSL https://ollama.com/install.sh | sh"},
            {"id": "vllm", "name": "vLLM", "desc": "fast serving of Hugging Face models on NVIDIA and AMD GPUs (Linux)",
             "ok": "vllm" in tools, "can": hw["os"] == "Linux" and hw["backend"] in ("cuda", "rocm"),
             "na": not (hw["os"] == "Linux" and hw["backend"] in ("cuda", "rocm"))},
            {"id": "mlx", "name": "MLX", "desc": "mlx_lm: Hugging Face models on Apple Silicon", "ok": "mlx_lm" in tools,
             "can": hw["backend"] == "metal", "na": hw["backend"] != "metal"}]
    return {"server": sid, "hardware": hw, "packages": rows}


# --- tasks' state: alive?, progress, ready?, what went wrong ---

STATUS = r'''
for id in {ids}; do
  alive=0; [ -f "$RUN/$id.pid" ] && kill -0 "$(cat "$RUN/$id.pid")" 2>/dev/null && alive=1
  echo "@@TASK $id $alive"
  tail -c 6000 "$RUN/$id.log" 2>/dev/null | tr '\r' '\n' | tail -n 60
done
echo "@@END"
'''

PROGRESS_RE = re.compile(r"(\d{1,3})%\|")
OOM_RE = (r"out of memory|OutOfMemory|Insufficient Memory|failed to allocate|insufficient memory|ggml_backend_.*alloc.*failed|"
          r"Compute error|backend is in error state")
DIAGNOSES = [
    (OOM_RE + "|CUDA error: out of memory|failed to allocate|OutOfMemoryError|insufficient memory|ggml_backend_.*alloc.*failed",
     "It ran out of memory.", "Use a smaller context, a smaller quant, or (vLLM) a lower GPU memory share.", "less_ctx"),
    (r"address already in use|bind.*failed|couldn't bind", "The port is taken by another program.", "Pick another port.", "port"),
    (r"isn't installed \(Dependencies", "The engine isn't installed on this server.", "Install it on the Dependencies tab.", "deps"),
    (r"command not found|No such file or directory.*(llama-server|vllm|ollama)", "A program it needs isn't there.",
     "Check the Dependencies tab.", "deps"),
    (r"401|403|gated repo|Access to model .* is restricted|Unauthorized", "Hugging Face refused: the model is gated or needs a token.",
     "Accept its license on huggingface.co and set your token in Settings.", "token"),
    (r"max_model_len.*(greater|larger)|exceeds the model's|context.*too large|n_ctx.*greater",
     "The context is larger than the model or memory allows.", "Use a smaller context.", "less_ctx"),
    (r"trust_remote_code|trust-remote-code", "The model needs custom code.", "Add --trust-remote-code to the extra arguments.", "trust"),
    (r"no CUDA GPUs|CUDA driver version is insufficient|NVIDIA driver|nvml", "The GPU driver isn't working for it.",
     "Check nvidia-smi on the server; update the driver.", ""),
    (r"Repository Not Found|404 Client Error|does not exist", "There's no such model on Hugging Face.", "Check the name.", ""),
    (r"failed to load model|error loading model|unknown model architecture", "The engine couldn't load this model.",
     "Update the engine (Dependencies), or try another quant or engine.", "deps"),
    (r"Traceback \(most recent call last\)", "It stopped with an error.", "The log below has the details.", ""),
]
READY_RE = re.compile(r"server is listening on|Uvicorn running on|Application startup complete|Ollama API ready on port|"
                      r"Starting httpd|main: server is listening", re.I)


def diagnose(log):
    for pat, msg, tip, fix in DIAGNOSES:
        if re.search(pat, log, re.I):
            return {"message": msg, "suggestion": tip, "fix": fix}
    return None


def parse_status(out):
    found, cur, lines = {}, None, []
    for line in out.splitlines():
        if line.startswith("@@TASK ") or line == "@@END":
            if cur:
                found[cur[0]] = {"alive": cur[1], "log": "\n".join(lines)}
            if line == "@@END":
                break
            _, tid, alive = line.split()
            cur, lines = (tid, alive == "1"), []
        elif cur:
            lines.append(line)
    return found


def download_progress(log):
    """(percent, speed) from the downloader's progress bars."""
    pct = [int(x) for x in PROGRESS_RE.findall(log)]
    agg = re.findall(r"(?:Fetching \d+ files|Downloading \(incomplete total[^)]*\)):\s+(\d{1,3})%", log)
    speed = re.findall(r"(\d+(?:\.\d+)?\s?[kMG]B/s)", log)
    p = int(agg[-1]) if agg else (pct[-1] if pct else None)
    return p, speed[-1] if speed else ""


def probe(url, key, timeout=2.5):
    try:
        r = nc.httpx.get(url.rstrip("/") + "/models", headers={"Authorization": f"Bearer {key}"} if key else {}, timeout=timeout)
        return r.status_code == 200
    except Exception:
        return False


def served_context(task, timeout=3):
    """The context a server picked itself (none was asked for): llama-server's from /props (it fits it to the
    memory), vLLM's max_model_len from its model list. 0 when it doesn't say."""
    headers = {"Authorization": f"Bearer {task['key']}"} if task.get("key") else {}
    try:
        if task.get("engine") == "llama.cpp":
            data = nc.httpx.get(re.sub(r"/v1$", "", task["base_url"]) + "/props", headers=headers, timeout=timeout).json()
            n = (data.get("default_generation_settings") or {}).get("n_ctx") or data.get("n_ctx")
        elif task.get("engine") == "vllm":
            data = nc.httpx.get(task["base_url"] + "/models", headers=headers, timeout=timeout).json()
            n = next((m.get("max_model_len") for m in data.get("data") or [] if m.get("max_model_len")), 0)
        else:
            return 0
        return int(n) if isinstance(n, int) and n >= 1024 else 0
    except Exception:
        return 0


def register(task):
    """The served model as a nanocode provider (in the model picker): its name, address and key."""
    from nanokit import providers
    # a provider's name is at most 32 characters: the model's name is shortened, its server and port are kept
    tail = f"-{task['port']}" if task["server"] == "local" else f"-{task['server']}-{task['port']}"
    tail = re.sub(r"[^a-z0-9-]", "-", tail.lower())[-20:]
    base = re.sub(r"[^a-z0-9-]", "-", task["served_name"].split("/")[-1].lower())
    pid = re.sub(r"-+", "-", "cb-" + base[:32 - 3 - len(tail)].strip("-") + tail)
    srv_name = server(task["server"])["name"] if task["server"] != "local" else ""
    label = (task["served_name"] + (f" · {srv_name}" if srv_name else ""))[:40]
    ctx = int((task.get("fields") or {}).get("ctx") or 0) or served_context(task)
    body = {"base_url": task["base_url"], "label": label, "models": [task["served_name"]], "api_key": task.get("key") or "",
            "local": True, "context_tokens": ctx if ctx >= 1024 else ""}   # trimmed to fit it, like LocalAI
    existing = pid in nc.PROVIDERS
    try:
        providers.update_provider(pid, body, create=not existing)
    except ValueError as e:
        return None, str(e)
    return pid, ""


def unregister(task):
    from nanokit import providers
    pid = task.get("provider")
    if not pid:
        return ""
    if nc.st.provider == pid:
        return "it's the provider the chat uses: it stays in the model picker until you switch"
    try:
        providers.remove_provider(pid)
    except ValueError as e:
        return str(e)
    return ""


def public_task(t):
    t = {k: v for k, v in t.items() if k != "key"}
    return t


_refreshing = threading.Lock()
_down = {}                                            # server id -> (when it didn't answer, why)
DOWN_SECONDS = 30


def tasks(refresh=True):
    """Every task with where it is now: status, progress, the log's end, a diagnosis. Starts what comes next
    (a download that finished and was asked to serve; a serve that's ready is added as a provider). One check
    runs at a time: a second page asking meanwhile gets the last known state."""
    if refresh and _refreshing.acquire(blocking=False):
        try:
            return _tasks(True)
        finally:
            _refreshing.release()
    return _tasks(False)


def _tasks(refresh):
    st = load()
    if refresh:
        by_server = {}
        for t in st["tasks"]:
            if t["status"] in ("running", "starting", "ready"):
                by_server.setdefault(t["server"], []).append(t)
        news, unreachable = {}, {}
        for sid, ts in by_server.items():
            down = _down.get(sid)
            if down and time.time() - down[0] < DOWN_SECONDS:
                for t in ts:
                    unreachable[t["id"]] = down[1]
                continue
            try:
                srv = server(sid, st)
                code, out = run(srv, STATUS.replace("{ids}", " ".join(t["id"] for t in ts)), timeout=20)
                news.update(parse_status(out))
                _down.pop(sid, None)
            except CookbookError as e:
                _down[sid] = (time.time(), str(e))
                for t in ts:
                    unreachable[t["id"]] = str(e)
        follow = []
        with _lock:
            fresh = load()
            index = {t["id"]: t for t in fresh["tasks"]}
            for tid, why in unreachable.items():
                if tid in index:
                    index[tid]["unreachable"] = why
            for tid, info in news.items():
                t = index.get(tid)
                if not t:
                    continue
                t.pop("unreachable", None)
                log = info["log"]
                t["log"] = log[-6000:]
                if t["kind"] == "download":
                    p, speed = download_progress(log)
                    t["progress"], t["speed"] = p, speed
                if info["alive"]:
                    if t["kind"] == "serve":
                        reachable = probe(t["base_url"], t.get("key"))
                        oom = re.search(OOM_RE, log, re.I)  # it runs, but a request ran out of memory
                        t["diagnosis"] = {"message": "It ran out of memory on a request.", "fix": "less_ctx",
                                          "suggestion": "Launch it again with a smaller context or quant."} if oom else None
                        # Ollama answers before the model is pulled: it's ready when its runner says so. Once ready,
                        # it stays ready while it runs (requests' log lines push the ready line out of the log's end)
                        said = READY_RE.search(log)
                        if t.get("ready_at") or (said if t.get("engine") == "ollama" else (reachable or said)):
                            if not t.get("ready_at"):
                                t["ready_at"] = time.time()
                                pid, err = register(t)
                                t["provider"], t["register_error"] = pid, err
                            t["status"] = "ready"
                            t["reachable"] = reachable
                        else:
                            t["status"] = "starting"
                            phase = re.findall(r"(loading model|load_tensors|Loading safetensors[^\n]*?(\d+)%|warming up|"
                                               r"Downloading[^\n]*?(\d+)%|Capturing CUDA graph)", log, re.I)
                            t["phase"] = phase[-1][0][:40] if phase else ""
                    continue
                ok = "DOWNLOAD_OK" in log or "INSTALL_OK" in log
                exited = re.search(r"=== Process exited with code (\d+) ===", log)
                if t.get("stopping"):
                    t["status"] = "stopped"
                elif ok or (exited and exited[1] == "0" and t["kind"] != "serve"):
                    t["status"] = "done"
                    if t["kind"] == "download" and t.get("then_serve"):
                        follow.append(t)
                else:
                    t["status"] = "error"
                    t["diagnosis"] = diagnose(log)
                    if t["kind"] == "serve" and t.get("provider"):
                        unregister(t)
                t["ended"] = time.time()
            save(fresh)
            st = fresh
        for t in follow:                              # "Run": a download that finished goes on to be served
            nxt = dict(t.pop("then_serve"))
            try:
                if nxt.get("engine") == "llama.cpp" and not nxt.get("file"):
                    files = [g for m in cached(t["server"]) if m["repo"] == t["repo"] for g in m["gguf"] if not g["mmproj"]]
                    want = _quant_of(t.get("include"))
                    pick = [g for g in files if want and want in g["name"].upper()] or files
                    if pick:
                        nxt["file"] = sorted(pick, key=lambda g: g["name"])[0]["path"]
                nxt["server"] = t["server"]
                serve(nxt)
            except CookbookError as e:
                t["then_error"] = str(e)
            with _lock:
                s2 = load()
                for x in s2["tasks"]:
                    if x["id"] == t["id"]:
                        x.pop("then_serve", None)
                        x["then_error"] = t.get("then_error", "")
                save(s2)
            st = load()
    return [public_task(t) for t in st["tasks"]]


STOP = r'''
id={id}
for sig in TERM KILL; do
  c=$(cat "$RUN/$id.child" 2>/dev/null) && kill -$sig -- -"$c" 2>/dev/null   # the task's whole process group
  for f in child pid; do
    p=$(cat "$RUN/$id.$f" 2>/dev/null) || continue
    pkill -$sig -P "$p" 2>/dev/null; kill -$sig "$p" 2>/dev/null
  done
  [ $sig = TERM ] && sleep 2
done
echo stopped
'''


def check_on_start():
    """When nanocode's server starts: looks at what was running, so a served model that stopped meanwhile leaves
    the model picker (and a ready one is added back). Runs in the background; never raises."""
    try:
        if any(t["status"] in ("running", "starting", "ready") for t in load()["tasks"]):
            tasks()
    except Exception:
        pass


def stop(tid):
    st = load()
    t = next((x for x in st["tasks"] if x["id"] == tid), None)
    if not t:
        raise CookbookError("no such task")
    with _lock:
        s2 = load()
        for x in s2["tasks"]:
            if x["id"] == tid:
                x["stopping"] = True
        save(s2)
    note = ""
    if t["status"] in ("running", "starting", "ready"):
        run(server(t["server"], st), STOP.replace("{id}", tid), timeout=30)
    if t["kind"] == "serve":
        note = unregister(t)
    with _lock:
        s2 = load()
        for x in s2["tasks"]:
            if x["id"] == tid:
                x["status"] = "stopped"
                x["ended"] = time.time()
                if not note:
                    x.pop("provider", None)
        save(s2)
    return {"stopped": True, "note": note}


def remove(tid):
    """Forgets a task that's over (its log on the server goes too)."""
    st = load()
    t = next((x for x in st["tasks"] if x["id"] == tid), None)
    if not t:
        return {"removed": False}
    if t["status"] in ("running", "starting", "ready"):
        stop(tid)
    try:
        run(server(t["server"], st), f'rm -f "$RUN/{tid}".*', timeout=15)
    except CookbookError:
        pass
    with _lock:
        s2 = load()
        s2["tasks"] = [x for x in s2["tasks"] if x["id"] != tid]
        save(s2)
    return {"removed": True}


def log_of(tid):
    st = load()
    t = next((x for x in st["tasks"] if x["id"] == tid), None)
    if not t:
        raise CookbookError("no such task")
    code, out = run(server(t["server"], st), f'tail -c 200000 "$RUN/{tid}.log" 2>/dev/null', timeout=20)
    return out


# --- servers and settings ---

def settings():
    st = load()
    tok = st.get("hf_token") or ""
    pub = ""
    for name in ("id_ed25519.pub", "id_rsa.pub", "id_ecdsa.pub"):
        p = Path.home() / ".ssh" / name
        if p.exists():
            pub = p.read_text().strip()
            break
    return {"servers": servers(st), "hf_token": bool(tok), "hf_token_masked": (tok[:3] + "…" + tok[-4:]) if len(tok) > 8 else "",
            "public_key": pub}


def set_settings(data):
    with _lock:
        st = load()
        if "hf_token" in data:
            tok = str(data["hf_token"] or "").strip()
            if tok and not re.fullmatch(r"hf_[A-Za-z0-9]{10,}", tok):
                raise CookbookError("a Hugging Face token starts with hf_")
            st["hf_token"] = tok
        save(st)
    return settings()


def save_server(data):
    """Adds or changes a server: {"id"?, "name", "host" (user@address), "port"?, "env"? (a Python venv's folder)}."""
    host = check_host(data.get("host"))
    name = re.sub(r"[^\w .-]", "", str(data.get("name") or host.split("@")[-1]))[:40] or host
    try:
        port = int(data.get("port") or 22)
    except ValueError:
        raise CookbookError("the SSH port is a number") from None
    env = str(data.get("env") or "").strip()
    if env and not re.fullmatch(r"[\w./~ -]+", env):
        raise CookbookError("the environment is the folder of a Python venv, like ~/venvs/llm")
    env = env.replace("~/", "$HOME/") if env.startswith("~/") else env
    with _lock:
        st = load()
        sid = str(data.get("id") or "")
        entry_ = {"id": sid or "srv-" + secrets.token_hex(3), "name": name, "host": host, "port": port, "env": env}
        if sid == "local":
            raise CookbookError("this machine can't be changed")
        st["servers"] = [s for s in st["servers"] if s.get("id") != sid] + [entry_] if sid else st["servers"] + [entry_]
        save(st)
    _hw_cache.pop(entry_["id"], None)
    return entry_


def delete_server(sid):
    with _lock:
        st = load()
        if any(t["server"] == sid and t["status"] in ("running", "starting", "ready") for t in st["tasks"]):
            raise CookbookError("something is still running there: stop it first")
        st["servers"] = [s for s in st["servers"] if s.get("id") != sid]
        save(st)
    return {"removed": True}


def ssh_target(srv):
    """(hostname, port) as ssh will really use them (an alias in ~/.ssh/config resolved)."""
    host, port = srv["host"].split("@")[-1], int(srv.get("port") or 22)
    try:
        p = subprocess.run(["ssh", "-G", "-p", str(port), srv["host"]], capture_output=True, text=True, timeout=10)
        conf = dict(line.split(" ", 1) for line in p.stdout.splitlines() if " " in line)
        return conf.get("hostname", host), int(conf.get("port", port))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return host, port


def host_keys(srv):
    """The server's SSH host keys as it presents them now: [(known_hosts line, type, SHA256 fingerprint)]."""
    host, port = ssh_target(srv)
    try:
        scan = subprocess.run(["ssh-keyscan", "-T", "8", "-p", str(port), host], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CookbookError(f"couldn't read {srv['name']}'s host key: {e}") from None
    keys = []
    for line in scan.stdout.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        try:
            fp = subprocess.run(["ssh-keygen", "-l", "-E", "sha256", "-f", "/dev/stdin"], input=line, capture_output=True,
                                text=True, timeout=10).stdout.split()
        except (OSError, subprocess.TimeoutExpired):
            continue
        if len(fp) >= 2:
            keys.append((line.strip(), line.split()[1], fp[1]))
    if not keys:
        raise CookbookError(f"couldn't read {srv['name']}'s host key: {(scan.stderr or 'no answer').strip()[-200:]}")
    order = ["ssh-ed25519", "ecdsa-sha2-nistp256", "ssh-rsa"]
    return sorted(keys, key=lambda k: order.index(k[1]) if k[1] in order else 9)


def test_server(sid):
    """Connects. A server whose host key isn't trusted yet comes back with its fingerprint to confirm (trust_server)."""
    srv = server(sid)
    try:
        code, out = run(srv, 'echo "nanocode-ok $(uname -s)"', timeout=20)
    except UntrustedHost as e:
        if "CHANGED" in str(e):
            raise
        key = host_keys(srv)[0]
        return {"ok": False, "needs_trust": True, "key_type": key[1], "fingerprint": key[2],
                "message": f"First connection to {srv['name']}: check that its {key[1]} key fingerprint is {key[2]}"}
    if "nanocode-ok" not in out:
        raise CookbookError(out.strip()[-300:] or "no answer")
    return {"ok": True, "os": out.split("nanocode-ok", 1)[1].strip()}


def trust_server(sid, fingerprint):
    """Adds the server's host key to ~/.ssh/known_hosts, only if it's still the one with the fingerprint you saw."""
    srv = server(sid)
    if not srv.get("host"):
        raise CookbookError("this machine needs no host key")
    match = [k for k in host_keys(srv) if k[2] == str(fingerprint or "").strip()]
    if not match:
        raise CookbookError("the server's key isn't the one you saw any more: Test it again")
    known = Path.home() / ".ssh" / "known_hosts"
    known.parent.mkdir(mode=0o700, exist_ok=True)
    with open(known, "a") as f:
        f.write(match[0][0] + "\n")
    os.chmod(known, 0o600)
    return test_server(sid)


def make_key():
    """An SSH key for reaching your servers (if there's none), and the line that puts it on a server."""
    p = Path.home() / ".ssh" / "id_ed25519"
    if not p.exists() and not (Path.home() / ".ssh" / "id_rsa").exists():
        p.parent.mkdir(mode=0o700, exist_ok=True)
        r = subprocess.run(["ssh-keygen", "-t", "ed25519", "-N", "", "-C", "nanocode-cookbook", "-f", str(p)], capture_output=True, text=True)
        if r.returncode:
            raise CookbookError("ssh-keygen failed: " + (r.stderr or r.stdout).strip()[-200:])
    return settings()


def fit(sid="local", **kw):
    """The ranking for a server, with its hardware and what's downloaded there already."""
    hw = hardware(sid, kw.pop("fresh", False))
    rows = rank(hw, **kw)
    return {"hardware": hw, "models": rows, "catalog_size": len(catalog())}
