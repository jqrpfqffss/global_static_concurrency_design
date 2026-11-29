"""Test the editor and native task snapshots on an isolated, disposable ECRA installation.

The test updates that installation's config/review_context.md through Studio. Its evidence,
both revisions and task snapshots remain available after the application closes.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def worker(kind,engine,folder,case):
    sys.path.insert(0,str(engine))
    from ecra.studio import review_materials as materials
    if kind=='reader':
        original=materials.inspect_document
        def observe(*args,**kwargs):
            if not (folder/'holding-reader').exists():
                (folder/'holding-reader').write_text('inside genuine describe under its real interprocess lock','utf8')
                end=time.monotonic()+120
                while not (folder/'release-reader').exists():
                    if time.monotonic()>end:raise TimeoutError('Harness failed to release the held reader')
                    time.sleep(.035)
            return original(*args,**kwargs)
        materials.inspect_document=observe
        docs=materials.describe()['documents']
        (folder/'reader.json').write_text(json.dumps({k:v['revision'] for k,v in docs.items()}),'utf8')
    else:
        dest=case/'work/material-test'/kind
        dest.mkdir(parents=True,exist_ok=False)
        metadata=materials.stage(dest.parent/'profile.yaml',dest)
        (dest/'checked.json').write_text(json.dumps(metadata,ensure_ascii=False),'utf8')
    return 0


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker',choices=['reader','first-snapshot','next-snapshot'])
    parser.add_argument('--engine',type=Path,required=True)
    parser.add_argument('--evidence',type=Path,required=True)
    parser.add_argument('--case',type=Path,help=argparse.SUPPRESS)
    parser.add_argument('--scripts',type=Path)
    parser.add_argument('--python',type=Path,default=Path(sys.executable))
    parser.add_argument('--expect-reader-conflict',action='store_true')
    args=parser.parse_args();engine=args.engine.resolve();out=args.evidence.resolve()
    if args.worker:
        if args.case is None or not args.case.resolve().is_relative_to(engine/'workspace/data-roots'):
            parser.error('The worker needs the data directory created by the test')
        return worker(args.worker,engine,out,args.case.resolve())
    from playwright.sync_api import expect, sync_playwright
    if out.exists():
        out=Path(tempfile.mkdtemp(prefix='ECRA-materials-',dir=out))
    else:
        out.mkdir(parents=True)
    print(str(out),flush=True)
    sys.path[:0]=[str(engine),str(args.scripts.resolve())]
    from validate_release_workflow import studio
    data=engine/'workspace/data-roots'/('material-readers-'+uuid4().hex[:12]);data.mkdir(parents=True)
    snapshots=data/'work/material-test'
    proof=dict(engine=str(engine),data=str(data),snapshots=str(snapshots),worker_runtime=str(args.python.resolve()),steps=[],passed=False)
    def save():(out/'receipt.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf8')
    def note(msg):
        proof['steps'].append(msg);save()
    def run_cmd(kind):
        return [str(args.python.resolve()),'-B','-X','utf8',str(Path(__file__).resolve()),'--worker',kind,'--engine',str(engine),'--evidence',str(out),'--case',str(data)]
    def snapshot(kind):
        with (out/(kind+'.log')).open('xb') as log:
            proc=subprocess.run(run_cmd(kind),cwd=engine,stdout=log,stderr=subprocess.STDOUT,timeout=45)
        return proc.returncode
    @contextmanager
    def first_reader():
        with (out/'reader.log').open('xb') as log:
            held=subprocess.Popen(run_cmd('reader'),cwd=engine,stdout=log,stderr=subprocess.STDOUT,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                until=time.monotonic()+30
                while not (out/'holding-reader').exists():
                    if held.poll() is not None or time.monotonic()>until:raise RuntimeError('First reader did not enter real describe')
                    time.sleep(.075)
                yield
            finally:
                (out/'release-reader').write_text('released','ascii')
                if held.wait(timeout=30)!=0:raise RuntimeError('First reader failed')
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome');page=browser.new_page(viewport={'width':1366,'height':850})
        page.set_default_timeout(25000)
        try:
            with studio(engine,data,out) as (url,api):
                page.goto(url);page.get_by_role('link',name='工程配置',exact=True).click()
                trigger=page.get_by_role('button',name='案例库与工程背景',exact=True)
                dialog=page.get_by_role('dialog',name='案例库与工程背景',exact=True)
                def click_response(control,method):
                    with page.expect_response(lambda response:response.url.endswith('/api/review-materials') and response.request.method==method) as capture:
                        control.click()
                    response=capture.value
                    return response.status,response.json()
                status,base=click_response(trigger,'GET');assert status==200 and base['documents']
                revisions={k:v['revision'] for k,v in base['documents'].items()}
                proof['prior']=revisions;note('普通用户界面成功读取两份材料并取得各自版本')
                dialog.get_by_role('button',name='关闭窗口',exact=True).click()
                with first_reader():
                    start=time.monotonic();status,loaded=click_response(trigger,'GET')
                    proof.update(read_status=status,read_seconds=round(time.monotonic()-start,3),snapshot_exit=snapshot('first-snapshot'))
                    if args.expect_reader_conflict:
                        assert status>=400 and 'review-material-lock' in str(loaded) and proof['snapshot_exit']!=0
                        proof.update(reproduced=True,read_error=str(loaded))
                        page.screenshot(path=out/'reader-conflict.png')
                        note('已持有读取锁的进程与正常界面读取、独立任务冻结相互排斥，两项均在写入任何材料前失败')
                        return 0
                    assert status==200 and {k:v['revision'] for k,v in loaded['documents'].items()}==revisions
                    assert proof['snapshot_exit']==0
                    frozen=json.loads((snapshots/'first-snapshot/checked.json').read_text('utf8'))['documents']
                    for name,revision in revisions.items():
                        raw=(snapshots/'first-snapshot'/name).read_bytes()
                        assert hashlib.sha256(raw).hexdigest()==frozen[name]['sha256']
                        if revision!='missing':assert frozen[name]['sha256']==revision
                    note('第二个界面读者和独立进程的任务快照均成功，两份材料逐字节一致')
                    dialog.get_by_role('tab',name='工程背景（可留空）').click()
                    editor=dialog.get_by_label('工程背景正文',exact=True)
                    expect(editor).to_be_visible()
                    text='并发验收的第二个材料版本。本次使用隔离副本 '+data.name+'。';editor.fill(text)
                    control=dialog.get_by_role('button',name='保存工程背景',exact=True)
                    write_status,denied=click_response(control,'POST')
                    proof['concurrent_write_status']=write_status
                    assert write_status>=400 and 'review-material-lock' in str(denied)
                    expect(editor).to_have_value(text)
                    page.screenshot(path=out/'preserved-writer-draft.png')
                final_status,written=click_response(control,'POST');assert final_status==200
                saved=written['documents']['review_context.md']['revision']
                assert saved!=revisions['review_context.md']
                proof.update(saved=saved,first_reader=json.loads((out/'reader.json').read_text('utf8')))
                assert proof['first_reader']==revisions and snapshot('next-snapshot')==0
                assert file_hash(snapshots/'next-snapshot/review_context.md')==saved
                assert file_hash(snapshots/'first-snapshot/review_context.md')==frozen['review_context.md']['sha256']
                note('写入者保留草稿并在读取结束后原位保存；先前冻结内容未变，后续任务获得新版本')
            with studio(engine,data,out) as (url,api):
                page.goto(url);page.get_by_role('link',name='工程配置',exact=True).click()
                st,again=click_response(trigger,'GET')
                assert st==200 and again['documents']['review_context.md']['revision']==proof['saved']
                note('关闭重开后界面重新读到了已保存材料')
            proof['passed']=True
        except BaseException as exc:
            proof['error']=repr(exc);page.screenshot(path=out/'failure.png')
            (out/'visible-error.txt').write_text(page.locator('body').inner_text(),'utf8')
            raise
        finally:
            save();browser.close()
    return 0


if __name__=='__main__':
    raise SystemExit(main())
