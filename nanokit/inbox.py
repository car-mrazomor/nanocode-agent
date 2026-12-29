"""The Inbox: questions the model is waiting on you for, across every chat.

The model asks with the ask_user tool (a question, maybe a few choices); its turn waits until you answer, in the
chat or in the web app's Inbox, or decline. Only in the web app and the API: in the terminal the model asks in its
reply instead."""
import asyncio
import secrets
import time

import nanocode as nc

QUESTIONS = {}            # id -> the question, with the future its turn waits on
MAX_OPTIONS = 8


def public(q):
    return {k: q[k] for k in ("id", "session_id", "title", "question", "options", "created")}


def pending():
    return sorted((public(q) for q in QUESTIONS.values()), key=lambda q: -q["created"])


def answer(question_id, text):
    q = QUESTIONS.get(question_id)
    if q is None or q["future"].done():
        raise KeyError(question_id)
    text = str(text or "").strip()
    if not text:
        raise ValueError("an empty answer: write one, or decline")
    q["future"].set_result(("answered", text[:20_000]))


def decline(question_id):
    q = QUESTIONS.get(question_id)
    if q is None or q["future"].done():
        raise KeyError(question_id)
    q["future"].set_result(("declined", ""))


@nc.tool("ask_user",
         "Ask the user a question and wait for the answer, when you can't go on well without it (a choice between "
         "approaches, a missing detail, a confirmation). Give `options` when there are a few clear choices; the user "
         "can also write their own answer, or decline. Ask one thing at a time, and only when it matters: "
         "otherwise make a sensible choice and say which.",
         {"question": {"type": "string", "description": "the question, short and clear"},
          "options": {"type": "array", "items": {"type": "string"}, "description": "up to 8 short choices"}},
         required=["question"])
async def ask_user(args):
    question = " ".join(str(args.get("question") or "").split())[:2000]
    if not question:
        return "error: give the question"
    options = [str(o).strip()[:200] for o in (args.get("options") or []) if str(o).strip()][:MAX_OPTIONS]
    if not nc.st.serving:
        return ("The user is in the terminal, where you can't wait for an answer: ask the question in your reply "
                "and end your turn; their next message is the answer.")
    qid = "q_" + secrets.token_hex(6)
    future = asyncio.get_running_loop().create_future()
    QUESTIONS[qid] = {"id": qid, "session_id": nc.st.session.get("id"), "title": nc.st.session.get("title") or "",
                      "question": question, "options": options, "created": time.time(), "future": future}
    nc.emit("question", id=qid, question=question, options=options)
    try:
        status, text = await future
    finally:
        QUESTIONS.pop(qid, None)
        if not future.done():
            future.cancel()
    nc.emit("question.closed", id=qid, status=status, answer=text)
    if status == "declined":
        return "The user declined to answer. Go on with your best judgment, and say what you assumed."
    return f"The user answered: {text}"


nc.READ_ONLY_TOOLS.add("ask_user")       # changes nothing: allowed on a read-only API, and beside other reads
