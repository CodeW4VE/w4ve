"""`server.logger` has to behave like the `logging.Logger` it is under MCDR.

Found under wings on 7-dic-2026 with PrimeBackup 1.13.1: `'Logger' object has no attribute 'setLevel'` at load,
so `!!pb` never existed. PrimeBackup also asks `isEnabledFor(DEBUG)` on hot paths and adds its own handlers.
"""
import logging
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcdr.host import Logger  # noqa: E402


class FakeHost:
    debug = False

    def __init__(self):
        self.lines = []

    def log(self, line):
        self.lines.append(line)


class Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


class LoggerSurface(unittest.TestCase):
    def test_primebackup_pattern(self):
        host = FakeHost()
        log = Logger(host, "prime_backup")
        log.setLevel(logging.INFO)                     # what prime_backup.logger.get() does
        self.assertFalse(log.isEnabledFor(logging.DEBUG))
        self.assertTrue(log.isEnabledFor(logging.INFO))
        log.debug("hidden")
        log.info("task worker heavy: queue size %s current %s", 3, None)
        self.assertEqual(host.lines, ["[prime_backup] [INFO] task worker heavy: queue size 3 current None"])

    def test_debug_level_turns_debug_on(self):
        host = FakeHost()
        log = Logger(host, "p")
        log.setLevel(logging.DEBUG)
        log.debug("now visible")
        self.assertEqual(host.lines, ["[p] [DEBUG] now visible"])

    def test_handlers_get_records(self):
        log = Logger(FakeHost(), "p")
        h = Capture()
        log.addHandler(h)
        log.warning("disk %s%%", 90)
        self.assertEqual([r.getMessage() for r in h.records], ["disk 90%"])
        log.removeHandler(h)
        log.warning("again")
        self.assertEqual(len(h.records), 1)

    def test_default_follows_host_debug(self):
        host = FakeHost()
        log = Logger(host, "p")
        log.debug("off")
        host.debug = True
        log.debug("on")
        self.assertEqual(host.lines, ["[p] [DEBUG] on"])


if __name__ == "__main__":
    unittest.main()


class PrimeBackupShapes(unittest.TestCase):
    """The other two things PrimeBackup 1.13.1 needed (7-dic): str-subclass fields and zero-argument requires."""

    def test_str_subclass_field_is_built(self):
        import mcdr.serializer as ser

        class Duration(str):
            @property
            def value(self):
                return {"m": 60, "h": 3600}[self[-1]] * int(self[:-1])

        class Job(ser.Serializable):
            interval: Duration = Duration("1h")

        job = ser.deserialize({"interval": "30m"}, Job) if hasattr(ser, "deserialize") else Job.deserialize({"interval": "30m"})
        self.assertIsInstance(job.interval, Duration)
        self.assertEqual(job.interval.value, 1800)

    def test_zero_argument_requires(self):
        from mcdr.command import _call
        self.assertTrue(_call(lambda: True, "source", "context"))
        self.assertEqual(_call(lambda s: s, "source", "context"), "source")
        self.assertEqual(_call(lambda s, c: (s, c), "source", "context"), ("source", "context"))
        self.assertEqual(_call(lambda *a: a, "source", "context"), ("source", "context"))


class OptionalFields(unittest.TestCase):
    def test_optional_custom_type_is_built(self):
        from typing import Optional
        import mcdr.serializer as ser

        class Duration(str):
            @property
            def value(self):
                return int(self[:-1]) * 3600

        class Job(ser.Serializable):
            interval: Optional[Duration] = None
            crontab: Optional[str] = None

        job = Job.deserialize({"interval": "2h", "crontab": None})
        self.assertIsInstance(job.interval, Duration)
        self.assertEqual(job.interval.value, 7200)
        self.assertIsNone(job.crontab)


class BuilderNodeDefinition(unittest.TestCase):
    """PrimeBackup 1.13: `builder.arg('x', Text).suggests(...)` and `@builder.command(...)` (7-dic)."""

    def test_arg_returns_a_definition_that_chains(self):
        from mcdr.command import SimpleCommandBuilder, Text, NodeDefinition
        builder = SimpleCommandBuilder()
        ran = []
        builder.command("!!pb make <comment>", lambda src, ctx: ran.append(ctx["comment"]))
        d = builder.arg("comment", Text).suggests(lambda: ["a", "b"]).requires(lambda: True)
        self.assertIsInstance(d, NodeDefinition)
        root = builder.build()[0]
        self.assertTrue(root.execute("source", "!!pb make hola"))
        self.assertEqual(ran, ["hola"])

    def test_command_as_decorator(self):
        from mcdr.command import SimpleCommandBuilder
        builder = SimpleCommandBuilder()

        @builder.command("!!pb list")
        def listar(src, ctx):
            return "ok"

        self.assertEqual(listar("s", {}), "ok")
        self.assertEqual(len(builder.build()), 1)


class NodeWalking(unittest.TestCase):
    def test_children_and_precondition(self):
        from mcdr.command import Literal
        ran = []
        root = Literal("!!pb")
        hidden = Literal("secret").precondition(lambda src: False).runs(lambda: ran.append("secret"))
        shown = Literal("list").runs(lambda: ran.append("list"))
        root.then(hidden).then(shown)
        self.assertTrue(root.has_children())
        self.assertEqual(len(root.get_children()), 2)
        self.assertTrue(root.execute("src", "!!pb list"))
        with self.assertRaises(Exception):
            root.execute("src", "!!pb secret")
        self.assertEqual(ran, ["list"])
        lines = []
        root.print_tree(lines.append)
        self.assertEqual(len(lines), 3)


class PatternLists(unittest.TestCase):
    def test_list_of_patterns_is_compiled(self):
        import re
        from typing import List
        import mcdr.serializer as ser

        class ServerConfig(ser.Serializable):
            saved_world_regex: List[re.Pattern] = [re.compile("Saved the game")]
            names: List[str] = []

        c = ServerConfig.deserialize({"saved_world_regex": ["Saved the (game|world)"], "names": ["a"]})
        self.assertTrue(c.saved_world_regex[0].fullmatch("Saved the world"))
        self.assertEqual(c.names, ["a"])


class RTextListHeader(unittest.TestCase):
    def test_set_color_on_a_list(self):
        from mcdr.text import RTextList, RText, RColor
        line = RTextList("Backup", RText("-", RColor.gray), "#12").set_color(RColor.dark_aqua)
        self.assertEqual(line.to_plain_text(), "Backup-#12")
        self.assertEqual(line.to_json_object()[0].get("color"), RColor.dark_aqua)
        self.assertEqual(RTextList("a", "b").to_json_object()[0], "")

    def test_styled_list_is_not_flattened(self):
        from mcdr.text import RTextList, RColor
        inner = RTextList("x").set_color(RColor.red)
        outer = RTextList("a", inner)
        self.assertEqual(outer.to_plain_text(), "ax")
        self.assertEqual(len(outer.children), 2)
