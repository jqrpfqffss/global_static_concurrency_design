"""Check history selection, frozen review inputs, and temporary detail-read failure against closed real tasks."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.parse import urlsplit
import uuid

from playwright.sync_api import expect, sync_playwright


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('engine', 'scripts', 'closed-data', 'evidence'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    root = args.engine.resolve(strict=True)
    src = args.closed_data.resolve(strict=True)
    evidence = args.evidence.resolve()
    try:
        evidence.mkdir(parents=True)
    except FileExistsError:
        evidence = Path(tempfile.mkdtemp(prefix='ECRA-tasks-', dir=evidence))
    sys.path.insert(0, str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import studio
    rows = {}
    for meta in (src / 'work/tasks').glob('*/task.json'):
        task = json.loads(meta.read_text('utf-8-sig'))
        assert task['state'] not in ('RUNNING', 'STOP_REQUESTED')
        frozen = meta.with_name('review-materials.json')
        if frozen.is_file() and meta.with_name('console.log').is_file():
            rows[task['id']] = dict(manifest=digest(frozen), log=digest(meta.with_name('console.log')))
    assert len(rows) >= 2, 'Select a completed private run with at least two review tasks'
    data = root / 'workspace/data-roots' / ('inspect-real-tasks-' + uuid.uuid4().hex[:12])
    shutil.copytree(src, data)
    receipt = dict(engine=str(root), source=str(src), data=str(data), originals=rows, observed={}, passed=False)
    def save():
        tmp = evidence / 'receipt.new'
        tmp.write_text(json.dumps(receipt, indent=2, ensure_ascii=False), 'utf8')
        tmp.replace(evidence / 'receipt.json')
    save()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()
        try:
            with studio(root, data, evidence) as (url, api):
                page.goto(url)
                page.get_by_role('link', name='扫描任务', exact=True).click()
                history = page.locator('.task-history')
                history.locator('summary').click()
                details = page.locator('.task-detail > p.identity')
                actual = api('/tasks')['items']
                selected = [item for item in actual if item['id'] in rows][:2]
                for row in selected:
                    ident = row['id']
                    history.get_by_role('button').filter(has_text=str(row['started'])).click()
                    expect(details).to_contain_text(ident, timeout=60000)
                    result = api('/tasks/' + ident)
                    frozen = result['review_materials']
                    assert frozen['status'] == 'FROZEN'
                    documents = frozen['documents']
                    section = page.locator('.task-controls details').filter(has_text='本任务实际使用的复核资料')
                    if not section.evaluate('el => el.open'):
                        section.locator('summary').click()
                    assert documents
                    for name, entry in documents.items():
                        expect(section).to_contain_text(name)
                        expect(section).to_contain_text(entry['sha256'])
                    receipt['observed'][ident] = dict(state=result['state'], mode=result['mode'],
                                                     documents={k:v['sha256'] for k,v in documents.items()})
                page.screenshot(path=evidence/'01-real-history-and-materials.png')
                pattern='**/api/tasks/' + ident + '?*'
                def fail_request(route):
                    route.abort('connectionfailed')
                page.route(pattern, fail_request)
                warn = page.get_by_role('alert').filter(has_text='任务状态暂时无法读取')
                expect(warn).to_be_visible(timeout=60000)
                warn.locator('summary').click()
                reason = warn.locator('details')
                expect(reason).to_be_visible()
                expect(details).to_contain_text(ident)
                receipt['while_read_failed']=dict(reason=reason.inner_text(), retained=details.inner_text())
                assert len(receipt['while_read_failed']['reason'].strip())>len('查看读取失败原因')
                page.screenshot(path=evidence/'02-detail-read-interrupted.png')
                with page.expect_response(lambda r: urlsplit(r.url).path=='/api/tasks/'+ident and r.ok, timeout=60000):
                    page.unroute(pattern, fail_request)
                expect(warn).to_have_count(0,timeout=60000)
                expect(details).to_contain_text(ident)
            with studio(root, data, evidence) as (url, api):
                page.goto(url)
                page.get_by_role('link', name='扫描任务', exact=True).click()
                page.locator('.task-history summary').click()
                for row in selected:
                    ident = row['id']
                    page.locator('.task-history').get_by_role('button').filter(has_text=str(row['started'])).click()
                    expect(page.locator('.task-detail > p.identity')).to_contain_text(ident, timeout=60000)
                    reopened=api('/tasks/'+ident)
                    assert reopened['state']==receipt['observed'][ident]['state']
                    assert {k:v['sha256'] for k,v in reopened['review_materials']['documents'].items()}==receipt['observed'][ident]['documents']
                    for base in [src,data]:
                        p=base/'work/tasks'/ident
                        assert digest(p/'console.log')==rows[ident]['log'] and digest(p/'review-materials.json')==rows[ident]['manifest']
                receipt.update(passed=True, checked_controls=['F04-TaskCenter-001','F04-TaskCenter-008','F04-TaskCenter-012'])
                save()
        except Exception:
            import traceback
            receipt['error']=traceback.format_exc();save()
            raise
        finally:
            browser.close()


if __name__=='__main__':
    main()
