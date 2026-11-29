"""Compare two independent full ARM scans with a real, paged Git differential scan from the Windows GUI."""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from playwright.sync_api import expect,sync_playwright


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('engine','scripts','project','evidence'):
        parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    engine,root,out=(p.resolve() for p in (args.engine,args.project,args.evidence))
    sys.path.insert(0,str(engine));sys.path.insert(0,str(args.scripts.resolve(strict=True)))
    from ecra.portable import tool_path
    from ecra.scan_store import EvidenceProvider
    from validate_release_workflow import check_and_save_profile,studio
    out.mkdir(parents=True,exist_ok=False);root.mkdir(parents=True,exist_ok=False)
    git=tool_path('git');cc=Path(tool_path('arm-none-eabi-gcc'))
    system=Path(os.environ['SystemRoot']);env=dict(os.environ,PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',GIT_CONFIG_GLOBAL='NUL',GIT_TERMINAL_PROMPT='0')
    if (engine/'runtime/python.exe').is_file():
        assert Path(git).resolve().is_relative_to(engine/'tools') and cc.resolve().is_relative_to(engine/'tools')
        env['PATH']=os.pathsep.join(map(str,(system/'System32',system)))
    def git_cmd(*pieces):
        return subprocess.check_output(list(map(str,[git,'-c','user.name=ECRA acceptance','-c','user.email=ecra@localhost.invalid',*pieces])),
                                       cwd=root,env=env,encoding='utf8',errors='replace',stderr=subprocess.STDOUT).strip()
    names=[f'control_{i:02d}' for i in range(53)]
    source=root/'main.c'
    def source_at(head):
        decl=[f'volatile unsigned {n};' for n in names]
        main=[f'        ++{n};' for n in names]
        irq=[f'    ++{n};' for n in names] if head else []
        source.write_text('\n'.join([*decl,'void TIM4_IRQHandler(void) {',*irq,'}',
            'int main(void) {','    for (;;) {',*main,'    }','}','']),'ascii')
    data=engine/'workspace/data-roots'/('many-diff-'+uuid.uuid4().hex[:10])
    cfg=dict(version=1,project=dict(root=str(root),chip='STM32F407',core='Cortex-M4',native_word_bits=32,nvic_priority_bits=4),
             analysis=dict(compile_database='auto',build_closure_only=True,extraction_workers=1,cmake=dict(build=True,generator='Ninja'),
                 git_diff=dict(enabled=False,base_ref='baseline',current_ref='HEAD',cache_enabled=True,verify_against_full=True)),
             contexts=[dict(id='main',kind='MAIN',functions=['main']),dict(id='irq',kind='ISR',functions=['TIM4_IRQHandler'])],
             review=dict(enabled=False))
    record=dict(engine=str(engine),data=str(data),project=str(root),names=names,checked_controls=[],steps=[],full={},pages=[],
                predeclared={'baseline':'53 single-main objects SAFE_PROVEN','head':'53 unprotected read-modify-write accesses shared with the IRQ, SUSPECT',
                           'scope':'main.c and its actual callees; keep input and 53 stable identities'},passed=False)
    def save():(out/'receipt.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf8')
    def note(message,*controls):
        record['steps'].append(message);record['checked_controls'].extend(i for i in controls if i not in record['checked_controls']);save()
    save()
    (root/'CMakeLists.txt').write_text('cmake_minimum_required(VERSION 3.18)\nset(CMAKE_SYSTEM_NAME Generic)\n'
        'set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)\nset(CMAKE_C_COMPILER "'+cc.as_posix()+'")\nproject(paged_f4 C)\n'
        'add_executable(board_f4.elf main.c)\ntarget_compile_options(board_f4.elf PRIVATE -mcpu=cortex-m4 -mthumb -ffreestanding)\n'
        'target_link_options(board_f4.elf PRIVATE -mcpu=cortex-m4 -mthumb -nostdlib -Wl,--entry=main)\n','utf8')
    git_cmd('init');source_at(False);git_cmd('add','--','CMakeLists.txt','main.c');git_cmd('commit','-m','Single main context');git_cmd('tag','baseline')
    def get_symbols(scan):
        reader=EvidenceProvider(scan/'scan.db')
        rows=reader.symbols(limit=100)['items']
        result={r['symbol_id']:[r['name'],r['static_classification']] for r in rows}
        assert len(rows)==len(result)==len(names)
        assert sorted(r[0] for r in result.values())==names
        return result
    def full(which,expected):
        filename=out/(which+'.json');filename.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),'utf8')
        before={x.parent.name for x in (data/'scans').glob('*/manifest.json')}
        cmd=list(map(str,[engine/'ECRA.cmd','run','--project',root,'--config',filename,'--scan-mode','full','--data-root',data,'--no-review']))
        with (out/(which+'.log')).open('xb') as fp:rc=subprocess.run(cmd,cwd=out,env=env,stdout=fp,stderr=subprocess.STDOUT).returncode
        current,=[x.parent for x in (data/'scans').glob('*/manifest.json') if x.parent.name not in before]
        assert rc in (0,1,2) and json.loads((current/'manifest.json').read_text('utf8'))['state']=='STATIC_VALIDATED'
        objects=get_symbols(current);assert all(row[1]==expected for row in objects.values())
        record['full'][which]=dict(commit=git_cmd('rev-parse','HEAD'),scan=str(current),command=cmd,exit=rc,objects=objects);save()
        return objects
    base=full('base','SAFE_PROVEN')
    source_at(True);git_cmd('add','--','main.c');git_cmd('commit','-m','IRQ now updates the 53 independent words')
    now=full('head','SUSPECT')
    assert base.keys()==now.keys() and git_cmd('diff','--name-only','baseline','HEAD')=='main.c'
    assert not git_cmd('status','--porcelain')
    note('两份真实 ARM 全量扫描得到预设的 53 个稳定身份，基准仅由主程序访问；新版本每一项均可被 IRQ 打断')
    cfg['analysis']['git_diff']['enabled']=True
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome');page=browser.new_page(viewport={'width':1400,'height':880})
        page.set_default_timeout(30000)
        def btn(scope,title):return scope.get_by_role('button',name=title,exact=True)
        def nav(title):page.get_by_role('link',name=title,exact=True).click()
        try:
            with studio(engine,data,out) as (url,api):
                page.goto(url)
                nav('工程配置')
                if not page.get_by_label('工程名称',exact=True).is_visible():
                    btn(page,'新建工程').click()
                page.get_by_label('工程名称',exact=True).fill('53 个真实调用关系变化')
                page.get_by_label('固件目录（绝对路径）',exact=True).fill(str(root))
                for _ in range(3):btn(page,'下一步').click()
                page.locator('.advanced-yaml > summary').click()
                page.get_by_label('高级完整 YAML',exact=True).fill(json.dumps(cfg,ensure_ascii=False,indent=2))
                record['profile']=check_and_save_profile(page)
                with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/tasks')) as tx:
                    btn(page,'开始此配置扫描').click()
                assert tx.value.ok
                ident=tx.value.json()['id'];start=time.monotonic()
                while time.monotonic()-start<900:
                    t=api('/tasks/'+ident)
                    if t['state']=='COMPLETE' and t['published']:break
                    if t['state'] not in ('RUNNING','STOP_REQUESTED'):raise RuntimeError((t['state'],t.get('error')))
                    page.wait_for_timeout(650)
                assert t['state']=='COMPLETE' and t['published']
                sid=t['scan_id'];folder=data/'scans'/sid
                assert get_symbols(folder)==now
                record.update(diff_task=ident,scan_id=sid,diff_seconds=round(time.monotonic()-start,2),config=cfg)
                btn(page,'打开扫描结果').click();nav('项目概览');btn(page,'查看差异结果').click()
                dialog=page.get_by_role('dialog',name='Git 差异结果',exact=True)
                payload='/scans/'+sid+'/diff-changes?kind=objects&limit=25&offset=';offset=0;visited=[]
                def assert_shown(result):
                    cards=dialog.locator('.comparison-row')
                    expect(cards).to_have_count(len(result['items']))
                    expect(cards.first.locator('h3')).to_contain_text(result['items'][0]['name'])
                    actual=cards.locator('h3').all_text_contents()
                    assert all(item['name'] in title for item,title in zip(result['items'],actual))
                while offset is not None:
                    if offset:btn(dialog,'下一页').click()
                    part=api(payload+str(offset))
                    assert part['total']==53
                    assert_shown(part)
                    for obj in part['items']:
                        visited.append(obj['name'])
                    record['pages'].append(dict(offset=offset,items=part['items']));save()
                    offset=part['next_offset']
                assert sorted(visited)==names and len(visited)==len(set(visited))
                expect(btn(dialog,'下一页')).to_be_disabled()
                for part in reversed(record['pages'][:-1]):
                    btn(dialog,'上一页').click();assert_shown(part)
                expect(btn(dialog,'上一页')).to_be_disabled()
                page.screenshot(path=out/'diff-first-page-returned.png')
                note('界面差异扫描与同版全量逐身份相等，三页恰好覆盖全部 53 项；末页、上页、首页和稳定顺序均已核对',
                     'F06-ScanDiff-010','F06-ScanDiff-011')
            with studio(engine,data,out) as (url,api):
                page.goto(url);nav('历史与对比')
                btn(page.get_by_label('归档 '+sid,exact=True),'打开结果').click();nav('项目概览');btn(page,'查看差异结果').click()
                expect(page.get_by_role('dialog',name='Git 差异结果')).to_be_visible()
                assert api(payload+'50')['items']==record['pages'][-1]['items']
                assert get_symbols(folder)==now and not git_cmd('status','--porcelain')
                note('重开差异批次后尾页和全量对照保持一致，原固件仓库保持干净')
            record['passed']=True
        except BaseException as exc:
            record['error']=repr(exc);page.screenshot(path=out/'failure.png')
            (out/'failure.txt').write_text(page.locator('body').inner_text(),'utf8');raise
        finally:
            save();browser.close()


if __name__=='__main__':
    main()
