"""Read original source lines, an archived evidence node, and directional call edges through Studio."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import uuid

from playwright.sync_api import expect, sync_playwright


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ('engine','package','source','scripts','evidence'):
        parser.add_argument('--'+field,type=Path,required=True)
    args=parser.parse_args()
    engine,package,source,scripts,folder=[getattr(args,key).resolve() for key in ('engine','package','source','scripts','evidence')]
    sys.path.insert(0,str(scripts))
    from validate_release_workflow import import_from_ui, studio
    folder.mkdir(parents=True,exist_ok=False)
    data=engine/'workspace/data-roots'/('reader-'+uuid.uuid4().hex[:8])
    proof=dict(engine=str(engine),data=str(data),package=str(package),package_sha256=hashlib.sha256(package.read_bytes()).hexdigest(),tests=[],passed=False)
    def note(message):
        proof['tests'].append(message)
        (folder/'receipt.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf8')
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        page=browser.new_page(viewport={'width':1280,'height':760})
        def button(name):return page.get_by_role('button',name=name,exact=True)
        def select():
            page.get_by_role('link',name='变量与风险',exact=True).click()
            page.get_by_label('查找变量、文件或规范身份',exact=True).fill('g_counter')
            button('搜索').click();page.locator('.symbol').filter(has_text='g_counter').first.click()
            expect(page.locator('.detail-heading h2')).to_have_text('g_counter')
        with studio(engine,data,folder) as (url,api):
            page.goto(url);page.get_by_role('link',name='数据与共享',exact=True).click()
            import_from_ui(page,api,package,proof.setdefault('import_progress',[]))
            button('打开导入归档').first.click(timeout=150000);select()
            button('定位此访问代码').first.click()
            pane=page.get_by_role('region',name='带行号的归档源码',exact=True)
            code=pane.locator('.source-code')
            expect(code).to_be_visible()
            filename=pane.locator('h3').inner_text().rsplit(':',1)[0]
            original=(source/filename).read_text('utf-8-sig').splitlines()
            assert len(original)>45,filename
            highlight=code.locator('.highlight')
            def line_matches(number):
                expect(highlight.locator('.source-line')).to_have_text(str(number))
                expect(highlight.locator('code')).to_have_text(original[number-1])
            def point(n):
                pane.get_by_label('定位源码行').fill(str(n));button('跳转行').click();line_matches(n)
            point(2);button('后一段代码').click();line_matches(33)
            button('前一段代码').click();line_matches(1)
            point(41)
            old=float(code.evaluate('e=>parseFloat(getComputedStyle(e).fontSize)'))
            button('放大源码字号').click();expect(code).to_have_css('font-size',f'{old+1:g}px')
            button('缩小源码字号').click();expect(code).to_have_css('font-size',f'{old:g}px')
            wrap=button('自动换行');wrap.click();expect(wrap).to_have_attribute('aria-pressed','true')
            assert 'wrap' in code.get_attribute('class').split()
            button('放大源码').click();dialog=page.get_by_role('dialog',name='归档源码阅读')
            expect(dialog).to_be_visible();point(41);folder.joinpath('source-screenshot.txt').write_text(dialog.inner_text(),'utf8')
            page.screenshot(path=folder/'01-expanded-source.png')
            dialog.get_by_role('button',name='关闭窗口').click();expect(dialog).to_have_count(0)
            point(41);note('按原始固件逐行检查归档，前后翻段、跳转、字号、换行、放大和还原均保持目标行内容')
            node=pane.locator('details.evidence-node').first
            page.route('**/api/scans/*/nodes/*',lambda route:route.abort(),times=1)
            node.locator('summary').first.click()
            # Report the actual route shape and retry only an observed application read.
            retry=node.get_by_role('button',name='重试读取证据')
            expect(retry).to_be_visible();retry.click();proof['retried_node']=True
            expect(node.locator('.reference').first).to_contain_text('SHA-256')
            proof['node_reference']=node.locator('.reference').first.inner_text()
            note('从当前行窗口打开完整归档证据，记录页面实际返回的节点及 SHA-256')
            page.get_by_text('调用与保护',exact=True).first.click()
            page.locator('summary').filter(has_text='追溯调用入口').click()
            direction=page.get_by_label('调用查询方向',exact=True)
            expect(direction).to_be_visible()
            for side in ('downstream','upstream'):
                direction.select_option(side);item=page.locator('.call-function').filter(has_text='Work()').first
                if side=='upstream':
                    page.route('**/api/scans/*/call-neighbors?*',lambda route:route.abort(),times=1)
                expect(item).to_be_enabled();item.click();expect(item).to_have_attribute('aria-expanded','true')
                parent=item.locator('..')
                if side=='upstream':
                    retry=parent.get_by_role('button',name='重试读取调用边');expect(retry).to_be_visible();retry.click()
                expect(parent.locator('.call-children').first).to_be_visible()
                expected_names=('ParseByte','HeaderUpdate') if side=='downstream' else ('ControlTask','ECAT_Task')
                for expected_name in expected_names:
                    expect(parent).to_contain_text(expected_name)
                proof[side]=parent.inner_text()[:2200]
                item.click();expect(item).to_have_attribute('aria-expanded','false')
            root=page.locator('.call-function').first.locator('../..')
            orig=root.evaluate('e=>getComputedStyle(e).fontSize')
            button('放大调用树').click();assert orig!=root.evaluate('e=>getComputedStyle(e).fontSize')
            button('缩小调用树').click();expect(root).to_have_css('font-size',orig)
            note('同一变量实际展开上下游调用关系，切换方向和字号后仍按函数身份读取')
            db=next((data/'scans').glob('*/scan.db'));digest=hashlib.sha256(db.read_bytes()).hexdigest()
            proof['scan']=db.parent.name;proof['sha256']=digest
        with studio(engine,data,folder) as (url,api):
            page.goto(url);page.get_by_role('link',name='历史与对比',exact=True).click()
            page.get_by_label('归档 '+proof['scan'],exact=True).get_by_role('button',name='打开结果').click()
            select();button('定位此访问代码').first.click();point(41)
            assert hashlib.sha256(db.read_bytes()).hexdigest()==digest
            proof['passed']=True;note('重开服务后按原批次和稳定变量身份重查相同源码行，权威 SQLite 字节一致')
        browser.close()


if __name__=='__main__':
    main()
