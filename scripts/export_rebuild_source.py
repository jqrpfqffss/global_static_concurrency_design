"""Write and verify a relocatable build-source ZIP from committed Git blobs."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile


def included(name):
    parts=name.split('/')
    if len(parts)==1:
        return name in {'ECRA.cmd','README.md','build_portable.ps1','prepare_portable_cache.ps1',
                        'run_ecra.py','pyproject.toml','requirements.txt','requirements-studio.txt','.gitattributes','.gitignore'}
    if parts[0] in {'config','ecra','examples','scripts','studio','tests'}:
        return True
    if parts[0]=='docs':
        return (name=='docs/acceptance-20261128/verify_windows_delivery.ps1' or
                len(parts)==2 and name.endswith(('.md','.txt')) or
                len(parts)==3 and parts[1]=='fixes' and name.endswith('.md') or
                parts[1]=='assets' or parts[1]=='rearchitecture' and name.endswith(('.md','.txt')) and
                (len(parts)==3 or len(parts)==4 and parts[2]=='ui'))
    return False


def export_source(repo,revision,destination):
    head=subprocess.check_output(['git','-C',str(repo),'rev-parse','--verify',revision+'^{commit}']).decode().strip()
    tree=subprocess.check_output(['git','-C',str(repo),'rev-parse',head+'^{tree}']).decode().strip()
    timestamp=int(subprocess.check_output(['git','-C',str(repo),'show','-s','--format=%ct',head]).strip())
    stamp=datetime.fromtimestamp(timestamp,timezone.utc).timetuple()[:6]
    entries=subprocess.check_output(['git','-C',str(repo),'ls-tree','-rz',head]).split(b'\0')
    files=[]
    for item in filter(None,entries):
        meta, raw=item.split(b'\t',1);name=raw.decode('utf-8')
        if not included(name):
            continue
        mode,kind,oid=meta.split()
        if kind!=b'blob' or mode not in {b'100644',b'100755'}:
            raise ValueError(f'Unexpected source entry: {name}')
        files.append((name,oid))
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    def entry(name):
        value=zipfile.ZipInfo(name,stamp);value.compress_type=zipfile.ZIP_DEFLATED
        return value
    manifest=dict(passed=True,head=head,tree=tree,scope='Runtime, build, tests, frontend, examples and shipped guides; Git history and QA captures excluded',files=[])
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        candidate=Path(work)/'source.zip'
        with zipfile.ZipFile(candidate,'x') as archive, subprocess.Popen(['git','-C',str(repo),'cat-file','--batch'],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE) as child:
            try:
                for name,oid in files:
                    child.stdin.write(oid+b'\n');child.stdin.flush()
                    actual,kind,size=child.stdout.readline().split()
                    if actual!=oid or kind!=b'blob':
                        raise ValueError(name)
                    data=child.stdout.read(int(size))
                    if len(data)!=int(size) or child.stdout.read(1)!=b'\n':
                        raise ValueError('Incomplete Git blob '+name)
                    archive.writestr(entry('ECRA-source/'+name),data)
                    manifest['files'].append(dict(file=name,size=len(data),sha256=hashlib.sha256(data).hexdigest()))
            finally:
                child.stdin.close()
            if child.wait():
                raise RuntimeError('git cat-file failed')
            archive.writestr(entry('ECRA-source.sha256.json'),json.dumps(manifest,indent=2,ensure_ascii=False).encode())
        with zipfile.ZipFile(candidate) as archive:
            assert len(archive.namelist())==len(files)+1
            stored=json.loads(archive.read('ECRA-source.sha256.json'))
            assert stored==manifest
            for item in stored['files']:
                data=archive.read('ECRA-source/'+item['file'])
                if len(data)!=item['size'] or hashlib.sha256(data).hexdigest()!=item['sha256']:
                    raise ValueError(item['file'])
        candidate.rename(destination)
    return dict(source_zip=str(destination),size=destination.stat().st_size,sha256=hashlib.sha256(destination.read_bytes()).hexdigest(),
                revision=head,tree=tree,files=len(files))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--revision',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(export_source(args.repo.resolve(),args.revision,args.output.resolve()),ensure_ascii=False,indent=2))
