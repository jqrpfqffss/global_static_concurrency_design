"""Restore a closed prior Studio workspace through the current settings page and reopen its verified archives."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import traceback
import uuid

from playwright.sync_api import expect, sync_playwright
from validate_release_workflow import studio


def evidence_state(folder):
    h=hashlib.sha256()
    with (folder/'scan.db').open('rb') as stream:
        for block in iter(lambda:stream.read(1024**2),b''):
            h.update(block)
    with closing(sqlite3.connect((folder/'reviews.db').resolve().as_uri()+'?mode=ro',uri=True)) as conn:
        events=conn.execute('SELECT event_id,payload FROM events ORDER BY event_id').fetchall()
        ai=conn.execute('SELECT hash,payload FROM ai_events ORDER BY hash').fetchall() if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='ai_events'").fetchone() else []
    return dict(static=h.hexdigest(),human=events,ai=ai)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('engine','closed-source','evidence'):
        p.add_argument('--'+name,type=Path,required=True)
    args=p.parse_args()
    engine,source,output=(v.resolve() for v in (args.engine,args.closed_source,args.evidence))
    output.mkdir(parents=True,exist_ok=False)
    roots=engine/'workspace/data-roots'
    nonce=uuid.uuid4().hex[:9]
    current=roots/('transfer-service-'+nonce)
    target=roots/('restored-'+nonce)
    sources={m.parent.name:m.parent for m in (source/'scans').glob('*/manifest.json')}
    assert sources and not target.exists()
    before={k:evidence_state(v) for k,v in sources.items()}
    records=dict(passed=False,source=str(source),engine=str(engine),target=str(target),steps=[],archives={
        k:dict(static=v['static'],human=len(v['human']),ai=len(v['ai'])) for k,v in before.items()})
    def report(step=None):
        if step:records['steps'].append(step)
        (output/'receipt.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),'utf8')
    def button(area,title):return area.get_by_role('button',name=title,exact=True)
    report()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        page=browser.new_page(viewport={'width':1440,'height':900})
        try:
            with studio(engine,current,output) as (url,_):
                page.goto(url)
                page.get_by_role('link',name='设置与验收状态').click()
                page.get_by_role('tab',name='整套迁移与恢复').click()
                panel=page.get_by_role('region',name='整套数据复制与恢复')
                panel.get_by_label('从旧 Studio 数据目录迁移').check()
                def select_directory(open_button,title,wanted):
                    button(panel,open_button).click()
                    picker=page.get_by_role('dialog',name=title,exact=True)
                    picker.get_by_label('要浏览的绝对目录').fill(str(wanted))
                    button(picker,'打开目录').click()
                    expect(picker.locator('.directory-selection')).to_contain_text(str(wanted))
                    button(picker,'使用此目录').click()
                select_directory('浏览来源目录','选择完整Studio来源目录',source)
                expect(panel.get_by_label('旧数据目录',exact=True)).to_have_value(str(source))
                panel.get_by_label('旧 Studio、扫描和复核写入进程均已退出').check()
                target.mkdir()
                select_directory('浏览复制目标','选择复制目标空目录',target)
                expect(panel.get_by_label('workspace/data-roots 下的目标空目录')).to_have_value(str(target))
                button(panel,'检查整套复制计划').click()
                expect(panel.locator('.banner').filter(has_text=str(target)).first).to_be_visible(timeout=180000)
                page.screenshot(path=output/'01-checked-plan.png')
                report('从设置页选定已关闭的原数据与新目录，显示具体路径、文件数与容量')
                started=time.perf_counter()
                button(panel,'开始完整复制并校验').click()
                expect(panel.get_by_role('heading',name='复制完成',exact=True)).to_be_visible(timeout=300000)
                records['copy_seconds']=round(time.perf_counter()-started,3)
                page.screenshot(path=output/'02-copy-complete.png')
                assert {m.parent.name for m in (target/'scans').glob('*/manifest.json')}==set(sources)
                assert {k:evidence_state(target/'scans'/k) for k in sources}==before
                panel.locator('summary').filter(has_text='复制与恢复历史').click()
                job_row=panel.locator('details article').filter(has_text=str(target))
                button(job_row,'查看此操作').click()
                expect(panel.get_by_role('heading',name='复制完成',exact=True)).to_be_visible()
                records['checked_controls']=['F11-DataRootTransfer-003','F11-DataRootTransfer-006','F11-DataRootTransfer-011','F11-DataRootTransfer-012']
                button(panel,'选择新副本作为启动数据目录').click()
                expect(page.get_by_label('下次启动数据目录（workspace 内的绝对路径）')).to_have_value(str(target),timeout=30000)
                report('副本已发布，逐库复核原始静态摘要、所有人工事件和 AI 收据，目标可选为启动目录')
            with studio(engine,target,output) as (url,api):
                page.goto(url)
                pg=page.get_by_role('link',name='历史与对比',exact=True)
                pg.click()
                first=next(iter(sources))
                row=page.get_by_role('row',name='归档 '+first,exact=True)
                row.get_by_role('button',name='打开结果',exact=True).click()
                page.get_by_role('link',name='变量与风险',exact=True).click()
                expect(page.locator('.symbol').first).to_be_visible(timeout=60000)
                page.locator('.symbol').first.click()
                expect(page.locator('.detail-heading h2')).to_be_visible()
                page.screenshot(path=output/'03-reopened-details.png')
                assert any(x['scan_id']==first for x in api('/scans')['items'])
                assert {k:evidence_state(target/'scans'/k) for k in sources}==before
                assert {k:evidence_state(v) for k,v in sources.items()}==before
            records['passed']=True
            report('在新目录重新启动，历史打开对应对象；原数据、副本的静态库和事件保持一致')
        except BaseException:
            records['error']=traceback.format_exc()
            page.screenshot(path=output/'failure.png')
            (output/'failure.txt').write_text(page.locator('body').inner_text(),'utf8')
            report()
            raise
        finally:
            browser.close()


if __name__=='__main__':
    main()
