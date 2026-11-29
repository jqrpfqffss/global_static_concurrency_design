"""Real Chrome fault injection: missing CMake/Ninja/Git in private tool roots.

Uses one private copy of the specified engine and the complete Portable dependencies.
Moves the single selected executable out of the private copy for each case and restores it afterwards.
Neither an installed package nor original firmware is edited. Not G8 clean-PC QA.
"""
import argparse
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request

TOOL=Path(__file__).resolve().parents[1];sys.path.insert(0,str(TOOL))
from ecra.report_package import sha256
from ecra.config import read_yaml,configured_project_root
from ecra.workspace import no_links
from ecra.portable import cmake_distribution


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ['config','tool-bundle','work','evidence']:parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--engine-python', type=Path, default=Path(sys.executable))
    parser.add_argument('--asset-bundle', type=Path, help='向源码实测提供完整的已验收 Portable 依赖；默认使用 --tool-bundle。')
    parser.add_argument('--cmake-distribution', type=Path, help=argparse.SUPPRESS)
    args=parser.parse_args()
    root=configured_project_root(args.config).resolve(strict=True)
    bundle=args.tool_bundle.resolve(strict=True)
    work_parent=args.work.resolve()
    # The probe copies application inputs and intentionally removes dependencies.
    # Give these mutable fixtures a private destination even when the user's folder has other content.
    assets=(args.asset_bundle or bundle).resolve(strict=True)
    copied_inputs=[root, bundle/'ecra', bundle/'config', assets/'runtime', assets/'tools']
    if args.cmake_distribution and args.cmake_distribution.resolve()!=assets/'tools/cmake':
        parser.error('请使用 --asset-bundle 指向一套完整的 Portable，以便仅隔离一个实际依赖。')
    if any(work_parent.is_relative_to(source) for source in copied_inputs):
        parser.error(f'临时故障测试会复制源码或写入构建文件。{work_parent} 位于本次读取的输入目录中。'
                     '请通过 --work 选择单独的临时工作位置，--evidence 可单独指定。')
    def new_destination(value,prefix,option):
        location=value.resolve()
        try:
            location.mkdir(parents=True,exist_ok=False)
            return location
        except FileExistsError:
            if not location.is_dir():
                parser.error(f'{option} 无法在 {location} 创建记录，该路径已是文件。请选择可写的目录重试。')
            try:
                return Path(tempfile.mkdtemp(prefix=prefix,dir=location))
            except OSError as exc:
                parser.error(f'{option} 无法在 {location} 建立本次专用目录，{exc}。请选择可写位置重试。')
        except OSError as exc:
            parser.error(f'{option} 无法创建 {location}，{exc}。可通过同一参数修改位置后重试。')
    # A new evidence directory can be expressly selected inside the project. Exclude
    # only its owned contents from the change audit, which still covers every original sibling.
    work=no_links(new_destination(work_parent,'ECRA-tools-','--work'))
    output=no_links(new_destination(args.evidence,'ECRA-evidence-','--evidence'))
    def firmware_state():
        return {p:(sha256(p),p.stat().st_mtime_ns) for p in root.rglob('*')
                if p.is_file() and not p.is_relative_to(output)}
    before=firmware_state()
    runtime=args.engine_python.resolve(strict=True)
    receipt=dict(engine=str(bundle),work=str(work),output=str(output),runtime=str(runtime),runtime_sha256=sha256(runtime),
                 assets=str(assets),passed=False,scope=__doc__,tests=[],page_errors=[],external_requests=[],screenshots=[])
    tools=work/'private-ECRA'
    def clone_binary(source,destination):
        # Both directory entries own the same immutable bytes. Never edit a linked file.
        try:
            os.link(source,destination)
            return destination
        except OSError:
            return shutil.copy2(source,destination)
    def copy_probe():
        tools.mkdir()
        for relative in ('ecra','config'):
            shutil.copytree(bundle/relative,tools/relative)
        for relative in ('tools','runtime'):
            shutil.copytree(assets/relative,tools/relative,copy_function=clone_binary)
        shutil.copy2(assets/'portable-lock.json',tools/'portable-lock.json')
        assert (tools/'runtime/python.exe').is_file()
        return {'cmake':cmake_distribution(tools)/'bin/cmake.exe','ninja':tools/'tools/ninja/ninja.exe',
                'git':tools/'tools/git/cmd/git.exe'}
    from playwright.sync_api import sync_playwright,expect
    try:
        entries=copy_probe()
        if runtime==(assets/'runtime/python.exe').resolve():
            runtime=tools/'runtime/python.exe'
        receipt.update(actual_interpreter=str(runtime),actual_runtime_sha256=sha256(runtime),
                       selected_executables={k:str(v) for k,v in entries.items()})
        original={name:sha256(path) for name,path in entries.items()}
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(channel='chrome',headless=True)
            for kind,field in [('cmake','analysis.cmake'),('ninja','analysis.cmake.generator'),('git','analysis.git_diff')]:
                case=work/kind;case.mkdir()
                data=tools/'workspace/data-roots'/kind
                missing=entries[kind];parked=case/missing.name
                assert all(sha256(v)==original[k] for k,v in entries.items())
                cfg=read_yaml(args.config);cfg['analysis']['output']=dict(location='user')
                if kind!='git':
                    cfg['analysis'].pop('compile_database',None);cfg['analysis']['cmake']=dict(generator='Ninja',build=True,location='workspace')
                else:cfg['analysis']['git_diff']=dict(enabled=True,base_ref='HEAD^',current_ref='HEAD',include_uncommitted=False)
                session=data/'work/session.json';log=(case/'server.log').open('wb')
                env=dict(os.environ,ECRA_PORTABLE_ROOT=str(tools),PYTHONIOENCODING='utf-8')
                # An embedded runtime has an isolated ._pth. Explicitly launch this private copy so the intentionally missing assets are actually tested.
                launch="import os,runpy,sys;sys.path.insert(0,os.getcwd());runpy.run_module('ecra.studio',run_name='__main__')"
                missing.rename(parked)
                server=None
                context=None
                try:
                    server=subprocess.Popen([str(runtime),'-B','-X','utf8','-c',launch,'--no-browser','--data-root',str(data),
                                             '--session-file',str(session)],cwd=tools,env=env,stdout=log,stderr=subprocess.STDOUT,
                                            creationflags=subprocess.CREATE_NO_WINDOW)
                    deadline=time.monotonic()+45
                    while not session.exists():
                        if server.poll() is not None or time.monotonic()>deadline:raise RuntimeError('Fault-injection Studio did not start')
                        time.sleep(.1)
                    info=json.loads(session.read_text('utf-8'));base='http://'+info['authority']
                    while True:
                        try:urllib.request.urlopen(urllib.request.Request(base+'/api/bootstrap',headers={'x-ecra-session':info['token']}),timeout=1).close();break
                        except OSError:
                            if time.monotonic()>deadline:raise
                            time.sleep(.1)
                    context=browser.new_context(viewport=dict(width=1366,height=768),record_video_dir=str(output/(kind+'-video')))
                    context.tracing.start(screenshots=True,snapshots=True,sources=True);page=context.new_page()
                    page.on('pageerror',lambda e:receipt['page_errors'].append(str(e)))
                    page.on('request',lambda r:receipt['external_requests'].append(r.url) if not r.url.startswith(base) else None)
                    page.goto(info['url']);page.get_by_role('link',name='工程配置',exact=True).click()
                    page.get_by_label('工程名称',exact=True).fill('缺工具故障验收');page.get_by_label('固件目录（绝对路径）',exact=True).fill(str(root))
                    for _ in range(3):page.get_by_role('button',name='下一步',exact=True).click()
                    page.locator('details.advanced-yaml > summary').click()
                    page.get_by_label('高级完整 YAML',exact=True).fill(json.dumps(cfg,ensure_ascii=False))
                    page.get_by_role('button',name='检查配置与工具路径',exact=True).click();expect(page.get_by_role('button',name='保存独立配置',exact=True)).to_be_enabled()
                    page.get_by_role('button',name='保存独立配置',exact=True).click()
                    panel=page.get_by_role('region',name='真实构建预检查')
                    panel.get_by_role('button',name='检查真实构建',exact=True).click()
                    alert=panel.get_by_role('alert').filter(has_text='检查未通过');expect(alert).to_be_visible(timeout=60000)
                    expect(alert).to_contain_text(field)
                    expect(alert).to_contain_text(re.compile(re.escape(kind),re.I))
                    expect(alert).to_contain_text(re.compile('修复|修正配置|重新保存|完整 ZIP'))
                    # A user may correct the input and run the one-click
                    # preflight again. A failed check cannot publish a scan.
                    expect(page.get_by_role('button',name='开始此配置扫描',exact=True)).to_be_enabled()
                    assert not list((data/'scans').glob('*/scan.db'))
                    path=output/(kind+'-missing.png');page.screenshot(path=str(path),full_page=True);receipt['screenshots'].append(str(path))
                    receipt['tests'].append(dict(name='actual_missing_'+kind+'_blocks_before_native_data',status='PASS',required_field=field,asset_root=str(tools),missing=str(missing),sha256=original[kind],other_entries_present=all(v.is_file() for k,v in entries.items() if k!=kind)))
                    print('PASS missing '+kind,flush=True)
                finally:
                    if context:context.tracing.stop(path=str(output/(kind+'-trace.zip')));context.close()
                    try:
                        if server is not None:
                            server.terminate();server.wait(timeout=30)
                    finally:
                        log.close()
                        parked.rename(missing)
                        assert sha256(missing)==original[kind]

            browser.close()
        assert before==firmware_state()
        assert not receipt['page_errors'] and not receipt['external_requests']
        receipt.update(passed=True,original_files_unchanged=len(before))
    except BaseException:
        receipt['error']=traceback.format_exc();raise
    finally:
        (output/'acceptance.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),'utf-8')
        print(json.dumps(dict(passed=receipt['passed'],tests=len(receipt['tests']),evidence=str(output)),ensure_ascii=False))


if __name__=='__main__':main()
