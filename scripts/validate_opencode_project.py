"""Opt-in Windows REAL CLI + REAL MODEL + existing verified project checkpoint.

Uses Studio's production task API, input gates, archive reader and stop/resume.
No simulated answers, synthetic facts, altered firmware, or implicit DB switch.
The executable, model, engine, checkpoint and any shared DB must be explicit.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.request


def wait_for_session(path, server, deadline):
    """Wait for this Studio child to publish a readable session on Windows."""
    while True:
        code = server.poll()
        if code is not None:
            raise RuntimeError(f'Studio exited with code {code} while publishing {path}')
        try:
            return json.loads(path.read_text(encoding='utf-8-sig'))
        except (FileNotFoundError, PermissionError) as exc:
            if time.monotonic() >= deadline:
                raise RuntimeError(f'Studio session {path} did not become readable: {exc}') from exc
            time.sleep(.1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'python', 'data', 'config', 'exe', 'evidence'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--scan', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--count', type=int, default=5)
    parser.add_argument('--workers', type=int, help='Number of real review workers for this isolated exercise')
    parser.add_argument('--finding-id', action='append', help='Select specific eligible archived findings')
    parser.add_argument('--database', type=Path)
    parser.add_argument('--project-note', type=Path, help='Optional project background for this isolated test installation')
    parser.add_argument('--pause', action='store_true')
    parser.add_argument('--failed-only', action='store_true', help='Retry only archived technical failures')
    parser.add_argument('--rerun-all', action='store_true', help='Exercise cancel and confirm for a complete rerun in an isolated scan')
    parser.add_argument('--expect-technical-failure', action='store_true',
                        help='Verify a deliberately unreachable test model produced a technical failure')
    parser.add_argument('--expect-prior-answer', action='store_true',
                        help='Read a previously signed answer from the failed history panel after restarting Studio')
    args = parser.parse_args()
    if args.workers is not None and args.workers < 1:
        parser.error('--workers must be positive')
    if args.rerun_all and (args.failed_only or args.pause or args.finding_id):
        parser.error('--rerun-all operates on the entire closed fixture queue')
    sys.path.insert(0, str(args.engine))
    import yaml
    from ecra.common import read_json, write_json
    from ecra.workspace import managed_path
    from ecra.scan_persistence import runtime
    from ecra.scan_store import EvidenceProvider
    out = managed_path(args.data/'scans'/args.scan)
    destination = args.evidence.resolve()
    try:
        destination.mkdir(parents=True)
        evidence = destination
    except FileExistsError:
        if not destination.is_dir():
            parser.error(f'无法保存本次复核验收记录，路径 {destination} 已是文件。请通过 --evidence 选择目录重试。')
        try:
            evidence = Path(tempfile.mkdtemp(prefix='ECRA-review-', dir=destination))
        except OSError as exc:
            parser.error(f'无法在 {destination} 创建本次复核验收目录，{exc}。请通过 --evidence 选择可写目录重试。')
    except OSError as exc:
        parser.error(f'无法创建复核验收目录 {destination}，{exc}。请通过 --evidence 选择可写目录重试。')
    print(f'本次复核验收记录将保存至 {evidence}', flush=True)
    cfg = yaml.safe_load(args.config.read_text('utf-8-sig'))
    rows = runtime(out)['reviews']
    prior_answers = {row['finding_id']: row['answer'] for row in rows
                     if row['state'] == 'DONE' and row.get('answer')}
    if args.expect_prior_answer and not (args.rerun_all and args.expect_technical_failure and prior_answers):
        parser.error('Historical answer verification needs a signed closed result and an explicit failed full rerun')
    eligible = 'TECH_FAILED' if args.failed_only else 'PENDING'
    eligible_ids = [r['finding_id'] for r in rows if args.rerun_all or r['state'] == eligible]
    if args.finding_id and (len(set(args.finding_id)) != len(args.finding_id) or not set(args.finding_id) <= set(eligible_ids)):
        raise ValueError(f'Requested finding is duplicated or outside state {eligible}')
    selected = eligible_ids if args.rerun_all else (args.finding_id or eligible_ids[:args.count])
    if not selected:
        raise ValueError(f'No real candidates in state {eligible}')
    def untouched(reviews):
        return {r['finding_id']: r for r in reviews if r['finding_id'] not in selected}
    other_before = untouched(rows)
    binding = EvidenceProvider(out/'scan.db').metadata()
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    result = dict(level='REAL_CLI_REAL_MODEL', required_enterprise_acceptance=False, passed=False,
                  engine=str(args.engine), exe=str(args.exe), executable_sha256=sha(args.exe),
                  database=str(args.database) if args.database else 'ECRA_PRIVATE_DATABASE',
                  project=cfg['project']['root'], scan=args.scan, finding_ids=selected,
                  entire_project_candidates=len(rows), static_before=sha(out/'scan.db'), stages=[])
    def save():
        write_json(evidence/'result.json', result)
    save()
    env = dict(os.environ, PYTHONPATH=str(args.engine), PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
    env.pop('ECRA_PORTABLE_ROOT', None)
    env.pop('ECRA_CONFIG_HOME', None)
    if args.database:
        env['OPENCODE_DB'] = str(args.database.resolve())
    elif env.get('OPENCODE_DB'):
        raise ValueError('Inherited OPENCODE_DB must be acknowledged with --database; refusing implicit replacement')
    cfg['review'].update(enabled=True, command=[str(args.exe.resolve())], model=args.model, retries=0,
                         workers=args.workers or (min(2,len(selected)) if args.pause else 3), finding_ids=selected,
                         session_cleanup={'enabled': not args.pause})
    workspace = managed_path(args.data/'work')
    workspace.mkdir(parents=True, exist_ok=True)
    private_run = tempfile.TemporaryDirectory(prefix='opencode-acceptance-', dir=workspace)
    session = Path(private_run.name)/'session.json'
    server = None
    log = None
    profile = None
    def start_server():
        nonlocal server, log, info, base
        session.unlink(missing_ok=True)
        log = (Path(private_run.name)/('studio-'+str(len(result['stages']))+'.log')).open('wb')
        server = subprocess.Popen([str(args.python), '-B', '-m', 'ecra.studio', '--no-browser',
            '--data-root', str(args.data), '--session-file', str(session)], cwd=args.engine, env=env,
            stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        deadline = time.monotonic()+45
        info = wait_for_session(session, server, deadline)
        base = 'http://'+info['authority']
        while True:
            try:
                boot = api('/bootstrap')
                break
            except OSError:
                if time.monotonic()>deadline:
                    raise
                time.sleep(.1)
        result.setdefault('runtime', []).append(boot)
    def api(path, body=None):
        req = urllib.request.Request(base+'/api'+path, data=None if body is None else json.dumps(body).encode(),
            headers={'X-ECRA-Session': info['token'], 'Content-Type': 'application/json', 'Origin': base})
        with urllib.request.urlopen(req, timeout=90) as response:
            return json.load(response)
    def stop_server():
        nonlocal server, log
        if server:
            server.terminate()
            server.wait(timeout=10)
            server = None
        if log:
            log_path = Path(log.name)
            log.close()
            raw = log_path.read_text('utf-8',errors='replace')
            (evidence/log_path.name).write_text(re.sub(r'(#session=)[A-Za-z0-9_-]+',r'\1<redacted>',raw),encoding='utf-8')
            log_path.unlink()
            log = None
    def profile_save():
        nonlocal profile
        if profile is None:
            profile = next((item for item in api('/profiles')['items']
                            if (item['id'], item['project_id']) == (binding['profile_id'], binding['project_id'])), None)
        payload = dict(id=profile['id'] if profile else binding['profile_id'], yaml=yaml.safe_dump(cfg, allow_unicode=True))
        if profile:
            payload['revision'] = profile['revision']
        profile = api('/profiles', payload)
    click_times = {}
    def task_start(pause=False):
        mode = 'review-failed' if args.failed_only and not result['stages'] else 'review-resume'
        if args.rerun_all:mode='review'
        from playwright.sync_api import sync_playwright, expect
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='chrome')
            page = browser.new_page(viewport={'width':1440,'height':960})
            page.goto(info['url'])
            page.get_by_role('link',name='历史与对比',exact=True).click()
            page.get_by_label('归档 '+args.scan,exact=True).get_by_role('button',name='打开结果',exact=True).click()
            page.get_by_role('link',name='OpenCode 复核',exact=True).click()
            if args.project_note and not result['stages']:
                note=args.project_note.read_text('utf-8-sig')
                page.get_by_role('button',name='案例库与工程背景',exact=True).click()
                dlg=page.locator('dialog[open]')
                dlg.get_by_role('tab',name='工程背景（可留空）',exact=True).click()
                editor=dlg.get_by_label('工程背景正文',exact=True)
                expect(editor).to_be_visible()
                if editor.input_value()!=note:
                    editor.fill(note)
                    with page.expect_response(lambda res: res.url==base+'/api/review-materials' and res.request.method=='POST') as saved:
                        dlg.locator('button.primary').click()
                    if not saved.value.ok: raise ValueError('Could not save project background')
                result['project_note_sha256']=sha(args.project_note)
                page.screenshot(path=str(evidence/'project-context.png'))
                dlg.get_by_role('button',name='关闭窗口',exact=True).click()
            page.get_by_text('复核配置与执行说明',exact=True).click()
            page.get_by_label('OpenCode复核配置',exact=True).select_option(profile['id'])
            with page.expect_response(lambda res:res.url==base+'/api/profiles/opencode-check' and res.request.method=='POST') as checked:
                page.get_by_role('button',name='检查本地启动条件（不运行 OpenCode）',exact=True).click()
            result['preflight']=checked.value.json();save()
            if not checked.value.ok or not result['preflight'].get('ready'):
                raise RuntimeError(str(result['preflight'].get('error') or checked.value.status))
            expect(page.locator('.ai-controls')).to_contain_text(str(args.exe.resolve()))
            assert page.get_by_label('OpenCode复核配置',exact=True).input_value()==profile['id']
            result['checked_controls']=['F09-ReviewCenter-001','F09-ReviewCenter-002','F09-ReviewCenter-003']
            label={'review-failed':'仅重试技术失败','review-resume':'继续复核剩余项','review':'重新复核全部'}[mode]
            button = page.get_by_role('button',name=label,exact=True)
            expect(button).to_be_enabled(timeout=30000)
            if args.rerun_all:
                task_ids={item['id'] for item in api('/tasks')['items']}
                queue_before=runtime(out)['reviews']
                button.click();confirm=page.get_by_role('dialog',name='重新复核全部疑似与未知',exact=True)
                expect(confirm).to_contain_text('历史收据保留')
                page.screenshot(path=str(evidence/'rerun-all-confirmation.png'))
                confirm.get_by_role('button',name='取消',exact=True).click();expect(confirm).to_have_count(0)
                assert {item['id'] for item in api('/tasks')['items']}==task_ids
                assert runtime(out)['reviews']==queue_before
                result['checked_controls']+=['F09-ReviewCenter-005','F09-ReviewCenter-009']
                button.click();button=confirm.get_by_role('button',name='确认重新复核',exact=True)
            page.screenshot(path=str(evidence/('before-'+mode+'.png')))
            started = time.monotonic()
            clicked_utc = datetime.now(timezone.utc)
            with page.expect_response(lambda response: response.url==base+'/api/tasks'
                                      and response.request.method=='POST') as sent:
                button.click()
            response = sent.value
            task = response.json()
            if not response.ok or 'id' not in task:
                raise ValueError(str(task))
            assert task['mode']==mode, (mode, task['mode'])
            if args.rerun_all:
                result['checked_controls'].append('F09-ReviewCenter-010')
            else:
                result['checked_controls'].append({'review-resume':'F09-ReviewCenter-004','review-failed':'F09-ReviewCenter-006'}[mode])
            response_elapsed = time.monotonic()-started
            click_times[task['id']] = started
            detail = page.locator('.task-detail')
            expect(detail.locator('p.identity').filter(has_text=task['id'])).to_be_visible(timeout=30000)
            visible_elapsed = time.monotonic()-started
            result['stages'].append(dict(task_id=task['id'], mode=mode, ingress='Studio button',
                click_utc=clicked_utc.isoformat(),
                response_seconds=response_elapsed, feedback_seconds=visible_elapsed,
                observed_feedback='visible task identity in task center', workers=cfg['review']['workers'],
                cleanup=cfg['review']['session_cleanup']['enabled']))
            save()
            page.screenshot(path=str(evidence/('started-'+mode+'.png')))
            if pause:
                monitor(task, pause_page=page)
            browser.close()
        return task
    def monitor(task, pause_page=None):
        monitor_start=time.monotonic()
        deadline = monitor_start+1800
        requested = False
        while True:
            page = api('/scans/'+args.scan+'/ai')
            current = runtime(out)['reviews']
            active = [r['finding_id'] for r in current if r['finding_id'] in selected and r['state']=='RUNNING']
            stage = result['stages'][-1]
            if len(active)>len(stage.get('concurrent_finding_ids',[])):
                stage['concurrent_finding_ids']=active
                stage.setdefault('first_observed_dispatch_seconds',time.monotonic()-click_times[task['id']])
                save()
            done = [r for r in current if r['finding_id'] in selected and r['state']=='DONE']
            if pause_page is not None and done and len(done)<len(selected) and not requested:
                from playwright.sync_api import expect
                detail = pause_page.locator('.task-detail')
                expect(detail.locator('p.identity').filter(has_text=task['id'])).to_be_visible()
                with pause_page.expect_response(lambda res: res.request.method=='POST' and
                                                res.url==base+'/api/tasks/'+task['id']+'/stop') as stopped:
                    detail.get_by_role('button',name='安全停止',exact=True).click()
                assert stopped.value.ok, (stopped.value.status, task['id'])
                expect(pause_page.get_by_text('复核停止请求已提交。已归档结果与静态检查点保留。',exact=True)).to_be_visible()
                pause_page.screenshot(path=str(evidence/'partial-archive-stop-acknowledged.png'))
                requested = True
                stage['stop_ingress']='Task center button, bound task identity and matching response'
                result['before_restart'] = {r['finding_id']:r['execution']['stdout_sha256'] for r in done}
                save()
            task = api('/tasks/'+task['id'])
            if task['state'] in {'COMPLETE','FAILED','INTERRUPTED'}:
                process_starts = [
                    (datetime.fromisoformat(attempt['started']), row['finding_id'])
                    for row in current if row['finding_id'] in selected
                    for attempt in row.get('attempts', [])
                    if attempt.get('started') and attempt.get('operation_stage') == 'run'
                ]
                clicked = datetime.fromisoformat(stage['click_utc'])
                dispatched = [(stamp, fid) for stamp, fid in process_starts if stamp >= clicked]
                if dispatched:
                    first, fid = min(dispatched)
                    stage['first_archived_dispatch_seconds'] = round((first - clicked).total_seconds(), 3)
                    stage['first_archived_dispatch_finding'] = fid
                result['stages'][-1].update(state=task['state'], progress=page.get('progress'), error=task.get('error'))
                save()
                if pause_page is not None and not requested:
                    raise RuntimeError('Task ended before a partial archive could be paused: '+str(task.get('error')))
                if task['state']=='FAILED' and not args.expect_technical_failure:
                    raise RuntimeError('Production task failed: '+str(task.get('error')))
                return
            if time.monotonic()>deadline:
                api('/tasks/'+task['id']+'/stop', {})
                raise TimeoutError('Acceptance stopped its own task after 1800 seconds')
            time.sleep(1)
    info, base = {}, ''
    try:
        start_server()
        profile_save()
        task=task_start(pause=args.pause)
        if not args.pause:
            monitor(task)
        if args.pause:
            stop_server()
            start_server()
            cfg['review'].update(workers=3, session_cleanup={'enabled':True})
            profile_save()
            monitor(task_start())
        current = runtime(out)['reviews']
        chosen = [r for r in current if r['finding_id'] in selected]
        result['archived'] = sum(r['state']=='DONE' for r in chosen)
        result['cli_attempts'] = sum(r['attempt_count'] if r.get('receipt_version') == 2
                                     else len(r.get('attempts', [])) for r in chosen)
        result['states'] = {r['finding_id']:r['state'] for r in chosen}
        result['capabilities'] = api('/scans/'+args.scan+'/ai').get('opencode')
        for row in chosen:
            if row['state']!='DONE':
                result.setdefault('errors', []).append(row.get('error'))
                continue
            if row['finding_id'] in result.get('before_restart', {}):
                assert row['execution']['stdout_sha256']==result['before_restart'][row['finding_id']]
            for key in ('stdout','stderr','prompt','packet'):
                from urllib.parse import urlencode
                artifact = api('/scans/'+args.scan+'/ai-artifact?'+urlencode(dict(finding_id=row['finding_id'], name=row['execution'][key+'_file'])))
                assert 'text' in artifact
        result['static_after'] = sha(out/'scan.db')
        assert result['static_before']==result['static_after']
        if args.expect_prior_answer:
            stop_server()
            start_server()
        from playwright.sync_api import sync_playwright
        with sync_playwright() as browser_runtime:
            browser = browser_runtime.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport=dict(width=1440,height=1000))
            page.goto(info['url'])
            page.get_by_role('link',name='历史与对比',exact=True).click()
            archive = page.get_by_label('归档 '+args.scan,exact=True)
            archive.get_by_role('button',name='打开结果',exact=True).click()
            page.get_by_role('link',name='OpenCode 复核',exact=True).click()
            page.get_by_text('复核配置与执行说明',exact=True).click()
            if args.expect_prior_answer:
                from playwright.sync_api import expect
                for finding_id, signed_answer in prior_answers.items():
                    page.get_by_label('查找复核变量或文件').fill(finding_id)
                    from urllib.parse import parse_qs, urlsplit
                    with page.expect_response(lambda resp: resp.url.startswith(base+'/api/scans/'+args.scan+'/ai?')
                                              and parse_qs(urlsplit(resp.url).query).get('search') == [finding_id],
                                              timeout=30000) as fetched:
                        page.get_by_role('button',name='搜索复核结果',exact=True).click()
                    assert fetched.value.ok
                    visible_rows = fetched.value.json()['items']
                    assert [item['finding_id'] for item in visible_rows] == [finding_id]
                    match = page.locator('.ai-table tbody tr').get_by_role('button',name=visible_rows[0].get('name') or finding_id,exact=True)
                    expect(match).to_have_count(1,timeout=30000)
                    match.click()
                    panel = page.locator('.inspector-detail')
                    expect(panel).to_contain_text('本项尚无当前有效的复核结论，不能判定安全。')
                    heading = panel.get_by_text('历史答复（不作为当前结论）',exact=True)
                    heading.click()
                    body = heading.locator('..').locator('pre')
                    expect(body).to_be_visible()
                    assert json.loads(body.inner_text()) == signed_answer
                    page.screenshot(path=str(evidence/('historical-answer-'+finding_id+'.png')))
                    heading.click()
                    expect(body).to_be_hidden()
                    panel.get_by_role('button',name='关闭详情',exact=True).click()
                result['historical_answers_reopened'] = sorted(prior_answers)
                result['checked_controls'].append('F09-ReviewCenter-020')
            page.screenshot(path=str(evidence/'studio-archive.png'),full_page=True)
            (evidence/'studio-text.txt').write_text(page.locator('body').inner_text(),encoding='utf-8')
            browser.close()
        assert untouched(current)==other_before, 'Unselected review state or receipt changed'
        result['unchanged_other_findings']=list(other_before)
        if args.expect_technical_failure:
            result['passed'] = (len(chosen)==len(selected) and all(
                r['state']=='TECH_FAILED' and r.get('error') for r in chosen))
        else:
            result['passed'] = len(chosen)==len(selected) and result['archived']==len(selected)
        save()
        return 0 if result['passed'] else 1
    except BaseException as exc:
        result['error'] = type(exc).__name__+': '+str(exc)
        result['cli_invocations_observed'] = sum(len(list((out/'review').glob(fid+'.*.attempt*.jsonl'))) for fid in selected)
        result['final_states'] = {r['finding_id']:r['state'] for r in runtime(out)['reviews'] if r['finding_id'] in selected}
        save()
        raise
    finally:
        if server:
            try:
                owned = {stage['task_id'] for stage in result['stages']}
                for task in api('/tasks')['items']:
                    if task['id'] in owned and task['state'] in {'RUNNING','STARTING','STOPPING'}:
                        api('/tasks/'+task['id']+'/stop', {})
            except Exception:
                pass
        try:
            stop_server()
        finally:
            private_run.cleanup()


if __name__=='__main__':
    raise SystemExit(main())
