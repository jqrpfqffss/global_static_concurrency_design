"""Open findings from a genuine OpenCode archive through a transferred report and verify identities, counts and receipts."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import sys
from urllib.parse import urlsplit
import uuid

from playwright.sync_api import expect,sync_playwright


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('engine','scan','scripts','evidence'):
        parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    engine,scan,scripts,folder=[getattr(args,key).resolve() for key in ('engine','scan','scripts','evidence')]
    sys.path.insert(0,str(engine));sys.path.insert(0,str(scripts))
    from ecra.report_package import export_report
    from validate_release_workflow import studio
    folder.mkdir(parents=True,exist_ok=False);data=engine/'workspace/data-roots'/('ai-reader-'+uuid.uuid4().hex[:8])
    package=folder/'real-model-records.ecra-report';static=hashlib.sha256((scan/'scan.db').read_bytes()).hexdigest()
    # Keep the archive and its storage lock under the sending tool's managed data area.
    sender=engine/'workspace/data-roots'/('ai-sender-'+uuid.uuid4().hex[:8])
    if any(p.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT for p in scan.rglob('*')):
        raise ValueError('Select a closed test archive without external reparse targets')
    source_copy=sender/'scans'/scan.name
    shutil.copytree(scan,source_copy)
    artifact=sender/'exports'/'real-model-records.ecra-report'
    export_report(source_copy,artifact)
    shutil.copyfile(artifact,package)
    result=dict(engine=str(engine),source=str(scan),static_sha256=static,package_sha256=hashlib.sha256(package.read_bytes()).hexdigest(),data=str(data),steps=[],passed=False)
    def done(message):
        result['steps'].append(message);(folder/'receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome');page=browser.new_page(viewport={'width':1366,'height':768})
        def btn(name):return page.get_by_role('button',name=name,exact=True)
        def nav(name):page.get_by_role('link',name=name,exact=True).click()
        with studio(engine,data,folder) as (url,api):
            page.goto(url);nav('数据与共享');page.locator('input[accept=".ecra-report"]').set_input_files(package)
            btn('打开导入归档').first.click(timeout=150000)
            nav('OpenCode 复核')
            endpoint='/scans/'+scan.name+'/ai'
            current=api(endpoint+'?limit=50')
            assert current['all_total']==4 and current['progress']['done']==4
            expected={row['finding_id']:row for row in current['items']}
            assert len(expected)==4 and all(r['state']=='DONE' for r in expected.values())
            result.update(states=current['states'],groups=current['groups'],ids=sorted(expected))
            counts=page.get_by_role('group',name='OpenCode结论分类')
            panel=page.locator('.ai-center');expect(panel.locator('.ai-progress')).to_contain_text('已完成 4')
            btn('全部 4').click()
            for group,title in [('confirmed','确认风险'),('likely','疑似风险'),('safe','确认安全 / 误报'),('unresolved','待复核 / 无法判断')]:
                n=current['groups'].get(group,0)
                counts.get_by_role('button',name=title+' '+str(n),exact=True).click()
                expect(panel.locator('.ai-table tbody tr')).to_have_count(n)
            btn('全部 4').click();expect(panel.locator('.ai-table tbody tr')).to_have_count(4)
            page.locator('summary').filter(has_text='执行状态与统计说明').click()
            expect(panel.locator('.ai-search')).to_contain_text('已通过答复与收据校验：4')
            selected=sorted(expected.values(),key=lambda r:r['finding_id'])[0];fid=selected['finding_id'];name=selected['name']
            q=page.get_by_label('查找复核变量或文件');q.fill('qa-no-such-numeric-identifier');btn('搜索复核结果').click()
            expect(panel).to_contain_text('没有符合当前筛选的复核对象')
            q.fill(fid);btn('搜索复核结果').click()
            expect(panel.locator('.ai-table tbody tr')).to_have_count(1)
            panel.locator('.ai-table tbody tr').get_by_role('button',name=name,exact=True).click()
            detail=panel.locator('.inspector-detail');expect(detail.locator('h2')).to_have_text(name)
            answer=selected['answer'];summary=answer.get('summary') or (answer.get('explanation') or {}).get('summary') or answer['reason']
            expect(detail.locator('.review-verdict-summary')).to_have_text(summary)
            page.screenshot(path=folder/'01-filtered-answer.png')
            done('四个实际模型结果各按有效状态与分类显示，零匹配和按唯一 finding_id 查询均对应真实归档，答复摘要逐字核对')
            detail.locator('summary').filter(has_text='复核身份、执行与阅读收据').click()
            expect(detail).to_contain_text(fid);expect(detail).to_contain_text(selected['symbol_id'])
            receipt_name=fid+'.result.json'
            detail.get_by_role('button',name=receipt_name,exact=True).click()
            dlg=page.get_by_role('dialog',name='AI 复核审计原件')
            expect(dlg).to_contain_text(receipt_name)
            fragment=dlg.locator('pre').inner_text()
            assert fid in fragment
            result['read_receipt_sha256']=hashlib.sha256(fragment.encode('utf8')).hexdigest()
            result['read_receipt']=receipt_name
            if dlg.get_by_role('button',name='继续完整读取').is_enabled():
                initial=fragment;dlg.get_by_role('button',name='继续完整读取').click()
                expect(dlg.locator('pre')).not_to_have_text(initial)
                dlg.get_by_role('button',name='回到开始').click();expect(dlg.locator('pre')).to_have_text(initial)
                result['artifact_paged']=True
            dlg.get_by_role('button',name='关闭窗口').click()
            locate=detail.get_by_role('button',name=re.compile('查看定义'))
            if locate.count():
                locate.click();source=page.get_by_role('dialog',name='复核源码依据');expect(source.locator('.highlight code')).to_contain_text(name)
                source.get_by_role('button',name='关闭窗口').click();result['definition_checked']=True
            detail.get_by_role('button',name='关闭详情').click();expect(detail).to_have_count(0)
            btn('清除筛选').click();expect(panel.locator('.ai-table tbody tr')).to_have_count(4)
            btn('任务日志与安全停止').click();expect(page.get_by_role('heading',name='扫描任务中心')).to_be_visible()
            done('真实逐变量归档可查看具体身份、审计原件和源码，关闭详情、清除筛选及任务页均可工作')
        with studio(engine,data,folder) as (url,api):
            page.goto(url);nav('历史与对比');page.get_by_label('归档 '+scan.name,exact=True).get_by_role('button',name='打开结果').click();nav('OpenCode 复核')
            expect(page.locator('.ai-progress')).to_contain_text('已完成 4')
            after=api(endpoint+'?limit=50')
            assert {r['finding_id']:r.get('answer') for r in after['items']}=={i:r.get('answer') for i,r in expected.items()}
            assert hashlib.sha256((data/'scans'/scan.name/'scan.db').read_bytes()).hexdigest()==static
            assert hashlib.sha256((scan/'scan.db').read_bytes()).hexdigest()==static
            result['passed']=True;done('重启后仍是相同四个 finding、四份实际答复和同一静态权威数据库')
        browser.close()


if __name__=='__main__':
    main()
