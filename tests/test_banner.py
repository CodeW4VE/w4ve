"""The wave banner: the CodeW4VE logo in 4s, shown by `w4ve` and `w4ve init`.

It is a greeting for a person, so it must never reach a script: nothing when
stdout is not a terminal (Out.enabled is false, which also covers NO_COLOR),
and the same nine rows as the logo when it is.
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import w4ve  # noqa: E402


def printed(enabled, env=None):
    with mock.patch.object(w4ve.Out, "enabled", enabled), \
            mock.patch.dict("os.environ", env or {}, clear=False), \
            contextlib.redirect_stdout(io.StringIO()) as out:
        w4ve.banner()
    return out.getvalue()


class BannerTest(unittest.TestCase):
    def test_nothing_for_scripts(self):
        self.assertEqual(printed(False), "")

    def test_the_wave_for_people(self):
        text = printed(True, {"COLORTERM": ""})
        for row in w4ve.wave_lines():
            self.assertIn(row, text)
        self.assertIn(f"W4VE {w4ve.VERSION}", text)
        self.assertIn("\033[38;5;", text)

    def test_truecolor_when_the_terminal_says_so(self):
        self.assertIn("\033[38;2;", printed(True, {"COLORTERM": "truecolor"}))

    def test_shape_matches_the_logo(self):
        rows = w4ve.wave_lines()
        self.assertEqual(len(rows), 9)
        self.assertEqual(rows[0], "      4444444444")
        self.assertEqual(rows[3], "444444444          4")
        self.assertTrue(all(set(r) <= {"4", " "} for r in rows))


if __name__ == "__main__":
    unittest.main()
