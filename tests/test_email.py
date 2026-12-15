"""The page's mailbox (nanokit/email.py over /v1/email) against a fake IMAP/SMTP server."""
import asyncio
import imaplib
import json
import smtplib
import sys
from email import message_from_bytes
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nanocode as nc  # noqa: E402
from nanokit import email as mail  # noqa: E402
from test_api import request, with_server  # noqa: E402

PASSWORD = "app-password"


def plain(uid, sender, subject, body, to="me@example.com", msgid=None, seen=True):
    head = (f"From: {sender}\r\nTo: {to}\r\nSubject: {subject}\r\nDate: Mon, 9 Nov 2026 10:0{uid % 10} +0100\r\n"
            f"Message-ID: <{msgid or f'm{uid}@x'}>\r\n")
    return (head + "Content-Type: text/plain; charset=utf-8\r\n\r\n" + body + "\r\n").encode()


def rich(uid):
    return ("From: News <news@x.com>\r\nTo: me@example.com\r\nSubject: Weekly\r\nDate: Tue, 10 Nov 2026 11:00 +0100\r\n"
            "Message-ID: <r@x>\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=\"b\"\r\n\r\n"
            "--b\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
            "<p style=\"color:red\">Hello <b>world</b><script>evil()</script>"
            "<a href=\"https://x.test/a\">link</a><a href=\"javascript:bad()\">bad</a></p>\r\n"
            "--b\r\nContent-Type: text/plain; name=\"notes.txt\"\r\nContent-Disposition: attachment; filename=\"notes.txt\"\r\n"
            "Content-Transfer-Encoding: base64\r\n\r\naGVsbG8gZnJvbSBhIGZpbGUNCg==\r\n--b--\r\n").encode()


class FakeIMAP:
    capabilities = ("IMAP4REV1", "MOVE")
    boxes, flags, selected = {}, {}, None

    def __init__(self, host, port, timeout=None):
        self.literal = None

    def login(self, user, password):
        if password != PASSWORD:
            raise imaplib.IMAP4.error("authentication failed")

    def logout(self):
        pass

    def capability(self):
        return "OK", [" ".join(self.capabilities).encode()]

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Sent) "/" "Sent"',
                      b'(\\HasNoChildren \\Drafts) "/" "Drafts"', b'(\\HasNoChildren \\Junk) "/" "Junk"',
                      b'(\\HasNoChildren \\Trash) "/" "Trash"']

    def status(self, name, what):
        box = self.boxes[name.strip('"')]
        unseen = sum(1 for u in box if "\\Seen" not in self.flags.get(u, ""))
        return "OK", [f'{name} (MESSAGES {len(box)} UNSEEN {unseen})'.encode()]

    def select(self, name, readonly=True):
        if name.strip('"') not in self.boxes:
            return "NO", [b"no such folder"]
        self.selected = name.strip('"')
        return "OK", [str(len(self.boxes[self.selected])).encode()]

    def uid(self, cmd, *args):
        box = self.boxes.get(self.selected, {})
        if cmd == "SEARCH":
            uids = [u for u in box if "UNSEEN" not in args or "\\Seen" not in self.flags.get(u, "")]
            literal, self.literal = getattr(self, "literal", None), None
            if "HEADER" in args:                         # HEADER Message-ID "<id>"
                uids = [u for u in uids if args[-1].strip('"').encode() in box[u]]
            if "TEXT" in args:
                needle = literal if args[-1] == "TEXT" else args[-1].strip('"').encode()
                uids = [u for u in uids if needle in box[u]]
            return "OK", [" ".join(map(str, uids)).encode()]
        if cmd == "FETCH":
            spec = args[-1]
            data = []
            for u in [int(x) for x in args[0].split(",") if int(x) in box]:
                raw = box[u]
                fl = f"FLAGS ({self.flags.get(u, '')})".encode()
                if "BODY" not in spec:                      # flags only
                    data += [b"1 (" + fl + f" UID {u})".encode()]
                    continue
                if "HEADER" in spec:
                    head = raw.split(b"\r\n\r\n")[0] + b"\r\n\r\n"
                    if "TEXT" in spec:                   # the list: the header and the start of the text
                        body = raw.split(b"\r\n\r\n", 1)[1][:1500]
                        data += [(b"1 (" + fl + f" UID {u} BODY[HEADER.FIELDS (FROM TO SUBJECT DATE)] {{{len(head)}}}".encode(), head),
                                 (b" BODY[TEXT]<0> {" + str(len(body)).encode() + b"}", body), b")"]
                    else:
                        data += [(b"1 (" + fl + f" UID {u} BODY[HEADER.FIELDS (FROM TO SUBJECT DATE)] {{{len(head)}}}".encode(), head), b")"]
                else:
                    data += [(b"1 (" + fl + f" UID {u} BODY[] {{{len(raw)}}}".encode(), raw), b")"]
            return "OK", data
        if cmd == "STORE":
            for u in args[0].split(","):
                if int(u) not in box:
                    continue
                change = " " + args[2].strip("()")
                cur = self.flags.get(int(u), "")
                if args[1].startswith("+") and change.strip() not in cur.split():
                    self.flags[int(u)] = cur + change
                elif args[1].startswith("-"):
                    self.flags[int(u)] = " ".join(f for f in cur.split() if f != change.strip())
            return "OK", [b""]
        if cmd == "MOVE":
            target = self.boxes[args[1].strip('"')]
            for u in args[0].split(","):
                if int(u) in box:
                    target[int(u)] = box.pop(int(u))
            return "OK", [b""]
        return "NO", [b"unsupported"]

    def append(self, mailbox, flags, date, data):
        box = self.boxes[mailbox.strip('"')]
        uid = max(box, default=100) + 1
        box[uid] = data
        self.flags[uid] = flags
        return "OK", [b""]


