"""Build two Cortex-M firmware images and verify their shared address through the real Studio merge wizard."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
import uuid

from playwright.sync_api import expect, sync_playwright
from validate_release_workflow import studio


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('engine', 'firmware', 'evidence'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    engine, project, evidence = [p.resolve() for p in (args.engine, args.firmware, args.evidence)]
    evidence.mkdir(parents=True, exist_ok=False)
    project.mkdir(parents=True, exist_ok=False)
    data = engine / 'workspace/data-roots' / ('linked-cores-' + uuid.uuid4().hex[:9])
    source = """#include <stdint.h>
__attribute__((section(".shared"))) volatile uint32_t shared_word;
#if defined(BUILD_CM7)
static uint32_t last_cm7;
#else
static uint32_t last_cm4;
#endif
void TIM2_IRQHandler(void) { shared_word++; }
int main(void) {
#if defined(BUILD_CM7)
    last_cm7 = shared_word; shared_word = last_cm7 + 1;
#else
    last_cm4 = shared_word; shared_word = last_cm4 + 2;
#endif
    for (;;) {}
}
"""
    link_script = """ENTRY(main)
SECTIONS {
 .text 0x08000000 : { *(.text*) *(.rodata*) }
 .shared 0x38000000 (NOLOAD) : { KEEP(*(.shared)) }
 .bss 0x24000000 (NOLOAD) : { *(.bss*) *(COMMON) }
}
"""
    definition = """cmake_minimum_required(VERSION 3.18)
project(ecra_linked_cores C)
if(ECRA_CPU STREQUAL "CM7")
  set(cpu cortex-m7)
elseif(ECRA_CPU STREQUAL "CM4")
  set(cpu cortex-m4)
else()
  message(FATAL_ERROR "Select CM7 or CM4")
