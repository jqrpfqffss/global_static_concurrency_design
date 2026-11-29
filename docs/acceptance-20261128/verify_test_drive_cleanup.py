"""Reproduce an expired test-owned Windows drive mapping and check the pytest fixture against the same two cases."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

CASES = '''
import ctypes,json,os,tempfile
from ctypes import wintypes
from pathlib import Path
from ecra.portable import default_alias_root
from ecra.windows_build_alias import retained_spelling

def mapping(letter):
    kernel=ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.QueryDosDeviceW.argtypes=[wintypes.LPCWSTR,wintypes.LPWSTR,wintypes.DWORD]
    b=ctypes.create_unicode_buffer(32768)
    return b.value if kernel.QueryDosDeviceW(letter,b,len(b)) else None

def test_01_release_fixture_source():
    area=default_alias_root();area.mkdir(parents=True,exist_ok=True)
    roots=[Path(tempfile.mkdtemp(prefix='隔离临时目录 ',dir=area)) for _ in range(2)]
    letters=[retained_spelling(p).drive for p in roots]
    assert len(set(letters))==2 and all(letter!=p.drive for p,letter in zip(roots,letters))
    record={k:{'path':str(p),'letter':l,'mapping':mapping(l)} for k,p,l in zip(('expired','live'),roots,letters)}
    record['system_mapping']=mapping(os.environ['SystemDrive'])
    Path(os.environ['ECRA_QA_MAPPING_RECORD']).write_text(json.dumps(record,ensure_ascii=False),'utf8')
    roots[0].rmdir()

def test_02_only_expired_mapping_released():
    p=Path(os.environ['ECRA_QA_MAPPING_RECORD'])
    record=json.loads(p.read_text('utf8'))
    expired,live=record['expired'],record['live']
    try:
        record['observed_expired']=mapping(expired['letter'])
        record['observed_live']=mapping(live['letter'])
        record['observed_system']=mapping(os.environ['SystemDrive'])
        p.write_text(json.dumps(record,ensure_ascii=False),'utf8')
        assert record['observed_live']==live['mapping'] and record['observed_system']==record['system_mapping']
        assert not Path(expired['path']).exists()
        assert record['observed_expired']!=expired['mapping'], 'deleted private root still owns its drive name'
    finally:
        Path(live['path']).rmdir()
'''

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    for key in ('archive','patched','work','evidence'):
        cli.add_argument('--'+key,required=True,type=Path)
    args=cli.parse_args()
    args.work.mkdir(parents=True,exist_ok=False)
    args.evidence.mkdir(parents=True,exist_ok=False)
    with zipfile.ZipFile(args.archive) as z:
        proof=json.loads(z.read('ECRA-source.sha256.json'))
        z.extractall(args.work)
    source=args.work/'ECRA-source'
    fixture=source/'tests/conftest.py'
    case=source/'tests/test_qa_owned_mapping_lifetime.py'
    assert not case.exists()
    case.write_text(CASES,'utf8')
    result=dict(head=proof['head'],passed=False,checks={})
    for label in ('before','after'):
        if label=='after':
            shutil.copyfile(args.patched,fixture)
        raw=args.evidence/(label+'-mapping.json')
        cmd=[sys.executable,'-B','-X','utf8','-m','pytest','-q','-p','no:cacheprovider','--tb=short','--junitxml='+str(args.evidence/(label+'.xml')),str(case)]
        with (args.evidence/(label+'.log')).open('xb') as stream:
            rc=subprocess.run(cmd,cwd=source,env=dict(os.environ,PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',ECRA_QA_MAPPING_RECORD=str(raw)),stdout=stream,stderr=subprocess.STDOUT).returncode
        evidence=json.loads(raw.read_text('utf8'))
        stale=evidence['observed_expired']==evidence['expired']['mapping']
        assert (rc,stale)==((1,True) if label=='before' else (0,False))
        assert evidence['observed_live']==evidence['live']['mapping'] and evidence['observed_system']==evidence['system_mapping']
        result['checks'][label]=dict(command=cmd,exit=rc,stale=stale,fixture_sha256=hashlib.sha256(fixture.read_bytes()).hexdigest(),receipt=str(raw))
    result['passed']=True
    (args.evidence/'receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')

if __name__=='__main__':
    main()
