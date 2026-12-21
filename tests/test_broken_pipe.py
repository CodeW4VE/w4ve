"""Output cut short by `| head` is not an error (21-dic: it left a traceback in w4ve/logs)."""
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import w4ve


class BrokenPipe(unittest.TestCase):
    def test_a_reader_that_leaves_early_is_not_an_unexpected_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "w4ve.toml").write_text('[server]\nmc="1.21.1"\nkind="server"\n')
            def cut_short(args, index):
                raise BrokenPipeError(32, "Broken pipe")
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(w4ve, "load_index", return_value={"schema": 1, "pieces": {}, "profiles": {}}), \
                    mock.patch.object(w4ve, "cmd_list", cut_short), redirect_stdout(out), redirect_stderr(err):
                code = w4ve.main(["--dir", str(root), "list"])
            self.assertEqual(code, 0)
            self.assertNotIn("unexpected error", out.getvalue() + err.getvalue())
            self.assertEqual(list((root / "w4ve" / "logs").glob("error-*.log")) if (root / "w4ve" / "logs").exists() else [], [])


if __name__ == "__main__":
    unittest.main()
