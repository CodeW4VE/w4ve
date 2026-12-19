# W4VE guide

**W4VE** (Ware 4 Vanilla Experience) installs, runs and looks after a Fabric
Minecraft server for you.

Think of it as two things in one:

- **An app store for your server.** `w4ve install carpet` downloads Carpet,
  picks the jar for your Minecraft version, brings Fabric API along because
  Carpet needs it, and puts everything in `mods/`.
- **A caretaker.** `w4ve run` starts the server, watches it, restarts it if
  it crashes, saves before stopping, and runs the extra programs some mods
  need next to the game (a web map, a Discord bridge, the WaveChat hub).

Your world, jars and configs stay **normal files**. If you stop using W4VE
tomorrow, the server still starts with plain Java.

## Is it for me?

| You... | W4VE |
| --- | --- |
| run a Fabric server on a VPS or your own Linux machine | yes, this is exactly it |
| run MCDReforged today | yes: your MCDR plugins keep working, without MCDR |
| play on a shared host (Aternos, Shockbyte...) | no: those do not let you run programs |
| run Paper/Spigot with Bukkit plugins | partly: it runs the server, but the catalog is Fabric |
| are on Windows | inside WSL, a Linux VM or a container |

## Three commands

```sh
curl -fsSL https://github.com/CodeW4VE/w4ve/releases/latest/download/get.sh | sh
cd my-server          # an existing server, or an empty folder
w4ve init             # looks first, shows the plan, then sets it up
w4ve run              # starts the server and looks after it
```

`w4ve init` never moves or deletes a file. It tells you what it found and
what it is going to do *before* doing it.

## The pages

1. [Your first server](first-server.md): a tutorial, from an empty folder to
   a running server with mods, showing what you will see at each step.
2. [How it works](how-it-works.md): the ideas behind it, with pictures:
   pieces, the catalog, the two files, the guardian.
3. [Everyday tasks](everyday.md): install, update, back up, restart, read
   the console, fix things.
4. [Coming from MCDReforged](from-mcdr.md): moving an MCDR server, and back
   if you change your mind.
5. [Reference](reference.md): every command, `w4ve.toml`, settings, and the
   rules W4VE promises to follow.
6. [When something goes wrong](troubleshooting.md): problems by symptom.

Writing your own piece? See
[Make a piece](../hacer-una-pieza.md) (in Spanish for now).
