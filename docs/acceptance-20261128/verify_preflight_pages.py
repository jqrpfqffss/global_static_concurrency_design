"""Drive a real 23-TU ARM build through stop, restart and checked pagination in the Studio preflight dialog."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time
import uuid

from playwright.sync_api import expect, sync_playwright


def make_firmware(root):
    root.mkdir(parents=True,exist_ok=False)
    units = ['main.c', *[f'unit_{i:02d}.c' for i in range(22)]]
    for i,name in enumerate(units[1:]):
        (root/name).write_text(f'volatile unsigned counter_{i:02d};\nvoid tick_{i:02d}(void) {{ counter_{i:02d} += BUILD_CHOICE; }}\n','ascii')
    main = [f'void tick_{i:02d}(void);' for i in range(22)] + ['int main(void) {', '  for (;;) {']
    main.extend(f'    tick_{i:02d}();' for i in range(22))
    (root/units[0]).write_text('\n'.join([*main,'  }','}','']),'ascii')
    (root/'CMakeLists.txt').write_text(
        'cmake_minimum_required(VERSION 3.18)\nproject(planner C)\nadd_executable(F4_2.1.axf '+' '.join(units)+')\n'
        'target_compile_definitions(F4_2.1.axf PRIVATE BUILD_CHOICE=9)\n'
        'target_compile_options(F4_2.1.axf PRIVATE -mcpu=cortex-m4 -mthumb -ffreestanding)\n'
        'target_link_options(F4_2.1.axf PRIVATE -mcpu=cortex-m4 -mthumb -nostdlib -Wl,--entry=main)\n','ascii')
    return sorted(units)


def snapshot(root):
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir() if p.is_file()}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for field in ('engine','scripts','project','evidence'):
        p.add_argument('--'+field,type=Path,required=True)
    args=p.parse_args()
    sys.path.insert(0,str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import check_and_save_profile,studio
    engine,fw,ev=(v.resolve() for v in (args.engine,args.project,args.evidence))
    ev.mkdir(parents=True,exist_ok=False)
    names=make_firmware(fw)
    initial=snapshot(fw)
    data=engine/'workspace/data-roots'/('real-plan-'+uuid.uuid4().hex[:10])
    cfg=dict(version=1,project=dict(root=str(fw),chip='STM32F407',core='Cortex-M4',native_word_bits=32),
             analysis=dict(compile_database='auto',cmake=dict(build=True,generator='Ninja',args=['-DCMAKE_SYSTEM_NAME=Generic',
                '-DCMAKE_TRY_COMPILE_TARGET_TYPE=STATIC_LIBRARY','-DCMAKE_C_COMPILER=arm-none-eabi-gcc'])),
             contexts=[dict(id='main',kind='MAIN',functions=['main'])],review=dict(enabled=False))
    result=dict(engine=str(engine),data=str(data),firmware=str(fw),config=cfg,expected_sources=names,
                expected_target='F4_2.1.axf',expected_macro='BUILD_CHOICE=9',inputs=initial,
                checked_controls=[],steps=[],passed=False)
    def save():
        (ev/'receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')
    def done(note,*controls):
        result['steps'].append(note)
        result['checked_controls'].extend(ctrl for ctrl in controls if ctrl not in result['checked_controls'])
        save()
    save()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        page=browser.new_page(viewport={'width':1400,'height':850})
        page.set_default_timeout(30000)
        def btn(scope,name):
            return scope.get_by_role('button',name=name,exact=True)
        panel=page.get_by_role('region',name='真实构建预检查',exact=True)
        def wait_task(api,ident,states,limit=600):
            until=time.monotonic()+limit
            previous=None
            track=result.setdefault('task_states',{}).setdefault(ident,[])
            while time.monotonic()<until:
                task=api('/tasks/'+ident)
                pair=[task['state'],(task.get('progress') or {}).get('stage')]
                if pair!=previous:
                    track.append(pair)
                    save()
                    previous=pair
                if task['state'] in states:
                    return task
                if task['state'] in ('FAILED','INTERRUPTED','COMPLETE'):
                    raise AssertionError((ident,task['state'],task.get('error')))
                page.wait_for_timeout(350)
            raise TimeoutError((ident,track))
        def plan_units(dialog,rows):
            shown=[]
            for row in rows:
                name=Path(row['source_file']).name
                details=dialog.locator('details').filter(has=page.locator('summary').filter(
                    has_text=re.compile(r'^'+str(row['ordinal']+1)+r' · ')))
                expect(details).to_have_count(1)
                title=details.locator('summary')
                assert name in title.inner_text()
                title.click()
                actual=[json.loads(v) for v in details.locator('pre').all_text_contents()]
                assert actual==[row['original_arguments'],row['arguments']]
                assert all(any('BUILD_CHOICE=9' in arg for arg in group) for group in actual), name
                title.click()
                shown.append(dict(ordinal=row['ordinal'],file=name,
                                  original=actual[0],clang=actual[1]))
            return shown
        try:
            with studio(engine,data,ev) as (url,api):
                page.goto(url)
                btn(page,'新建工程').click()
                page.get_by_label('工程名称',exact=True).fill('F4 编译计划逐页验收')
                page.get_by_label('固件目录（绝对路径）',exact=True).fill(str(fw))
                for _ in range(3):btn(page,'下一步').click()
                page.locator('.advanced-yaml > summary').click()
                page.get_by_label('高级完整 YAML',exact=True).fill(json.dumps(cfg,ensure_ascii=False,indent=2))
                result['profile']=check_and_save_profile(page)
                with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/tasks')) as start:
                    btn(panel,'检查真实构建').click()
                assert start.value.ok
                first=start.value.json()['id']
                with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/'+first+'/stop')) as stop:
                    btn(panel,'安全停止检查').click()
                assert stop.value.ok
                interrupted=wait_task(api,first,{'INTERRUPTED'})
                expect(panel).to_contain_text('检查已停止 / 上次中断')
                assert not any((data/'scans').glob('*/manifest.json'))
                done('从工程页安全停止确切的预检查，历史记录中断，尚未产生扫描或安全分类','F03-BuildPreflight-002')
                with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/tasks')) as restart:
                    btn(panel,'重新检查真实构建').click()
                assert restart.value.ok
                ident=restart.value.json()['id']
                assert first!=ident
                full=wait_task(api,ident,{'COMPLETE'})
                expect(panel).to_contain_text('真实构建与编译输入检查通过')
                btn(panel,'查看完整构建计划与逐 TU 参数').click()
                dialog=page.get_by_role('dialog',name='真实构建计划与完整编译参数',exact=True)
                a=api('/tasks/'+ident+'/plan?offset=0')
                assert a['total']==len(names) and a['limit']==20 and a['next_offset']==20
                assert a['check']['passed'] and a['check']['target']=='F4_2.1.axf'
                assert a['check']['target_selection']['source']=='automatic'
                attempts=[]
                def one_context_failure(route):
                    attempts.append(route.request.url.split('?')[-1])
                    route.fulfill(status=503,content_type='application/json',body='{"detail":"acceptance: plan read interrupted"}')
                page.route('**/api/tasks/'+ident+'/plan?offset=20',one_context_failure,times=1)
                first_page=plan_units(dialog,a['items'])
                btn(dialog,'下一页编译命令').click()
                expect(btn(dialog,'重试读取此页')).to_be_visible()
                expect(dialog).to_contain_text('编译命令 1–20 / 23')
                assert attempts==['offset=20'] and len(first_page)==20
                btn(dialog,'重试读取此页').click()
                expect(dialog).to_contain_text('编译命令 21–23 / 23')
                b=api('/tasks/'+ident+'/plan?offset=20')
                assert b['next_offset'] is None and len(b['items'])==3
                both=first_page+plan_units(dialog,b['items'])
                assert list(range(23))==[r['ordinal'] for r in both]
                assert names==sorted(r['file'] for r in both)
                expect(btn(dialog,'下一页编译命令')).to_be_disabled()
                btn(dialog,'上一页编译命令').click()
                expect(dialog).to_contain_text('编译命令 1–20 / 23')
                expect(btn(dialog,'上一页编译命令')).to_be_disabled()
                result.update(plan=both,task_id=ident,stopped=interrupted['id'],plan_sha256=a['check']['plan_sha256'],
                              tool_versions=a['check']['tools'],target_selection=a['check']['target_selection'])
                page.screenshot(path=ev/'plan-first-page-after-retry.png')
                done('自动选择 F4_2.1.axf，首尾两页逐项核对全部 23 个 TU 的原始编译参数与 Clang 参数，暂时读取失败后原位恢复',
                     'F03-BuildPreflight-001','F03-BuildPreflight-005','F03-BuildPreflight-006','F03-BuildPreflight-008','F03-BuildPreflight-009','F03-BuildPreflight-010')
                assert snapshot(fw)==initial and not any((data/'scans').glob('*/manifest.json'))
            with studio(engine,data,ev) as (url,api):
                page.goto(url)
                page.get_by_role('link',name='工程配置',exact=True).click()
                # History records and their immutable SQLite plan are independently read after service shutdown.
                assert api('/tasks/'+first)['state']=='INTERRUPTED' and api('/tasks/'+ident)['state']=='COMPLETE'
                reopened=api('/tasks/'+ident+'/plan?offset=20')
                assert reopened==b and snapshot(fw)==initial
                assert all(Path(r['source_file']).name in names for r in reopened['items'])
                done('关闭并重开服务后，同一工程保留停止及完成两次真实任务，尾页及签名与重启前一致')
            result['passed']=True
        except BaseException as exc:
            result['error']=repr(exc)
            page.screenshot(path=ev/'failure.png')
            (ev/'failure.txt').write_text(page.locator('body').inner_text(),'utf8')
            raise
        finally:
            save()
            browser.close()


if __name__=='__main__':
    main()
