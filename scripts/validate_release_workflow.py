"""Operate a real Windows Studio release through its launcher and Chromium.

Run with development Python. The target's ECRA.cmd selects its own runtime.
Each invocation creates its own data root and never opens a user's project.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
import traceback
import urllib.request
import uuid
import zipfile

import psutil
import yaml
from playwright.sync_api import sync_playwright, expect


@contextmanager
def studio(engine, data, evidence):
    session = data / 'work' / 'session.json'
    log = evidence / ('launcher-' + uuid.uuid4().hex[:8] + '.log')
    argv = [engine / 'ECRA.cmd', '--no-browser', '--data-root', data, '--session-file', session]
    command = subprocess.list2cmdline([str(p) for p in argv])
    env = dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONHASHSEED='0')
    if (engine / 'runtime/python.exe').is_file():
        windows = Path(os.environ['SystemRoot'])
        env['PATH'] = os.pathsep.join(map(str, (windows / 'System32', windows)))
    with log.open('xb') as stream:
        process = subprocess.Popen(f'cmd.exe /d /s /c "{command}"', cwd=evidence, env=env,
                                   stdout=stream, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and process.poll() is None:
                if session.is_file():
                    info = json.loads(session.read_text('utf-8'))
                    def api(path):
                        req = urllib.request.Request('http://' + info['authority'] + '/api' + path,
                                                     headers={'X-ECRA-Session': info['token']})
                        with urllib.request.urlopen(req, timeout=15) as res:
                            return json.load(res)
                    try:
                        api('/bootstrap')
                    except OSError:
                        time.sleep(.2)
                        continue
                    yield info['url'], api
                    return
                time.sleep(.2)
            raise RuntimeError(f'Studio startup failed. See {log}')
        finally:
            if process.poll() is None:
                children = psutil.Process(process.pid).children(recursive=True)
                for child in reversed(children):
                    try:
                        child.terminate()
                    except psutil.NoSuchProcess:
                        pass
                psutil.wait_procs(children, timeout=5)
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=10)
            session.unlink(missing_ok=True)


def run(args):
    engine, evidence = args.engine.resolve(), args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    data = engine / 'workspace/data-roots' / ('ui-' + uuid.uuid4().hex[:10])
    cfg = yaml.safe_load(args.config.read_text('utf-8-sig'))
    result = dict(engine=str(engine), data=str(data), config=str(args.config.resolve()), steps=[], page_errors=[])
    def save():
        (evidence / 'receipt.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), 'utf-8')
    def passed(step):
        result['steps'].append(step)
        save()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        context = browser.new_context(viewport=dict(width=1440, height=900), accept_downloads=True)
        page = context.new_page()
        page.set_default_timeout(20000)
        page.on('pageerror', lambda exc: result['page_errors'].append(str(exc)))
        def button(name):
            return page.get_by_role('button', name=name, exact=True)
        def nav(name):
            page.get_by_role('link', name=name, exact=True).click()
        def capture(name):
            page.screenshot(path=evidence / (name + '.png'))
            (evidence / (name + '.txt')).write_text(page.locator('body').inner_text(), 'utf-8')
        try:
            with studio(engine, data, evidence) as (url, api):
                page.goto(url)
                button('新建工程').click()
                page.get_by_label('工程名称', exact=True).fill('验收固件')
                page.get_by_label('固件目录（绝对路径）', exact=True).fill(cfg['project']['root'])
                button('下一步').click()
                page.get_by_label('真实构建方式', exact=True).select_option('cmake')
                button('下一步').click()
                button('下一步').click()
                page.locator('.advanced-yaml > summary').click()
                page.get_by_label('高级完整 YAML', exact=True).fill(json.dumps(cfg, ensure_ascii=False, indent=2))
                button('检查配置与工具路径').click()
                button('保存独立配置').click()
                expect(page.locator('.activity')).to_have_count(0)
                capture('01-saved-profile')
                passed('wizard_saved_config')
                started = time.monotonic()
                button('开始此配置扫描').click()
                deadline = started + args.timeout
                while time.monotonic() < deadline:
                    tasks = api('/tasks')['items']
                    if tasks and 'first_feedback_seconds' not in result:
                        result['first_feedback_seconds'] = time.monotonic() - started
                    failed = [t for t in tasks if t['state'] in ('FAILED', 'TECH_FAILED', 'CANCELLED')]
                    if failed:
                        raise RuntimeError('Studio task failed: ' + str(failed))
                    scans = [t for t in tasks if t['mode'] == 'scan' and t['state'] == 'COMPLETE']
                    if scans:
                        break
                    page.wait_for_timeout(500)
                else:
                    raise TimeoutError(f'No complete scan in {args.timeout}s: {tasks}')
                scan_id = scans[0]['scan_id']
                result.update(scan_id=scan_id, tasks=tasks, scan_seconds=time.monotonic() - started)
                db = data / 'scans' / scan_id / 'scan.db'
                assert db.is_file()
                capture('02-complete-task')
                passed('ui_scan_completed_and_published')
                nav('历史与对比')
                page.get_by_role('button', name='打开结果', exact=True).first.click()
                nav('变量与风险')
                page.get_by_label('查找变量、文件或规范身份', exact=True).fill(args.symbol)
                button('搜索').click()
                row = page.locator('.symbol').filter(has_text=args.symbol).first
                row.click()
                expect(page.locator('.detail-heading h2')).to_have_text(args.symbol)
                capture('03-variable')
                passed('search_and_open_symbol')
                page.get_by_role('button', name=re.compile('填写人工确认|人工记录（无需确认）')).click()
                page.get_by_label('确认者', exact=True).fill('ECRA 验收')
                page.get_by_label('依据 / 修改或撤销理由', exact=True).fill('中断和主路径均访问该对象，保留现场核对。')
                button('暂无法确认').click()
                expect(page.locator('.activity')).to_have_count(0)
                with sqlite3.connect((db.parent/'reviews.db').as_uri()+'?mode=ro', uri=True) as conn:
                    events = conn.execute('SELECT event_id, payload FROM events').fetchall()
                assert len(events) == 1 and 'ECRA 验收' in json.dumps(json.loads(events[0][1]), ensure_ascii=False)
                event_id = events[0][0]
                passed('human_decision_committed')
                capture('04-human-review')
                for idx, name in enumerate(('项目概览', '工程配置', '扫描任务', '变量与风险', '覆盖与诊断',
                                            'OpenCode 复核', '人工确认', '历史与对比', '数据与共享', '设置与验收状态')):
                    nav(name)
                    capture(f'page-{idx:02}')
                passed('navigated_all_pages_with_published_scan')
                nav('数据与共享')
                button('导出标准完整包').click()
                with page.expect_download(timeout=90000) as transfer:
                    button('下载结果包').first.click(timeout=90000)
                destination = (args.export_dir or evidence).resolve()
                destination.mkdir(parents=True, exist_ok=True)
                exported = destination / (scan_id + '.ecra-report')
                transfer.value.save_as(exported)
                with zipfile.ZipFile(exported) as packet:
                    assert packet.testzip() is None
                    assert any(Path(p).name == 'scan.db' for p in packet.namelist())
                    assert any(Path(p).name == 'reviews.db' for p in packet.namelist())
                result['export'] = str(exported)
                passed('full_export_download_and_zip_integrity')
                before = hashlib.sha256(db.read_bytes()).hexdigest()
            with studio(engine, data, evidence) as (url, api):
                page.goto(url)
                nav('历史与对比')
                button('打开结果').first.click()
                nav('变量与风险')
                page.get_by_label('查找变量、文件或规范身份', exact=True).fill(args.symbol)
                button('搜索').click()
                page.locator('.symbol').filter(has_text=args.symbol).first.click()
                expect(page.locator('.detail-heading h2')).to_have_text(args.symbol)
                assert hashlib.sha256(db.read_bytes()).hexdigest() == before
                with sqlite3.connect((db.parent/'reviews.db').as_uri()+'?mode=ro', uri=True) as conn:
                    assert conn.execute('SELECT event_id FROM events').fetchall() == [(event_id,)]
                expect(page.locator('.conclusion')).to_contain_text('暂无法确认')
                capture('05-reopened')
                passed('reopened_saved_scan_with_same_static_database')
            assert not result['page_errors'], result['page_errors']
            result['passed'] = True
        except Exception:
            result['passed'] = False
            result['error'] = traceback.format_exc()
            capture('failure')
            raise
        finally:
            save()
            browser.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'config', 'evidence'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--symbol', default='g_counter')
    parser.add_argument('--export-dir', type=Path)
    parser.add_argument('--timeout', type=int, default=600)
    run(parser.parse_args())
