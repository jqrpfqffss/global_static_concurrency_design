"""Operate a real Windows Studio release through its launcher and Chromium.

Run with development Python. The target's ECRA.cmd selects its own runtime.
Each invocation creates its own data root and never opens a user's project.
"""
import argparse
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

import psutil
import yaml
from playwright.sync_api import sync_playwright, expect


def check_and_save_profile(page):
    """Wait for the selected profile's real responses and verify the visible persisted identity."""
    def response_for(path,method):
        return lambda res: urllib.parse.urlsplit(res.url).path==path and res.request.method==method
    began=time.monotonic()
    with page.expect_response(response_for('/api/profiles/check','POST'),timeout=60000) as check:
        page.get_by_role('button',name='检查配置与工具路径',exact=True).click()
    assert check.value.ok,check.value.text()
    project=check.value.json()['project_id'];checked=time.monotonic()
    with page.expect_response(response_for('/api/profiles','GET'),timeout=60000) as listing:
        with page.expect_response(response_for('/api/profiles','POST'),timeout=60000) as save:
            page.get_by_role('button',name='保存独立配置',exact=True).click()
        assert save.value.ok,save.value.text()
        item=save.value.json();saved=time.monotonic()
        assert item['saved'] and item['project_id']==project,item
    assert listing.value.ok,listing.value.text()
    assert any(row['id']==item['id'] and row['revision']==item['revision'] for row in listing.value.json()['items'])
    expect(page.get_by_role('status').filter(has_text='配置已保存')).to_be_visible()
    return dict(id=item['id'],revision=item['revision'],project=project,check_seconds=round(checked-began,2),
                save_seconds=round(saved-checked,2),read_back_seconds=round(time.monotonic()-saved,2))


def import_from_ui(page, api, package, trace):
    previous = {row['id'] for row in api('/import-jobs')['items']}
    with page.expect_response(lambda r: r.request.method=='POST' and
            urllib.parse.urlsplit(r.url).path=='/api/import-jobs', timeout=120000) as sent:
        page.locator('input[accept=".ecra-report"]').set_input_files(package)
    assert sent.value.ok, sent.value.text()
    # Chromium may evict a response body from DevTools after a large upload.
    # The actual UI sends its durable job identity on the upload request.
    ident = sent.value.request.header_value('x-upload-id')
    assert ident is not None and re.fullmatch('[0-9a-f]{32}', ident) and ident not in previous
    job = api('/import-jobs/'+ident)
    assert job['id']==ident
    started = changed = time.monotonic()
    seen = None
    while True:
        state = tuple(job.get(k) for k in ('state','stage','message','completed','total','graph_completed','graph_total'))
        now = time.monotonic()
        if state != seen:
            trace.append(dict(id=ident, seconds=round(now-started, 2), state=state[0], stage=state[1],
                              message=state[2], completed=state[3], total=state[4], graph_completed=state[5], graph_total=state[6]))
            seen, changed = state, now
        if job['state'] not in {'UPLOADING','RUNNING','CANCELLING'}:
            break
        if now-changed>240 or now-started>1200:
            raise TimeoutError(f'导入 {ident} 未完成，最近进度为 {state}')
        page.wait_for_timeout(600)
        job=api('/import-jobs/'+ident)
    assert job['state']=='COMPLETE' and job.get('result',{}).get('scan_id'), job
    assert {r['id'] for r in api('/import-jobs')['items']} - previous == {ident}
    return job


