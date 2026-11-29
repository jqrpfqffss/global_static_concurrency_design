"""Start a full scan from Studio and measure the native worker until the immutable archive is published."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
import traceback
import uuid

import psutil
from playwright.sync_api import sync_playwright
import yaml


def completed_scan(task):
    state = task['state']
    if state in ('FAILED', 'TECH_FAILED', 'CANCELLED', 'INTERRUPTED'):
        raise RuntimeError(f"Scan {task['id']} ended in {state}. {task.get('error') or ''}")
    return task['scan_id'] if state == 'COMPLETE' else None


def observe_tasks(api, task_id, data, workers, proof):
    requested_at = time.time()
    try:
        items = api('/tasks')['items']
    except TimeoutError:
        # A slow status page is itself evidence. Keep measuring a known running
        # worker, then require the service to confirm its actual terminal state.
        if not task_id or not workers():
            raise
        local = json.loads((data/'work/tasks'/task_id/'task.json').read_text('utf-8-sig'))
        if local.get('id') != task_id or local.get('state') not in {'RUNNING', 'STOP_REQUESTED'}:
            raise
        proof['status_read_timeouts'] = proof.get('status_read_timeouts', 0) + 1
        proof.setdefault('first_unanswered_read_epoch', requested_at)
        return []
    gap = proof.pop('first_unanswered_read_epoch', None)
    if gap is not None:
        proof['longest_observed_feedback_gap_seconds'] = max(
            proof.get('longest_observed_feedback_gap_seconds', 0), round(time.time()-gap, 2))
    return [task for task in items if task['mode'] == 'scan']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scripts', 'config', 'evidence'):
        parser.add_argument('--'+name, required=True, type=Path)
    parser.add_argument('--expected-tus', required=True, type=int)
    parser.add_argument('--expected-variables', required=True, type=int)
    parser.add_argument('--peak-gib', type=int, help='Choose an explicit memory budget in the scan task page')
    parser.add_argument('--workers', type=int, default=8, help='TU workers when using the manual task budget')
    args = parser.parse_args()
    engine = args.engine.resolve(strict=True)
    config = args.config.resolve(strict=True)
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    data = engine/'workspace/data-roots'/('measured-ui-'+uuid.uuid4().hex)
    sys.path.insert(0, str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import check_and_save_profile, studio
    sys.path.insert(0, str(engine))
    from ecra.common import replace_file
    from ecra.scan_store import EvidenceProvider
    settings = yaml.safe_load(config.read_text('utf-8-sig'))
    proof = dict(engine=str(engine), config=str(config), data=str(data),
                 config_sha256=hashlib.sha256(config.read_bytes()).hexdigest(),
                 expected=[args.expected_tus, args.expected_variables], peak_working_set=0,
                 peak_private_commit=0, samples=0, passed=False)
    def save():
        path = evidence/'receipt.new'
        path.write_text(json.dumps(proof, ensure_ascii=False, indent=2), 'utf8')
        replace_file(path, evidence/'receipt.json')
    def workers():
        for proc in psutil.Process().children(recursive=True):
            try:
                arguments = proc.cmdline()
                if (proc.name().lower() in ('python.exe', 'pythonw.exe') and
                        'ecra.studio.task_worker' in arguments and '--data-root' in arguments and
                        Path(arguments[arguments.index('--data-root')+1]) == data and Path(proc.cwd()) == engine):
                    return [proc, *proc.children(recursive=True)]
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return []
    save()
    try:
        with sync_playwright() as pw, studio(engine, data, evidence) as (url, api):
            browser = pw.chromium.launch(channel='chrome')
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            def button(name):
                return page.get_by_role('button', name=name, exact=True)
            page.goto(url)
            button('新建工程').click()
            page.get_by_label('工程名称', exact=True).fill('完整扫描验收')
            page.get_by_label('固件目录（绝对路径）', exact=True).fill(settings['project']['root'])
            button('下一步').click()
            page.get_by_label('真实构建方式', exact=True).select_option('cmake')
            button('下一步').click()
            button('下一步').click()
            page.locator('.advanced-yaml > summary').click()
            page.get_by_label('高级完整 YAML', exact=True).fill(json.dumps(settings, ensure_ascii=False))
            proof['profile'] = check_and_save_profile(page)
            if args.peak_gib is None:
                start_button = button('开始此配置扫描')
            else:
                page.get_by_role('link', name='扫描任务', exact=True).click()
                budget = page.locator('.task-controls details').first
                if not budget.evaluate('(element) => element.open'):
                    budget.locator('summary').click()
                page.get_by_label('扫描工程配置', exact=True).select_option(proof['profile']['id'])
                page.get_by_label('资源预设', exact=True).select_option('manual')
                page.get_by_label('进程树峰值提交预算（GiB）', exact=True).fill(str(args.peak_gib))
                page.get_by_label('最大 TU 并行数', exact=True).fill(str(args.workers))
                start_button = button('检查并扫描')
            started = time.monotonic()
            if args.peak_gib is None:
                start_button.click()
            else:
                with page.expect_response(lambda r: r.request.method=='POST' and r.url.endswith('/api/tasks')) as created:
                    start_button.click()
                assert created.value.ok, created.value.text()
                policy = created.value.json()['resource_policy']
                assert policy['preset']=='manual' and policy['peak_bytes']==args.peak_gib*2**30
                assert policy['workers']==args.workers
                proof['resource_policy']=policy
                save()
            last_active = started
            previous = None
            task_id = None
            with (evidence/'resources.jsonl').open('x', encoding='utf8') as log:
                while True:
                    tasks = observe_tasks(api, task_id, data, workers, proof)
                    if len(tasks) > 1:
                        raise ValueError('The isolated workflow launched multiple scans')
                    state = None
                    if tasks:
                        task = tasks[0]
                        if task_id is None:
                            task_id = task['id']
                            proof['task_first_listed_seconds'] = round(time.monotonic()-started, 3)
                            proof['task'] = task_id
                            page.screenshot(path=evidence/'running.png')
                            save()
                        if task['id'] != task_id:
                            raise ValueError('The active task changed identity')
                        state = task['state']
                        proof['last_task_state'] = state
                        if scan_id := completed_scan(task):
                            proof['scan_id'] = scan_id
                            break
                    current = dict(working_set=0, private_commit=0, cpu=0, read=0, written=0, processes=[])
                    for proc in workers():
                        try:
                            with proc.oneshot():
                                memory = proc.memory_info()
                                cpu = proc.cpu_times()
                                io = proc.io_counters()
                                current['working_set'] += memory.rss
                                current['private_commit'] += memory.private
                                current['read'] += io.read_bytes
                                current['written'] += io.write_bytes
                                current['cpu'] += cpu.user+cpu.system
                                current['processes'].append(proc.pid)
                        except psutil.NoSuchProcess:
                            continue
                    now = time.monotonic()
                    current.update(state=state, seconds=round(now-started, 2))
                    log.write(json.dumps(current)+'\n')
                    log.flush()
                    proof['peak_working_set'] = max(proof['peak_working_set'], current['working_set'])
                    proof['peak_private_commit'] = max(proof['peak_private_commit'], current['private_commit'])
                    proof['samples'] += 1
                    activity = (state,current['cpu'],current['read'],current['written'])
                    if activity != previous:
                        previous, last_active = activity, now
                    if now-last_active > 2700:
                        raise TimeoutError('No observed worker CPU, disk I/O or task transition for 45 minutes')
                    if proof['samples'] % 6 == 0:
                        save()
                    page.wait_for_timeout(10000 if task_id else 350)
            proof['scan_seconds'] = round(time.monotonic()-started, 2)
            path = data/'scans'/proof['scan_id']
            manifest = json.loads((path/'manifest.json').read_text('utf8'))
            closure = json.loads((path/'input_closure.json').read_text('utf8'))
            ids = [(u['tu_id'],u['source_file']) for u in closure['units']]
            provider = EvidenceProvider(path/'scan.db')
            binding = provider.metadata()
            proof.update(counts=provider.counts(), tu=len(ids), database_bytes=(path/'scan.db').stat().st_size)
            assert len(ids)==len(set(ids))==args.expected_tus
            assert manifest['state']=='STATIC_VALIDATED'
            assert all(manifest[k]==binding[k] for k in ('scan_id','project_id','facts_hash','report_hash'))
            assert sum(proof['counts'].values())==args.expected_variables
            assert proof['peak_working_set']>0 and proof['peak_private_commit']>0
            page.screenshot(path=evidence/'published.png')
            browser.close()
            proof['passed'] = True
    except BaseException:
        proof['error'] = traceback.format_exc()
        raise
    finally:
        save()


if __name__ == '__main__':
    main()
