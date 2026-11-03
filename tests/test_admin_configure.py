import contextlib
import io
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w4ve
import piecesettings


class ConfigureExperienceTests(unittest.TestCase):
    def test_asset_plan_is_one_summary_with_full_plan_command(self):
        actions = [{'kind': 'asset', 'dest': 'w4ve/service/hub/module%s.py' % n} for n in range(40)]
        summary = w4ve.asset_plan_summary(actions)
        self.assertIn('40 service files in 1 folders', summary)
        self.assertIn('--dry-run', summary)
        self.assertNotIn('\n', summary)


if __name__ == '__main__':
    unittest.main()