@pytest.fixture(name="mailbox")
def mailbox_fixture(monkeypatch):
    FakeIMAP.boxes = {"INBOX": {1: plain(1, "Ana <ana@x.com>", "Lunch?", "Lunch on Friday?\nI can do noon.", msgid="a1@x", seen=True),
                                2: plain(2, "Win <spam@x.biz>", "You WON", "You have won a prize, click here", seen=False),
                                3: rich(3), 4: plain(4, "Bo <bo@x.com>", "Re: Lunch?", "Noon works", seen=False)},
                      "Sent": {5: plain(5, "me@example.com", "Hi", "sent by me", to="ana@x.com")},
                      "Drafts": {}, "Junk": {}, "Trash": {}}
    FakeIMAP.flags = {1: "\\Seen", 5: "\\Seen"}
    FakeIMAP.selected = None
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def login(self, user, password):
            if password != PASSWORD:
                raise smtplib.SMTPAuthenticationError(535, b"bad")

        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    return sent


def cfg():
    nc.st.config["email"] = {"address": "me@example.com", "imap_host": "imap.example.com", "imap_port": 993,
                             "smtp_host": "smtp.example.com", "smtp_port": 465, "user": "me@example.com", "password": PASSWORD}


def test_the_page_lists_folders_and_messages(sandbox, mailbox):
    cfg()
    folders = mail.api_folders()
    by = {f["name"]: f for f in folders}
    assert by["INBOX"]["kind"] == "inbox" and by["INBOX"]["total"] == 4 and by["INBOX"]["unread"] == 3
    assert by["Sent"]["kind"] == "sent" and by["Drafts"]["kind"] == "drafts" and by["Junk"]["kind"] == "junk"
    listed = mail.api_list()["messages"]
    assert [m["uid"] for m in listed] == [4, 3, 2, 1]
    oldest, newest = listed[-1], listed[0]
    assert oldest["from"] == {"name": "Ana", "address": "ana@x.com"} and oldest["subject"] == "Lunch?"
    assert oldest["snippet"].startswith("Lunch on Friday? I can do noon.") and not oldest["unread"]
    assert newest["unread"] and newest["date"] == pytest.approx(1794219300, abs=366 * 86400)
    assert [m["uid"] for m in mail.api_list(unread=True)["messages"]] == [4, 3, 2]
    assert [m["uid"] for m in listed if m["has_attachment"]] == [3] and listed[1]["snippet"].startswith("Hello world")
    assert [m["uid"] for m in mail.api_list(query="prize")["messages"]] == [2]
    assert [m["uid"] for m in mail.api_list(folder="sent")["messages"]] == [5]