@contextmanager
def studio(engine, data, evidence, *, port=None):
    session = data / 'work' / 'session.json'
    log = evidence / ('launcher-' + uuid.uuid4().hex[:8] + '.log')
    argv = [engine / 'ECRA.cmd', '--no-browser', '--data-root', data, '--session-file', session]
    if port is not None:
        argv.extend(['--port', str(port)])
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
                try:
                    info = json.loads(session.read_text('utf-8'))
                except (FileNotFoundError, PermissionError, json.JSONDecodeError):
                    # A restarting Windows launcher can briefly own or replace its session file.
                    time.sleep(.2)
                    continue
                if info:
                    def api(path):
                        req = urllib.request.Request('http://' + info['authority'] + '/api' + path,
                                                     headers={'X-ECRA-Session': info['token']})
                        for attempt in range(2):
                            began = time.monotonic()
                            try:
                                with urllib.request.urlopen(req, timeout=15) as res:
                                    return json.load(res)
                            except urllib.error.HTTPError as exc:
                                raw=exc.read()
                                detail=raw.decode('utf-8',errors='replace')
                                with log.with_suffix('.read-errors.jsonl').open('a', encoding='utf-8') as trace:
                                    trace.write(json.dumps(dict(path=urllib.parse.urlsplit(path).path, status=exc.code,
                                                                attempt=attempt+1, detail=detail[:4096]), ensure_ascii=False)+'\n')
                                # A progress read can coincide with SQLite finishing a slow commit.
                                if not attempt and exc.code==409 and '"DATABASE_BUSY"' in detail and path.startswith(('/import-jobs','/export-jobs')):
                                    time.sleep(.5)
                                    continue
                                raise urllib.error.HTTPError(exc.url,exc.code,exc.reason,exc.headers,io.BytesIO(raw)) from exc
                            except TimeoutError:
                                note = dict(path=urllib.parse.urlsplit(path).path, attempt=attempt+1,
                                            seconds=round(time.monotonic()-began, 2))
                                with log.with_suffix('.read-timeouts.jsonl').open('a', encoding='utf-8') as trace:
                                    trace.write(json.dumps(note)+'\n')
                                if attempt:
                                    raise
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
        def open_requested_symbol():
            page.get_by_label('查找变量、文件或规范身份', exact=True).fill(args.symbol_id or args.symbol)
            button('搜索').click()
            row = page.locator('.symbol').filter(has=page.get_by_text(args.symbol, exact=True))
            expect(row).to_have_count(1)
            row.click()
            expect(page.locator('.detail-heading h2')).to_have_text(args.symbol)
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
                result['profile_operation']=check_and_save_profile(page)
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
                open_requested_symbol()
                capture('03-variable')
                passed('search_and_open_symbol')
                page.get_by_role('button', name=re.compile('填写人工确认|人工记录（无需确认）')).click()
                page.get_by_label('确认者', exact=True).fill('ECRA 验收')
                page.get_by_label('依据 / 修改或撤销理由', exact=True).fill('隔离验收中保留此对象，供人工复核访问位置与上下文。')
                with page.expect_response(lambda response: response.request.method == 'POST'
                                          and response.url.endswith('/human'), timeout=60000) as saved:
                    button('暂无法确认').click()
                assert saved.value.ok and saved.value.json().get('saved'), '人工事件尚未持久化'
                expect(page.get_by_text('已保存，静态分类保持独立。', exact=True)).to_be_visible(timeout=60000)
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
                with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/export-jobs'),timeout=60000) as started_export:
                    button('导出标准完整包').click()
                response=started_export.value
                assert response.ok,response.text()
                job=response.json();ident=job['id'];assert job['scan_id']==scan_id
                progress=result['export_progress']=[];since=time.monotonic();last_change=since;previous=None
                while job['state'] in ('RUNNING','CANCELLING'):
                    job=api('/export-jobs/'+ident);now=time.monotonic()
                    state={k:job.get(k) for k in ('state','stage','completed','total','message')}
                    if state!=previous:
                        progress.append(dict(seconds=round(now-since,2),**state));save()
                        previous=state;last_change=now
                    if now-last_change>240 or now-since>900:raise TimeoutError(f'Export {ident} stopped advancing: {state}')
                    if job['state'] in ('RUNNING','CANCELLING'):page.wait_for_timeout(500)
                assert job['state']=='COMPLETE' and job['scan_id']==scan_id,job
                with page.expect_download(timeout=30000) as transfer:
                    button('下载结果包').first.click()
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
                open_requested_symbol()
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
    parser.add_argument('--symbol-id', help='Search one archived identity when a source name occurs more than once')
    parser.add_argument('--export-dir', type=Path)
    parser.add_argument('--timeout', type=int, default=600)
    run(parser.parse_args())
