# When something goes wrong

**First, always:** `w4ve doctor`. Most of what is below, it already says,
with the command that fixes it on the line after `Next step:`.

**Got a code in brackets**, like `[HTTP-PERM]` or `[HTTPS-NEEDED]`? Each one
has its own section in [Fixes, by code](fixes.md), and the `why:` line under
it links straight there. `w4ve doctor --fix` applies the safe ones for you.

**Pictures, songs or community chat not working from outside?**
`w4ve http check` asks every public route the way a player's game does and
says which one fails, and why.

## "there is no server in this folder"

You are in a different folder than your server. W4VE says where yours is:

```
✗ there is no server in this folder
  Yours is in /home/you/myserver
```

`cd` there, or set `W4VE_SERVER=/home/you/myserver`.

## "w4ve: command not found" after installing

`~/.local/bin` is not on your PATH. Add this line to `~/.bashrc` (or your
shell's file) and open a new terminal:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

## The server does not start

1. `w4ve logs` shows the last console lines. The real reason is usually the
   last `ERROR` or the last lines before the stop.
2. `w4ve doctor` catches the usual suspects: the wrong Java version, a mod
   for another Minecraft version, a missing dependency, two copies of one mod.
3. Took a mod out of `mods/` by hand and the server is fine without it? Run
   `w4ve adopt` so W4VE writes down the new reality.

If it crashed three times in ten minutes, the guardian stops trying on
purpose: `w4ve logs --journal` shows the crashes. Fix the cause, then
`w4ve run` again.

## "waits for restart" never goes away

New pieces load when Minecraft starts. W4VE does not restart by itself (only at
your `[schedule]` hour, if nobody is on), so they wait for you: `w4ve restart`
when it suits your players.

## Java is wrong or missing

`doctor` compares the Java on your PATH with the one in `w4ve.toml`.
Minecraft 1.21 needs Java 21; 26.x needs Java 25. Install the right one, or
point `start` in `w4ve.toml` at it:

```toml
start = "/usr/lib/jvm/java-21/bin/java -Xmx8G -jar fabric-server-launch.jar nogui"
```

## An install was interrupted

Power cut, SSH dropped, Ctrl-C at the worst moment: `doctor` reports it, and

```sh
w4ve repair
```

puts back exactly what was there before the install started.

## A file "changed behind W4VE's back"

Somebody (maybe you) replaced a jar by hand. W4VE noticed because the
fingerprint no longer matches the one it recorded. If the change was on
purpose, `w4ve adopt` accepts it. If not, `w4ve sync` puts back what
`w4ve.toml` says.

## A service (like the WaveChat hub) does not start

```sh
w4ve doctor          # missing Python packages, unanswered settings
w4ve status          # is the service up, and since when
w4ve logs --journal  # what the guardian saw when starting it
```

A service with an unanswered secret (a token) is not started at all,
on purpose: `w4ve configure <piece>` answers it.

## An MCDR plugin does not load

`w4ve plugins` tells you why without loading anything. Two kinds of failure
are said differently, because they are different problems:

- **A name W4VE does not carry yet**: that is W4VE's gap, and it says which
  name. Report it.
- **A pip package the plugin needs**: it would be missing under MCDR too.
  `w4ve plugins` prints the exact `pip install` line.

## The world did not save

`w4ve stop` asks Minecraft to save and waits up to 90 seconds before forcing
anything. If you see a forced stop in `w4ve logs --journal`, the server was
frozen. Check `w4ve logs` for what it was doing, and use PrimeBackup
(`w4ve backup now --world`) before trying risky things.

## See the full error

An unexpected error is saved under `w4ve/logs/`. To see the traceback on
screen:

```sh
W4VE_DEBUG=1 w4ve <the command that failed>
```

## Where to ask

First make a report: it saves the back and forth of "send me your doctor,
now your logs, now your config".

```sh
w4ve doctor --report
```

It writes one file (`w4ve-report-<server>-<date>.txt`) with what doctor and
status say, your `w4ve.toml`, the Java version and the last lines of every log.
Tokens and secrets, your players' IPs and what they said in chat are hidden,
`secrets.json` is never included, and nothing is sent anywhere. Read it, then
attach it.

- Questions: the [MineWave Discord](https://discord.gg/keyy8As).
- Bugs: [issues on CodeW4VE/w4ve](https://github.com/CodeW4VE/w4ve/issues),
  with the file `w4ve doctor --report` writes and the `W4VE_DEBUG=1` output.
