"""Drive YAML import, every structured input type, file selection and a scoped real build."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import time
import traceback
import uuid

import yaml
from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'config', 'database', 'evidence', 'scripts'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    engine, evidence = args.engine.resolve(), args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(args.scripts.resolve()))
    from validate_release_workflow import studio
    sys.path.insert(0, str(engine))
    from ecra.scan_store import EvidenceProvider

    document = yaml.safe_load(args.config.read_text('utf-8-sig'))
    origin = Path(document['project']['root'])
    project = evidence/'设置 工程'
    project.mkdir()
    for filename in ('CMakeLists.txt', 'main.c', 'other.c', 'shared.h'):
        shutil.copy2(origin/filename, project/filename)
    nested = project/'构建 输入'
    nested.mkdir()
    toolchain = nested/'cortex-m7.cmake'
    toolchain.write_text('set(CMAKE_SYSTEM_NAME Generic)\nset(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)\n', encoding='utf8')
    database = nested/'compile_commands.json'
    shutil.copy2(args.database.resolve(strict=True), database)
    document['project'].update(root=str(project), name='排除文件与真实访问')
    document['acceptance_note'] = {'retain': '中文与空格'}
    raw = yaml.safe_dump(document, allow_unicode=True, sort_keys=False)
    incoming = evidence/'导入 配置.yaml'
    incoming.write_bytes(raw.encode())
    original = {p.relative_to(project).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in project.rglob('*') if p.is_file()}
    data = engine/'workspace/data-roots'/('form-files-'+uuid.uuid4().hex[:10])
    state = dict(data=str(data), engine=str(engine), passed=False, steps=[], independent_expectation={
        'TUs': ['main.c', 'other.c'], 'absent_private_symbol':'tu::other.c::c:other.c@state',
        'retained_private_symbol':'tu::main.c::c:main.c@state', 'retained_access':['c:@g_counter','c:@F@USART1_IRQHandler','RMW','other.c']})
    def save():
        p=evidence/'receipt.new'
        p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf8')
        p.replace(evidence/'receipt.json')
    def done(msg):
        state['steps'].append(msg)
        save()
    save()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        page=browser.new_page(viewport={'width':1460,'height':900})
        page.set_default_timeout(25000)
        def btn(name, where=None):return (where or page).get_by_role('button', name=name, exact=True)
        def field(name, where=None):return (where or page).get_by_label(name, exact=True)
        def card(kind):
            return page.locator('.option-card').filter(has=page.get_by_text(kind,exact=True))
        def select_card(key,label):
            row=card(key)
            if row.get_attribute('open') is None:row.locator('summary').click()
            activate=btn('设置'+label,row)
            if activate.count():activate.click()
            return field(label,row)
        def path_is(view, path):expect(field('要浏览的绝对目录',view)).to_have_value(str(path))
        def child(view,n):return view.get_by_role('option', name=n, exact=True)
        def back():btn('上一步').click()
        def forward():btn('下一步').click()
        def tab(label):page.get_by_role('tab',name=label,exact=True).click()
        def editor():
            summary=page.locator('details.advanced-yaml:not([open]) > summary')
            if summary.count():summary.click()
            return field('高级完整 YAML')
        def visit(url):
            page.goto(url)
            page.get_by_role('link',name='工程配置',exact=True).click()
        try:
            with studio(engine,data,evidence) as (url,api):
                visit(url)
                expect(field('从现有 YAML 导入')).to_be_enabled()
                expect(page.locator('.activity')).to_have_count(0)
                field('从现有 YAML 导入').set_input_files(incoming)
                expect(page.locator('details.advanced-yaml > summary')).to_be_visible(timeout=30000)
                expect(editor()).to_have_value(raw)
                back();back();back()
                expect(field('固件目录（绝对路径）')).to_have_value(str(project))
                select_card('project.chip','芯片型号').fill('STM32 Cortex-M7 教学')
                select_card('project.native_word_bits','原生字长（位）').fill('32')
                forward()
                field('核心标识').fill('Cortex-M7')
                field('真实构建方式').select_option('database')
                btn('选择编译数据库文件').click()
                dlg=page.get_by_role('dialog',name='选择编译数据库文件')
                child(dlg,nested.name).dblclick();path_is(dlg,nested)
                child(dlg,database.name).click();btn('使用此文件',dlg).click()
                expect(dlg).to_have_count(0)
                expect(field('编译数据库路径')).to_have_value(str(database))
                field('真实构建方式').select_option('cmake');field('目标名称').fill('demo')
                field('构建变体').fill('Debug')
                btn('选择 Toolchain 文件').click()
                dlg=page.get_by_role('dialog',name='选择 Toolchain 文件')
                child(dlg,nested.name).dblclick();path_is(dlg,nested)
                child(dlg,toolchain.name).click();btn('使用此文件',dlg).click()
                expect(dlg).to_have_count(0)
                selected_toolchain=field('Toolchain 文件').input_value()
                assert (project/selected_toolchain).resolve()==toolchain.resolve()
                done('导入完整 YAML 后原文可读；两个不同类型的选取器只列对应实际文件，切换构建方式后 CMake 目标、变体和工具链可编辑。')
                forward();tab('纳入与排除')
                excluded=field('排除文件路径');excluded.fill('main.c\nother.c')
                btn('移除排除文件 main.c').click();expect(excluded).to_have_value('other.c')
                btn('清空文件排除').click();expect(excluded).to_have_value('')
                btn('从工程选择文件').click()
                dlg=page.get_by_role('dialog',name='选择要排除变量的文件')
                child(dlg,nested.name).dblclick();path_is(dlg,nested)
                btn('后退目录',dlg).click();path_is(dlg,project)
                btn('前进目录',dlg).click();path_is(dlg,nested)
                btn('上一级',dlg).click();path_is(dlg,project)
                child(dlg,nested.name).dblclick();path_is(dlg,nested)
                dlg.locator('.directory-location').get_by_role('button',name=project.name,exact=True).click();path_is(dlg,project)
                child(dlg,nested.name).dblclick();path_is(dlg,nested)
                btn('工程根',dlg).click();path_is(dlg,project)
                child(dlg,'main.c').click();child(dlg,'other.c').click()
                expect(btn('添加选中文件（2）',dlg)).to_be_enabled()
                btn('清空勾选',dlg).click();expect(btn('添加选中文件（0）',dlg)).to_be_disabled()
                dlg.get_by_role('navigation',name='常用目录').get_by_role('button',name='工程根目录',exact=True).click();path_is(dlg,project)
                child(dlg,'other.c').click();btn('添加选中文件（1）',dlg).click()
                expect(dlg).to_have_count(0)
                expect(excluded).to_have_value('other.c')
                done('目录前进、后退、上移、面包屑和工程根均抵达原生目录；排除、移除、全部清空、重新勾选得到唯一 other.c。')
                tab('OpenCode复核')
                btn('直接编辑案例库与工程背景').click()
                materials=page.get_by_role('dialog',name='案例库与工程背景')
                expect(materials.get_by_role('button',name='新增案例')).to_be_enabled()
                materials.get_by_role('button',name='关闭',exact=True).click()
                expect(materials).to_have_count(0)
                state['checked_controls']=['F02-App-021']
                tab('解析与范围细节')
                select_card('analysis.auto_contexts','自动识别执行入口').select_option('true')
                flags=select_card('analysis.expected_defines','必须存在的编译宏')
                flags.fill('__arm__\nFLAG_WITH_SPACE')
                btn('恢复默认',card('analysis.expected_defines')).click()
                expect(btn('设置必须存在的编译宏',card('analysis.expected_defines'))).to_be_visible()
                tab('扩展语义')
                spec=next(x for x in api('/profiles/options')['items'] if x['path']=='api_patterns')
                form=select_card('api_patterns',spec['label'])
                form.fill('{');expect(card('api_patterns').get_by_role('alert').last).to_be_visible()
                form.fill(json.dumps(document['api_patterns'],ensure_ascii=False))
                records=select_card('call_edges','补充真实调用边');records.fill('[]')
                forward()
                staged=yaml.safe_load(editor().input_value())
                assert staged['analysis']['exclude_files']==['other.c'] and staged['analysis']['cmake']['target']=='demo'
                assert staged['project']['chip']=='STM32 Cortex-M7 教学' and staged['project']['native_word_bits']==32
                assert staged['analysis']['auto_contexts'] is True and 'expected_defines' not in staged['analysis']
                assert staged['acceptance_note']==document['acceptance_note'] and staged['api_patterns']==document['api_patterns']
                assert staged['call_edges']==[]
                inventory=page.locator('details.configuration-inventory');inventory.locator('summary').click()
                expect(inventory).to_contain_text('analysis.exclude_files')
                btn('检查配置与工具路径').click()
                detail=page.locator('details.profile-check')
                if detail.get_attribute('open') is None:detail.locator('summary').click()
                expect(detail).to_contain_text(str(project));expect(detail).to_contain_text(str(data))
                with page.expect_response(lambda r: r.url.endswith('/api/profiles') and r.request.method=='GET') as refreshed:
                    with page.expect_response(lambda r: r.url.endswith('/api/profiles') and r.request.method=='POST') as saved:
                        btn('保存独立配置').click()
                assert saved.value.ok and refreshed.value.ok
                saved_id=saved.value.json()['id']
                assert saved_id in {item['id'] for item in refreshed.value.json()['items']}
                expect(page.get_by_role('status').filter(has_text='配置已保存')).to_be_visible()
                persisted=next((data/'projects').glob('*/profiles/*.yaml'))
                assert yaml.safe_load(persisted.read_text('utf-8'))==staged
                state['profile']=str(persisted);state['profile_sha256']=hashlib.sha256(persisted.read_bytes()).hexdigest()
                page.screenshot(path=evidence/'saved-fields.png')
                done('文本、整数、布尔、逐行列表、对象、对象数组和恢复默认全部走表单；无效 JSON 就地修正，未识别的旧字段逐值保留。')
                btn('开始此配置扫描').click()
                start=time.monotonic()
                while time.monotonic()-start < 700:
                    items=api('/tasks')['items']
                    failed=[x for x in items if x['state'] in ('FAILED','CANCELLED','TECH_FAILED','INTERRUPTED')]
                    if failed:raise RuntimeError(str(failed))
                    if any(x['mode']=='scan' and x['state']=='COMPLETE' for x in items):break
                    page.wait_for_timeout(700)
                else:raise TimeoutError('Native scan did not complete during this test')
                scan=next((data/'scans').glob('*/manifest.json')).parent
                provider=EvidenceProvider(scan/'scan.db')
                rows=provider.symbols(limit=200)['items'];ids={v['symbol_id'] for v in rows}
                assert state['independent_expectation']['retained_private_symbol'] in ids and state['independent_expectation']['absent_private_symbol'] not in ids
                relation=provider.records('accesses',symbol_id='c:@g_counter')['items']
                assert any(q['function_id']=='c:@F@USART1_IRQHandler' and q['summary']['file']=='other.c' and q['summary']['access_kind']=='RMW' for q in relation)
                units=provider.load('facts',('translation_units',))
                assert sorted(u['source_file'] for u in units)==['main.c','other.c'] and all(q['parse_status']=='PARSED' for q in units)
                state.update(scan=scan.name,variable_count=len(rows),source_files=[q['source_file'] for q in units],native_seconds=round(time.monotonic()-start,1))
                done('真实扫描仍解析两个 TU，排除文件的私有 state 离开变量清单，另一个同名 state 及 USART1 对 g_counter 的 RMW 原位保留。')
            with studio(engine,data,evidence) as (url,api):
                visit(url);btn('排除文件与真实访问 · 打开完整 YAML').click()
                assert yaml.safe_load(editor().input_value())==staged
                assert hashlib.sha256(persisted.read_bytes()).hexdigest()==state['profile_sha256']
                assert {p.relative_to(project).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in project.rglob('*') if p.is_file()}==original
                state['passed']=True
                done('关闭工具再打开，保存的 YAML 和原固件每个文件的 SHA-256 一致。')
        except BaseException:
            state['error']=traceback.format_exc();save()
            if not page.is_closed():page.screenshot(path=evidence/'failure.png')
            raise
        finally:browser.close()


if __name__=='__main__':
    main()
