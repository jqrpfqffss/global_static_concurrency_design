"""Check the official CLI with a deliberately unavailable optional reviewer and a real, private firmware build."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('engine', 'config', 'evidence'):
        parser.add_argument('--'+key, required=True, type=Path)
    args = parser.parse_args()
    engine, source_cfg, folder = (p.resolve() for p in (args.engine, args.config, args.evidence))
    folder.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(engine))
    import yaml
    from ecra.scan_store import EvidenceProvider
    data = engine/'workspace/data-roots'/('cli-'+uuid.uuid4().hex[:9])
    config = folder/'optional-review.json'
    cfg = yaml.safe_load(source_cfg.read_text('utf-8-sig'))
    cfg.setdefault('review', {}).update(enabled=False, command=[str(folder/'missing-opencode.exe')])
    config.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), 'utf8')
    firmware = Path(cfg['project']['root'])
    env = dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
    if (engine/'runtime/python.exe').exists():
        win = Path(os.environ['SystemRoot'])
        env['PATH'] = os.pathsep.join(map(str, (win/'System32', win)))
    output = dict(passed=False, actions=[], data=str(data), engine=str(engine), config=str(config))
    receipt = folder/'receipt.json'
    def save():
        receipt.write_text(json.dumps(output, ensure_ascii=False, indent=2), 'utf8')
    def call(verb, *flags):
        cmd = list(map(str,[engine/'ECRA.cmd', verb, '--project', firmware, '--config', config, '--data-root', data, *flags]))
        line = subprocess.list2cmdline([os.environ['COMSPEC'],'/d','/v:off','/s','/c'])+' "'+subprocess.list2cmdline(cmd)+'"'
        now = time.perf_counter()
        run = subprocess.run(line, cwd=folder, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
        name = str(len(output['actions'])+1)+'-'+verb+'.log'
        (folder/name).write_bytes(run.stdout)
        output['actions'].append(dict(command=cmd, code=run.returncode, seconds=round(time.perf_counter()-now,2), output=name))
        save()
        return run.returncode, run.stdout.decode('utf-8-sig', errors='replace')
    save()
    code, text = call('status', '--json')
    assert code==0 and json.loads(text)['state']=='NOT_SCANNED',text[-800:]
    code, text = call('opencode-check', '--json')
    capability = json.loads(text)
    assert code==1 and not capability['ready'] and capability['cli_launch_attempts']==capability['model_calls']==0, capability
    code, text = call('doctor')
    assert code in (0,2),text[-1000:]
    code, text = call('run','--no-review')
    assert code in (0,1,2),text[-1000:]
    database = next((data/'scans').glob('*/scan.db'))
    reader = EvidenceProvider(database)
    binding = reader.validate(deep=True)
    recorded = reader.load('facts')
    assert {r['name'] for r in recorded['variables']}=={'counter','heartbeat'}
    assert all(u['parse_status']=='PARSED' for u in recorded['translation_units'])
    digest = hashlib.sha256(database.read_bytes()).hexdigest()
    code, text = call('status','--json')
    status = json.loads(text)
    assert code==0 and status['variables']==len(recorded['variables']) and status['findings']>0
    code, text = call('report')
    assert code in (0,1,2),text[-1000:]
    assert digest==hashlib.sha256(database.read_bytes()).hexdigest()
    output.update(passed=True, scan=database.parent.name, static_sha256=digest, binding=binding,
                  symbols=[r['name'] for r in recorded['variables']], variables=status['variables'],
                  findings=status['findings'], status=status['state'], parsed=len(recorded['translation_units']),
                  optional_diagnostic=capability.get('error'))
    save()


if __name__=='__main__':
    main()
