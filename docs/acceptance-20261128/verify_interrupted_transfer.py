"""Recover a real whole-directory copy after a private NTFS file was held open."""
import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from urllib.parse import urlsplit
import uuid
from playwright.sync_api import expect, sync_playwright


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('engine','scripts','closed-data','evidence'):
        parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    engine=args.engine.resolve(strict=True)
    sys.path.insert(0,str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import studio
    from validate_workspace_copy_ui import evidence_state
    from contextlib import contextmanager
    @contextmanager
    def locked(path):
        k=ctypes.WinDLL('kernel32',use_last_error=True)
        k.CreateFileW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,wintypes.LPVOID,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
        k.CreateFileW.restype=wintypes.HANDLE;k.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=k.CreateFileW(str(path),0x80000000,0,None,3,0x80,None)
        if handle==wintypes.HANDLE(-1).value:raise ctypes.WinError(ctypes.get_last_error())
        try:yield
        finally:k.CloseHandle(handle)
    folder=args.evidence.resolve()
    try:folder.mkdir(parents=True)
    except FileExistsError:folder=Path(tempfile.mkdtemp(prefix='ECRA-transfer-',dir=folder))
    nonce=uuid.uuid4().hex[:12]
    roots=engine/'workspace/data-roots';service=roots/('transfer-monitor-'+nonce);source=roots/('transfer-input-'+nonce);target=roots/('transfer-output-'+nonce)
    shutil.copytree(args.closed_data.resolve(strict=True),source)
    reserved=source/'zz-test-files'/'last-private-file.bin';reserved.parent.mkdir()
    reserved.write_bytes(os.urandom(4096))
    checksum=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
    prior=checksum(reserved)
    scans={p.parent.name:evidence_state(p.parent) for p in (source/'scans').glob('*/manifest.json')}
    assert scans and any(v.get('human') for v in scans.values()),'Use an isolated, closed scan with a recorded manual decision'
    record=dict(engine=str(engine),data=str(service),source=str(source),target=str(target),passed=False,
                originals={k:dict(static=v['static'],human=len(v['human']),ai=len(v['ai'])) for k,v in scans.items()})
    def save():
        f=folder/'receipt.new';f.write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf8');f.replace(folder/'receipt.json')
    def waitjob(api,ident):
        last=None;changed=time.monotonic()
        while True:
            item=api('/data-transfers/'+ident)
            progress=(item['state'],item.get('copied_files'),item.get('copied_bytes'),item.get('reused_files'))
            if progress!=last:changed=time.monotonic();last=progress
            if item['state'] in {'COMPLETE','FAILED','INTERRUPTED'}:return item
            if time.monotonic()-changed>240:raise TimeoutError(str(progress))
            time.sleep(.3)
    save()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome');page=browser.new_page()
        def openpanel(url):
            page.goto(url)
            page.get_by_role('link',name='设置与验收状态').click()
            page.get_by_role('tab',name='整套迁移与恢复').click()
            return page.get_by_role('region',name='整套数据复制与恢复')
        try:
            with studio(engine,service,folder) as (url,api):
                panel=openpanel(url)
                panel.get_by_label('从旧 Studio 数据目录迁移').check()
                panel.get_by_label('旧数据目录',exact=True).fill(str(source))
                panel.get_by_label('旧 Studio、扫描和复核写入进程均已退出').check()
                panel.get_by_label('workspace/data-roots 下的目标空目录').fill(str(target))
                panel.get_by_role('button',name='检查整套复制计划').click()
                start=panel.get_by_role('button',name='开始完整复制并校验')
                expect(start).to_be_enabled(timeout=60000)
                with locked(reserved):
                    with page.expect_response(lambda r:r.request.method=='POST' and urlsplit(r.url).path=='/api/data-transfers') as acknowledged:
                        start.click()
                    assert acknowledged.value.ok,acknowledged.value.status
                    ident=acknowledged.value.json()['id'];failed=waitjob(api,ident)
                    assert failed['state']=='FAILED' and failed.get('journal') and 0<failed.get('copied_files',0)<failed['total_files'],failed
                    assert reserved.name in str(failed.get('error','')),failed.get('error')
                    expect(panel.get_by_role('button',name='重新校验并恢复复制')).to_be_visible(timeout=60000)
                    page.screenshot(path=folder/'01-locked-file-recovery-available.png')
                record['failed']={k:failed.get(k) for k in ['id','state','journal','error','copied_files','total_files']};save()
            with studio(engine,service,folder) as (url,api):
                panel=openpanel(url)
                panel.get_by_label('从旧 Studio 数据目录迁移').check()
                panel.get_by_label('旧 Studio、扫描和复核写入进程均已退出').check()
                history=panel.locator('details').filter(has_text='复制与恢复历史')
                if not history.evaluate('el=>el.open'):history.locator('summary').click()
                row=history.locator('article').filter(has_text=str(target))
                row.get_by_role('button',name='查看此操作').click()
                with page.expect_response(lambda r:r.request.method=='POST' and urlsplit(r.url).path==f'/api/data-transfers/{ident}/resume') as reopened:
                    panel.get_by_role('button',name='重新校验并恢复复制').click()
                assert reopened.value.ok,reopened.value.text()
                second=reopened.value.json()['id'];assert second!=ident
                result=waitjob(api,second)
                assert result['state']=='COMPLETE' and result['reused_files']>=failed['copied_files'] and result['journal']==failed['journal'],result
                expect(panel).to_contain_text('文件摘要、数据库和归档已校验，副本已发布。',timeout=60000)
                page.screenshot(path=folder/'02-resumed-and-verified.png')
                record['resumed']={k:result.get(k) for k in ['id','state','journal','total_files','reused_files','copied_files','copied_bytes']};save()
            with studio(engine,target,folder) as (url,api):
                page.goto(url);page.get_by_role('link',name='历史与对比').click()
                sid=next(iter(scans))
                page.get_by_role('row',name='归档 '+sid,exact=True).get_by_role('button',name='打开结果').click()
                page.get_by_role('link',name='变量与风险').click();page.locator('.symbol').first.click()
                expect(page.locator('.detail-heading h2')).to_be_visible(timeout=60000)
                for k in scans:
                    assert evidence_state(source/'scans'/k)==scans[k]==evidence_state(target/'scans'/k)
                assert prior==checksum(reserved)==checksum(target/reserved.relative_to(source))
                record.update(passed=True,reopened_scan=sid,original_and_copied_file_sha256=prior,
                              checked_controls=['F11-DataRootTransfer-010']);save()
        except Exception:
            import traceback
            record['error']=traceback.format_exc();save();raise
        finally:browser.close()


if __name__=='__main__':
    main()
