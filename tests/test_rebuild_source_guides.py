"""Keep the firmware target instructions reachable in an exported source kit."""
from pathlib import Path
import re
import unittest

from scripts.export_rebuild_source import included


class RebuildSourceGuidesTest(unittest.TestCase):
    def test_operator_illustrations_are_in_the_source_kit(self):
        repo = Path(__file__).resolve().parents[1]
        illustrations = set()
        for guide in (repo / 'docs').glob('studio-*.md'):
            for link in re.findall(r'!\[[^\]]*\]\(([^)]+)\)', guide.read_text(encoding='utf-8')):
                image = guide.parent / link
                with self.subTest(guide=guide.name, image=link):
                    self.assertTrue(image.is_file())
                    self.assertTrue(included(image.relative_to(repo).as_posix()))
                    illustrations.add(image)
        self.assertTrue(illustrations)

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

    def test_independent_windows_entry_is_in_the_source_kit(self):
        entry = 'docs/acceptance-20261128/verify_windows_delivery.ps1'
        self.assertTrue((Path(__file__).resolve().parents[1] / entry).is_file())
        self.assertTrue(included(entry))
        self.assertFalse(included('docs/acceptance-20261128/matrix.csv'))
