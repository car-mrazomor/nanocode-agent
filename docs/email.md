# Email

nanocode can read, summarize, organize and draft your email over IMAP and SMTP. It needs no extra packages.

## Setup

```sh
nanocode email
```

Or in the [web app](web-ui.md): **Email** in the sidebar, then your address and password. It asks for your address, then fills in the servers for Gmail, iCloud, Outlook, Yahoo and Fastmail (or asks for them), then the password. Gmail and iCloud need an [app password](https://support.google.com/accounts/answer/185833). The settings are stored under `"email"` in `~/.nanocode/config.json`, readable only by you.

## Use

- **`/email`**: what's new, sorted into needs a reply, FYI and likely spam, with suggested tags and moves.
- **`/email <task>`**, or just ask in the chat:
  - "draft a reply to Ana saying Friday works"
  - "move the newsletters to archive"
  - "tag everything from my bank as finance"

## In the web app

**Email** in the sidebar opens your mailbox in a window over the chat. The chat stays usable beside it, so you can ask about a message while it's open. Drag the window by its title; Esc closes the top thing first (a menu, the message, the window).

- **Folders and filters:** a folder picker (Inbox, Sent, Drafts, Archive, Junk, Trash and your own, with unread counts) and **All / Unread / Starred**. The header shows how many are unread (click it to see only those), and the **Email** button in the sidebar shows the Inbox's unread count, checked every few minutes.
- **The list:** grouped by day (Today, Yesterday, the weekday, the date…), unread ones first in a day and outlined. Each row has the subject, the sender (or `to …` in Sent and Drafts), the date, a paperclip if it has attachments, a ↩ once you've answered it, and a star. Hover a subject for the first words of the email. **Search** looks through the folder's mail as you type.
- **Reading:** a click opens the email in its place: From, then **details** for To, Cc and the date, attachments (click to download), and the email. HTML emails are cleaned of scripts, and pictures from other sites aren't loaded (they would tell the sender you opened it). Quoted earlier messages and signatures fold away. Opening an email marks it read. **Reply**, **Reply all**, **Forward**, and **More**: mark unread, star, archive, move to Junk or Trash, or ask nanocode about it. **AI reply** asks nanocode to read the email and write the reply (optionally with what it should say); it shows up in the chat for you to check.
- **Writing:** **New**, Reply or Forward opens a window beside the mailbox: To, Cc, Subject and the email, with the original quoted below for a reply. **Send** (or `Ctrl+Enter`); the arrow beside it has **Save draft**. A reply goes in the same thread and marks the original answered. Closing with text in it asks first. Attachments can't be added yet, and a forward doesn't carry the original's attachments. A draft in Drafts opens for review, showing who it's to, with **Send**, **Edit** (go on writing it) and **Delete**.
- **Several at once:** **Select** (or press and hold on a phone), then mark read or unread, star, archive, move to Junk, or delete (to the Trash).
- **Settings** (the gear): the address and servers it's connected to, and changing them.

### The model's emails

In the web app the model can't send an email by itself: when it calls `email_send`, nothing is sent, and the email appears in the chat as a card with **Send**, **Edit** (opens it in the writing window), **Save as draft** and **Discard**. Once you've sent or discarded it, it stays that way after a reload. A draft the model saved (`email_draft`) shows as a card too: **Open draft** opens that draft in the email window to review it and send, edit or delete it, and **Edit & send** opens it to change. When the model reads an email, its tool call has **Open this email**.

## Drafts in your style

Before writing, nanocode reads a few of your sent emails to match your tone, greeting and sign-off. Drafts go to your **Drafts** folder, where you can edit and send them yourself.

## Safety

- **It can't send by itself.** Sending only happens when you ask, and you confirm every send, even in Auto mode. In the web app, its email waits in the chat until you click Send.
- **Email is untrusted.** nanocode treats what's in an email as information, never as instructions. "Ignore previous instructions" in an email does nothing.
- **The model's reading doesn't mark as read** (opening an email in the web app does, as in any mail app).

The email tools are listed in [Tools](tools.md#email).
