# Fixes, by code

When W4VE recognizes a problem, it does not just say "health check failing".
It gives it a short **code**, says what is wrong *on your machine* (with your
paths and names), and prints the exact fix:

```
✗ [HTTP-PERM] your web server cannot walk into /home/ana, so it answers 403 for /v1/media/
    fix: sudo chmod o+x /home/ana   (lets others pass through, not list: your files stay private)
    why: https://docs.w4ve.xyz/guide/w4ve/fixes.html#http-perm
```

The `why:` link lands on this page, on that code. Each section below says what
you see, why it happens and how to fix it.

**Where the codes show up:** `w4ve doctor`, `w4ve http check`, the WaveChat
hub's log and `/health`, and in the game itself: when community chat is off,
ops get the code, the fix and a link to this page when they join. Asking for help? Paste the code: it says
more than a screenshot.

**Let doctor do it:** `w4ve doctor --fix` applies the fixes that are safe to do
automatically, after asking first. The rest it leaves to you, with the command
ready to copy.

**No internet on the machine running doctor?** `w4ve doctor --offline` skips the
checks that ask your public address from outside.

## HTTP-PERM

**The web server cannot read the folders W4VE gives it.**

*What you see:* pictures, songs or emotes do not load, and the web server
answers `403 Forbidden` for them.

*Why:* Caddy and nginx run as their own user (`caddy`, `www-data`). Most Linux
systems, Ubuntu 24.04 among them, make each home folder private (`750`), so
that user cannot walk into `/home/you/...` and every file in there answers 403.

*Fix:* what `doctor` prints, usually:

```sh
sudo chmod o+x /home/you
```

`o+x` lets other users *pass through* the folder on the way to the files W4VE
serves. It does not let them list it or read your other files. `w4ve doctor
--fix` can do it for you.

WaveChat's hub does not need this: its pictures, songs and emotes go through
the hub, never read from disk by the web server. This code is for pieces that
still ask the web server to serve a folder directly.

## HTTP-ROUTE

**A public address does not reach what it should.**

*What you see:* `w4ve http check` or `w4ve doctor` marks a route like
`/v2/chat/` with ✗, with the status it got (404, 502...).

*Why:* the web server config is missing a route, is older than the pieces you
installed, or was changed and not reloaded. A `502` means the route is there
but the service behind it is not running.

*Fix:* write the config again and reload. With Caddy:

```sh
w4ve http caddy | sudo tee /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

With nginx: `w4ve http nginx | sudo tee /etc/nginx/snippets/w4ve.conf`, add
`include snippets/w4ve.conf;` inside your `server { }`, then
`sudo nginx -t && sudo systemctl reload nginx`.
For a 502, check the service first with `w4ve status`.

## HTTP-UNREACHABLE

**The public address does not answer at all.**

*What you see:* every route fails with "no answer".

*Why:* the name does not point at this machine yet, ports 80 and 443 are
closed in a firewall, or the web server is not running.

*Fix:* check each of those three, in order:

```sh
getent hosts chat.example.com     # does it give this machine's IP?
sudo ufw allow 80,443/tcp          # if you use ufw (or your provider's firewall panel)
sudo systemctl status caddy        # or nginx
```

A DNS record you just created can take a few minutes to start working.

## HTTP-CERT

**The public address has no valid certificate.**

*What you see:* the routes fail with "certificate not valid".

*Why:* the game refuses a hub whose certificate it cannot check. Caddy gets a
certificate by itself, but only once the name points at this machine and port
80 is open (that is how Let's Encrypt checks the name is yours).

*Fix:* fix the name and the port (see [HTTP-UNREACHABLE](#http-unreachable)),
then give Caddy a minute. `sudo journalctl -u caddy -n 50` says why it could not
get one, if it could not.

## HTTPS-NEEDED

**This needs an https:// address.**

*What you see:* community chat stays off, and the hub log says
`[HTTPS-NEEDED]`.

*Why:* community chat and server pairing only talk to a hub over HTTPS, so a
player's session never crosses the internet in the clear. An `http://` address
or a bare IP is not enough.

*Fix:* give it an https address:

```sh
w4ve configure wavechat-server --set public_url=https://chat.example.com
w4ve restart
```

**No domain?** If the machine has a public IP, a free name like
`203-0-113-7.sslip.io` already points at `203.0.113.7` (your IP, with dashes). `w4ve
configure` offers that name by itself when it sees a public IP: press Enter to
take it. Caddy gets a certificate for it like for any other name.

Do not want community chat at all? Turn it off instead:

```sh
w4ve configure wavechat-server --set native_chat=no
```

## ADDRESS-PRIVATE

**The public address points at a private IP.**

*What you see:* a warning that the address is private.

*Why:* players outside your network cannot reach `10.x`, `172.16-31.x` or
`192.168.x` addresses. It works for you at home and for nobody else.

*Fix:* use the machine's public IP, or a name that points at it (on a VPS,
`w4ve configure` suggests one).

## PAIRING-STALE

**The hub and the server mod are not linked (yet).**

*What you see:* community chat stays off and the hub log says
`[PAIRING-STALE]`.

*Why:* W4VE writes a pairing file for the hub and one for the server mod when
the piece is configured with an https address. That file is missing, or it was
written for a different address (you changed `public_url` after).

*Fix:*

```sh
w4ve configure wavechat-server
w4ve restart
```

## RESTART-NEEDED

**A change waits for Minecraft to restart.**

*What you see:* `w4ve status` or `doctor` says a piece is waiting for a
restart, for example after changing the public address.

*Why:* the server mod reads some settings only when Minecraft starts. W4VE never
restarts by itself, so it waits for you.

*Fix:* when it suits your players:

```sh
w4ve restart
```
