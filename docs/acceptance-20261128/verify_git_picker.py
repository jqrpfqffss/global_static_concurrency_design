"""Exercise the Studio Git version picker against actual refs, staged and working tree inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid
from urllib.parse import urlsplit

import yaml
from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('engine', 'firmware', 'project', 'evidence', 'scripts'):
        parser.add_argument('--'+field, required=True, type=Path)
    args = parser.parse_args()
    engine, firmware, project, evidence, scripts = [getattr(args, k).resolve() for k in ('engine','firmware','project','evidence','scripts')]
    sys.path.insert(0,str(scripts))
    from validate_release_workflow import check_and_save_profile, studio
    evidence.mkdir(parents=True, exist_ok=False)
    shutil.copytree(firmware, project, ignore=shutil.ignore_patterns('.git','workspace'))
    git = engine/'tools/git/cmd/git.exe'
    if not git.exists():
        git=Path(shutil.which('git.exe'))
    env=dict(os.environ,GIT_CONFIG_GLOBAL='NUL',GIT_CONFIG_NOSYSTEM='1',GIT_OPTIONAL_LOCKS='0')
    for name in list(env):
        if name.startswith('GIT_CONFIG_') and name not in ('GIT_CONFIG_GLOBAL','GIT_CONFIG_NOSYSTEM'):
            env.pop(name)
    def call(*args,stdin=None):
        result = subprocess.run([git,'-C',project,*args], env=env,
                                input=stdin.encode('utf-8') if stdin is not None else None, capture_output=True)
        if result.returncode:
            raise RuntimeError(result.stderr.decode('utf-8', errors='replace'))
        return result.stdout.decode('utf-8').strip()
    call('init','-b','primary');call('config','user.name','ECRA acceptance');call('config','user.email','qa@example.invalid')
    call('config','core.autocrlf','false');call('add','.');call('commit','-qm','Original compiler inputs')
    base=call('rev-parse','HEAD');call('tag','accepted-base')
    marker=project/'version.txt';marker.write_text('version two\n','utf8');call('add',marker.name);call('commit','-qm','Current compiler inputs')
    head=call('rev-parse','HEAD')
    call('update-ref','--stdin',stdin=''.join(f'update refs/heads/fixture/{i:03} {head}\n' for i in range(63)))
    marker.write_text('index\n','utf8');call('add',marker.name);marker.write_text('working bytes\n','utf8')
    (project/'未跟踪文件.txt').write_text('not staged','utf8')
    def raw():
        return {p.relative_to(project).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in project.rglob('*') if p.is_file()}
    initial=raw();data=engine/'workspace/data-roots'/('versions-'+uuid.uuid4().hex[:8])
    proof=dict(engine=str(engine),project=str(project),data=str(data),base=base,head=head,tests=[],passed=False)
    def note(message):
        proof['tests'].append(message)
        (evidence/'receipt.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf8')
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome');page=browser.new_page(viewport={'width':1366,'height':768})
        def button(name):return page.get_by_role('button',name=name,exact=True)
        def input_(name):return page.get_by_label(name,exact=True)
        with studio(engine,data,evidence) as (url,_):
            page.goto(url);button('新建工程').click()
            input_('工程名称').fill('真实 Git 版本');input_('固件目录（绝对路径）').fill(str(project));button('下一步').click()
            input_('真实构建方式').select_option('cmake');button('下一步').click()
            page.get_by_role('tab',name='版本对比',exact=True).click()
            pick=page.get_by_role('region',name='Git 版本选择',exact=True)
            button('读取并核对本地 Git 版本').click()
            expect(pick).to_contain_text(head)
            expect(pick).to_contain_text('已暂存 1 · 工作区修改 1 · 未跟踪 1 · 冲突 0')
            options=input_('选择当前分支或标签').locator('option')
            first=options.all_text_contents();button('下一批版本').click()
            expect(pick).to_contain_text('本页 15 项')
            assert first!=options.all_text_contents()
            button('上一批版本').click();expect(pick).to_contain_text('本页 50 项')
            assert options.all_text_contents()==first
            note('65 个真实引用分两页，实际暂存、工作区和未跟踪计数与原仓库相同；可以前后翻页')
            base_input=input_('Diff 基准 ref（空表示全量）')
            current_input=input_('当前 ref')
            toggle=input_('全量扫描纳入当前工作区未提交输入')
            toggle.check();base_input.fill('accepted-base');expect(button('取消纳入未提交输入')).to_be_visible()
            button('取消纳入未提交输入').click();expect(button('取消纳入未提交输入')).to_have_count(0)
            search=input_('筛选分支或标签');search.fill('accepted-base');button('检索版本').click()
            expect(pick).to_contain_text('匹配 1 个真实引用');input_('选择基准分支或标签').select_option('refs/tags/accepted-base')
            search.fill('fixture/062');search.press('Enter');expect(pick).to_contain_text('本页 1 项')
            expect(options.filter(has_text='fixture/062')).to_have_count(1)
            input_('选择当前分支或标签').select_option('refs/heads/fixture/062')
            button('读取并核对本地 Git 版本').click()
            expect(pick).to_contain_text('基准提交：'+base);expect(pick).to_contain_text('当前提交：'+head)
            def check_typed_ref(ref):
                current_input.fill(ref)
                def is_preview(response):
                    return (response.request.method == 'POST' and
                            urlsplit(response.url).path == '/api/profiles/git-versions' and
                            response.request.post_data_json.get('current_ref') == ref)
                with page.expect_response(is_preview, timeout=60000) as response:
                    button('读取并核对本地 Git 版本').click()
                return response.value
            bad = check_typed_ref('missing-acceptance-ref')
            assert 400 <= bad.status < 500, bad.status
            proof['invalid_ref_status'] = bad.status
            expect(pick.get_by_role('alert')).to_contain_text(re.compile('提交|引用|Git'))
            expect(pick).not_to_contain_text('基准提交：'+base)
            assert check_typed_ref('refs/heads/fixture/062').ok
            expect(pick).to_contain_text('当前提交：'+head)
            page.screenshot(path=evidence/'01-real-refs.png');note('工作区与 Diff 冲突可原地取消；手填失效引用会清除过期 SHA，原位修正后显示真实两端身份')
            button('下一步').click();page.locator('.advanced-yaml > summary').click()
            text=input_('高级完整 YAML');cfg=yaml.safe_load(text.input_value())
            selected=cfg['analysis']['git_diff']
            assert selected['base_ref']=='refs/tags/accepted-base' and selected['current_ref']=='refs/heads/fixture/062' and not selected.get('include_uncommitted')
            proof['profile_operation']=check_and_save_profile(page)
            y=next((data/'projects').glob('*/profiles/*.yaml'))
            assert yaml.safe_load(y.read_bytes())['analysis']['git_diff']==selected
            proof['profile']=str(y);proof['profile_sha256']=hashlib.sha256(y.read_bytes()).hexdigest()
        with studio(engine,data,evidence) as (url,_):
            page.goto(url);page.get_by_role('link',name='工程配置',exact=True).click()
            page.get_by_role('button',name=re.compile('真实 Git 版本.*打开完整 YAML')).click()
            assert yaml.safe_load(input_('高级完整 YAML').input_value())['analysis']['git_diff']==selected
            assert raw()==initial
            page.screenshot(path=evidence/'02-profile-reopen.png')
            proof['passed']=True;note('正式配置已落盘；关闭服务后从已保存配置重开，所选双引用、Git 和固件的全部原始字节不变')
        browser.close()


if __name__=='__main__':
    main()
