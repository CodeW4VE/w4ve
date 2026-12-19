# w4ve

**W4VE, Ware 4 Vanilla Experience**, installs, runs and looks after your
Fabric Minecraft server.

- **An app store for your server.** `w4ve install carpet` downloads the right
  jar for your Minecraft version and brings along what it needs.
- **A caretaker.** `w4ve run` starts the server, restarts it if it crashes,
  saves before stopping, and runs the programs some mods need next to the
  game.
- **Your MCDReforged plugins keep working**, without MCDR.
- **Nothing is locked in.** Your world, jars and configs stay normal files.
  Stop using W4VE and the server still starts with plain Java.

**[Read the guide](https://docs.w4ve.xyz/guide/w4ve/)** · [Español](https://docs.w4ve.xyz/es/guide/w4ve/) · [The catalog](https://docs.w4ve.xyz/pieces/)

## Three commands

```sh
curl -fsSL https://github.com/CodeW4VE/w4ve/releases/latest/download/get.sh | sh
cd your-server          # or an empty folder, and W4VE makes a Fabric server in it
w4ve init               # looks first, shows the plan, then sets it up
w4ve run                # starts the server and looks after it
```

`w4ve init` says what it found and what it is going to do before it does
anything. It never moves or deletes a file.

After that, the everyday ones:

```sh
w4ve install shapeboard     # add a piece; it asks what it needs to know
w4ve status                 # what is running, what waits for a restart
w4ve doctor                 # what is wrong, before the server finds out
w4ve update                 # move everything to its newest version
w4ve backup now --world     # config snapshot, plus the world through PrimeBackup
```

## How it works, in one picture

![The model](docs/guide/img/the-model.svg)

You say what the server should have in `w4ve.toml`; W4VE makes the folder
match, and the guardian keeps Minecraft and its services running.
[The full explanation](docs/guide/how-it-works.md) has no code.

## The guide

| I want to... | Read |
| --- | --- |
| set up my first server, step by step | [Your first server](docs/guide/first-server.md) |
| understand pieces, the catalog, the guardian | [How it works](docs/guide/how-it-works.md) |
| install, update, back up, restart | [Everyday tasks](docs/guide/everyday.md) |
| move my MCDReforged server | [Coming from MCDReforged](docs/guide/from-mcdr.md) |
| know exactly what a command does | [Reference](docs/guide/reference.md) |
| fix something | [When something goes wrong](docs/guide/troubleshooting.md) |
| make my own piece | [Make a piece](docs/hacer-una-pieza.md) (in Spanish) |

The same guide is at **[docs.w4ve.xyz](https://docs.w4ve.xyz/guide/w4ve/)**,
in English and Spanish.

## Requirements

Linux (a VM or a container is fine) and Python 3.11 or newer, standard
library only. On Windows, use WSL, a Linux VM or a container. Java is
whatever your Minecraft server needs; W4VE does not install it.

## Help

- Questions: the [MineWave Discord](https://discord.gg/keyy8As).
- Bugs: [issues](https://github.com/CodeW4VE/w4ve/issues), with what
  `w4ve doctor` says.

## Developing

```sh
python3 -m pytest tests/                                  # the test suite
python3 tools/build_distribution.py --out build/distribution   # the release archive, reproducible
```

How releases are built and checked, the plugin protocol and the local API are
in the [reference](docs/guide/reference.md).

MIT. Part of [W4VE](https://github.com/CodeW4VE), Ware 4 Vanilla Experience.
