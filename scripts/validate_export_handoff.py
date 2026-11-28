"""Exercise archive handoff through the real browser using a previously exported report."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid
import zipfile

from playwright.sync_api import expect, sync_playwright
from validate_release_workflow import studio


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def events(db):
    with sqlite3.connect(db.as_uri()+'?mode=ro', uri=True) as connection:
        return connection.execute('SELECT event_id,payload FROM events ORDER BY rowid').fetchall()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('engine','package','evidence'):
        parser.add_argument('--'+field,type=Path,required=True)
    args=parser.parse_args()
    engine,package,evidence=(p.resolve() for p in (args.engine,args.package,args.evidence))
    evidence.mkdir(parents=True,exist_ok=False)
    data=engine/'workspace/data-roots'/('handoff-'+uuid.uuid4().hex[:9])
    result=dict(engine=str(engine),data=str(data),input=str(package),input_sha256=sha(package),steps=[],pages=[],scale=[])
    def save():
        (evidence/'receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf-8')
    def passed(step):
        result['steps'].append(step);save()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        ctx=browser.new_context(viewport=dict(width=1280,height=800), accept_downloads=True)
        page=ctx.new_page()
        page.set_default_timeout(16000)
        def shot(label):
            page.screenshot(path=evidence/(label+'.png'))
            (evidence/(label+'.txt')).write_text(page.locator('body').inner_text(),'utf-8')
        def link(name):
            page.get_by_role('link',name=name,exact=True).click()
        def button(name):
            return page.get_by_role('button',name=name,exact=True)
        def upload_full_and_verify(api):
            previous = {job['id'] for job in api('/import-jobs')['items']}
            page.locator('input[accept=".ecra-report"]').set_input_files(package)
            started = last_change = time.monotonic()
            last = None
            trace = []
            result.setdefault('full_imports', []).append(trace)
            while True:
                jobs = [job for job in api('/import-jobs')['items'] if job['id'] not in previous]
                if len(jobs) > 1:
                    raise AssertionError('A single upload started more than one import job')
                now = time.monotonic()
                if jobs:
                    job = jobs[0]
                    progress = (job['state'], job['stage'], job.get('completed'), job.get('elapsed_seconds'))
                    if progress != last:
                        last_change, last = now, progress
                    if not trace or (job['state'], job['stage']) != (trace[-1]['state'], trace[-1]['stage']):
                        trace.append({k: job.get(k) for k in ('id', 'state', 'stage', 'elapsed_seconds', 'message')})
                        save()
                    if job['state'] == 'COMPLETE':
                        return job
                    if job['state'] in ('FAILED', 'INTERRUPTED', 'CANCELLED'):
                        raise AssertionError('Full report did not import: ' + str(job.get('error')))
                elif now - started > 30:
                    raise AssertionError('Studio did not register the uploaded report')
                if now - last_change > 180 or now - started > 1200:
                    raise TimeoutError(f'Full report import stalled or exceeded its budget: {last}')
                page.wait_for_timeout(1000)
        def select_variable():
            link('变量与风险')
            page.get_by_label('查找变量、文件或规范身份',exact=True).fill('g_counter')
            button('搜索').click()
            page.locator('.symbol').filter(has_text='g_counter').first.click()
            expect(page.locator('.detail-heading h2')).to_have_text('g_counter')
        try:
            with studio(engine,data,evidence) as (url,api):
                page.goto(url)
                link('数据与共享')
                upload_full_and_verify(api)
                button('打开导入归档').first.click(timeout=90000)
                scan=next((data/'scans').glob('*/scan.db'))
                human=scan.parent/'reviews.db'
                with zipfile.ZipFile(package) as zipped:
                    original=next(p for p in zipped.namelist() if p.split('/')[-1]=='scan.db')
                    assert hashlib.sha256(zipped.read(original)).hexdigest()==sha(scan)
                static=sha(scan)
                first_events=events(human)
                assert len(first_events)==1
                select_variable()
                expect(page.locator('.conclusion')).to_contain_text('暂无法确认')
                passed('导入完整结果，静态数据库逐字节一致，人工记录与页面一致')
                button('定位此访问代码').first.click()
                expect(page.locator('body')).to_contain_text('g_counter = g_counter + 1;')
                shot('01-archive-source')
                passed('从变量访问定位归档源代码')
                for title in ('调用与保护','人工历史','时序与访问'):
                    page.get_by_text(title,exact=True).first.click()
                    expect(page.locator('.detail-heading h2')).to_have_text('g_counter')
                passed('同一对象查看调用与保护、人工事件及访问位置')
                def edit(label,note):
                    form=page.get_by_label('依据 / 修改或撤销理由',exact=True)
                    if not form.is_visible():
                        page.get_by_role('button',name=re.compile('填写人工确认|人工记录（无需确认）|修改人工确认|编辑人工')).first.click()
                    page.get_by_label('确认者',exact=True).fill('交接工程师')
                    form.fill(note)
                    button(label).click()
                    expect(page.locator('.activity')).to_have_count(0)
                edit('确认有风险','主循环与中断的读改写可重叠。')
                assert len(events(human))==2 and events(human)[0]==first_events[0]
                expect(page.locator('.conclusion')).to_contain_text('人工确认有风险')
                passed('修改人工判定并保留之前的事件')
                edit('撤销上次确认','重新交给现场工程师核对。')
                assert len(events(human))==3 and events(human)[0]==first_events[0]
                shot('02-undo')
                passed('撤销追加新事件，之前两次确认仍可审计')
                link('数据与共享')
                button('导出人工确认增量').click()
                with page.expect_download(timeout=90000) as dl:
                    button('下载结果包').first.click(timeout=90000)
                delta=evidence/'handoff.ecra-review-delta'
                dl.value.save_as(delta)
                assert delta.stat().st_size>0
                old_events=events(human)
                page.locator('input[accept=".ecra-review-delta"]').set_input_files(delta)
                expect(page.get_by_text('人工确认已合并',exact=True).first).to_be_visible(timeout=90000)
                assert events(human)==old_events and sha(scan)==static
                passed('下载真实确认增量，再次导入时无重复事件或静态更改')
                upload_full_and_verify(api)
                expect(page.get_by_text(re.compile('结果包数据库字节摘要已核对')).first).to_be_visible(timeout=90000)
                assert events(human)==old_events and len(list((data/'scans').glob('*/scan.db')))==1
                passed('重复导入完整包保留新旧记录，维持单个归档')
                for scale in (1,1.25,1.5):
                    mini=browser.new_context(viewport=dict(width=1024,height=720),device_scale_factor=scale)
                    view=mini.new_page();view.goto(url)
                    menu=view.get_by_role('button',name='展开导航',exact=True)
                    if menu.is_visible():
                        menu.click()
                    view.get_by_role('link',name='工程配置',exact=True).click()
                    picker=view.get_by_role('button',name=re.compile('选择固件目录|浏览固件目录|浏览目录|浏览…')).first
                    if picker.count():
                        picker.click()
                    else:
                        view.get_by_role('button',name=re.compile('浏览|选择目录')).first.click()
                    dlg=view.locator('dialog[open]')
                    expect(dlg).to_be_visible()
                    btn=dlg.get_by_role('button',name='关闭窗口')
                    btn.scroll_into_view_if_needed()
                    rect=btn.bounding_box()
                    assert rect and rect['y']>=0 and rect['y']+rect['height']<=721
                    dlg.get_by_role('button',name='最大化窗口').click()
                    view.screenshot(path=evidence/('scale-'+str(scale)+'.png'))
                    dlg.get_by_role('button',name='还原窗口').click()
                    btn.click()
                    expect(dlg).to_have_count(0)
                    result['scale'].append(dict(browser_device_scale_factor=scale,viewport='1024x720',close_button=rect))
                    mini.close();save()
                passed('三种浏览器设备缩放下打开目录对话框，最大化、还原和关闭')
            with studio(engine,data,evidence) as (url,api):
                page.goto(url);link('历史与对比');button('打开结果').first.click()
                select_variable()
                assert sha(scan)==static and events(human)==old_events
                shot('03-reopened')
                passed('关闭进程后重开，三条事件和静态数据库保留')
            assert sha(package)==result['input_sha256']
            result['passed']=True
        except Exception as exc:
            result['error']=str(exc);result['passed']=False;shot('failure');raise
        finally:
            save();browser.close()


if __name__=='__main__':
    main()
