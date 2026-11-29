"""Collect repeatable tests, referenced case receipts and the two formal packaging gates in a movable ZIP."""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile


def digest(data):
    return hashlib.sha256(data).hexdigest()


SECRET_VALUE=re.compile(r'(?i)((?:#session=|[?&](?:ticket|token)=|Bearer\s+|X-ECRA-Session[\'"]?\s*[:=]\s*[\'"]?))[-\w.~/+=]{8,}')
KEY_VALUE=re.compile(r'(?i)(["\'](?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|client[_-]?secret|authorization)["\']\s*:\s*["\'])[^"\']+(["\'])')
PRIVATE_LITERAL=re.compile(r'(?<!\w)(?:gh[pousr]_[A-Za-z0-9]{22,}|sk-[A-Za-z0-9_-]{20,})(?!\w)')


def redact(text):
    text=SECRET_VALUE.sub(r'\1[已隐去]',text)
    text=KEY_VALUE.sub(r'\1[已隐去]\2',text)
    return PRIVATE_LITERAL.sub('[已隐去]',text)


def main():
    parser=argparse.ArgumentParser(description=__doc__, fromfile_prefix_chars='@')
    for key in ('evidence','source','formal-qa','release','output'):
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--packaging-receipt',type=Path,required=True,help='Executed release receipt for this exact installation')
    parser.add_argument('--extra-evidence',type=Path,action='append',default=[],help='Additional source, test or model receipts')
    args=parser.parse_args()
    e=args.evidence.resolve(strict=True)
    src=args.source.resolve(strict=True)
    docs=src/'docs/acceptance-20261128'
    target=args.output.resolve()
    target.parent.mkdir(parents=True,exist_ok=True)
    contents={}
    origins={}
    unresolved=set()
    screenshots=set()
    documented={}
    def put(key,raw,origin=None):
        key=str(key).replace('\\','/')
        if any(part in ('..','.') for part in key.split('/')) or key.startswith('/') or ':' in key:
            raise ValueError('Nonportable archive name '+key)
        if key in contents and contents[key]!=raw:raise ValueError('Two different sources selected for '+key)
        contents[key]=raw
        if origin:origins[key]=str(origin)

    def key_for(p):
        if p.is_relative_to(e):return 'evidence/'+p.relative_to(e).as_posix()
        if p.is_relative_to(src):return 'source-reference/'+p.relative_to(src).as_posix()
        location=digest(str(p.parent).encode('utf8'))[:12]
        return 'external/'+location+'/'+p.name

    def collect(p,key=None):
        p=p.resolve()
        if not p.is_file():return None
        if p.suffix.lower() not in {'.json','.csv','.png','.xml','.log','.txt','.exit','.md','.py','.ps1','.vue','.vmx','.sha256','.yaml'}:
            raise ValueError('Unexpected evidence file type '+p.suffix)
        name=key or key_for(p)
        if name in contents:return name
        raw=p.read_bytes()
        if p.suffix.lower() not in {'.png'}:
            encoding='utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf8'
            try:
                text=raw.decode(encoding)
            except UnicodeDecodeError:
                text=raw.decode('gb18030',errors='replace')
            cleaned=redact(text)
            if cleaned!=text:raw=cleaned.encode('utf8')
        put(name,raw,p)
        return name

    def select(reference,*,companions=True):
        raw=reference.strip()
        if raw=='H743-frozen/execution.json、console.log':
            return '；'.join(select('H743-frozen/'+n) for n in ('execution.json','console.log'))
        if raw.startswith('studio/src/App.vue'):return collect(src/'studio/src/App.vue')+' · saveDecision'
        if raw.startswith('ecra/') and (src/raw).is_file():return collect(src/raw)
        p=Path(raw)
        if not p.is_absolute():p=e/p
        if not p.exists():
            unresolved.add(raw);return raw
        if p.is_dir():
            for x in sorted(p.iterdir()):
                if x.is_file() and (x.name in ('receipt.json','acceptance.json','result.json','plan.json','execution.json','console.log') or p.name.endswith('final-suite') and x.suffix in ('.json','.xml')):
                    collect(x)
            return key_for(p)
        selected=collect(p)
        if companions and p.parent!=e and p.suffix=='.json' and p.name in ('acceptance.json','receipt.json','result.json'):
            screenshots.update(p.parent.glob('*.png'))
        return selected

    for name in ('matrix.csv','controls.csv'):
        with (docs/name).open(encoding='utf-8-sig',newline='') as source:
            rows=list(csv.DictReader(source))
        reference_columns = [key for key in rows[0] if
                             key in ('证据位置', '历次证据') or
                             (key.startswith('历史 R') and key.endswith(('证据', '记录'))) or
                             key.endswith('逐控件证据')]
        for r in rows:
            for column in reference_columns:
                r[column]='；'.join(select(it) for it in r[column].split('；') if it)
        output=io.StringIO(newline='')
        writer=csv.DictWriter(output,fieldnames=rows[0].keys());writer.writeheader();writer.writerows(rows)
        put(name,output.getvalue().encode('utf-8-sig'))
    for p in sorted(docs.glob('*.md')):
        body=p.read_text('utf8')
        def replace(m):
            text,ref=m.group(1),m.group(2)
            if ref.startswith(('http://','https://')) or not Path(ref).is_absolute():return m.group(0)
            if Path(ref).suffix=='.zip':
                documented[Path(ref).name]=ref
                return text+'（交付文件 '+Path(ref).name+'）' if text!=Path(ref).name else text
            entry=select(ref)
            return '['+text+'](<'+entry+'>)'
        body=re.sub(r'\[([^\]]+)\]\(<?([^()<>\n]+)>?\)',replace,body)
        body=body.replace(str(e),'evidence')
        put(p.name,body.encode('utf8'))
    # This report uses the actual receipt names in its before/after table.
    issues=(docs/'issues.md').read_text('utf8')
    for p in e.iterdir():
        label=p.name
        if len(label)<5 or not re.search(r'(?<![\w-])'+re.escape(label)+r'(?![\w-])',issues,flags=re.ASCII):continue
        if p.is_dir() or p.suffix in ('.log','.json','.xml','.png','.txt'):select(str(p))
    for ref in ('initial-inputs.json','initial-revisions.txt','initial-sentinel.json','irq-four-before.md','irq-pair-before.md',
                'r8-final.json','r8-formal.log','r8-offline.log','R8B.json','R8B-ready.json','R8B-f103-business.json','R8B-f407-business.json',
                'R8B-f103-full-records.json','R8B-f407-full-records.json','R8B-f103-objects.json','R8B-f407-objects.json',
                'r8-same-input/receipt.json','model-b-r8-final-audit.json','model-b-r8-recovery-final-audit.json','model-b-r8-closure.json',
                'model-b-r8-session-and-archive.json','R8B-ai-panel/receipt.json','R8B-many/receipt.json','R8B-many-resumed/receipt.json',
                'r6-format-chosen-system.json','r6-format-within-source.json','rebuild-assets-r2.json','native-dpi-restored.json',
                'explorer-r8b-proof.json','actual-low-space-retry/receipt.json','closed-tests-relocated.json','closed-test-ntfs-compression.json',
                'r7-final-suite','F103.yaml','F407.json','H743.json','independent-environment.json','least-privilege.json',
                'H743-frozen/execution.json','H743-frozen/console.log','R8B-large-resources.json','R8B-h743.log',
                'H743-index-summary.json','R8B-large-ui/receipt.json','H743-published-ui/receipt.json'):
        if (e/ref).exists():select(ref)
    for folder in ('r8-same-input',):
        for p in (e/folder).glob('*.json'):collect(p)
    for p in e.glob('R8B-v-*.json'):collect(p)
    for p in e.glob('R8B-more-*.json'):collect(p)
    for p in e.glob('R8B-*.log'):
        if p.name in ('R8B-f103.log','R8B-f407.log','R8B-diff.log','R8B-handoff.log'):collect(p)
    for p in args.extra_evidence:
        selected=p.resolve(strict=True)
        select(str(selected))
        if selected.is_file() and selected.suffix=='.json':
            metadata=json.loads(selected.read_text('utf-8-sig'))
            if isinstance(metadata,dict):
                operations=metadata.get('operations',[])
                if isinstance(operations,dict):operations=operations.values()
                for operation in [metadata,*operations]:
                    if not isinstance(operation,dict):continue
                    receipt=operation.get('receipt')
                    if isinstance(receipt,str) and Path(receipt).is_file():select(receipt)
    for p in sorted(screenshots):
        if p.is_file() and p.stat().st_size<=8*1024*1024:collect(p)
    for leaf in ('uncompressed','zip-extracted'):
        f=args.formal_qa/leaf
        for p in f.glob('*.json'):collect(p,'formal/'+leaf+'/'+p.name)
        if json.loads((f/'acceptance.json').read_text('utf-8-sig'))['result']!='PASS':raise ValueError('Formal gate failed '+leaf)
    release=args.release.resolve(strict=True)
    for name in ('FILES.sha256.json','portable-lock.json','SOURCE-SNAPSHOT.json','requirements-studio.txt','requirements-portable.lock.txt'):
        collect(release/name,'release/'+name)
    packaged=json.loads(args.packaging_receipt.read_text('utf-8-sig'))
    if not packaged.get('passed') or packaged['head'] not in (release/'VERSION.txt').read_text('utf-8-sig'):
        raise ValueError('Release selection does not match the installed revision')
    submitted=Path(packaged['published'])
    release_hash=hashlib.sha256()
    with submitted.open('rb') as fp:
        for block in iter(lambda:fp.read(2<<20),b''):release_hash.update(block)
    if release_hash.hexdigest()!=packaged['sha256']:raise ValueError('Release ZIP digest differs from executed receipt')
    collect(args.packaging_receipt,'release/formal-build.json')
    collect(submitted.with_name(submitted.name+'.receipt.json'),'release/'+submitted.name+'.receipt.json')
    for p in sorted(docs.glob('verify_*.py')):collect(p,'checks/'+p.name)
    for p in (docs/'verify_windows_delivery.ps1', docs/'display_scale.ps1', docs/'build_reader_fixture.py'):
        collect(p,'checks/'+p.name)
    for name in ('test_portable_build.py', 'test_runtime_storage.py', 'test_opencode_protocol.py', 'test_studio_review_materials.py'):
        collect(src/'tests'/name,'checks/tests/'+name)
    collect(src/'tests/conftest.py','checks/tests/conftest.py')
    collect(Path(__file__),'checks/assemble_evidence_kit.py')
    for p in sorted((src/'scripts').glob('validate_*.py')):collect(p,'checks/scripts/'+p.name)
    for p in (src/'scripts/validate_disk_full_volume.ps1', src/'scripts/validate_publication_volume.ps1', docs/'test_verify_target_suite.py'):
        if p.is_file():collect(p, 'checks/'+('scripts/' if p.parent.name=='scripts' else '')+p.name)
    collect(src/'tests/test_portable_build.py','checks/tests/test_portable_build.py')
    head=subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD'],text=True).strip()
    put('版本.json',json.dumps(dict(product=packaged['head'],qa_commit_at_collection=head,final_zip_sha256=packaged['sha256'],release_files=documented,unresolved_references=sorted(unresolved)),ensure_ascii=False,indent=2).encode('utf8'))
    index=io.StringIO(newline='')
    writer=csv.writer(index);writer.writerow(('相对路径','字节','交接副本 SHA-256','原始位置'))
    for key in sorted(contents):writer.writerow((key,len(contents[key]),digest(contents[key]),origins.get(key,'从报告生成')))
    put('证据索引.csv',index.getvalue().encode('utf-8-sig'))
    with tempfile.TemporaryDirectory(prefix='.ecra-qa-',dir=target.parent) as stage:
        private=Path(stage)/'report.zip'
        with zipfile.ZipFile(private,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=3,allowZip64=True) as out:
            for name,raw in sorted(contents.items()):out.writestr(name,raw)
        with zipfile.ZipFile(private) as out:
            assert set(out.namelist())==set(contents)
            for name in out.namelist():assert digest(out.read(name))==digest(contents[name])
        if target.exists():raise FileExistsError(target)
        os.rename(private,target)
    print(json.dumps(dict(archive=str(target),bytes=target.stat().st_size,sha256=digest(target.read_bytes()),files=len(contents),missing=sorted(unresolved)),ensure_ascii=False))


if __name__=='__main__':
    main()
