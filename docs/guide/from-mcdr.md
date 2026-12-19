# Coming from MCDReforged

If your server runs on [MCDReforged](https://mcdreforged.com) today, W4VE can
take its place **and keep your MCDR plugins running**, without MCDR
installed. And if you change your mind, you can go back.

## What stays the same

- **Your plugins.** `.py`, folders, `.mcdr` and `.pyz` plugins load under
  W4VE. On MineWave, 13 out of 13 load and work: backups, `!!help`, reloads,
  plugin-to-plugin events.
- **Your permissions.** MCDR's `permission.yml` is read as it is.
- **Your files.** The world, the configs and the plugin folders stay where
  they are.

**A plugin that fails under MCDR fails the same way under W4VE.** On the
MineWave test, the one plugin that did not load gave the exact same error
under both, because it used something MCDR removed years ago. That is not a
step backwards.

## Step 1: ask before moving anything

Run this **while MCDR is still the thing running**. It needs no `w4ve.toml`:

```sh
cd your-mcdr-server
w4ve plugins
```

It reads every plugin **without running it** and tells you: versions, the
order dependencies force, two copies of the same plugin, a dependency nobody
installed, a backup file that is not a plugin, a file that does not parse.

It finds the server's own Python (`venv/`, `.venv/`) and asks *that* one
what is installed, because MCDR lives in a virtual environment and asking the
system Python would report everything as missing. If a plugin needs a pip
package, it prints the exact `pip install` line. It never installs anything
itself.

## Step 2: rehearse

```sh
w4ve migrate mcdr inspect --load
```

This loads the plugins **for real, against nothing**: no server, no world.
If something fails here that does not also fail under MCDR, stop and ask.

## Step 3: see the plan

```sh
w4ve migrate mcdr plan
```

Every step of the move, **and the way back**, before anything happens.

## Step 4: move

1. Make a world backup with what you already have (`!!qb make before-w4ve`
   or `!!pb make`).
2. Stop MCDR.
3. Hand the server to W4VE, start it, and check that everything made it:

   ```sh
   w4ve migrate mcdr cutover
   w4ve run
   w4ve migrate mcdr verify
   ```

The guardian starts Minecraft *and* your plugins. `!!` commands work as
before. Keep it running a few days: the way back stays open the whole time,
and `w4ve migrate mcdr status` always says where the move is.

## Changed your mind?

```sh
w4ve stop --guardian
w4ve migrate mcdr rollback
```

Start MCDR again. On the MineWave rehearsal, MCDR even listed the backup W4VE
had made in between.

## The part that is not a plugin

Some MCDR setups run extra programs that import MCDR without being plugins
(ChatBridge's daemon is the classic one). W4VE carries a small compatibility
package for those, so you do not have to pip install MCDR just for one class.
A service marked `mcdr = true` in `w4ve.toml` gets it automatically.

## Running inside a panel (Pterodactyl)

In a panel the container's main process has to end when Minecraft ends, like
MCDR does. Start W4VE with:

```sh
w4ve run --exit-with-server
```

The full reports of the real migration, every step as it happened, are in
[cutover-del-mirror.md](../cutover-del-mirror.md) and
[ensayo-de-cutover.md](../ensayo-de-cutover.md) (in Spanish).
