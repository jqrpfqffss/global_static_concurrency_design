"""Exercise the 50-row multicore and migration history controls using genuine archived results."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import time
from urllib.parse import parse_qs, urlsplit
import uuid

from playwright.sync_api import expect, sync_playwright


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def inventory(root):
    files = {}
    for parent, folders, names in os.walk(root, followlinks=False):
        for name in folders + names:
            path = Path(parent, name)
            assert not path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT, path
        for name in names:
            path = Path(parent, name)
            files[path.relative_to(root).as_posix()] = digest(path)
    return files


def copy_archive(root, dest):
    old = inventory(root)
    shutil.copytree(root, dest)
    assert inventory(dest) == old == inventory(root)
    return old


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scripts', 'inputs', 'evidence'):
        arg.add_argument('--'+name, required=True, type=Path)
    arg.add_argument('--mode', required=True, choices=['multicore', 'migration'])
    arg.add_argument('--source', type=Path, help='Existing legacy results for real repeated import')
    arg.add_argument('--previous', type=Path, help='Previously closed and verified migration corpus')
    a = arg.parse_args()
    engine = a.engine.resolve(strict=True)
    sys.path[:0] = [str(a.scripts.resolve(strict=True)), str(engine)]
    from validate_release_workflow import studio
    base = a.evidence.resolve()
    base.mkdir(parents=True, exist_ok=False)
    data = engine/'workspace/data-roots'/('catalog-'+a.mode+'-'+uuid.uuid4().hex[:10])
    data.mkdir(parents=True)
    doc = dict(engine=str(engine), data=str(data), mode=a.mode, passed=False, checked_controls=[])
    def save():
        t = base/'receipt.partial'
        t.write_text(json.dumps(doc, ensure_ascii=False, indent=2), 'utf8')
        t.replace(base/'receipt.json')
    try:
        save()
        if a.mode == 'multicore':
            candidates = json.loads(a.inputs.read_text('utf-8-sig'))['scans']
            selected = sorted(candidates, key=lambda row: (row['bytes'], row['id']))[:53]
            assert len({v['id'] for v in selected}) == 53
            doc['archives'] = {}
            for row in selected:
                origin = Path(row['archive']).resolve(strict=True)
                target = data/'scans'/row['id']
                hashes = copy_archive(origin, target)
                doc['archives'][row['id']] = dict(origin=str(origin), sqlite=hashes['scan.db'],
                                                  manifest=hashes['manifest.json'], files=len(hashes))
            save()
        elif a.previous:
            previous = json.loads(a.previous.read_text('utf-8-sig'))
            assert previous['passed'] and previous['mode'] == 'migration'
            original = Path(previous['data'])
            for rel in ['scans','work/migration-jobs']:
                copy_archive(original/rel, data/rel)
            doc['history_source'] = str(a.previous)
            doc['job_ids'] = previous['job_ids']
            assert len(doc['job_ids']) == 51
        else:
            from ecra.studio.migration_jobs import MigrationJobs
            origin = a.source.resolve(strict=True)
            original_hashes = inventory(origin)
            project = json.loads((origin/'scan_state.json').read_text('utf-8-sig'))['project_root']
            manager = MigrationJobs(data)
            doc.update(job_ids=[], scan_ids=[], source=str(origin))
            for i in range(51):
                plan = manager.preview(str(origin), project, allow_degraded=True)
                result = manager.start(str(origin), project, plan['revision'], allow_degraded=True)
                ident = result['id']
                while True:
                    state = manager.get(ident)
                    if state['state'] != 'RUNNING':
                        break
                    time.sleep(.15)
                assert state['state'] == 'COMPLETE', state
                assert state['result']['source_preserved'] and state['result']['repeated'] == bool(i)
                assert ident not in doc['job_ids']
                doc['job_ids'].append(ident)
                doc['scan_ids'].append(state['scan_id'])
                save()
            assert len(set(doc['scan_ids'])) == 1 and original_hashes == inventory(origin)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='chrome')
            for round_id in range(2):
                with studio(engine, data, base) as (url, api):
                    page = browser.new_page(viewport=dict(width=1280, height=800))
                    page.goto(url)
                    page.get_by_role('link', name='数据与共享', exact=True).click()
                    def wait_offset(endpoint, offset):
                        def matching(resp):
                            target = urlsplit(resp.url)
                            return (resp.request.method == 'GET' and target.path == '/api/'+endpoint
                                    and parse_qs(target.query).get('offset') == [str(offset)])
                        return page.expect_response(matching, timeout=120000)
                    if a.mode == 'multicore':
                        page.get_by_role('button', name='合并已有多核结果', exact=True).click()
                        panel = page.get_by_role('region', name='多核已有结果合并')
                        disclosure = panel.locator('button[aria-expanded]').first
                        expect(disclosure).to_be_visible(timeout=120000)
                        if disclosure.get_attribute('aria-expanded') == 'false':
                            disclosure.click()
                        earlier = panel.get_by_role('button', name='读取更早扫描批次')
                        expect(earlier).to_be_enabled(timeout=120000)
                        with wait_offset('history', 50) as resp:
                            earlier.click()
                        assert resp.value.ok
                        tail = resp.value.json()
                        first = api('/history?limit=50&offset=0')
                        eligible = [r['scan_id'] for r in first['items']+tail['items']
                                    if r['can_confirm'] and r['identity'].get('config_sha256')]
                        assert first['total'] == tail['total'] == 53 and len(tail['items']) == 3
                        assert len(eligible) == len(set(eligible))
                        select = panel.get_by_label('多核扫描 1', exact=True)
                        expect(select.locator('option')).to_have_count(len(eligible)+1, timeout=120000)
                        assert select.locator('option').evaluate_all('(els)=>els.map(x=>x.value)')[1:] == eligible
                        eligible_tail = [r['scan_id'] for r in tail['items'] if r['scan_id'] in eligible]
                        assert eligible_tail, tail['items']
                        select.select_option(eligible_tail[0])
                        expect(select).to_have_value(eligible_tail[0])
                        expect(earlier).to_have_count(0)
                        doc.update(rows=53, eligible=len(eligible), selected=eligible_tail[0])
                    else:
                        page.get_by_role('tab',name='旧结果迁移',exact=True).click()
                        panel = page.get_by_role('region',name='旧结果只读迁移',exact=True)
                        panel.locator('summary').filter(has_text='迁移历史与中断诊断').click()
                        panel.get_by_role('button',name='刷新迁移历史').click()
                        rows = panel.locator('.history-row')
                        expect(rows).to_have_count(50,timeout=120000)
                        with wait_offset('migrations',50) as resp:
                            panel.get_by_role('button', name='下一页迁移').click()
                        last = resp.value.json()
                        assert resp.value.ok and last['total']==51 and len(last['items'])==1
                        assert last['items'][0]['id']==doc['job_ids'][0]
                        expect(rows).to_have_count(1)
                        expect(rows.first).to_contain_text(last['items'][0]['started'])
                        with wait_offset('migrations',0) as resp:
                            panel.get_by_role('button',name='上一页迁移').click()
                        first=resp.value.json()
                        assert resp.value.ok and [r['id'] for r in first['items']]==list(reversed(doc['job_ids'][1:]))
                        expect(rows).to_have_count(50)
                        expect(rows.first).to_contain_text(first['items'][0]['started'])
                        doc['rows']=51
                    page.screenshot(path=base/f'pages-{round_id}.png')
                    page.close()
            browser.close()
        doc['passed']=True
        doc['checked_controls']=(['F07-MulticoreCenter-007'] if a.mode=='multicore'
                                 else ['F10-MigrationCenter-010','F10-MigrationCenter-011'])
    except Exception:
        import traceback
        doc['error']=traceback.format_exc()
        raise
    finally:
        save()


if __name__=='__main__':
    main()