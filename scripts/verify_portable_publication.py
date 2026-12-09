"""Run the publication regression and real Git scans with an installed Portable Python."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import traceback


def logged(command, log, cwd):
    with log.open('x', encoding='utf-8') as stream:
        subprocess.run(command, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT,
                       env=dict(os.environ, PYTHONIOENCODING='utf-8'), check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path(tempfile.gettempdir()),
                        help='验收记录父目录。每次创建独立子目录并打印实际位置。')
    args = parser.parse_args()
    python = Path(sys.executable).resolve()
    bundle = python.parent.parent
    if os.name != 'nt' or python != bundle/'runtime/python.exe' or not (bundle/'portable-lock.json').is_file():
        parser.error('请使用待验收 ECRA Portable 内的 runtime\\python.exe')
    output = args.output.resolve()
    if output.is_relative_to(bundle):
        parser.error('验收工程和记录应保存在 Portable 程序目录以外，请指定 --output')
    output.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='ecra-publication-', dir=output))
    receipt = work/'acceptance.json'
    print(f'验收记录 {receipt}', flush=True)
    result = dict(passed=False, os=platform.platform(), windows_build=sys.getwindowsversion().build,
                  python=platform.python_version(), sqlite=sqlite3.sqlite_version, bundle=str(bundle),
                  started_at=datetime.now(timezone.utc).isoformat())
    kit = Path(__file__).resolve().parents[1]
    try:
        # Only test modules go on this child search path. Its ecra package and
        # those used by the independent writer processes must come from the installation.
        tests = work/'support/tests'
        tests.mkdir(parents=True)
        (tests/'__init__.py').touch()
        shutil.copyfile(kit/'tests/test_archive_publication_paths.py', tests/'test_archive_publication_paths.py')
        launcher = ("import sys,unittest;sys.path.insert(0,sys.argv.pop(1));"
                    "unittest.main(module=None,argv=['unittest','-v','tests.test_archive_publication_paths'])")
        logged([python,'-B','-X','utf8','-c',launcher,tests.parent], work/'paths.log', work)
        result['archive_path_regressions'] = 'PASS'

        fixture = work/'固件 中文'
        logged([python, '-B', '-X', 'utf8', kit/'scripts/validate_portable_diff_target.py',
                '--bundle', bundle, '--work', fixture, '--isolated-data', '--check-publication-cache'],
               work/'git.log', work)
        git = json.loads(fixture.with_name(fixture.name+'-acceptance.json').read_text('utf-8'))
        result['git_runs'] = git['runs']
        expected = ['full', 'diff-first', 'diff-cached', 'fixed-first', 'fixed-repeat']
        if not git['complete'] or [item['name'] for item in git['runs']] != expected:
            raise ValueError('全量、CMake 差异或固定编译数据库的差异验收未完成')
        repeated = git['runs'][-1]

        from ecra.common import read_json
        from ecra.config import TOOL_ROOT
        from ecra.path_io import filesystem_path, ordinary_path
        from ecra.report_package import export_report, import_report, validate_objects
        from ecra.scan_store import EvidenceProvider
        if TOOL_ROOT.resolve() != bundle:
            raise ValueError('当前导入的 ECRA 不属于待验收安装')
        out = Path(repeated['output'])
        original = EvidenceProvider(out/'scan.db').validate(deep=True)
        manifest = read_json(out/'manifest.json')
        if (manifest['state'] != 'STATIC_VALIDATED' or manifest.get('source_reverification') is not True
                or read_json(out/'result_validity.json').get('analysis_valid') is not True):
            raise ValueError('源扫描缺少有效发布或输入复验记录')
        validate_objects(out, manifest)
        package = work/'report.ecra-report'
        export_report(out, package)
        imports = ordinary_path(tempfile.mkdtemp(prefix='verify-import-', dir=filesystem_path(Path(git['data']).parent)))
        imported = import_report(package, imports)
        restored = imports/'scans'/imported['scan_id']
        binding = EvidenceProvider(restored/'scan.db').validate(deep=True)
        for key in ('scan_id','project_id','profile_id','facts_hash','report_hash'):
            if original[key] != binding[key]:
                raise ValueError('重新导入后身份或证据摘要不一致 '+key)
        validate_objects(restored, read_json(restored/'manifest.json'))
        result.update(passed=True, data_root=git['data'], imported=str(restored), binding=binding)
    except Exception:
        result['traceback'] = traceback.format_exc()
        print(result['traceback'], file=sys.stderr)
    finally:
        result['finished_at'] = datetime.now(timezone.utc).isoformat()
        receipt.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print('PASS' if result['passed'] else 'FAIL', receipt, flush=True)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
