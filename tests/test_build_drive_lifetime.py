"""A Windows build spelling must identify the same files and disappear after the last owner."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


CHILD = '''
import json, pathlib, sys
sys.path.insert(0, sys.argv[1])
from ecra.windows_build_alias import retained_spelling
parent = pathlib.Path(sys.argv[2])
spelling = retained_spelling(parent)
assert spelling.samefile(parent)
assert retained_spelling(parent) == spelling
(spelling / sys.argv[3]).write_text('same physical file', 'utf8')
print(json.dumps(str(spelling)), flush=True)
sys.stdin.readline()
'''


@unittest.skipUnless(os.name == 'nt', 'Windows local build spelling')
class TemporaryBuildDriveTests(unittest.TestCase):
    def mapping(self, letter):
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        value = ctypes.create_unicode_buffer(32768)
        return value.value if kernel.QueryDosDeviceW(letter, value, len(value)) else None

    def start_owner(self, parent, marker):
        import ecra
        root = Path(ecra.__file__).resolve().parents[1]
        p = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', '-c', CHILD, str(root), str(parent), marker],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.close, p)
        deadline = time.monotonic() + 15
        while not (parent/marker).exists():
            if p.poll() is not None:
                self.fail(p.stderr.read().decode('utf8', errors='replace'))
            if time.monotonic() >= deadline:
                self.fail('Owned alias process did not write its marker')
            time.sleep(.03)
        return p, Path(json.loads(p.stdout.readline()))

    @staticmethod
    def close(p):
        if p.poll() is None:
            p.terminate()
        p.wait(timeout=10)
        for pipe in (p.stdin, p.stdout, p.stderr):
            if not pipe.closed:
                pipe.close()

    def test_sharing_crash_cleanup_and_foreign_volume_preservation(self):
        with tempfile.TemporaryDirectory(prefix='ECRA 临时构建 ') as temp:
            parent = Path(temp).resolve()
            physical = parent.drive
            system_mapping = self.mapping(physical)
            first, spelling = self.start_owner(parent, 'first')
            self.assertNotEqual(spelling.drive.casefold(), physical.casefold())
            self.assertTrue(str(spelling).isascii() and ' ' not in str(spelling))
            second, shared = self.start_owner(parent, 'second')
            self.assertEqual(spelling, shared)
            self.assertEqual((parent/'first').read_text('utf8'), 'same physical file')
            self.assertEqual((spelling/'second').read_text('utf8'), 'same physical file')
            self.close(first)
            self.assertTrue(shared.samefile(parent))
            second.stdin.write(b'\n')
            second.stdin.flush()
            self.assertEqual(second.wait(timeout=10), 0)
            deadline = time.monotonic() + 3
            while self.mapping(spelling.drive) and time.monotonic() < deadline:
                time.sleep(.03)
            self.assertIsNone(self.mapping(spelling.drive))
            self.assertEqual(self.mapping(physical), system_mapping)
            self.assertTrue((parent/'first').is_file())
