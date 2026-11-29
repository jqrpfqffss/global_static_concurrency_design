"""Compare the header and identity dialog with two closed native archives, including navigation and restart."""
import argparse
import json
from pathlib import Path
import sys
import uuid

from playwright.sync_api import expect, sync_playwright
from verify_coverage_drill import digest
from verify_progress_controls import clone_closed_scan


def main():
    args_parser=argparse.ArgumentParser(description=__doc__)
    for flag in ('engine','scripts','evidence'):
        args_parser.add_argument('--'+flag,type=Path,required=True)
    args_parser.add_argument('--scan',type=Path,nargs=2,required=True)
    args=args_parser.parse_args()
    engine=args.engine.resolve();out=args.evidence.resolve();out.mkdir(parents=True,exist_ok=False)
    sys.path[:0]=[str(engine),str(args.scripts.resolve())]
    from ecra.scan_store import EvidenceProvider
    from ecra.scan_identity import query
    from validate_release_workflow import studio
    data=engine/'workspace/data-roots'/('identity-'+uuid.uuid4().hex[:10])
    scans=[p.resolve(strict=True) for p in args.scan]
    records={}
    for p in scans:
        target=data/'scans'/p.name
        clone_closed_scan(p,target)
        records[p.name]=dict(identity=query(EvidenceProvider(p/'scan.db')),digest=digest(p/'scan.db'),
                             native=str(p),copy=str(target))
    assert len(records)==2
    assert len({v['identity']['project_root'] for v in records.values()})==2
    r=dict(engine=str(engine),data=str(data),sources=records,checked_controls=[],steps=[],passed=False)
    def save():
        (out/'receipt.json').write_text(json.dumps(r,ensure_ascii=False,indent=2),'utf8')
    save()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        page=browser.new_page(viewport={'width':1280,'height':720})
        page.set_default_timeout(25000)
        def nav(name):
            page.get_by_role('link',name=name,exact=True).click()
        def select(scan):
            nav('历史与对比')
            page.get_by_label('归档 '+scan,exact=True).get_by_role('button',name='打开结果',exact=True).click()
            nav('项目概览')
        def inspect(scan,escape=False):
            ident=records[scan]['identity']
            launch=page.get_by_role('button',name='查看当前工程与构建身份',exact=True)
            expect(launch).to_contain_text(ident['project_name'])
            expect(page.locator('header .header-scan')).to_contain_text(scan)
            launch.click()
            dialog=page.get_by_role('dialog',name='当前工程与构建身份',exact=True)
            expect(dialog).to_be_visible()
            def value(label):
                return dialog.locator('dt').filter(has_text=label).locator('xpath=following-sibling::dd[1]')
            for label,key in [('工程名称','project_name'),('归档工程根','project_root'),('芯片 / 核心','project_chip'),
                              ('配置目标','configured_target'),('构建变体','build_variant'),('实际编译数据库','compile_database'),
                              ('配置文件 / SHA-256','config_sha256')]:
                if ident.get(key):expect(value(label)).to_contain_text(str(ident[key]))
            expect(value('批次 / 生成时间')).to_contain_text(scan)
            expect(value('归档记录的Git提交')).to_contain_text(ident['recorded_git_commit'] if ident.get('recorded_git_commit') not in ('unknown',None,'') else '未记录可用Git提交')
            page.screenshot(path=out/(scan+('-esc' if escape else '-footer')+'.png'))
            if escape:page.keyboard.press('Escape')
            else:dialog.get_by_role('button',name='关闭身份详情',exact=True).click()
            expect(dialog).to_have_count(0);expect(launch).to_be_focused()
            r['steps'].append(dict(scan=scan,key=ident['config_sha256'],close='Escape' if escape else 'footer',
                                   note='核对页头、项目根、配置摘要、构建、Git 和批次；关闭后焦点回到入口'))
            save()
        try:
            with studio(engine,data,out) as (url,api):
                page.goto(url)
                for no,scan in enumerate(records):
                    select(scan);inspect(scan,escape=bool(no))
                nav('覆盖与诊断');inspect(scans[-1].name)
            with studio(engine,data,out) as (url,api):
                page.goto(url);select(scans[0].name);inspect(scans[0].name,escape=True)
            assert all(digest(Path(v['native'])/'scan.db')==v['digest']==digest(Path(v['copy'])/'scan.db') for v in records.values())
            r.update(passed=True,checked_controls=['F07-ScanIdentity-001','F07-ScanIdentity-002','F01-WorkspaceDialog-001'])
        except BaseException as exc:
            r['error']=repr(exc);page.screenshot(path=out/'failure.png');raise
        finally:
            save();browser.close()


if __name__=='__main__':
    main()