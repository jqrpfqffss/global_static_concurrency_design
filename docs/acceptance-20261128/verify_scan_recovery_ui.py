"""Reopen a discontinued private Studio run, retry with its checks intact and verify the published archive, human event and export."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import time
import zipfile

from playwright.sync_api import expect, sync_playwright
import psutil


def sha(path):
    with path.open('rb') as f:
        h=hashlib.sha256()
        for block in iter(lambda:f.read(2**20),b''):
            h.update(block)
        return h.hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ('engine','scripts','previous','expectation','evidence'):
        parser.add_argument('--'+field,type=Path,required=True)
    args=parser.parse_args()
    engine,ev=args.engine.resolve(strict=True),args.evidence.resolve()
    old=json.loads((args.previous.resolve(strict=True)/'receipt.json').read_text('utf8'))
    oracle=json.loads(args.expectation.read_text('utf8'))
    data=Path(old['data']).resolve(strict=True)
    assert data.is_relative_to(engine/'workspace') and old.get('passed') is False and old['engine']==str(engine)
    records=[json.loads(p.read_text('utf8')) for p in (data/'work/tasks').glob('*/task.json')]
    assert len(records)==1 and records[0]['mode']=='scan' and records[0]['profile_id']==old['profile_operation']['id']
    prev=records[0]['id']
    assert not (data/'scans'/records[0]['scan_id']/'manifest.json').is_file(), 'Use the completed archive without retrying'
    sys.path.insert(0,str(args.scripts.resolve(strict=True)))
    sys.path.insert(0,str(engine))
    from validate_release_workflow import studio
    from ecra.scan_store import EvidenceProvider
    from ecra.storage_activity import DataActivity
    ev.mkdir(parents=True,exist_ok=False)
    r=dict(engine=str(engine),data=str(data),old_task=prev,old_evidence=str(args.previous.resolve()),old_state=records[0]['state'],
           predeclared=oracle,previous_feedback_s=old.get('first_feedback_seconds'),checked_controls=[],steps=[],progress=[],passed=False)
    def save():
        tmp=ev/'receipt.new'
        tmp.write_text(json.dumps(r,ensure_ascii=False,indent=2),'utf8')
        tmp.replace(ev/'receipt.json')
    def note(msg):
        r['steps'].append(msg);save()
    def history(db):
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as conn:
            return conn.execute('SELECT event_id,payload FROM events ORDER BY rowid').fetchall()
    save()
    # A second Studio must never change the first supervisor's task state.
    deadline=time.monotonic()+900
    while True:
        try:
            with DataActivity(data,exclusive=True,purpose='scan-budget'):
                break
        except ValueError:
            if time.monotonic()>=deadline:raise TimeoutError('The first Studio still owns this data area')
            time.sleep(2)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        page=browser.new_page(viewport={'width':1440,'height':900},accept_downloads=True)
        page.set_default_timeout(30000)
        def nav(name):page.get_by_role('link',name=name,exact=True).click()
        def btn(name):return page.get_by_role('button',name=name,exact=True)
        def choose_symbol():
            nav('变量与风险')
            page.get_by_label('查找变量、文件或规范身份',exact=True).fill(oracle['selected'])
            btn('搜索').click()
            row=page.locator('.symbol').filter(has=page.get_by_text(oracle['name'],exact=True))
            expect(row).to_have_count(1)
            row.click()
            expect(page.locator('.detail-heading h2')).to_have_text(oracle['name'])
        try:
            with studio(engine,data,ev) as (url,api):
                page.goto(url);nav('扫描任务')
                old_task=api('/tasks/'+prev)
                assert old_task['state']=='INTERRUPTED',old_task['state']
                if not btn('校验输入并重试扫描').is_visible():
                    title=page.locator('.task-history summary')
                    if not title.evaluate('e=>e.parentElement.open'): title.click()
                    page.locator('.task-history button.profile').first.click()
                expect(btn('校验输入并重试扫描')).to_be_enabled()
                now=time.monotonic()
                with page.expect_response(lambda x:x.request.method=='POST' and x.url.endswith('/tasks/'+prev+'/retry')) as tx:
                    btn('校验输入并重试扫描').click()
                assert tx.value.ok,tx.value.text()
                new=tx.value.json();ident=new['id']
                assert ident!=prev and new['project_id']==old_task['project_id'] and new['profile_id']==old_task['profile_id']
                r.update(task=ident,scan_id=new['scan_id'],retry_feedback_s=round(time.monotonic()-now,2))
                note('打开原数据区后真实任务标为中断，从界面要求重新校验同一工程和配置')
                task_dir=data/'work/tasks'/ident;scan=data/'scans'/new['scan_id']
                worker=None;prior=None;last_change=now
                while time.monotonic()-now<7200:
                    detail=api('/tasks/'+ident)
                    if detail['state']=='COMPLETE' and detail.get('published'):break
                    if detail['state'] not in ('RUNNING','STOP_REQUESTED'):
                        raise RuntimeError((detail['state'],detail.get('error')))
                    if worker is None:
                        for p in psutil.process_iter(['name','cmdline']):
                            try:
                                a=p.info['cmdline'] or []
                                if 'ecra.studio.task_worker' in a and str(task_dir/'semantics.yaml') in a:
                                    worker=p;break
                            except (OSError,psutil.Error):continue
                    cpu=read=written=0
                    if worker is not None:
                        try:
                            times=worker.cpu_times();cpu=int(times.user+times.system)
                            io=worker.io_counters();read=io.read_bytes//2**20;written=io.write_bytes//2**20
                        except (OSError,psutil.Error):pass
                    log=task_dir/'console.log'
                    pending=sum(p.stat().st_size for p in scan.glob('scan.db*') if p.is_file())
                    marker=[detail.get('progress_kind'),log.stat().st_size if log.is_file() else 0,pending,cpu,read,written]
                    t=time.monotonic()
                    if prior!=marker:
                        last_change=t;prior=marker
                        if not r['progress'] or t-now-r['progress'][-1]['seconds']>=15:
                            r['progress'].append(dict(seconds=round(t-now,2),phase=marker[0],log_bytes=marker[1],
                                publishing_bytes=pending,cpu_seconds=cpu,read_mib=read,write_mib=written));save()
                    if t-last_change>300:raise TimeoutError(f'No worker CPU, I/O, published file growth or stage activity for 300 s: {marker}')
                    page.wait_for_timeout(2500)
                assert detail['state']=='COMPLETE' and detail['published']
                r['scan_seconds']=round(time.monotonic()-now,2)
                btn('打开扫描结果').click()
                choose_symbol()
                store=EvidenceProvider(scan/'scan.db')
                closure=json.loads((scan/'input_closure.json').read_text('utf8'))
                units=[(u['tu_id'],u['source_file']) for u in closure['units']]
                assert len(units)==len(set(units))==oracle['tus']
                classes=store.counts()
                assert classes==oracle['classes'] and sum(classes.values())==oracle['count']
                selected=store.symbols(search=oracle['selected'],limit=20)['items']
                assert any(v['symbol_id']==oracle['selected'] and v['static_classification']=='SUSPECT' for v in selected)
                r.update(native_scan=str(scan),classes=classes,processed_tus=units,selected=selected,static_sha256=sha(scan/'scan.db'))
                page.screenshot(path=ev/'recovered-variable.png')
                note('完整输入校验后真实发布，逐项核对基线 TU、分类及预先选定对象，界面定位同一规范身份')
                form=page.get_by_label('依据 / 修改或撤销理由',exact=True)
                if not form.is_visible():btn('填写人工确认').click()
                page.get_by_label('确认者',exact=True).fill('中断恢复验收')
                form.fill('保留此中断与主程序共享的访问，交由现场核对时序。')
                with page.expect_response(lambda x:x.request.method=='POST' and x.url.endswith('/human')) as human:
                    btn('暂无法确认').click()
                assert human.value.ok
                events=history(scan/'reviews.db');assert len(events)==1 and json.loads(events[0][1])['symbol_id']==oracle['selected']
                nav('数据与共享')
                with page.expect_response(lambda x:x.request.method=='POST' and x.url.endswith('/export-jobs')) as started:
                    btn('导出标准完整包').click()
                assert started.value.ok
                started_job=started.value.json()
                assert started_job['scan_id']==new['scan_id']
                with page.expect_download(timeout=1200000) as dl:
                    btn('下载结果包').first.click(timeout=1200000)
                exported=ev/'restored-user-report.ecra-report';dl.value.save_as(exported)
                with zipfile.ZipFile(exported) as z:
                    assert z.testzip() is None
                    with z.open('scan.db') as stream:
                        h=hashlib.sha256()
                        for block in iter(lambda:stream.read(2**20),b''):h.update(block)
                    assert h.hexdigest()==r['static_sha256']
                r.update(export=str(exported),export_sha256=sha(exported),event_id=events[0][0])
                note('人工意见按对象可靠保存，下载完整包并核对归档静态数据库的 SHA-256')
            with studio(engine,data,ev) as (url,api):
                page.goto(url);nav('历史与对比')
                scope=page.get_by_label('归档 '+new['scan_id'],exact=True)
                scope.get_by_role('button',name='打开结果',exact=True).click()
                choose_symbol()
                expect(page.locator('.conclusion')).to_contain_text('暂无法确认')
                assert events==history(scan/'reviews.db') and sha(scan/'scan.db')==r['static_sha256']
                assert api('/tasks/'+prev)['state']=='INTERRUPTED' and api('/tasks/'+ident)['state']=='COMPLETE'
                note('关闭重开后保留原中断与新完成任务，归档数据和唯一人工事件可重读')
            r['passed']=True
        except BaseException as exc:
            r['error']=repr(exc)
            page.screenshot(path=ev/'failure.png')
            (ev/'failure.txt').write_text(page.locator('body').inner_text(),'utf8')
            raise
        finally:
            save();browser.close()


if __name__=='__main__':
    main()
