"""Run the focused diff regression with isolated, tool-owned scratch paths.

Studio can change tempfile's process-wide default. Restore it before each case
so subsequent fixture data roots cannot land inside a retired private directory.
No production paths, preferences, path checks or test assertions are patched.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parent = ROOT/'workspace/data-roots'
    parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix='direct-selection-qa-', dir=parent))
    temporary, data = scratch/'tmp', scratch/'data'
    temporary.mkdir(); data.mkdir()
    modules = sys.argv[1:] or [
        'tests.test_diff_direct_selection', 'tests.test_diff_focus', 'tests.test_diff_impact_contract',
        'tests.test_studio_filters', 'tests.test_diff_studio_contract',
    ]
    initial_env = dict(os.environ)
    # These local fixtures never contact an authenticated remote. On Windows,
    # restoring an empty injected Git config value removes it from the native
    # environment while leaving GIT_CONFIG_COUNT set, breaking even git init.
    initial_env = {key: value for key, value in initial_env.items()
                   if key != 'GIT_CONFIG_COUNT' and not key.startswith(('GIT_CONFIG_KEY_', 'GIT_CONFIG_VALUE_'))}

    class Result(unittest.TextTestResult):
        def startTest(self, test):
            os.chdir(ROOT)
            os.environ.clear(); os.environ.update(initial_env)
            tempfile.tempdir = str(temporary)
            for key in ('TMP','TEMP','TMPDIR','SQLITE_TMPDIR'):
                os.environ[key] = str(temporary)
            os.environ['ECRA_DATA_ROOT'] = str(data)
            super().startTest(test)

    print('Isolated QA data (retained):', scratch, flush=True)
    suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
    result = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
