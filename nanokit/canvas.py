"""Canvas: whiteboards you and the model draw on together (boxes, sticky notes, text, arrows, lines, pen strokes).

Kept in the project, .nanocode/canvas/<id>.json: {id, title, rev, updated, by, shapes}. A shape is
{id, type: rect|ellipse|sticky|text|arrow|line|pen, x, y, w, h, text, color, points: [[x, y], ...] for pen,
from/to: shape ids an arrow joins}. The web app's Canvas pane draws them; the `canvas` tool lets the model read
a board and add, change or remove shapes (a plan as boxes and arrows, a sketch of a layout, a mind map)."""
import json
import re
import secrets
import time

import nanocode as nc

ID_RE = re.compile(r"^c_[0-9a-f]{10}$")
TYPES = ("rect", "ellipse", "sticky", "text", "arrow", "line", "pen")
COLORS = ("default", "red", "orange", "yellow", "green", "blue", "purple", "gray")
MAX_SHAPES = 3000


class Conflict(Exception):
    def __init__(self, board):
        super().__init__("the board changed meanwhile")
        self.board = board


def root():
    return nc.project_dir() / "canvas"


def get(board_id):
    if not ID_RE.match(board_id or ""):
        return None
    try:
        return json.loads((root() / f"{board_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def listing():
    boards = []
    if root().is_dir():
        for p in root().glob("c_*.json"):
            b = get(p.stem)
            if b:
                boards.append({k: b[k] for k in ("id", "title", "rev", "updated", "by")} | {"shapes": len(b["shapes"])})
    return sorted(boards, key=lambda b: -b["updated"])


def clean_shape(s, existing=None):
    """A shape as it's kept: known fields only, numbers as numbers."""
    if not isinstance(s, dict):
        raise ValueError("a shape is an object")
    out = dict(existing or {})
    for k, v in s.items():
        if k in ("x", "y", "w", "h") and v is not None:
            out[k] = round(float(v), 1)
        elif k == "type":
            if v not in TYPES:
                raise ValueError(f"a shape's type is one of {', '.join(TYPES)}")
            out[k] = v
        elif k == "color":
            out[k] = v if v in COLORS else "default"
        elif k == "text":
            out[k] = str(v)[:5000]
        elif k in ("from", "to"):
            out[k] = str(v)[:40] if v else None
        elif k == "points" and isinstance(v, list):
            out[k] = [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in v[:2000] if isinstance(p, (list, tuple)) and len(p) == 2]
    out.setdefault("type", "rect")
    out.setdefault("color", "default")
    out["id"] = str(s.get("id") or out.get("id") or "s_" + secrets.token_hex(4))[:40]
    for k, default in (("x", 0), ("y", 0), ("w", 160 if out["type"] != "text" else 200), ("h", 90 if out["type"] != "text" else 40)):
        out.setdefault(k, default)
    return out


def save(board):
    nc.ensure_project_dir()
    root().mkdir(parents=True, exist_ok=True)
    path = root() / f"{board['id']}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(board), encoding="utf-8")
    tmp.replace(path)
    return board


def create(title, shapes=(), by="you"):
    board = {"id": "c_" + secrets.token_hex(5), "title": " ".join(str(title or "Board").split())[:120] or "Board",
             "created": time.time(), "updated": time.time(), "rev": 1, "by": by, "shapes": []}
    board["shapes"] = [clean_shape(s) for s in list(shapes)[:MAX_SHAPES]]
    return save(board)


def put(board_id, shapes=None, title=None, base_rev=None, by="you"):
    """Replaces the board's shapes (the page sends the whole board), on its revision."""
    board = get(board_id)
    if board is None:
        raise KeyError(board_id)
    if base_rev is not None and int(base_rev) != board["rev"]:
        raise Conflict(board)
    if shapes is not None:
        if len(shapes) > MAX_SHAPES:
            raise ValueError(f"a board holds at most {MAX_SHAPES} shapes")
        board["shapes"] = [clean_shape(s) for s in shapes]
    if title is not None:
        board["title"] = " ".join(str(title).split())[:120] or board["title"]
    board.update(rev=board["rev"] + 1, updated=time.time(), by=by)
    return save(board)


def remove(board_id):
    if get(board_id) is None:
        raise KeyError(board_id)
    (root() / f"{board_id}.json").unlink(missing_ok=True)


def find(ref):
    ref = str(ref or "").strip()
    if ID_RE.match(ref):
        return get(ref)
    near = [b for b in listing() if ref.lower() in b["title"].lower()]
    return get(near[0]["id"]) if len(near) == 1 else None


def describe(board):
    lines = [f"# {board['title']} ({board['id']}, revision {board['rev']}, {len(board['shapes'])} shapes)"]
    for s in board["shapes"]:
        bits = [s["id"], s["type"], f"at {s['x']:g},{s['y']:g}", f"size {s['w']:g}x{s['h']:g}"]
        if s.get("color", "default") != "default":
            bits.append(s["color"])
        if s["type"] in ("arrow", "line") and (s.get("from") or s.get("to")):
            bits.append(f"from {s.get('from') or '-'} to {s.get('to') or '-'}")
        if s["type"] == "pen":
            bits.append(f"{len(s.get('points') or [])} points")
        lines.append("- " + " · ".join(bits) + (f": {s['text']!r}" if s.get("text") else ""))
    return "\n".join(lines)


@nc.tool("canvas",
         "Whiteboards the user and you draw on together (the web app's Canvas). action: list; read (board: id or "
         "title: its shapes); create (title, shapes); add (board, shapes); update (board, shapes: each with its id "
         "and the fields to change); remove (board, ids). A shape: {id (optional, yours to name), type: rect | "
         "ellipse | sticky | text | arrow | line, x, y, w, h (pixels; y grows down; an arrow or line goes from x,y "
         "to x+w,y+h, or joins shapes with from/to ids), text, color: default|red|orange|yellow|green|blue|purple|"
         "gray}. Lay shapes out on a grid with room between them (e.g. boxes 180x80, 60px apart). Use it for "
         "diagrams, flows, plans, mind maps, layout sketches. Read a board again before changing it.",
         {"action": {"type": "string", "enum": ["list", "read", "create", "add", "update", "remove"]},
          "board": {"type": "string"}, "title": {"type": "string"},
          "shapes": {"type": "array", "items": {"type": "object"}},
          "ids": {"type": "array", "items": {"type": "string"}}},
         required=["action"])
async def tool_canvas(args):
    action = args.get("action")
    try:
        if action == "list":
            return "\n".join(f"- {b['id']} · {b['title']} · {b['shapes']} shapes" for b in listing()) or "No boards yet."
        if action == "create":
            board = create(args.get("title"), args.get("shapes") or [], by="nanocode")
        else:
            board = find(args.get("board"))
            if board is None:
                raise nc.ToolError(f"no board {args.get('board')!r} (action list shows them)")
            if action == "read":
                return describe(board)
            shapes = board["shapes"]
            if action == "add":
                new = [clean_shape(s) for s in args.get("shapes") or []]
                taken = {s["id"] for s in shapes}
                for s in new:
                    if s["id"] in taken:
                        s["id"] = "s_" + secrets.token_hex(4)
                    taken.add(s["id"])
                shapes = shapes + new
            elif action == "update":
                by_id = {s["id"]: s for s in shapes}
                for change in args.get("shapes") or []:
                    sid = isinstance(change, dict) and change.get("id")
                    if sid not in by_id:
                        raise nc.ToolError(f"no shape {sid!r} on the board (read it again)")
                    by_id[sid] = clean_shape(change, by_id[sid])
                shapes = [by_id[s["id"]] for s in shapes]
            elif action == "remove":
                gone = set(args.get("ids") or [])
                shapes = [s for s in shapes if s["id"] not in gone]
            else:
                raise nc.ToolError("action is list, read, create, add, update or remove")
            board = put(board["id"], shapes, by="nanocode")
    except ValueError as e:
        raise nc.ToolError(str(e)) from None
    nc.emit("canvas.changed", id=board["id"], rev=board["rev"])
    return f"saved the board “{board['title']}” ({board['id']}), {len(board['shapes'])} shapes, revision {board['rev']}"
