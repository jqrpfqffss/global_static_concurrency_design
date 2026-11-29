from pathlib import Path
import runpy
import unittest


counts = runpy.run_path(str(Path(__file__).with_name('verify_target_suite.py')))['pytest_pass_counts']


class TargetPassCountsTest(unittest.TestCase):
    def test_warnings_subtests_and_independent_node_count(self):
        for line, expected in (
            ('8 passed, 1 warning in 11.23s', (8, 0)),
            ('50 passed, 115 subtests passed in 35.77s', (50, 115)),
            ('=== 3 passed, 1 subtest passed, 2 warnings in 0.74s ===', (3, 1)),
            ('2 passed in 8.04s', (2, 0)),
        ):
            with self.subTest(line=line):
                self.assertEqual(counts(line), expected)

    def test_skip_or_failure_cannot_become_a_pass(self):
        for line in ('1 failed, 8 passed, 1 warning in 2s', '8 passed, 1 skipped in 2s', 'pending'):
            with self.subTest(line=line), self.assertRaises(ValueError):
                counts(line)
