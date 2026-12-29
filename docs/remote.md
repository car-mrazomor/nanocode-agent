# Remote access

Use nanocode web from your phone, a tablet or another computer. Your chats, files and keys stay on the computer that runs nanocode. The other device only opens the page and signs in.

You need two things, both in **Settings → Remote** on the computer running nanocode:

1. **A sign-in password.** Your other devices sign in with it instead of pasting the API key.
2. **An address** the other device can reach: a tunnel, or your own proxy.

```sh
nanocode web --tunnel cloudflared   # or: --tunnel tailscale
```

## 1 · The password

Set it in Settings → Remote. It needs at least 10 characters. Only its scrypt hash is kept, in `~/.nanocode/remote.json`, which only you can read.

On the other device, open the address. The page asks for the password and shows **Sign in** (*Use the API key instead* is still there). Each device that signs in gets a token of its own and stays signed in until you sign it out.

- **Signed-in devices** are listed in Settings → Remote: their name (for example "Safari on iPhone"), when they signed in, when they were last used and from what address. Sign any of them out, or every one at once.
- **Changing the password** or turning it off signs every device out.
- **Wrong passwords:** after 5 wrong tries from one address in 10 minutes, that address waits. After 30 from everywhere together, everyone waits. Behind a tunnel, the address counted is the one the tunnel forwards for.
- **What a device can do:** chat and everything else the page does, like the computer itself. It can't change the password or the tunnel. Only the page opened with the API key (the computer running nanocode) can, so a lost phone can't lock you out. Sign it out from the computer.
- The sidebar's key button and Settings → This browser show **Sign out** on a device that signed in with the password.

## People: invite links and roles

Settings → Remote → **People** invites someone else. Pick a role, note who it's for (only you see that), and **Make an invite link**. Send them the link: it works once, for a week, and is shown only then. They open it, type their name and **Join**. They're listed under People, where you can change their role or remove them. Cancel a link nobody has used yet the same way.

| Role | Can | Can't |
|---|---|---|
| **Owner** (you: the API key, or a device signed in with the password) | Everything | |
| **Editor** | Chat (the model edits files and runs commands for them as it does for you), documents, boards, apps, the Inbox, read-only slash commands | Your settings and providers, secrets, backups, machines and terminals, email, notes, the cookbook, ports, deleting chats, managing who has access |
| **Viewer** | Read along: chats as they're written, documents, boards, apps | Send messages or change anything |

The page hides what they can't use, and the server refuses it (`403`). Changing the password or **Sign out every device** leaves the people you invited signed in; remove them one by one. The link needs an address that reaches this computer (step 2 below).

## 2 · The address

Pick one in Settings → Remote. Whichever is on starts again with the server next time; Stop turns it off.

| | What you get | Needs |
|---|---|---|
| **Cloudflare** | A public `https://….trycloudflare.com` address, no account. A new address each time it starts | `cloudflared` (`brew install cloudflared`, or [Cloudflare's downloads](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)) |
| **Tailscale** | `https://<computer>.<tailnet>.ts.net`, reachable only by your own devices on your tailnet (`tailscale serve`) | [Tailscale](https://tailscale.com/download) on this computer and on the phone, signed in to the same account |
| **Your own** | Any address you already point at nanocode's port: a reverse proxy (Caddy, nginx), ngrok, a Cloudflare named tunnel… | Your proxy. nanocode only shows the address, to copy |

Tailscale keeps nanocode off the public internet entirely. Choose it if you can.

The server itself keeps listening only on `127.0.0.1`: the tunnel connects to it from this computer. Stopping nanocode stops the tunnel (Tailscale's `serve` is turned off too).

## Safety

- Anyone who signs in can make nanocode edit files and run commands in the project folder, as you. Pick a password you use nowhere else.
- A Cloudflare quick-tunnel address is public, so anyone who finds it sees the sign-in page. They still need the password, and wrong guesses are limited.
- Shared notes (`/n/…` links) work through the tunnel too. They open only that one note.
- See also [Safety](safety.md) and the [HTTP API's security notes](api.md#security).

## API

| Method | Path | What it does |
|---|---|---|
| `POST` | `/v1/login` | `{"password"}` → `{"token", "device"}`, without the key. The token is used like the key (`Authorization: Bearer ncd_…`). `401` for a wrong password, `429` while an address waits, `404` when no password is set |
| `GET` | `/v1/remote` | `password_set`, `devices` (id, name, created, seen, address), `tunnel` (`kind`, `status`: off, starting, on, failed; `url`, `error`, which tools are `available`), `signed_in_with` (`key` or `password`) and `this_device` |
| `POST` | `/v1/remote/password` | `{"password": "…"}` sets or changes it; `{"password": null}` turns signing in with one off. Both sign every device out |
| `POST` | `/v1/remote/tunnel` | `{"kind": "cloudflared"}`, `"tailscale"`, `{"kind": "custom", "url": "https://…"}`, or `"off"`. Needs a password set first |
| `POST` | `/v1/remote/devices/{id}/sign-out` · `/v1/remote/devices/sign-out-all` | Sign one device out, or all the ones that signed in with the password |
| `POST` | `/v1/remote/invites` · `/v1/remote/invites/{id}/revoke` | `{"role": "editor" \| "viewer", "note", "days": 7, "uses": 1}` → an invite with its `code` (shown once; the link is `/#invite=<code>`); cancel one. `GET /v1/remote` lists the open `invites` |
| `POST` | `/v1/join` | `{"code", "name"}` → `{"token", "device"}`, without the key: someone joining from an invite link. `401` for a used, expired or wrong code (wrong ones count like wrong passwords) |
| `POST` | `/v1/remote/devices/{id}/role` | `{"role": "owner" \| "editor" \| "viewer"}` |
| `GET` | `/v1/me` | `{"role", "name", "device"}` for the key or token sent |

`GET /health` says `"login": true` when a password is set, so the page knows to ask for it. Changing the password or the tunnel needs the API key (`403` with a device token).
