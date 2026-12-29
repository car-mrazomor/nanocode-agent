"""Chats talking to each other: the `chats` tool lets the model list this folder's other chats, read one, and send
one a message. A message to a chat that's answering goes into its running reply (its model reads it at its next
step); to an idle chat, it starts a reply there, and the sender can wait for that reply. Only with the web app or
the API server (`nanocode web`, `nanocode serve`), which answer several chats at once."""
import re

import nanocode as nc
from nanokit import mentions

BRIDGE = None          # set by the API server: async fn(target, text, wait, sender_id, sender_title) -> dict
ID_RE = re.compile(r"^[\w.-]{1,64}$")
WAIT_SECONDS = 600


@nc.tool("chats",
         "The other chats in this folder, as if they were teammates. action: list (the recent chats: id, title, "
         "whether one is answering now), read (chat: its id; what was said in it), send (chat: its id, or 'new' for "
         "a new chat; text: the message, with everything it needs, since that chat doesn't see this one; wait: true "
         "to get its reply back, for an idle chat). Use it when the user asks you to hand work to, ask, or tell "
         "another chat something. A chat that's answering gets the message into its running reply.",
         {"action": {"type": "string", "enum": ["list", "read", "send"]},
          "chat": {"type": "string", "description": "a chat's id (from list), or 'new' with send"},
          "text": {"type": "string"}, "wait": {"type": "boolean"}},
         required=["action"])
async def tool_chats(args):
    action = args.get("action")
    me = (nc.st.session or {}).get("id")
    if action == "list":
        rows = []
        for c in nc.list_sessions(30):
            if c.get("id") == me:
                continue
            rows.append(f"- {c.get('id')} · {c.get('title') or 'untitled'}" + (" · answering now" if c.get("id") in running_chats() else ""))
        return "\n".join(rows) or "There are no other chats in this folder."
    chat = str(args.get("chat") or "").strip()
    if action == "read":
        if not ID_RE.match(chat):
            raise nc.ToolError("give the chat's id (action list shows them)")
        found = mentions.transcript(chat, 20_000)
        if found is None:
            raise nc.ToolError(f"no chat {chat!r} in this folder")
        data, body = found
        return f"Chat “{data.get('title') or chat}” ({chat}):\n\n{body or '(nothing said yet)'}"
    if action == "send":
        text = str(args.get("text") or "").strip()
        if not text:
            raise nc.ToolError("give the text to send")
        if BRIDGE is None or not nc.st.serving:
            raise nc.ToolError("sending to another chat works in the web app (nanocode web), not here")
        if nc.is_temporary():
            raise nc.ToolError("a temporary chat can't send to other chats")
        if chat != "new" and not ID_RE.match(chat):
            raise nc.ToolError("give the chat's id (action list shows them), or 'new'")
        if chat == me:
            raise nc.ToolError("that's this chat")
        result = await BRIDGE(chat, text[:50_000], bool(args.get("wait")), me, (nc.st.session or {}).get("title") or "")
        status = result["status"]
        if status == "steered":
            return f"Sent into the reply chat {result['id']} is writing now: its model reads it at its next step."
        if status == "started":
            return f"Sent: chat {result['id']} is answering it now (you didn't wait for the reply; read it later)."
        if status == "timeout":
            return f"Sent, but chat {result['id']} took longer than {WAIT_SECONDS // 60} minutes; read it later."
        if status == "failed":
            return f"Chat {result['id']} couldn't answer: {result.get('error')}"
        return f"Chat {result['id']} replied:\n\n{result.get('reply') or '(an empty reply)'}"
    raise nc.ToolError("action is list, read or send")


def running_chats():
    """The chats answering now (the API server sets this)."""
    return set()
