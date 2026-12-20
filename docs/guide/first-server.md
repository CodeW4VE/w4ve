# Your first server

By the end of this page you will have a Fabric server for Minecraft 1.21,
with two mods, running and looked after by W4VE. It takes about ten minutes.
The output shown at each step is what W4VE really prints.

**You need:** a Linux machine (a VPS, or WSL on Windows), Python 3.11 or
newer, and Java 21 for Minecraft 1.21.

```sh
python3 --version     # Python 3.11.x or newer
java -version         # openjdk version "21..."
```

No Java 21 yet? On Ubuntu or Debian:

```sh
sudo apt install openjdk-21-jre-headless
```

`headless` is the version without windows, which is all a server needs.
Other systems: any Java 21 build works, for example
[Adoptium Temurin](https://adoptium.net/temurin/releases/?version=21).

## 1. Install W4VE

```sh
curl -fsSL https://github.com/CodeW4VE/w4ve/releases/latest/download/get.sh | sh
```

This installs into `~/.local`, for your user only, no root. It checks the
download's fingerprint before installing. If it says `~/.local/bin` is not on
your PATH, add the line it prints to your `~/.bashrc`.

```sh
w4ve --version
```
```
w4ve 1.1.0
```

## 2. Make the server

```sh
mkdir myserver && cd myserver
w4ve init --create --mc 1.21 --accept-eula
```

`--accept-eula` means *you* accept the
[Minecraft EULA](https://www.minecraft.net/eula). W4VE never accepts it for
you. First it shows the plan:

```
Looking at /home/you/myserver
  no Minecraft server here yet
  Minecraft 1.21

Plan
  write w4ve.toml: Minecraft 1.21, game in ./
  download the Fabric server launcher for Minecraft 1.21 into
    fabric-server-launch.jar
  start it with 8.0 GB of memory (--memory changes it)
  write eula.txt, only if you accept the Minecraft EULA
  nothing is moved or deleted
```

Then it does it:

```
✓ Fabric loader 0.20.1 for Minecraft 1.21, in fabric-server-launch.jar
✓ wrote /home/you/myserver/w4ve.toml

Next step:
→ w4ve run
```

8 GB too much for your machine? Add `--memory 4` (in GB).

**Already have a server?** Run `w4ve init` (without `--create`) inside its
folder. It finds the Minecraft version, Java, your mods and MCDR if you use
it, and writes down what is there without touching it.

## 3. Add mods

```sh
w4ve install gooderrails
```
```
also needs: fabric-api
✓ gooderrails  1.0.1  (waits for restart)
✓ fabric-api  0.102.0+1.21  (waits for restart)

2 pieces waiting for a restart: gooderrails, fabric-api
```

You asked for one mod and got two: Gooder Rails needs Fabric API, so W4VE
brought it. It chose the jars made for 1.21 by itself.

Not sure what to install? `w4ve search rails`, `w4ve info shapeboard`, or a
whole curated set at once with `w4ve profiles`.

## 4. Check before starting

```sh
w4ve doctor
```
```
⚠ waiting for a restart: gooderrails, fabric-api

0 problems, 2 warnings
```

`doctor` looks for what would break the server *before* the server finds out:
missing dependencies, two copies of the same mod, the wrong Java, files
changed behind W4VE's back. **0 problems** is the goal. The warnings here are
fine: the mods simply have not been loaded yet.

When it does find something it knows, it says it with a code, the cause on
your machine and the exact fix:

```
✗ [HTTPS-NEEDED] the public address http://203.0.113.7 is not https, so community chat and pairing stay off
    fix: w4ve configure wavechat-server --set public_url=https://...
    why: https://docs.w4ve.xyz/guide/w4ve/fixes.html#https-needed
```

`w4ve doctor --fix` applies the fixes that are safe to do by itself, after
asking. Every code is explained in [Fixes, by code](fixes.md).

## 5. Start it

```sh
w4ve run
```

The server starts and you see its console scroll by. The first start takes a
minute: Minecraft downloads itself and makes a new world. Then:

```
✓ Minecraft is ready on port 25565.
Status
  ✓ Guardian   running
  ✓ Minecraft  running
```

At a terminal, W4VE now gives your prompt back and keeps watching in the
background. If the server crashes, it starts it again (and stops trying after
three crashes in ten minutes, so a broken mod does not loop forever).

Want to stay and watch? `w4ve run --here`, and Ctrl-C saves and stops
everything:

```
  'ServerLevel[world]'/minecraft:overworld
  'ServerLevel[world]'/minecraft:the_end
  'ServerLevel[world]'/minecraft:the_nether
  are saved
guardian stopped
```

## 6. Look at it

```sh
w4ve status
```

It shows the guardian, Minecraft, and every installed piece with its
version. The `waits for restart` from before is gone, because the mods are
loaded now:

```
Installed pieces
  ✓ fabric-api   0.102.0+1.21
  ✓ gooderrails  1.0.1
```

Join it from Minecraft at your machine's address. Done: you have a server.

## What just happened

You now have a normal Fabric server folder, plus two things W4VE added:

```
myserver/
  fabric-server-launch.jar   the server, as Fabric ships it
  mods/                      the jars, where Fabric expects them
  eula.txt                   because you accepted
  w4ve.toml                  what this server should have (yours to edit)
  w4ve/                      W4VE's own state and logs
```

`w4ve.toml` is short and readable:

```toml
[server]
kind     = "server"
mc       = "1.21"
java     = "21"
game_dir = "."
start    = "java -Xms512M -Xmx8192M -jar fabric-server-launch.jar nogui"
restart_policy = "on-failure"

[pieces]
gooderrails = "1.0.1"
fabric-api  = "0.102.0+1.21"
```

## Next

- [How it works](how-it-works.md), to understand what you just did.
- [Everyday tasks](everyday.md): updating, backups, the console.
