"""Rescan unchanged and changed real ARM inputs from the overview and trace the human decision across three native batches."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
from urllib.parse import urlencode
import uuid

from playwright.sync_api import expect, sync_playwright


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def events(db):
    with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as conn:
        return [json.loads(r[0]) for r in conn.execute('SELECT payload FROM events ORDER BY revision,event_id')]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for n in ('engine','scripts','project','evidence'):
        parser.add_argument('--'+n,type=Path,required=True)
    args=parser.parse_args()
    engine,project,ev=(p.resolve() for p in (args.engine,args.project,args.evidence))
    sys.path.insert(0,str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import check_and_save_profile,studio
    ev.mkdir(parents=True,exist_ok=False)
    project.mkdir(parents=True,exist_ok=False)
    data=engine/'workspace/data-roots'/('repeat-lineage-'+uuid.uuid4().hex[:10])
    compiler=engine/'tools/arm-gcc/bin/arm-none-eabi-gcc.exe' if (engine/'runtime/python.exe').is_file() else Path(shutil.which('arm-none-eabi-gcc.exe')).resolve()
    assert compiler.is_file()
    source=project/'main.c'
    source.write_text('volatile unsigned counter;\nvoid TIM2_IRQHandler(void) { ++counter; }\n'
                      'int main(void) { for (;;) { ++counter; } }\n','ascii')
    obj=project/'main.o'
    argv=list(map(str,[compiler,'-mcpu=cortex-m4','-mthumb','-std=c11','-ffreestanding','-O0','-c',source,'-o',obj]))
    info=[dict(directory=str(project),file=str(source),output=str(obj),arguments=argv)]
    db=project/'compile_commands.json'
    db.write_text(json.dumps(info,indent=2,ensure_ascii=False),'utf8')
    cfg=dict(version=1,project=dict(root=str(project),chip='STM32F407',core='Cortex-M4',native_word_bits=32),
             analysis=dict(compile_database='compile_commands.json'),
             contexts=[dict(id='main',kind='MAIN',functions=['main']),dict(id='irq',kind='ISR',functions=['TIM2_IRQHandler'])],
             review=dict(enabled=False))
    proof=dict(engine=str(engine),data=str(data),project=str(project),compiler=str(compiler),command=argv,
               steps=[],checked_controls=[],batches=[],expected='Same inputs inherit the original event. A changed main access requires rechecking.',
               passed=False)
    def save():
        (ev/'receipt.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf8')
    def complete(note,*controls):
        proof['steps'].append(note)
        proof['checked_controls'].extend(c for c in controls if c not in proof['checked_controls'])
        save()
    def compile_source():
        run=subprocess.run(argv,cwd=project,capture_output=True,check=True)
        assert b'ELF' in obj.read_bytes()[:6]
        return dict(source=digest(source),object=digest(obj),commands=digest(db),exit=run.returncode)
    proof['initial']=compile_source()
    save()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        page=browser.new_page(viewport={'width':1400,'height':850})
        page.set_default_timeout(30000)
        def btn(title):return page.get_by_role('button',name=title,exact=True)
        def nav(title):page.get_by_role('link',name=title,exact=True).click()
        def variable():
            nav('变量与风险')
            search=page.get_by_label('查找变量、文件或规范身份',exact=True)
            search.fill('counter');btn('搜索').click()
            entry=page.locator('.symbol').filter(has_text='counter').first
            entry.click()
            expect(page.locator('.detail-heading h2')).to_have_text('counter')
        def expand_form():
            if not page.get_by_label('独立处理状态',exact=True).is_visible():
                btn('填写人工确认').click()
            expect(page.get_by_label('独立处理状态',exact=True)).to_be_enabled()
        def run_scan(api,action):
            before={r['id'] for r in api('/tasks')['items']}
            with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/tasks')) as created:
                btn(action).click()
            assert created.value.ok
            ident=created.value.json()['id']
            assert ident not in before
            start=time.monotonic()
            until=start+480
            while time.monotonic()<until:
                task=api('/tasks/'+ident)
                if task['state']=='COMPLETE' and task.get('scan_id'):
                    break
                if task['state'] not in ('RUNNING','STOP_REQUESTED'):
                    raise AssertionError((task['state'],task.get('error')))
                page.wait_for_timeout(500)
            assert task['state']=='COMPLETE' and task['published']
            scan=task['scan_id']
            file=data/'scans'/scan/'scan.db'
            row=dict(task=ident,scan=scan,profile=task['profile_id'],project=task['project_id'],static_sha256=digest(file),
                     seconds=round(time.monotonic()-start,2))
            proof['batches'].append(row);save()
            btn('打开扫描结果').click()
            variable()
            return row
        try:
            with studio(engine,data,ev) as (url,api):
                page.goto(url);btn('新建工程').click()
                page.get_by_label('工程名称',exact=True).fill('同一配置连续扫描')
                page.get_by_label('固件目录（绝对路径）',exact=True).fill(str(project))
                for _ in range(3):btn('下一步').click()
                page.locator('.advanced-yaml > summary').click()
                page.get_by_label('高级完整 YAML',exact=True).fill(json.dumps(cfg,ensure_ascii=False,indent=2))
                proof['profile']=check_and_save_profile(page)
                one=run_scan(api,'开始此配置扫描')
                expand_form()
                page.get_by_label('确认者',exact=True).fill('复测工程师')
                page.get_by_label('依据 / 修改或撤销理由',exact=True).fill('主循环和 TIM2_IRQHandler 均对 counter 执行无保护读改写。')
                page.get_by_label('独立处理状态',exact=True).select_option('TO_VERIFY')
                with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/human')) as human:
                    btn('确认有风险').click()
                assert human.value.ok
                expect(page.locator('.conclusion')).to_contain_text('人工确认有风险')
                first_events=events(data/'scans'/one['scan']/'reviews.db')
                assert len(first_events)==1 and first_events[0]['handling_status']=='TO_VERIFY'
                first=first_events[0]
                query='?'+urlencode(dict(symbol_id=first['symbol_id']))
                def human_state(scan):
                    return api('/scans/'+scan+'/human'+query)
                complete('首轮真实跨上下文读改写已从界面记录人工有风险和待验证状态，数据库仅新增一个事件','F07-App-051')
                nav('项目概览')
                two=run_scan(api,'按此配置重新扫描')
                state=human_state(two['scan'])
                proof['unchanged_state']={k:state.get(k) for k in ('decision','handling_status','inherited','prior_reviews','inherited_sources')}
                save()
                assert one['scan']!=two['scan'] and one['profile']==two['profile'] and one['project']==two['project']
                assert state['inherited'] and state['decision']=='CONFIRMED_RISK' and state['handling_status']=='TO_VERIFY'
                assert not events(data/'scans'/two['scan']/'reviews.db')
                page.get_by_role('tab',name='人工历史',exact=True).click()
                history=page.locator('details').filter(has=page.locator('summary').filter(has_text='旧扫描 '+one['scan']))
                history.locator('summary').click()
                expect(history).to_contain_text(first['comment'])
                expand_form()
                origin=page.locator('details').filter(has=page.locator('summary').filter(has_text='已沿用原确认'))
                origin.locator('summary').click()
                expect(origin).to_contain_text(one['scan'])
                expect(origin).to_contain_text(first['reviewer'])
                page.screenshot(path=ev/'same-input-inherited.png')
                complete('概览按原配置重新扫描，原批次与新批次身份不同，来源、处理状态及原始事件逐项核对，未复制本轮事件',
                         'F02-App-001','F08-App-004','F08-App-006')
                source.write_text(source.read_text('ascii').replace('for (;;) { ++counter; }','for (;;) { counter += 2u; }'),'ascii')
                proof['changed']=compile_source()
                assert proof['changed']['source']!=proof['initial']['source'] and proof['changed']['object']!=proof['initial']['object']
                assert proof['changed']['commands']==proof['initial']['commands']
                nav('项目概览')
                three=run_scan(api,'按此配置重新扫描')
                state3=human_state(three['scan'])
                assert not state3['inherited'] and state3['decision']=='RECHECK_REQUIRED'
                assert any(r['binding']['scan_id']==one['scan'] for r in state3['prior_reviews'])
                page.get_by_role('tab',name='人工历史',exact=True).click()
                expect(page.get_by_role('heading',name='旧扫描确认保留为历史，当前证据须重新确认')).to_be_visible()
                assert events(data/'scans'/one['scan']/'reviews.db')==first_events
                complete('仅改变主循环写入并真实重编译，第三批须重新确认，原始人工记录可查')
            with studio(engine,data,ev) as (url,api):
                page.goto(url);nav('历史与对比')
                row=page.get_by_label('归档 '+three['scan'],exact=True)
                row.get_by_role('button',name='打开结果',exact=True).click()
                variable()
                for item in proof['batches']:
                    assert digest(data/'scans'/item['scan']/'scan.db')==item['static_sha256']
                assert human_state(two['scan'])['inherited'] and not human_state(three['scan'])['inherited']
                assert events(data/'scans'/one['scan']/'reviews.db')==first_events
                complete('重开后可以从历史定位第三批变量，三批静态摘要、原事件和继承状态全部保留')
            proof['passed']=True
        except BaseException as exc:
            proof['error']=repr(exc)
            page.screenshot(path=ev/'failure.png')
            (ev/'failure.txt').write_text(page.locator('body').inner_text(),'utf8')
            raise
        finally:
            save()
            browser.close()


if __name__=='__main__':
    main()