def test_the_page_reads_a_message_made_safe_and_its_attachments(sandbox, mailbox):
    cfg()
    msg = mail.api_read("inbox", 3)
    assert msg["from"] == [{"name": "News", "address": "news@x.com"}] and msg["unread"] and msg["subject"] == "Weekly"
    assert "<script" not in msg["html"] and "javascript:" not in msg["html"] and "<b>world</b>" in msg["html"]
    assert "Hello world" in msg["text"]
    assert msg["attachments"] == [{"n": 0, "name": "notes.txt", "mime": "text/plain", "size": 19}]
    assert mail.api_attachment("inbox", 3, 0) == ("notes.txt", "text/plain", b"hello from a file\r\n")
    assert "\\Seen" not in FakeIMAP.flags.get(3, "")                       # reading doesn't mark it read
    assert mail.api_read("sent", 5)["text"].strip() == "sent by me"
    with pytest.raises(mail.EmailError):
        mail.api_read("inbox", 99)


def test_the_page_marks_moves_writes_drafts_and_sends(sandbox, mailbox):
    cfg()
    mail.api_tag({"uids": [4], "add": ["read", "starred"]})
    assert FakeIMAP.flags[4].split() == ["\\Seen", "\\Flagged"]
    mail.api_tag({"uids": [2], "move_to": "junk"})
    assert 2 in FakeIMAP.boxes["Junk"] and 2 not in FakeIMAP.boxes["INBOX"]
    for bad in ({"uids": [2]}, {"uids": [], "add": ["read"]}, {"uids": "x"}):
        with pytest.raises(mail.EmailError):
            mail.api_tag(bad)
    out = mail.api_draft({"to": "ana@x.com", "subject": "Friday", "body": "Noon it is.", "cc": "bo@x.com"})
    assert out["saved"] and out["uid"] == 101 and out["folder"] == "Drafts" and FakeIMAP.boxes["Drafts"] and FakeIMAP.flags[101] == "\\Draft \\Seen" and not mailbox
    draft = message_from_bytes(FakeIMAP.boxes["Drafts"][101])
    assert draft["To"] == "ana@x.com" and draft["Cc"] == "bo@x.com" and draft["From"] == "me@example.com"
    for bad in ({"to": "", "body": "x"}, {"to": "not an address", "body": "x"}, {"to": "a@b.c"}):
        with pytest.raises(mail.EmailError):
            mail.api_draft(bad)
    reply = {"to": "ana@x.com", "body": "See you then", "reply_to": {"uid": 1, "folder": "inbox"}}
    assert mail.api_send(reply)["sent"] and len(mailbox) == 1
    sent = mailbox[0]
    assert "\\Answered" in FakeIMAP.flags[1]
    assert sent["Subject"] == "Re: Lunch?" and sent["In-Reply-To"] == "<a1@x>" and sent["To"] == "ana@x.com"
    nc.st.config["email"]["password"] = "wrong"
    with pytest.raises(mail.EmailError):
        mail.api_send({"to": "a@b.c", "body": "x"})


