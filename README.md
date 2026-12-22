# w4ve

[![Release](https://img.shields.io/github/v/release/CodeW4VE/w4ve?label=release)](https://github.com/CodeW4VE/w4ve/releases)
![Python](https://img.shields.io/badge/python-3.11%2B-3776AB)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

A command line tool that installs, runs and maintains a Fabric Minecraft server.

![Installing a mod, checking the server and finding a missing file, in a terminal](docs/img/terminal.png)

[Guide](https://docs.w4ve.xyz/guide/w4ve/) · [Español](https://docs.w4ve.xyz/es/guide/w4ve/) · [Catalog](https://docs.w4ve.xyz/pieces/) · [Discord](https://discord.gg/keyy8As)

## Features

- **Installs mods and plugins** in the right version for your Minecraft, with their dependencies.
- **Runs the server**: restarts it after a crash, saves before stopping, and runs the services some mods need.
- **Runs MCDReforged plugins** without MCDReforged.
- **Finds problems** with `w4ve doctor`, which gives the command that fixes each one.
- **Does not lock you in.** The world, jars and configuration stay ordinary files, and the server still starts with plain Java.

## Quick start

```sh
curl -fsSL https://github.com/CodeW4VE/w4ve/releases/latest/download/get.sh | sh
cd your-server          # or an empty folder, and W4VE makes a Fabric server in it
w4ve init               # looks first, shows the plan, then sets it up
w4ve run                # starts the server and looks after it
```

`w4ve init` says what it found and what it is going to do before it does
anything. It never moves or deletes a file.

Everyday commands:

```sh
w4ve install shapeboard     # add a piece; it asks what it needs to know
w4ve status                 # what is running, what waits for a restart
w4ve doctor                 # what is wrong, before the server finds out
w4ve update                 # move everything to its newest version
w4ve backup now --world     # config snapshot, plus the world through PrimeBackup
```

## How it works

![The model](docs/guide/img/the-model.svg)

You say what the server should have in `w4ve.toml`; W4VE makes the folder
match, and the guardian keeps Minecraft and its services running.
See [the full explanation](docs/guide/how-it-works.md).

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

## License

[MIT](LICENSE)
