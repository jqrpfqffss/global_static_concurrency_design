"""Check a user-selected verification output against the actual review invocation and a failed sibling path."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('invocation','evidence'):
        parser.add_argument('--'+key, type=Path, required=True)
    parser.add_argument('--side', choices=('A','B'), required=True)
    args = parser.parse_args()
    wrapper = json.loads(args.invocation.read_text('utf8'))
    native = wrapper['results'][args.side]
    cmd = next(op['command'] for op in wrapper['operations'] if op['name'] == args.side+'-answer')
    original = Path(cmd[cmd.index('--evidence')+1]).resolve(strict=True)
    result_file = Path(native['receipt']).resolve(strict=True)
    assert result_file.parent.parent == original and result_file.parent.name.startswith('ECRA-review-')
    result = json.loads(result_file.read_text('utf8'))
    boots = result['runtime']
    assert boots and len({b['tool_root'] for b in boots})==len({b['data_root'] for b in boots})==1
    tool = Path(boots[0]['tool_root']).resolve(strict=True)
    data = Path(boots[0]['data_root']).resolve(strict=True)
    assert not original.is_relative_to(tool) and data.is_relative_to(tool/'workspace')
    assert result['cli_attempts'] and result['states'] and result['static_before'] == result['static_after']
    sentinel = original/'已存在的无关文件.txt'
    assert sha256(sentinel.read_bytes()).hexdigest()==native['unchanged_unrelated_file']
    assert native['unchanged_test_sessions']
    logs = sorted(result_file.parent.glob('studio-*.log'))
    assert logs
    for log in logs:
        if re.search(r'#session=[A-Za-z0-9_-]+', log.read_text('utf8')):
            raise AssertionError('An unredacted Studio session was written to the chosen destination')
    assert not list(result_file.parent.glob('*session*.json'))
    proof = dict(engine=str(tool),archive_sha256=native.get('release_sha256'),destination=str(original),
                 written=str(result_file),user_file_sha256=native['unchanged_unrelated_file'],
                 data=str(data),external_database=result['database'],real_attempts=result['cli_attempts'],
                 real_states=result['states'],static_unchanged=True,external_log_names=[p.name for p in logs],
                 previously_existing_sessions_preserved=True,passed=False)
    out=args.evidence.resolve()
    out.mkdir(parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='invalid-output-',dir=out) as temp:
        blocker=Path(temp)/'用户已有文件，勿覆盖'
        blocker.write_text('任务外的数据','utf8')
        before=sha256(blocker.read_bytes()).digest()
        modified=cmd.copy()
        modified[modified.index('--evidence')+1]=str(blocker)
        wrong=subprocess.run(modified,cwd=out,capture_output=True,encoding='utf8',errors='replace')
        assert wrong.returncode!=0 and '--evidence' in wrong.stderr and str(blocker) in wrong.stderr
        assert '已是文件' in wrong.stderr and before==sha256(blocker.read_bytes()).digest()
        proof['invalid_file']={'exit':wrong.returncode,'diagnostic':wrong.stderr.splitlines()[-1],'preserved':True}
    proof['passed']=True
    (out/'receipt.json').write_text(json.dumps(proof,indent=2,ensure_ascii=False),'utf8')


if __name__ == '__main__':
    main()
