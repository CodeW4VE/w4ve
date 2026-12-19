# How W4VE works

Five ideas explain all of W4VE. None of them needs code to understand.

![The model](img/the-model.svg)

## 1. Everything is a piece

A **piece** is anything you can add to a server: a Fabric mod, an MCDR
plugin, a library, or a bigger thing that is more than a file (a mod plus a
program that runs next to the game, like the WaveChat hub).

Every piece has an **id** (`carpet`, `shapeboard`, `fabric-api`) and W4VE
knows, for each one:

- which file to download for **your** Minecraft version;
- what else it needs (`requires fabric-api`) and brings it along;
- what it does not get along with, and at which versions;
- where it goes (`mods/`, `plugins/`, a service folder).

## 2. The catalog is the shop window

The **catalog** is the list of every piece W4VE knows. It is public, lives
in [CodeW4VE/registry](https://github.com/CodeW4VE/registry), and is what you
browse at [docs.w4ve.xyz](https://docs.w4ve.xyz/pieces/).

```sh
w4ve search map          # find pieces
w4ve info bluemap        # everything about one
w4ve profiles            # curated sets: "technical survival" in one command
```

A **profile** is a shopping list. `w4ve install --profile technical-survival`
installs twelve pieces that are meant to go together.

## 3. Two files: what you want, and what you have

This is the heart of it.

```
w4ve.toml         you edit this. It says what the server SHOULD have.
w4ve/state.json   W4VE writes this. It says what the server REALLY has.
```

Like a recipe and the cake. `w4ve.toml` is the recipe. `w4ve sync` bakes:
it makes the folder match the recipe, downloading what is missing and
removing what you took out of the list.

```toml
[pieces]
fabric-api = "0.102.0+1.21"   # exactly this version
shapeboard = "1.6.0"
primebackup = "*"             # whatever is newest
```

You can edit `w4ve.toml` by hand, or let `w4ve install` and `w4ve update`
edit it for you. Either way, your comments and layout are kept: it is a file
for people.

**What about mods you add by hand?** Drop a jar in `mods/` and run
`w4ve adopt`: W4VE reads the jar's own manifest (not its file name, file
names lie) and writes it down. W4VE never deletes a file it did not install.

## 4. The guardian looks after the server

`w4ve run` starts the **guardian**, a small program that:

- starts Minecraft with the command in `w4ve.toml`;
- knows the difference between **alive** and **ready**: a server generating
  a world is alive but not ready, and that is not a crash;
- restarts it when it crashes, but gives up after three crashes in ten
  minutes instead of looping;
- **saves before stopping**, always, and only forces a stop if the server
  refuses for 90 seconds;
- starts and watches the **services** pieces bring (a web map, a bridge, a
  hub), and restarts them too;
- runs **plugins**: W4VE's own, and your MCDReforged ones.

Two things it promises:

- **Killing the guardian never kills the server.** Start it again and it
  finds the running server and adopts it.
- **It never restarts your server on its own** because something was
  installed. It tells you a restart is pending and lets you choose when, so
  nobody gets kicked in the middle of a raid.

## 5. Bigger pieces are packages

Some pieces cannot be a single jar. The WaveChat hub is a mod *and* a web
service *and* a folder of pictures *and* a route on your web server. For those
there is the **`.w4ve` package**: one zip that carries all the halves, and
says what each one is:

| A package can bring | Example |
| --- | --- |
| jars, for every Minecraft version | ShapeBoard ships 13 in one package; the install picks yours |
| a **service** (a program next to the game) | the WaveChat hub; the guardian watches it |
| **questions** to ask you | "what is your public address?", "your Discord token?" |
| a **web route** | `w4ve http` writes the nginx or Caddy config for it |
| **storage** with a ceiling | "keep pictures 7 days, at most 1 GB" |
| a **timer** | "scan every minute", watched by the guardian, not cron |
| the jars **players** download | with a `latest.json` so the mod updates itself |

**A package cannot run code during install.** It places files and declares
processes. "Install this piece" never means "run this stranger's script".

When a piece asks for a Discord channel, it never asks you to paste an ID:
give it the token and it lists your channels by name.

## Several servers, one community

With the WaveChat hub on one server, the others join it with a code, like a
Discord invite. Private messages, the album and chat between servers then
work across all of them. See [Everyday tasks](everyday.md#join-several-servers).

## What it is not

- **Not a hosting panel.** It runs on the machine, under your user. It fits
  inside a Pterodactyl container too (`w4ve run --exit-with-server`).
- **Not a world editor.** It never touches your world files; world backups go
  through PrimeBackup, the server's own engine.
- **Not magic for Bukkit.** On Paper it runs and stops the server cleanly, but
  the catalog is Fabric mods and MCDR plugins.
