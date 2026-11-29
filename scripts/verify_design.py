"""Run the design cases and publish their verified reports to a user-selected directory."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ecra.workspace import managed_root


def new_run_directory(selected):
    try:
        selected.mkdir(parents=True)
        return selected
    except FileExistsError:
        if not selected.is_dir():
            raise NotADirectoryError(selected)
        return Path(tempfile.mkdtemp(prefix='design-run-', dir=selected))


def run_suite(all_tests, destination, log):
    if not all_tests:
        suite = unittest.defaultTestLoader.loadTestsFromName('tests.test_design_acceptance')
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
        return dict(success=result.wasSuccessful() and result.testsRun > 0, tests=result.testsRun,
                    failures=len(result.failures), errors=len(result.errors),
                    skipped=[dict(test=t.id(), reason=reason) for t, reason in result.skipped])
    # Repository tests include module-level functions, parametrization and workspace fixtures.
    xml = destination/'junit.xml'
    cmd = [sys.executable, '-B', '-m', 'pytest', '-q', '-p', 'no:cacheprovider', str(ROOT/'tests'),
           '--junitxml', str(xml)]
    print(subprocess.list2cmdline(cmd), file=log, flush=True)
    child = subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    if not xml.exists():
        raise RuntimeError(f'完整回归未生成 JUnit，退出码 {child.returncode}。查看 {log.name}，检查当前 Python 是否已安装 pytest 和测试依赖。')
    suites = list(ET.parse(xml).getroot().iter('testsuite'))
    counts = {key: sum(int(s.get(key, 0)) for s in suites) for key in ('tests','failures','errors')}
    skipped = [dict(test=case.get('classname','')+'.'+case.get('name',''), reason=skip.get('message',''))
               for case in (case for suite in suites for case in suite.findall('testcase'))
               for skip in case.findall('skipped')]
    return dict(success=child.returncode == 0 and counts['tests'] > 0 and not (counts['failures'] or counts['errors']),
                **counts, skipped=skipped, exit_code=child.returncode)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--all', action='store_true', help='run the entire repository suite using pytest')
    parser.add_argument('--out', type=Path, default=managed_root()/'acceptance/design-acceptance',
                        help='report destination; an existing directory receives a new run subdirectory')
    args = parser.parse_args()
    requested = args.out.resolve()
    try:
        destination = new_run_directory(requested)
    except OSError as exc:
        print(f'创建验收报告目录 {requested} 失败。{exc}。用 --out 选择另一可写目录后重试。', file=sys.stderr)
        return 1
    print(f'验收报告目录 {destination}', flush=True)
    parent = managed_root()/'data-roots'
    parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='design-', dir=parent) as temporary:
        scratch = Path(temporary)
        temp = scratch/'tmp'
        temp.mkdir()
        for key in ('TMP','TEMP','TMPDIR','SQLITE_TMPDIR'):
            os.environ[key] = str(temp)
        tempfile.tempdir = str(temp)
        os.environ.update(ECRA_ACCEPTANCE_OUT=str(destination), ECRA_DATA_ROOT=str(scratch/'data'),
                          XDG_CONFIG_HOME=str(scratch/'model-config'), XDG_DATA_HOME=str(scratch/'model-data'),
                          PYTHONDONTWRITEBYTECODE='1')
        os.environ.pop('OPENCODE_DB', None)  # Test subprocesses use their own disposable database.
        with (destination/'verification.log').open('x', encoding='utf-8') as log:
            summary = run_suite(args.all, destination, log)
    scenarios = {}
    for case in (f'D{i:02d}' for i in range(1,21)):
        folder = destination/case/'.ecra'
        artifacts = {'index': folder/'index.html', 'review': folder/'opencode_review.html',
                     'facts': folder/'facts.json', 'database': folder/'facts.db'}
        if all(p.is_file() for p in artifacts.values()):
            scenarios[case] = {key: str(path) for key,path in artifacts.items()}
    summary.update(success=summary['success'] and len(scenarios) == 20, scenarios=scenarios,
                   elapsed_seconds=round(time.monotonic()-started, 3), command=sys.argv,
                   output=str(destination))
    (destination/'verification.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), 'utf-8')
    print(f"{summary['tests']} 项，失败 {summary['failures']}，错误 {summary['errors']}，"
          f"生成 {len(scenarios)}/20 组报告。详见 {destination/'verification.json'}")
    return int(not summary['success'])


if __name__ == '__main__':
    raise SystemExit(main())
