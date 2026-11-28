"""Check a real, paged Studio workbench against a completed native archive."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import time
import uuid

from playwright.sync_api import expect, sync_playwright
from validate_release_workflow import studio


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as src:
        for chunk in iter(lambda: src.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def check(engine, archive, output):
    output.mkdir(parents=True, exist_ok=False)
    data = engine/'workspace/data-roots'/('workbench-'+uuid.uuid4().hex[:12])
    metadata = json.loads((archive/'manifest.json').read_text('utf-8-sig'))
    assert metadata['state']=='STATIC_VALIDATED' and metadata['scan_id']==archive.name
    copied = data/'scans'/archive.name
    shutil.copytree(archive, copied, ignore=shutil.ignore_patterns('reviews.db*'))
    uri = (archive/'reviews.db').resolve().as_uri()+'?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as original, closing(sqlite3.connect(copied/'reviews.db')) as private:
        original.backup(private)
    before = digest(archive/'scan.db')
    assert before==digest(copied/'scan.db')
    with closing(sqlite3.connect((copied/'scan.db').resolve().as_uri()+'?mode=ro', uri=True)) as db:
        rows = db.execute('SELECT name,symbol_id,static_classification,definition_file FROM symbols ORDER BY name COLLATE BINARY,symbol_id').fetchall()
    assert len(rows)>50 and any(row[2]=='SUSPECT' for row in rows)
    results = dict(passed=False, engine=str(engine), scan=archive.name, data=str(data), total=len(rows), steps=[], page_errors=[])
    def save(step):
        results['steps'].append(step)
        (output/'receipt.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),'utf-8')
    with sync_playwright() as pw, studio(engine, data, output) as (url, api):
        browser = pw.chromium.launch(channel='chrome')
        ctx = browser.new_context(viewport={'width':1280,'height':800})
        page = ctx.new_page()
        page.on('pageerror', lambda exc: results['page_errors'].append(str(exc)))
        def button(name):
            return page.get_by_role('button',name=name,exact=True)
        def open_filters():
            button('筛选').click()
            return page.get_by_role('dialog',name='筛选变量与风险',exact=True)
        def read_names(expected):
            expect(page.locator('.symbol strong')).to_have_text(expected, timeout=30000)
        def status(count, first, last):
            expect(page.locator('.list-panel .page-controls')).to_contain_text(f'匹配 {count} 项 · {first}–{last}',timeout=30000)
        def shot(name):
            page.screenshot(path=str(output/(name+'.png')),full_page=True)
        try:
            page.goto(url)
            page.get_by_role('link',name='历史与对比',exact=True).click()
            page.get_by_role('row',name='归档 '+archive.name,exact=True).get_by_role('button',name='打开结果').click()
            page.get_by_role('link',name='变量与风险',exact=True).click()
            button('清空').click()
            dlg=open_filters()
            dlg.get_by_label('列表排序',exact=True).select_option('name')
            dlg.get_by_label('排序方向',exact=True).select_option('asc')
            dlg.get_by_role('button',name='查看结果').click()
            status(len(rows),1,50);read_names([r[0] for r in rows[:50]])
            shot('01-ascending');save('名称升序与 SQLite 按字典序排列的首 50 个变量逐项一致')
            button('下一页').click()
            status(len(rows),51,min(100,len(rows)));read_names([r[0] for r in rows[50:100]])
            button('上一页').click();status(len(rows),1,50)
            save('翻至第二页逐项一致，返回第一页位置和总数一致')
            dlg=open_filters()
            dlg.get_by_label('排序方向',exact=True).select_option('desc')
            dlg.get_by_label('静态分类',exact=True).select_option('SUSPECT')
            dlg.get_by_role('button',name='查看结果').click()
            suspects=sorted((r for r in rows if r[2]=='SUSPECT'),key=lambda r:r[0],reverse=True)
            status(len(suspects),1,min(50,len(suspects)));read_names([r[0] for r in suspects[:50]])
            save('按原始疑似分类筛选并降序排列，集合、数量及顺序与原始证据一致')
            file=next(r[3] for r in suspects if r[3])
            dlg=open_filters()
            dlg.get_by_label('定义文件包含',exact=True).fill(file)
            dlg.get_by_label('定义文件包含',exact=True).press('Enter')
            if dlg.is_visible():dlg.get_by_role('button',name='查看结果').click()
            subset=[r for r in suspects if file in (r[3] or '')]
            status(len(subset),1,min(50,len(subset)));read_names([r[0] for r in subset[:50]])
            shot('02-file-and-risk');save('组合筛选保留同一文件内所有疑似变量')
            button('清空').click();status(len(rows),1,50)
            chosen=next(r for r in rows if r[2]=='SUSPECT')
            page.get_by_label('查找变量、文件或规范身份',exact=True).fill(chosen[1]);button('搜索').click()
            matches=[r for r in rows if chosen[1] in r[1] or chosen[1] in (r[3] or '') or chosen[1] in r[0]]
            status(len(matches),1,min(50,len(matches)))
            exact=page.locator('.symbol').filter(has=page.get_by_text(chosen[0],exact=True))
            exact.first.click()
            expect(page.locator('.detail-heading h2')).to_have_text(chosen[0])
            page.locator('.object-identity summary').click()
            expect(page.locator('.object-identity')).to_contain_text(chosen[1])
            button('专注阅读').click();expect(button('恢复双栏')).to_be_visible();button('恢复双栏').click()
            splitter=page.get_by_role('separator',name='调整列表与证据宽度');old=splitter.get_attribute('aria-valuenow')
            splitter.focus();splitter.press('ArrowRight' if int(old)<46 else 'ArrowLeft')
            expect(splitter).not_to_have_attribute('aria-valuenow',old)
            save('精确变量身份和定义可读，专注阅读可往返，键盘可调整分栏')
            page.get_by_role('tab',name='调用与保护').click();expect(page.get_by_text('需要核对的调用与保护',exact=True)).to_be_visible()
            page.get_by_role('tab',name='人工历史').click();expect(page.get_by_text('不可变确认历史',exact=False).first).to_be_visible()
            page.get_by_role('tab',name='时序与访问').click()
            shot('03-evidence');save('同一变量可切换调用、保护、人工历史和时序证据')
            page.get_by_role('link',name='覆盖与诊断',exact=True).click()
            page.get_by_role('link',name='变量与风险',exact=True).click()
            expect(page.get_by_role('heading',name='变量与风险',exact=True)).to_be_visible()
            assert not results['page_errors'] and digest(copied/'scan.db')==before==digest(archive/'scan.db')
            results['static_sha256']=before;results['passed']=True;save('切换页面后两份静态数据库字节未变')
        except Exception:
            shot('failed')
            (output/'failed.txt').write_text(page.locator('body').inner_text(),'utf-8')
            raise
        finally:
            ctx.close();browser.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('engine','archive','evidence'):
        parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args()
    check(args.engine.resolve(),args.archive.resolve(),args.evidence.resolve())