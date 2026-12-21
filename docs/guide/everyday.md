# Everyday tasks

Short recipes. Each one starts from inside your server folder.

Every command that changes something takes **`-n`** to show what it would do
without doing it, and **`-y`** to answer yes to every question (for scripts).

## Add a mod or plugin

```sh
w4ve search worldedit        # find its id
w4ve install worldedit       # download it, with whatever it needs
```

It lands in `mods/` and waits for the next restart. A specific version:
`w4ve install worldedit@7.3.6`.

## Update

```sh
w4ve update -n               # what would change
w4ve update                  # everything to its newest version
w4ve update carpet           # just one
w4ve self-update             # W4VE itself (the old version stays installed)
```

W4VE refuses an update that would put together two pieces known not to work
at those versions, and says which pair and why.

## Remove something

```sh
w4ve remove gooderrails
```
```
would delete mods/gooderrails-1.0.1.jar
✓ removed gooderrails
```

It deletes exactly what it installed. If the piece kept data (pictures,
songs), that is **never** deleted: W4VE tells you where it is.

## Restart to load what is pending

```sh
w4ve status                  # shows "waits for restart" next to new pieces
w4ve restart                 # saves, stops, starts again
```

W4VE does not restart on its own unless you ask for it. Want to warn players
first? Say it in the console, then restart.

### Every day, when nobody is on

```toml
# w4ve.toml
[schedule]
restart = "05:00"            # or ["05:00", "17:00"]; this machine's clock
```

At that hour, if the server is empty, W4VE restarts it. If anyone is on (a
Carpet bot counts: it is somebody's farm), it lets that day go: no warnings,
no countdown, nobody kicked. The next restart is the next day, or yours.
If W4VE cannot tell who is on (no RCON, and it took the server over from
another guardian), it does not guess: it skips.

```sh
w4ve schedule                # the hours, the next one, and what happened last time
```

## Look at the console

```sh
w4ve console                 # attach to the live console; detach without stopping anything
w4ve logs                    # the latest console lines
w4ve logs -f                 # keep following
w4ve logs --journal          # what the guardian itself did: starts, crashes, restarts
```

## Stop

```sh
w4ve stop                    # save and stop Minecraft; the guardian stays
w4ve stop --guardian         # stop everything
```

## Back up

```sh
w4ve backup                  # what is covered right now
w4ve backup now --note "before 1.21.4"     # snapshot of every config
w4ve backup now --world      # also the world, through PrimeBackup
w4ve backup list
w4ve backup verify           # check every file's fingerprint
w4ve backup restore <id>
```

The config snapshot is W4VE's. The world goes through
[PrimeBackup](https://docs.w4ve.xyz/pieces/primebackup.html), because the
server itself has to save safely while it copies; W4VE asks it to, it does
not copy the world on its own.

## Check what is wrong

```sh
w4ve doctor
```

It finds missing dependencies, two copies of the same jar, the wrong Java,
files changed behind W4VE's back, services whose Python packages are missing,
and installs that were interrupted. **0 problems** is the goal.

If an install was killed halfway (power cut, Ctrl-C at the worst moment),
`w4ve repair` puts things back as they were before it started. Every step is
written to a journal on disk *before* it happens, which is what makes that
possible.

## Leave a note for future you

```sh
w4ve btw "lowered view distance, lag from the farm at -2000"
```

`w4ve status` shows the latest note. A logbook for the server.

## Answer what a piece needs

Some pieces need to know things: a public address, a Discord token.

```sh
w4ve configure wavechat-server            # only what is missing
w4ve configure wavechat-server --all      # go through everything again
w4ve configure wavechat-server --show     # what is set; secrets are never printed
```

Answers go into `w4ve.toml`, with the piece's own explanation as a comment
above each line. Secrets go into `w4ve/secrets.json`, readable only by you,
and nowhere else.

## Put a piece's web part online

With Caddy, W4VE writes the whole site:

```sh
w4ve http caddy | sudo tee /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

With nginx, it writes the `location` blocks; they go inside the `server { }`
of your https address:

```sh
w4ve http nginx | sudo tee /etc/nginx/snippets/w4ve.conf >/dev/null
# in that server { }, add the line:  include snippets/w4ve.conf;
sudo nginx -t && sudo systemctl reload nginx
```

Not in `conf.d/`: nginx reads that folder outside any `server { }` and
`nginx -t` refuses a `location` there. W4VE writes the config; reloading the
web server as root is your call.

## See what pieces store on disk

```sh
w4ve storage                 # how full each folder is, against its ceiling
w4ve storage --purge         # make room now
```

## Join several servers

On the server that runs the WaveChat hub:

```sh
w4ve community invite creative      # a code, good once, for 30 minutes
```

On the other server:

```sh
w4ve join https://chat.example.com W4-7K2P-9QXM
```

Nobody copies an ID, a secret or an address by hand. `w4ve community` lists
the servers and how their lines look in chat; `w4ve community color creative
red` changes the colour of the `[creative]` tag.

## Upgrade W4VE without stopping the world

```sh
w4ve self-update
w4ve run --take-over
```

The new guardian takes the running server, console and all, from the old one.
The server process never changes; players do not notice. `w4ve restart` is not
the same thing: it restarts Minecraft and keeps the guardian it had.

Pieces that run their own service next to Minecraft (WaveChat's hub, for one)
come over too, each with its console and without restarting. Only a guardian
from W4VE 1.0.0 cannot hand over more than one process: it says so and nothing
changes. That once, `w4ve stop --guardian` (plain `w4ve stop` leaves the old
guardian waiting) and then `w4ve run`: a minute without the world.
