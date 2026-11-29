"""Start a full scan from Studio and measure the native worker until the immutable archive is published."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import traceback
import uuid

import psutil
from playwright.sync_api import sync_playwright
import yaml


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scripts', 'config', 'evidence'):
        parser.add_argument('--'+name, required=True, type=Path)
    parser.add_argument('--expected-tus', required=True, type=int)
    parser.add_argument('--expected-variables', required=True, type=int)
    args = parser.parse_args()
    engine = args.engine.resolve(strict=True)
    config = args.config.resolve(strict=True)
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    data = engine/'workspace/data-roots'/('measured-ui-'+uuid.uuid4().hex)
    sys.path.insert(0, str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import check_and_save_profile, studio
    sys.path.insert(0, str(engine))
    from ecra.scan_store import EvidenceProvider
    settings = yaml.safe_load(config.read_text('utf-8-sig'))
    proof = dict(engine=str(engine), config=str(config), data=str(data),
                 config_sha256=hashlib.sha256(config.read_bytes()).hexdigest(),
                 expected=[args.expected_tus, args.expected_variables], peak_working_set=0,
                 peak_private_commit=0, samples=0, passed=False)
    def save():
        path = evidence/'receipt.new'
        path.write_text(json.dumps(proof, ensure_ascii=False, indent=2), 'utf8')
        os.replace(path, evidence/'receipt.json')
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
            started = time.monotonic()
            button('开始此配置扫描').click()
            last_active = started
            previous = None
            task_id = None
            with (evidence/'resources.jsonl').open('x', encoding='utf8') as log:
                while True:
                    tasks = [t for t in api('/tasks')['items'] if t['mode']=='scan']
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
                        if state in ('FAILED','TECH_FAILED','CANCELLED'):
                            raise RuntimeError('Scan ended in '+state+' '+str(task.get('error','')))
                        if state == 'COMPLETE':
                            proof['scan_id'] = task['scan_id']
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
