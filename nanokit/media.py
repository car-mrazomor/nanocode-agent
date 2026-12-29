"""Two tools that use other models for a job: image_generate makes a picture (through OpenRouter or OpenAI) and
classify sorts many items into labels (the chat's model, or a cheaper one, in parallel batches).

Config (optional): "images": {"provider": "openrouter" | "openai", "model": "..."}; "classify_model": "...".
Without it, pictures use OpenRouter (google/gemini-2.5-flash-image) when there's an OpenRouter key, else OpenAI
(gpt-image-1) when the OpenAI provider is set up."""
import asyncio
import base64
import csv
import io
import json
import re
import time
from pathlib import Path

import httpx

import nanocode as nc

OPENROUTER_IMAGE_MODEL = "google/gemini-2.5-flash-image"
OPENAI_IMAGE_MODEL = "gpt-image-1"
BATCH = 25
PARALLEL = 4
MAX_ITEMS = 2000


def image_backend():
    """(provider, model), or raises ToolError saying how to set one up."""
    cfg = nc.st.config.get("images") or {}
    want, model = cfg.get("provider"), cfg.get("model")
    openai = nc.API_PROVIDERS.get("openai")
    has_openai = openai is not None and bool(getattr(openai, "key", lambda: None)())
    if want == "openai" or (not want and not nc.st.openrouter_key and has_openai):
        if not has_openai:
            raise nc.ToolError("making pictures with OpenAI needs its key: /provider openai")
        return "openai", model or OPENAI_IMAGE_MODEL
    if not nc.st.openrouter_key:
        raise nc.ToolError("making pictures needs an OpenRouter key (/provider openrouter) or the OpenAI provider "
                           "set up; then \"images\": {\"model\": ...} in the config picks the model")
    return "openrouter", model or OPENROUTER_IMAGE_MODEL


def _data_url(path):
    mime = {"jpg": "jpeg", "jpeg": "jpeg", "webp": "webp", "gif": "gif"}.get(path.suffix.lower().lstrip("."), "png")
    return f"data:image/{mime};base64," + base64.b64encode(path.read_bytes()).decode()


async def generate(prompt, references=(), size=None):
    """The picture's bytes and the model that made it."""
    provider, model = image_backend()
    timeout = httpx.Timeout(connect=20, read=240, write=60, pool=20)
    async with httpx.AsyncClient(timeout=timeout) as http:
        if provider == "openai":
            api = nc.API_PROVIDERS["openai"]
            body = {"model": model, "prompt": prompt, "n": 1}
            if size:
                body["size"] = size
            resp = await http.post(api.base() + "/images/generations", json=body,
                                   headers={**nc.client_headers(), **api.headers()})
            if resp.status_code != 200:
                raise nc.ToolError(f"OpenAI didn't make the picture ({resp.status_code}): {resp.text[:400]}")
            item = (resp.json().get("data") or [{}])[0]
            if item.get("b64_json"):
                return base64.b64decode(item["b64_json"]), model
            if item.get("url"):
                return (await http.get(item["url"])).content, model
            raise nc.ToolError("OpenAI answered without a picture")
        content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {"url": _data_url(p)}}
                                                         for p in references]
        resp = await http.post(nc.OPENROUTER_URL, headers={**nc.client_headers(), "Authorization": f"Bearer {nc.st.openrouter_key}"},
                               json={"model": model, "modalities": ["image", "text"],
                                     "messages": [{"role": "user", "content": content if references else prompt}]})
        if resp.status_code != 200:
            raise nc.ToolError(f"{model} didn't make the picture ({resp.status_code}): {resp.text[:400]}")
        message = ((resp.json().get("choices") or [{}])[0]).get("message") or {}
        for image in message.get("images") or []:
            url = (image.get("image_url") or {}).get("url") or ""
            m = re.match(r"data:image/[\w.+-]+;base64,(.*)$", url, re.S)
            if m:
                return base64.b64decode(m.group(1)), model
        said = message.get("content") or ""
        raise nc.ToolError(f"{model} answered without a picture" + (f": {said[:300]}" if said else "") +
                           " (pick a model that makes images: \"images\": {\"model\": ...})")


@nc.tool("image_generate",
         "Make a picture from a description (an illustration, an icon, a mockup, a photo-like image), optionally "
         "based on pictures in the project (`images`: their paths, to edit or follow). It's saved in the project "
         "(`path`, by default in this chat's scratch folder) and shown to the user in the web app. Describe it "
         "fully: subject, style, colors, composition, any text in it.",
         {"prompt": {"type": "string"}, "path": {"type": "string", "description": "where to save it (.png)"},
          "images": {"type": "array", "items": {"type": "string"}, "description": "pictures to start from"},
          "size": {"type": "string", "description": "e.g. 1024x1024 (OpenAI only)"}},
         required=["prompt"])
