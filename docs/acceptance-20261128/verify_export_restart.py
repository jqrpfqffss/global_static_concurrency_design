"""Crash only a private live Studio export, reopen its archive, retry and verify the downloaded bytes."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import time
import traceback
import uuid
import zipfile

import psutil
from playwright.sync_api import expect, sync_playwright


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            value.update(chunk)
    return value.hexdigest()


def events(db):
    with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True)) as conn:
        return conn.execute('SELECT event_id, payload FROM events ORDER BY event_id').fetchall()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scripts', 'archive', 'evidence'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    engine = args.engine.resolve(strict=True)
    scripts = args.scripts.resolve(strict=True)
    archive = args.archive.resolve(strict=True)
    evidence = args.evidence.resolve()
    sys.path.insert(0, str(scripts))
    from validate_release_workflow import studio
    evidence.mkdir(parents=True, exist_ok=False)
    data = engine/'workspace/data-roots'/('export-reopen-'+uuid.uuid4().hex[:10])
    archive_id = archive.name
    scan = data/'scans'/archive_id
    shutil.copytree(archive, scan)
    exports = data/'exports'
    exports.mkdir()
    sibling = exports/'其他文件 keep.txt'
    sibling.write_bytes(os.urandom(113))
    result = dict(engine=str(engine), data=str(data), source=str(archive), scan_id=archive_id,
                  static_sha256=digest(scan/'scan.db'), sibling_sha256=digest(sibling), steps=[], passed=False)
    prior = events(scan/'reviews.db')
    assert prior == events(archive/'reviews.db') and result['static_sha256'] == digest(archive/'scan.db')
    result['original_events'] = [r[0] for r in prior]
    markers = ('ecra/human_reviews.py', 'ecra/studio/export_jobs.py', 'ecra/studio/export_scratch.py',
               'ecra/studio/job_progress.py', 'ecra/report_package.py', 'ecra/review_archive.py')
    result['implementation'] = {p: digest(engine/p) for p in markers}
    def save(step=None):
        if step: result['steps'].append(step)
        target=evidence/'receipt.json'
        temp=target.with_suffix('.new')
        temp.write_text(json.dumps(result, ensure_ascii=False, indent=2), 'utf8')
        temp.replace(target)
    def open_share(page, url):
        page.goto(url)
        page.get_by_role('link', name='历史与对比', exact=True).click()
        page.get_by_role('button', name='打开结果', exact=True).first.click()
        page.get_by_role('link', name='数据与共享', exact=True).click()
        expect(page.get_by_role('button', name='导出标准完整包', exact=True)).to_be_enabled(timeout=60000)
    def start_from_ui(page):
        with page.expect_response(lambda r: r.request.method=='POST' and r.url.endswith('/export-jobs'), timeout=90000) as started:
            page.get_by_role('button', name='导出标准完整包', exact=True).click()
        assert started.value.ok, started.value.text()
        value=started.value.json()
        assert value['scan_id']==archive_id
        return value['id']
    save()
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='chrome')
            page=browser.new_page(viewport=dict(width=1440,height=900),accept_downloads=True)
            page.set_default_timeout(45000)
            with studio(engine,data,evidence) as (url, api):
                open_share(page,url)
                page.screenshot(path=evidence/'01-selected-archive.png')
                # Match the Python server by its exact, private session file and data root.
                session=data/'work/session.json'
                matching=[]
                for proc in psutil.process_iter(['name','cmdline']):
                    try:
                        argv=proc.info['cmdline'] or []
                        if (proc.info['name'] or '').lower()=='python.exe' and '--session-file' in argv and '--data-root' in argv and Path(argv[argv.index('--session-file')+1])==session and Path(argv[argv.index('--data-root')+1])==data:
                            matching.append(proc)
                    except (psutil.NoSuchProcess,psutil.AccessDenied):continue
                assert len(matching)==1, [p.pid for p in matching]
                server=matching[0]; job=start_from_ui(page);private=exports/('.ecra-export-'+job)
                result.update(interrupted_job=job,pid=server.pid,server_started=server.create_time())
                began=time.monotonic()
                jobs_db=(data/'work/export-jobs/jobs.db').as_uri()+'?mode=ro'
                with closing(sqlite3.connect(jobs_db, uri=True, timeout=2)) as observer:
                    while True:
                        row=observer.execute("SELECT json_extract(payload,'$.stage') FROM jobs WHERE id=?", (job,)).fetchone()
                        if row and row[0] in ('EVIDENCE','REVIEW_EVIDENCE','COMPRESS'):
                            server.suspend()
                            result['interruption_stage']=row[0]
                            break
                        if time.monotonic()-began>180:raise TimeoutError('未在这次真实导出中观测到可中断的证据校验阶段')
                        time.sleep(.035)
                files={p.name:p.stat().st_size for p in private.iterdir() if p.is_file()}
                assert 'reviews.db' in files and 'check.db' in files and not (exports/(job+'.ecra-report')).exists()
                result['scratch_before']=files;result['scratch_bytes']=sum(files.values())
                save('captured_in_progress_private_databases_before_actual_service_termination')
            assert not server.is_running()
            with studio(engine,data,evidence) as (url,api):
                open_share(page,url)
                old=api('/export-jobs/'+job)
                assert old['state']=='INTERRUPTED' and not private.exists(),old
                assert digest(sibling)==result['sibling_sha256']
                assert digest(scan/'scan.db')==result['static_sha256'] and events(scan/'reviews.db')==prior
                result['old_job_after_restart']=old
                page.screenshot(path=evidence/'02-recovered.png')
                save('reopened_interrupted_job_and_removed_only_its_registered_scratch')
                retry=start_from_ui(page);assert retry!=job
                result['retry']=retry;result['progress']=[]
                began=last=time.monotonic();seen=None
                while True:
                    record=api('/export-jobs/'+retry);now=time.monotonic()
                    state=tuple(record.get(k) for k in ('state','stage','message','completed','total'))
                    if seen!=state:
                        last=now;seen=state
                        result['progress'].append(dict(seconds=round(now-began,2),state=state))
                    if record['state'] not in ('RUNNING','CANCELLING'):break
                    if now-began>1200 or now-last>300:raise TimeoutError(record)
                    page.wait_for_timeout(500)
                assert record['state']=='COMPLETE' and record['scan_id']==archive_id,record
                with page.expect_download(timeout=90000) as down:page.get_by_role('button',name='下载结果包',exact=True).first.click()
                packet=evidence/'recovered.ecra-report';down.value.save_as(packet)
                with zipfile.ZipFile(packet) as z:
                    assert z.testzip() is None
                    assert hashlib.sha256(z.read('scan.db')).hexdigest()==result['static_sha256']
                    copy=evidence/'exported-reviews.db';copy.write_bytes(z.read('reviews.db'))
                    assert events(copy)==prior
                result.update(retry_seconds=round(time.monotonic()-began,2),download=str(packet),export_sha256=digest(packet))
                save('ui_retry_exported_exact_static_database_and_all_original_human_events')
            with studio(engine,data,evidence) as (url,api):
                open_share(page,url)
                assert api('/export-jobs/'+retry)['state']=='COMPLETE' and api('/export-jobs/'+job)['state']=='INTERRUPTED'
                assert not (exports/('.ecra-export-'+retry)).exists()
                assert digest(sibling)==result['sibling_sha256'] and events(scan/'reviews.db')==prior
                page.screenshot(path=evidence/'03-cold-reopen.png')
            save('both_jobs_and_unrelated_file_survived_a_second_restart')
            browser.close()
        result['passed']=True
    except BaseException:
        result['error']=traceback.format_exc()
        raise
    finally:
        save()


if __name__=='__main__':
    main()
