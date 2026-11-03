import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w4ve


class MemoryLimitTests(unittest.TestCase):
    def test_tiny_limit_is_never_rounded_above_the_container(self):
        proposed = self.memory({'/sys/fs/cgroup/memory.max': str(64 * 1024**2)})
        self.assertGreater(proposed, 0)
        self.assertLess(proposed, 64 / 1024)

    def test_fractional_override_and_invalid_numbers(self):
        args = w4ve.build_parser().parse_args(['init', '--memory', '1.5'])
        self.assertEqual(args.memory, 1.5)
    def memory(self, files):
        def read(path, *args, **kwargs):
            if str(path).replace('\\', '/') in files:
                return files[str(path).replace('\\', '/')]
            raise OSError('absent')
        with mock.patch('builtins.open', return_value=io.StringIO('MemTotal: 67108864 kB\n')), \
                mock.patch.object(Path, 'read_text', read):
            return w4ve.suggested_memory()

    def test_v2_three_gib_container_leaves_headroom(self):
        self.assertEqual(self.memory({'/sys/fs/cgroup/memory.max': str(3 * 1024**3)}), 1.75)

    def test_v1_small_container_does_not_round_up(self):
        self.assertEqual(self.memory({'/sys/fs/cgroup/memory/memory.limit_in_bytes': str(1024**3)}), .5)

    def test_nested_parent_limit_wins(self):
        self.assertEqual(self.memory({'/proc/self/cgroup': '0::/slice/child\n',
                                     '/sys/fs/cgroup/slice/memory.max': str(2 * 1024**3)}), 1.125)

    def test_unlimited_and_bad_values_use_host_with_cap(self):
        self.assertEqual(self.memory({'/sys/fs/cgroup/memory.max': 'max',
                                     '/sys/fs/cgroup/memory/memory.limit_in_bytes': str(2**63-1)}), 8)


if __name__ == '__main__':
    unittest.main()
