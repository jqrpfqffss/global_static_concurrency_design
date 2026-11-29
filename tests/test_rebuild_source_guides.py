"""Keep the firmware target instructions reachable in an exported source kit."""
from pathlib import Path
import unittest

from scripts.export_rebuild_source import included


class RebuildSourceGuidesTest(unittest.TestCase):
    def test_f4_target_and_automatic_selection_guides_are_exported(self):
        repo = Path(__file__).resolve().parents[1]
        target = 'docs/fixes/stm32f4-cmake-build-target-fix.md'
        automatic = 'cmake-auto-firmware-target.md'
        self.assertIn('(' + target + ')', (repo / 'README.md').read_text('utf-8'))
        self.assertIn('(' + automatic + ')', (repo / target).read_text('utf-8'))
        for path in (target, 'docs/fixes/' + automatic):
            with self.subTest(path=path):
                self.assertTrue((repo / path).is_file())
                self.assertTrue(included(path))
        self.assertFalse(included('docs/fixes/site-capture.zip'))