def test_setup_from_the_page_and_what_it_may_know(sandbox, mailbox, monkeypatch):
    saved = []
    monkeypatch.setattr(nc, "save_config", lambda: saved.append(True))
    assert mail.api_settings() == {"set_up": False, "address": "", "imap_host": "", "smtp_host": "", "presets": [k[0] for k in mail.EMAIL_PRESETS]}
    for bad in ({"address": "nope", "password": PASSWORD}, {"address": "me@gmail.com"}, {"address": "me@nowhere.test", "password": PASSWORD},
                {"address": "me@gmail.com", "password": "wrong"}):
        with pytest.raises(mail.EmailError):
            mail.api_setup(bad)
    assert not saved
    out = mail.api_setup({"address": "Me@Gmail.com", "password": PASSWORD})
    assert out == {"set_up": True, "address": "Me@Gmail.com"} and saved
    cfg_now = nc.st.config["email"]
    assert cfg_now["imap_host"] == "imap.gmail.com" and cfg_now["smtp_port"] == 465 and cfg_now["user"] == "Me@Gmail.com"
    known = mail.api_settings()
    assert known["set_up"] and known["address"] == "Me@Gmail.com" and known["gmail"] and "password" not in json.dumps(known)


def test_the_email_api(sandbox, mailbox):
    cfg()

    async def test(port, api):
        status, _, body = await request(port, "GET", "/v1/email/settings")
        assert status == 200 and json.loads(body)["address"] == "me@example.com"
        status, _, body = await request(port, "GET", "/v1/email/folders")
        assert status == 200 and [f["kind"] for f in json.loads(body)["data"]] == ["inbox", "sent", "drafts", "junk", "trash"]
        status, _, body = await request(port, "GET", "/v1/email?folder=inbox")
        assert status == 200 and [m["uid"] for m in json.loads(body)["messages"]] == [4, 3, 2, 1]
        status, _, body = await request(port, "GET", "/v1/email/sent/5")
        assert status == 200 and json.loads(body)["text"].strip() == "sent by me"          # a folder name in the path
        status, headers, data = await request(port, "GET", "/v1/email/inbox/3/attachments/0", as_bytes=True)
        assert status == 200 and data == b"hello from a file\r\n" and "attachment" in headers["content-disposition"]
        status, _, body = await request(port, "POST", "/v1/email/tag", {"uids": [4], "add": ["read"]})
        assert status == 200 and json.loads(body)["done"]
        status, _, body = await request(port, "POST", "/v1/email/send", {"to": "ana@x.com", "body": "hi"})
        assert status == 200 and json.loads(body)["sent"] and len(mailbox) == 1
        assert (await request(port, "GET", "/v1/email/inbox/x"))[0] == 404
        assert (await request(port, "GET", "/v1/email/inbox/3/attachments/x"))[0] == 404
        assert (await request(port, "POST", "/v1/email/send", {"to": "nope", "body": "x"}))[0] == 400
        nc.st.auto_approve = False                      # "api": {"permissions": "read-only"}
        assert (await request(port, "POST", "/v1/email/send", {"to": "a@b.c", "body": "x"}))[0] == 400
        assert (await request(port, "GET", "/v1/email?folder=inbox"))[0] == 200            # reading is fine
        nc.st.config.pop("email")
        status, _, body = await request(port, "GET", "/v1/email?folder=inbox")
        assert status == 400 and "isn't set up" in body

    with_server(test)


def test_the_model_s_email_waits_for_the_user_in_the_web_app(sandbox, mailbox, monkeypatch):
    cfg()
    monkeypatch.setattr(nc.st, "serving", True)
    monkeypatch.setattr(nc.st, "headless", True)
    monkeypatch.setattr(nc.st, "email_in_page", True)
    out = asyncio.run(mail.tool_email_send({"to": "ana@x.com", "subject": "Hi", "body": "hello"}))
    assert out.startswith("not sent yet") and not mailbox                # nothing left: the page shows it to the user
    monkeypatch.setattr(nc.st, "email_in_page", False)                   # the gateway, an editor: nobody to show it to
    assert asyncio.run(mail.tool_email_send({"to": "ana@x.com", "subject": "Hi", "body": "hello"})) == nc.DENIED and not mailbox
