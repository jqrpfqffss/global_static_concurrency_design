"""Use independent preflight and manual resource settings, then verify the completed Studio task and its diagnostics."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import uuid
import zipfile

import yaml
from playwright.sync_api import expect, sync_playwright


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('engine','config','evidence','scripts'):
        parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args()
    engine,config,folder,scripts=[getattr(args,k).resolve() for k in ('engine','config','evidence','scripts')]
    sys.path.insert(0,str(scripts));sys.path.insert(0,str(engine))
    from validate_release_workflow import studio
    from ecra.scan_store import EvidenceProvider
    folder.mkdir(parents=True,exist_ok=False)
    data=engine/'workspace/data-roots'/('task-form-'+uuid.uuid4().hex[:8])
    cfg=yaml.safe_load(config.read_bytes())
    proof=dict(engine=str(engine),config=str(config),data=str(data),steps=[],passed=False)
    def write(msg):
        proof['steps'].append(msg);(folder/'receipt.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf8')
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        page=browser.new_page(viewport={'width':1366,'height':768})
        def btn(name):return page.get_by_role('button',name=name,exact=True)
        def nav(name):page.get_by_role('link',name=name,exact=True).click()
        def expand(str_part):
            summary=page.locator('summary').filter(has_text=str_part).first
            if not summary.evaluate('e=>e.parentElement.open'):summary.click()
        with studio(engine,data,folder) as (url,api):
            page.goto(url);btn('新建工程').click();page.get_by_label('工程名称',exact=True).fill('任务诊断')
            page.get_by_label('固件目录（绝对路径）',exact=True).fill(cfg['project']['root'])
            for _ in range(3):btn('下一步').click()
            expand('高级完整 YAML');page.get_by_label('高级完整 YAML',exact=True).fill(json.dumps(cfg,ensure_ascii=False))
            btn('检查配置与工具路径').click();btn('保存独立配置').click();expect(page.locator('.activity')).to_have_count(0)
            panel=page.get_by_role('region',name='真实构建预检查',exact=True)
            page.route('**/api/tasks/*/plan?*',lambda route:route.abort(),times=1)
            panel.get_by_role('button',name=re.compile('^(重新)?检查真实构建$')).click()
            retry=panel.get_by_role('button',name='重试读取编译计划')
            expect(retry).to_be_visible(timeout=240000);retry.click()
            panel.get_by_role('button',name='查看完整构建计划与逐 TU 参数').click()
            dialog=page.get_by_role('dialog',name='真实构建计划与完整编译参数',exact=True)
            expect(dialog).to_contain_text('全部 1 TU')
            pre=next(t for t in api('/tasks')['items'] if t['mode']=='precheck')
            plan=api('/tasks/'+pre['id']+'/plan?offset=0')
            assert pre['state']=='COMPLETE' and plan['total']==1 and plan['check']['passed']
            checked=plan['items'][0];details=dialog.locator('details').filter(has_text='原始编译参数').first
            details.locator('summary').click()
            pres=details.locator('pre').all_text_contents()
            assert list(map(json.loads,pres))==[checked['original_arguments'],checked['arguments']]
            dialog.locator('summary').filter(has_text='实际工具路径与版本').click();expect(dialog).to_contain_text('arm-none-eabi')
            proof['compile_plan']=dict(id=pre['id'],source=checked['source_file'],arguments=checked['arguments'],tools=plan['check']['tools'])
            page.screenshot(path=folder/'01-real-plan.png')
            dialog.get_by_role('button',name='关闭窗口').click();panel.get_by_role('button',name='查看检查日志与资源').click()
            expect(page.get_by_role('heading',name='扫描任务中心',exact=True)).to_be_visible()
            write('独立真实构建预检查完成，故意中断一次计划读取后原位恢复，显示的全部原始参数和 Clang 参数逐项对应实际计划')
            nav('工程配置');btn('进入扫描任务中心').click()
            expect(page.get_by_role('heading',name='扫描任务中心',exact=True)).to_be_visible()
            assert any(t['id']==pre['id'] and t['state']=='COMPLETE' for t in api('/tasks')['items'])
            proof['checked_controls']=['F02-App-032']
            expand('构建检查、数据位置与预算说明');expand('扫描配置与资源预算')
            profile=page.get_by_label('扫描工程配置');profile.select_option(pre['profile_id'])
            preset=page.get_by_label('资源预设')
            preset.select_option('low');expect(page.get_by_label('最大 TU 并行数')).to_be_disabled()
            preset.select_option('manual');page.get_by_label('进程树峰值提交预算（GiB）').fill('8')
            page.get_by_label('最大 TU 并行数').fill('1')
            with page.expect_response(lambda x:x.request.method=='POST' and x.url.endswith('/api/tasks'),timeout=45000) as created:
                btn('检查并扫描').click()
            assert created.value.ok
            expect(btn('打开扫描结果')).to_be_visible(timeout=240000)
            expect(page.locator('.task-detail > h3')).to_contain_text('扫描已发布',timeout=60000)
            scan=next(t for t in api('/tasks')['items'] if t['mode']=='scan');details=api('/tasks/'+scan['id'])
            assert scan['published'] and scan['state']=='COMPLETE' and details['budget_bytes']==8*2**30
            db=data/'scans'/scan['scan_id']/'scan.db';reader=EvidenceProvider(db);reader.validate(deep=True)
            symbols=sorted(r['name'] for r in reader.symbols(limit=20)['items'])
            assert symbols==['counter','heartbeat']
            proof['scan']=scan['id'];proof['static_sha256']=hashlib.sha256(db.read_bytes()).hexdigest()
            proof['budget_bytes']=details['budget_bytes'];proof['resources']=details['resources'];proof['symbols']=symbols
            search=page.get_by_label('检索任务日志');search.fill('阶段')
            expect(page.locator('pre.task-log')).to_contain_text('阶段')
            assert all('阶段' in s for s in page.locator('pre.task-log').inner_text().splitlines() if s.strip())
            search.fill('');expect(page.locator('pre.task-log')).to_contain_text('阶段')
            btn('完整资源采样与趋势').click()
            mem=page.get_by_role('dialog');expect(mem).to_contain_text('系统可用物理内存')
            mem.get_by_role('button',name='关闭窗口').click();expand('任务历史')
            btn('保存诊断包到数据目录').click()
            status=page.get_by_role('status').filter(has_text='诊断包已保存')
            expect(status).to_be_visible(timeout=60000)
            out=Path(status.inner_text().split('诊断包已保存：')[-1].strip())
            assert out.is_relative_to(data) and zipfile.is_zipfile(out)
            with zipfile.ZipFile(out) as archive:
                assert archive.testzip() is None
                members=archive.namelist();assert any('log' in name.lower() for name in members)
            proof['diagnostic']=str(out);proof['diagnostic_members']=members
            page.screenshot(path=folder/'02-budget-log-diagnostics.png')
            write('按选择的 8 GiB 进程预算发起同一工程完整扫描；两项变量、实际资源采样、可搜索日志与 ZIP 内诊断文件均核对')
        with studio(engine,data,folder) as (url,api):
            page.goto(url);nav('扫描任务');expand('任务历史')
            states={x['id']:x['state'] for x in api('/tasks')['items']}
            assert states=={pre['id']:'COMPLETE',scan['id']:'COMPLETE'}
            assert db.is_file() and hashlib.sha256(db.read_bytes()).hexdigest()==proof['static_sha256'] and out.is_file()
            history=page.locator('.task-history')
            expect(history.get_by_role('button',name=re.compile('扫描分析.*扫描已发布'))).to_be_visible()
            expect(history.get_by_role('button',name=re.compile('仅预检查.*检查通过'))).to_be_visible()
            proof['passed']=True;write('关闭服务并重开，历史仍包含独立预检和已完成的扫描；数据库和诊断包完整')
        browser.close()


if __name__=='__main__':
    main()