endif()
add_executable(${ECRA_CPU}.elf main.c)
target_compile_definitions(${ECRA_CPU}.elf PRIVATE BUILD_${ECRA_CPU})
target_compile_options(${ECRA_CPU}.elf PRIVATE -mcpu=${cpu} -mthumb -ffreestanding)
target_link_options(${ECRA_CPU}.elf PRIVATE -mcpu=${cpu} -mthumb -nostdlib "-T${CMAKE_CURRENT_SOURCE_DIR}/image.ld")
"""
    for name, content in [('main.c', source), ('image.ld', link_script), ('CMakeLists.txt', definition)]:
        (project / name).write_text(content, 'utf8')
    original = {p.name: digest(p) for p in project.iterdir()}
    result = dict(passed=False, data=str(data), engine=str(engine), firmware=str(project), steps=[], inputs=[],
                  expected={'id':'shared:0x38000000:4', 'bytes':4, 'address':'0x38000000', 'cores':['CM7', 'CM4'],
                  'private_variables':['last_cm7','last_cm4'], 'physical_board':False})
    def save(step=None):
        if step:
            result['steps'].append(step)
        (evidence / 'receipt.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), 'utf8')
    save()
    sys.path.insert(0, str(engine))
    from ecra.multicore import elf_objects
    from ecra.scan_store import EvidenceProvider
    runtime = engine / 'runtime/python.exe'
    environment = dict(os.environ)
    if runtime.exists():
        environment['PATH'] = os.pathsep.join([os.environ['SystemRoot'] + '/System32', os.environ['SystemRoot']])
    else:
        runtime = Path(sys.executable)
    try:
        inputs = []
        for core, cpu in [('CM7', 'Cortex-M7'), ('CM4', 'Cortex-M4')]:
            cfg = dict(version=1, project=dict(root=str(project), name='共享 SRAM 验收工程', chip='STM32H745', core=cpu,
                       native_word_bits=32, nvic_priority_bits=4),
                       analysis=dict(compile_database='auto', cmake=dict(generator='Ninja', target=core+'.elf', build=True,
                                     args=['-DCMAKE_SYSTEM_NAME=Generic','-DCMAKE_TRY_COMPILE_TARGET_TYPE=STATIC_LIBRARY',
                                           '-DCMAKE_C_COMPILER=arm-none-eabi-gcc','-DECRA_CPU='+core])),
                       contexts=[dict(id='main',kind='MAIN',functions=['main']),dict(id='irq',kind='ISR',functions=['TIM2_IRQHandler'])],
                       review=dict(enabled=False, prepare_packets=False))
            config = evidence / (core + '.json')
            config.write_text(json.dumps(cfg,ensure_ascii=False,indent=2), 'utf8')
            before = set((data / 'scans').glob('*/manifest.json'))
            argv = list(map(str, [runtime, '-B', engine/'run_ecra.py', 'run', '--config', config, '--project', project,
                                   '--data-root', data, '--no-review']))
            with (evidence / (core + '.log')).open('xb') as log:
                rc = subprocess.run(argv, cwd=evidence, env=environment, stdout=log, stderr=subprocess.STDOUT).returncode
            new = set((data/'scans').glob('*/manifest.json')) - before
            assert rc in (0,1,2) and len(new)==1, (core, rc, new)
            scan = new.pop().parent
            provider = EvidenceProvider(scan/'scan.db')
            provider.validate(deep=True)
            facts = provider.load('facts')
            actual = {v['name'] for v in facts['variables']}
            assert {'shared_word','last_'+core.lower()} <= actual and len(facts['translation_units'])==1
            images = [p for p in (data/'projects').rglob(core+'.elf') if p.is_file()]
            assert images and len({digest(p) for p in images})==1, images
            elf = images[0]
            shared = [s for s in elf_objects(elf) if s['name']=='shared_word']
            assert len(shared)==1 and shared[0]['address']==0x38000000 and shared[0]['size']==4
            inputs.append((core,scan,elf))
            result['inputs'].append(dict(core=core,sha256=digest(elf),elf=str(elf),scan=scan.name,static=digest(scan/'scan.db'),
                                         objects=sorted(actual),exit=rc,command=argv))
            save(cpu+' 已真实链接并扫描，ELF 符号地址和变量集合符合预期')
        with studio(engine,data,evidence) as (url, api), sync_playwright() as pw:
            browser = pw.chromium.launch(channel='chrome')
            page = browser.new_page(viewport={'width':1440,'height':900},accept_downloads=True)
            page.goto(url)
            page.get_by_role('link',name='数据与共享',exact=True).click()
            page.get_by_role('button',name='合并已有多核结果',exact=True).click()
            expect(page.get_by_role('tab',name='多核合并',exact=True)).to_have_attribute('aria-selected','true')
            panel=page.get_by_role('region',name='多核已有结果合并')
            if not panel.get_by_label('核心别名 1').is_visible():
                panel.get_by_role('button',name='选择多核输入').click()
            panel.get_by_role('button',name='添加核心输入',exact=True).click()
            extra=panel.get_by_role('group',name='核心输入 3',exact=True)
            extra.get_by_label('核心别名 3').fill('temporary draft')
            extra.get_by_role('button',name='移除此核心输入',exact=True).click()
            expect(panel.locator('.multicore-input')).to_have_count(2)
            for index,(core,scan,elf) in enumerate(inputs,1):
                panel.get_by_label('核心别名 '+str(index),exact=True).fill(core)
                panel.get_by_label('多核扫描 '+str(index),exact=True).select_option(scan.name)
                panel.get_by_label('多核ELF '+str(index),exact=True).set_input_files(elf)
                expect(panel.get_by_text('已上传：'+elf.name,exact=True)).to_be_visible(timeout=60000)
            advance=panel.get_by_role('button',name='下一步：共享区域')
            advance.click()
            panel.get_by_role('button',name='添加共享区域').click()
            extra_region=panel.locator('.multicore-region').nth(1)
            extra_region.get_by_label('共享RAM起始地址 2').fill('0x39000000')
            extra_region.get_by_role('button',name='移除此区域').click()
            expect(panel.locator('.multicore-region')).to_have_count(1)
            panel.get_by_role('button',name='返回核心输入').click()
            for index,(core,scan,elf) in enumerate(inputs,1):
                expect(panel.get_by_label('多核扫描 '+str(index),exact=True)).to_have_value(scan.name)
                expect(panel.get_by_text('已上传：'+elf.name,exact=True)).to_be_visible()
            advance.click()
            panel.get_by_role('button',name='检查多核输入').click()
            expect(panel.get_by_role('alert')).to_contain_text('共享RAM')
            panel.get_by_label('共享RAM起始地址 1',exact=True).fill('0x38000000')
            panel.get_by_label('共享RAM长度 1',exact=True).fill('0x10000')
            panel.get_by_label('多核资源预设',exact=True).select_option('low')
            panel.get_by_role('button',name='检查多核输入').click()
            plan=panel.get_by_role('region',name='多核输入检查计划')
            for _,scan,_ in inputs:
                expect(plan).to_contain_text(scan.name,timeout=120000)
            plan.get_by_text('查看归档配置来源指纹',exact=True).click()
            for supplied in result['inputs']:
                expect(plan).to_contain_text('ELF SHA-256 '+supplied['sha256'])
            panel.get_by_role('button',name='返回共享区域').click()
            expect(panel.get_by_label('共享RAM起始地址 1',exact=True)).to_have_value('0x38000000')
            expect(panel.get_by_label('共享RAM长度 1',exact=True)).to_have_value('0x10000')
            panel.get_by_role('button',name='检查多核输入').click()
            expect(plan).to_contain_text(inputs[0][1].name)
            result['checked_controls']=['F07-App-053','F07-MulticoreCenter-005','F07-MulticoreCenter-006','F07-MulticoreCenter-011','F07-MulticoreCenter-012','F07-MulticoreCenter-014','F07-MulticoreCenter-016','F07-MulticoreCenter-017']
            page.screenshot(path=evidence/'01-bound-inputs.png')
            panel.get_by_role('button',name='开始派生合并').click()
            expect(page.get_by_role('heading',name='扫描任务中心')).to_be_visible(timeout=30000)
            deadline=time.monotonic()+180
            while time.monotonic()<deadline:
                tasks=[t for t in api('/tasks')['items'] if t['mode']=='multicore']
                if len(tasks)==1 and tasks[0]['state'] not in {'RUNNING','STOP_REQUESTED'}:
                    break
                page.wait_for_timeout(250)
            assert len(tasks)==1 and tasks[0]['state']=='COMPLETE' and tasks[0]['published'],tasks
            task=tasks[0]
            merged=data/'scans'/task['scan_id']
            provider=EvidenceProvider(merged/'scan.db')
            provider.validate(deep=True)
            merged_facts=provider.load('facts')
            linked=[r for r in merged_facts['linked_objects'] if r['combined_symbol_id']=='shared:0x38000000:4']
            assert {r['variant'] for r in linked}=={'CM7','CM4'}
            private={v['symbol_id'] for v in merged_facts['variables'] if v['name'].startswith('last_cm')}
            assert len(private)==2 and all(v.startswith(('CM7::','CM4::')) for v in private)
            report=provider.load('report')
            assert any(r['symbol_id']=='shared:0x38000000:4' and 'GS-CROSS-CORE' in r['rules'] for r in report['findings'])
            result.update(derived=merged.name, shared_evidence=linked, distinct_private=sorted(private),static_sha256=digest(merged/'scan.db'))
            save('界面绑定两份原生扫描及各自 ELF，归档将共享地址合并并保留两项私有身份与跨核风险')
            page.get_by_role('button',name='打开扫描结果').click()
            page.get_by_role('link',name='变量与风险',exact=True).click()
            page.get_by_label('查找变量、文件或规范身份').fill('shared_word')
            page.get_by_role('button',name='搜索',exact=True).click()
            page.locator('.symbol').filter(has_text='shared_word').first.click()
            expect(page.locator('.detail-heading h2')).to_contain_text('shared_word')
            page.screenshot(path=evidence/'02-derived-detail.png')
            browser.close()
        with studio(engine,data,evidence) as (_,api):
            rows={r['scan_id'] for r in api('/scans')['items']}
            assert {result['derived'],*(s.name for _,s,_ in inputs)} <= rows
            assert all(digest(s/'scan.db')==item['static'] for (_,s,_),item in zip(inputs,result['inputs']))
            assert {p.name:digest(p) for p in project.iterdir()}==original
        result['passed']=True
        save('重开后派生批次和两个原批次仍可读取；原数据库、固件和链接脚本字节保持一致')
    except BaseException:
        result['error']=traceback.format_exc()
        save()
        raise


if __name__ == '__main__':
    main()
