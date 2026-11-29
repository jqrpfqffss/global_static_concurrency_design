"""Produce a real 1,000-variable Cortex-M build and save 1,000 distinct human decisions with two actual restarts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import uuid

from playwright.sync_api import expect, sync_playwright


def stream_hash(path):
    digest=hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda:source.read(1 << 20),b''):
            digest.update(block)
    return digest.hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('engine','project','scripts','evidence'):
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--resume-from',type=Path,help='Continue the same private archive after verifying the signed prefix')
    args=parser.parse_args()
    engine,project,scripts,folder=[getattr(args,k).resolve() for k in ('engine','project','scripts','evidence')]
    folder.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(engine));sys.path.insert(0,str(scripts))
    from ecra.scan_store import EvidenceProvider
    from validate_release_workflow import studio
    total=1000
    symbols=[f'qa_shared_{i:04}' for i in range(total)]
    functions='\n'.join('    ++'+name+';' for name in symbols)
    declarations='\n'.join('volatile unsigned '+name+';' for name in symbols)
    inputs={'main.c':declarations+'\nvoid TIM2_IRQHandler(void) {\n'+functions+'\n}\nint main(void) {\n for (;;) {\n'+functions+'\n }\n}\n',
            'CMakeLists.txt':'cmake_minimum_required(VERSION 3.18)\nproject(reviews C)\nadd_executable(reviews.elf main.c)\ntarget_compile_options(reviews.elf PRIVATE -mcpu=cortex-m4 -mthumb -ffreestanding)\ntarget_link_options(reviews.elf PRIVATE -mcpu=cortex-m4 -mthumb -nostdlib -Wl,--entry=main)\n'}
    if args.resume_from:
        for name,expected in inputs.items():assert (project/name).read_text('utf8')==expected
    else:
        project.mkdir(parents=True,exist_ok=False)
        for name,contents in inputs.items():(project/name).write_text(contents,'utf8')
    cfg=dict(version=1,project=dict(root=str(project),chip='STM32F407',core='Cortex-M4',native_word_bits=32),
             analysis=dict(compile_database='auto',cmake=dict(build=True,generator='Ninja',args=['-DCMAKE_SYSTEM_NAME=Generic','-DCMAKE_TRY_COMPILE_TARGET_TYPE=STATIC_LIBRARY','-DCMAKE_C_COMPILER=arm-none-eabi-gcc'])),
             contexts=[dict(id='main',kind='MAIN',functions=['main']),dict(id='irq',kind='ISR',functions=['TIM2_IRQHandler'])],review=dict(enabled=False))
    config=folder/'semantics.json';config.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),'utf8')
    data=engine/'workspace/data-roots'/('decisions-'+uuid.uuid4().hex[:8])
    results=dict(complete=False,passed=False,requested=total,recorded=0,engine=str(engine),project=str(project),data=str(data),expected_symbols=symbols,
                 expected='Both entry contexts perform an unprotected read-modify-write on every volatile object; all require review.',restarts=[])
    def save():
        f=folder/'receipt.new';f.write_text(json.dumps(results,ensure_ascii=False,indent=2),'utf8');f.replace(folder/'receipt.json')
    start=time.monotonic()
    cmd=[engine/'ECRA.cmd','run','--config',config,'--project',project,'--data-root',data,'--no-review']
    line=subprocess.list2cmdline([os.environ['COMSPEC'],'/d','/v:off','/s','/c'])+' "'+subprocess.list2cmdline(list(map(str,cmd)))+'"'
    env=dict(os.environ,PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
    if (engine/'runtime/python.exe').exists():
        win=Path(os.environ['SystemRoot']);env['PATH']=os.pathsep.join(map(str,(win/'System32',win)))
    if args.resume_from:
        previous=json.loads(args.resume_from.read_text('utf-8-sig'))
        assert Path(previous['engine']).resolve()==engine and Path(previous['project']).resolve()==project
        assert previous['requested']==total and previous['expected_symbols']==symbols
        assert (args.resume_from.parent/'semantics.json').read_bytes()==config.read_bytes()
        data=Path(previous['data']).resolve(strict=True)
        assert data.parent==(engine/'workspace/data-roots').resolve() and data.name.startswith('decisions-')
        results.update(previous)
        results['resumed_from']=str(args.resume_from.resolve(strict=True))
    else:
        save()
        with (folder/'compile-analysis.log').open('xb') as log:
            rc=subprocess.run(line,cwd=folder,env=env,stdout=log,stderr=subprocess.STDOUT).returncode
        assert rc==2,('Missing expected pending review',rc)
    db=next((data/'scans').glob('*/scan.db'));human=db.parent/'reviews.db'
    provider=EvidenceProvider(db);provider.validate(deep=True)
    allnames={r['name'] for r in provider.load('facts')['variables']}
    assert allnames==set(symbols) and provider.counts().get('SUSPECT')==total
    initial=stream_hash(db)
    if args.resume_from:
        assert db.parent.name==previous['scan'] and initial==previous['static_sha256']
    else:
        results.update(scan=db.parent.name,static_sha256=initial,scan_seconds=round(time.monotonic()-start,3),graph_bytes=db.stat().st_size,counts=provider.counts())
    def events():
        with sqlite3.connect(human.resolve().as_uri()+'?mode=ro',uri=True) as tx:
            return [json.loads(v[0]) for v in tx.execute('select payload from events')]
    prefix=events()
    signed={v['symbol_id'] for v in prefix}
    assert len(signed)==len(prefix) and signed=={'c:@'+s for s in symbols[:len(prefix)]}
    assert all(v['decision']=='NEED_MORE_EVIDENCE' and v['reviewer']=='容量验收' for v in prefix)
    if args.resume_from:
        results['recovered_prefix']=len(prefix)
    results['recorded']=len(prefix)
    results.setdefault('longest_view_refresh_seconds',0.0)
    save()
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome');page=b.new_page(viewport={'width':1366,'height':768})
        def button(n):return page.get_by_role('button',name=n,exact=True)
        def find_symbol(name):
            from urllib.parse import parse_qs, urlsplit
            search.fill(name)
            def requested(response):
                target = urlsplit(response.url)
                return (target.path.endswith('/symbols') and
                        parse_qs(target.query).get('search') == [name])
            with page.expect_response(requested, timeout=60000) as query:
                button('搜索').click()
            assert query.value.ok, query.value.status
            payload = query.value.json()
            assert [item['name'] for item in payload['items']] == [name], payload.get('total')
            row = page.locator('.symbol').filter(has=page.get_by_text(name,exact=True))
            expect(row).to_have_count(1, timeout=60000)
            row.click()
        lo=len(prefix)
        for hi in [n for n in (350,700,1000) if n>lo]+[1000]:
            with studio(engine,data,folder) as (url,api):
                page.goto(url);page.get_by_role('link',name='历史与对比',exact=True).click()
                page.get_by_label('归档 '+db.parent.name,exact=True).get_by_role('button',name='打开结果').click()
                page.get_by_role('link',name='变量与风险',exact=True).click()
                history=events();assert len(history)==lo and len({r['symbol_id'] for r in history})==lo
                if lo:
                    results['restarts'].append(dict(after=lo,retained=len(history)));save()
                search=page.get_by_label('查找变量、文件或规范身份',exact=True)
                if lo and args.resume_from:
                    find_symbol(symbols[lo-1])
                    expect(page.locator('.detail-heading h2')).to_have_text(symbols[lo-1])
                    expect(page.locator('.conclusion')).to_contain_text('暂无法确认')
                for i in range(lo,hi):
                    name=symbols[i];find_symbol(name)
                    expect(page.locator('.detail-heading h2')).to_have_text(name)
                    comment=page.get_by_label('依据 / 修改或撤销理由',exact=True)
                    if not comment.is_visible():
                        button('填写人工确认').click()
                    page.get_by_label('确认者',exact=True).fill('容量验收')
                    comment.fill('双上下文读改写，本次只记录待核实意见。对象 '+name)
                    with page.expect_response(lambda x:x.request.method=='POST' and x.url.endswith('/human')) as changed:
                        button('暂无法确认').click()
                    assert changed.value.ok and changed.value.json().get('saved') is True
                    submitted_at=time.monotonic()
                    # The acknowledgement precedes the actual list and detail refresh.
                    # Wait on that operation, then require the signed decision on the same object.
                    expect(page.locator('.activity')).to_have_count(0,timeout=60000)
                    expect(page.locator('.detail-heading h2')).to_have_text(name)
                    expect(page.locator('.conclusion')).to_contain_text('暂无法确认')
                    results['longest_view_refresh_seconds']=max(results['longest_view_refresh_seconds'],round(time.monotonic()-submitted_at,3))
                    results['recorded']=i+1
                    if (i+1)%25==0:
                        written=events()
                        assert len(written)==i+1 and len({v['symbol_id'] for v in written})==i+1
                        results['elapsed_seconds']=round(time.monotonic()-start,2);save()
                page.screenshot(path=folder/f'{lo:04}-{hi:04}.png')
            lo=hi
        b.close()
    final=events();assert len(final)==total and len({r['symbol_id'] for r in final})==total
    assert all(r['decision']=='NEED_MORE_EVIDENCE' for r in final) and stream_hash(db)==initial
    results.update(complete=True,passed=True,elapsed_seconds=round(time.monotonic()-start,2),distinct=total);save()


if __name__=='__main__':
    main()