async def image_generate(args):
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise nc.ToolError("describe the picture in prompt")
    refs = []
    for p in args.get("images") or []:
        path = nc.resolve(str(p))
        if not path.is_file():
            raise nc.ToolError(f"{p} isn't a file")
        refs.append(path)
    data, model = await generate(prompt, refs, args.get("size"))
    if args.get("path"):
        path = nc.resolve(str(args["path"]))
    else:
        folder = Path(nc.scratch_dir() or ".nanocode/scratch/images")
        slug = re.sub(r"[^a-z0-9]+", "-", prompt.lower())[:40].strip("-") or "picture"
        path = nc.resolve(str(folder / f"{slug}-{time.strftime('%H%M%S')}.png"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    said = f"made a picture with {model}: {nc.display_path(path)} ({len(data) // 1024} KB)"
    if nc.st.serving:
        try:
            from nanokit import outbox
            said += "\n" + await outbox.send_file({"path": str(path)})
        except Exception as e:                    # it's saved either way
            nc.log_error(e)
    return said


async def _classify_batch(items, labels, instructions, multi, offset):
    system = ("You label items. Answer with JSON only: a list with one entry per item, in order, each "
              + ("a list of the labels that apply" if multi else "exactly one label") + f", from: {json.dumps(labels)}."
              + (f"\n\nHow to label them:\n{instructions}" if instructions else ""))
    listing = "\n".join(f"{i + 1}. {json.dumps(t)}" for i, t in enumerate(items))
    message, usage = await nc.model_call(system, [{"role": "user", "content": f"{len(items)} items:\n{listing}"}],
                                         use_tools=False)
    text = message.get("content") or ""
    m = re.search(r"\[.*\]", text, re.S)
    try:
        got = json.loads(m.group(0)) if m else None
    except ValueError:
        got = None
    if not isinstance(got, list) or len(got) != len(items):
        raise ValueError(f"items {offset + 1}-{offset + len(items)}: the model's answer wasn't a list of "
                         f"{len(items)} labels")
    out = []
    for g in got:
        picked = g if isinstance(g, list) else [g]
        picked = [str(x) for x in picked if str(x) in labels]
        out.append(picked if multi else (picked[:1] or ["?"]))
    return out, usage


@nc.tool("classify",
         "Sort many items into labels at once (support tickets by topic, reviews by sentiment, files by kind, "
         "rows of a CSV): it asks a model in parallel batches and returns the counts and every item's label. "
         "Give `items` (a list of texts), or `file` (one item per line, or a CSV with `column`). `multi`: an item "
         "can have several labels. The full result is saved as a CSV in this chat's scratch folder.",
         {"items": {"type": "array", "items": {"type": "string"}}, "file": {"type": "string"},
          "column": {"type": "string", "description": "the CSV column to label (with file)"},
          "labels": {"type": "array", "items": {"type": "string"}},
          "instructions": {"type": "string", "description": "what each label means, edge cases"},
          "multi": {"type": "boolean"}},
         required=["labels"])
async def classify(args):
    labels = [str(x).strip() for x in args.get("labels") or [] if str(x).strip()]
    if len(labels) < 2:
        raise nc.ToolError("give at least two labels")
    items = [str(x) for x in args.get("items") or []]
    if args.get("file"):
        path = nc.resolve(str(args["file"]))
        if not path.is_file():
            raise nc.ToolError(f"{args['file']} isn't a file")
        text = path.read_text(encoding="utf-8", errors="replace")
        if args.get("column"):
            rows = list(csv.DictReader(io.StringIO(text)))
            if rows and args["column"] not in rows[0]:
                raise nc.ToolError(f"no column {args['column']!r}; the columns are {', '.join(rows[0])}")
            items += [r.get(args["column"]) or "" for r in rows]
        else:
            items += [line for line in text.splitlines() if line.strip()]
    if not items:
        raise nc.ToolError("nothing to label: give items, or a file")
    if len(items) > MAX_ITEMS:
        raise nc.ToolError(f"{len(items)} items; at most {MAX_ITEMS} at a time")
    multi = bool(args.get("multi"))
    model = nc.st.config.get("classify_model")
    gate = asyncio.Semaphore(PARALLEL)

    async def one(start):
        async with gate:
            async def quiet():
                nc.QUIET.set(True)
                if model:
                    nc.CALL_MODEL.set(model)
                return await _classify_batch(items[start:start + BATCH], labels, args.get("instructions"), multi, start)
            return await asyncio.ensure_future(quiet())
    results = await asyncio.gather(*(one(i) for i in range(0, len(items), BATCH)), return_exceptions=True)
    picked, failed, cost = [], [], 0.0
    for i, r in zip(range(0, len(items), BATCH), results):
        if isinstance(r, BaseException):
            failed.append(str(r))
            picked += [["?"]] * len(items[i:i + BATCH])
        else:
            picked += r[0]
            for k in ("input", "output", "cost"):
                nc.st.usage[k] += r[1].get(k) or 0
            cost += r[1].get("cost") or 0
    counts = {label: 0 for label in labels}
    for p in picked:
        for label in p:
            counts[label] = counts.get(label, 0) + 1
    folder = Path(nc.scratch_dir() or ".nanocode/scratch")
    out_path = nc.resolve(str(folder / f"classified-{time.strftime('%Y%m%d-%H%M%S')}.csv"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["item", "label"])
        for item, p in zip(items, picked):
            w.writerow([item, ";".join(p)])
    lines = [f"Labelled {len(items)} items" + (f" (${cost:.4f})" if cost else "") + f"; all of them in {nc.display_path(out_path)}",
             "", "Counts:"] + [f"- {label}: {n}" for label, n in sorted(counts.items(), key=lambda x: -x[1])]
    if failed:
        lines += ["", f"{len(failed)} batch(es) failed (labelled ?): " + "; ".join(failed[:3])]
    lines += ["", "Items:"] + [f"{i + 1}. {', '.join(p)} · {item[:100]}" for i, (item, p) in enumerate(zip(items, picked))][:60]
    if len(items) > 60:
        lines.append(f"… and {len(items) - 60} more in the CSV")
    return "\n".join(lines)
