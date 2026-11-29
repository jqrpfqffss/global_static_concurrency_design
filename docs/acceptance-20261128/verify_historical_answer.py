"""Read a real superseded signed answer after report transfer and two independent Studio starts."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile
import uuid
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright


def ledger(scan):
    uri = (scan / 'reviews.db').resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        return list(connection.execute(
            'SELECT sequence, finding_id, state, hash, payload FROM ai_events ORDER BY sequence'
        ))


def sha(path):
    with path.open('rb') as handle:
        hashed = hashlib.sha256()
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            hashed.update(block)
    return hashed.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scripts', 'scan', 'project', 'evidence'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--finding-id', required=True)
    args = parser.parse_args()
    engine, scripts, src, project = [p.resolve(strict=True) for p in (args.engine, args.scripts, args.scan, args.project)]
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    evidence = Path(tempfile.mkdtemp(prefix='history-', dir=evidence)) if any(evidence.iterdir()) else evidence
    sys.path[:0] = [str(engine), str(scripts)]
    from ecra.report_package import export_report
    from ecra.review import verify_receipt
    from validate_release_workflow import import_from_ui, studio

    fid = args.finding_id
    rows = ledger(src)
    source_hashes = [(seq, ident, digest) for seq, ident, _, digest, _ in rows]
    old_answers = []
    for _, ident, state, digest, raw in rows:
        if ident == fid and state == 'DONE':
            assert hashlib.sha256(raw.encode()).hexdigest() == digest
            record = json.loads(raw)
            answer = verify_receipt(project, src / 'review', record)
            assert answer == record['answer'] and answer['finding_id'] == fid
            old_answers.append(answer)
    assert old_answers and [row[2] for row in rows if row[1] == fid][-1] == 'TECH_FAILED'
    if src.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or any(
            file.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT for file in src.rglob('*')):
        raise ValueError('Use a closed fixture whose files all belong to the selected scan directory')
    slot = uuid.uuid4().hex[:12]
    area = engine / 'workspace/data-roots'
    sender, data = area / ('historical-sender-' + slot), area / ('historical-reader-' + slot)
    source_copy = sender / 'scans' / src.name
    shutil.copytree(src, source_copy)
    package = sender / 'exports/signed-history.ecra-report'
    export_report(source_copy, package)
    result = dict(engine=str(engine), source=str(src), data=str(data), scan_id=src.name, finding_id=fid,
                  static_sha256=sha(src / 'scan.db'), package=str(package), package_sha256=sha(package),
                  historical_answers=len(old_answers), signed_answers_sha256=[
                      hashlib.sha256(json.dumps(a, ensure_ascii=False, sort_keys=True).encode()).hexdigest() for a in old_answers
                  ], observations=[], checked_controls=[], passed=False)
    def save():
        tmp = evidence / 'receipt.new'
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
        tmp.replace(evidence / 'receipt.json')
    save()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        for turn in range(2):
            page = browser.new_page(viewport={'width': 1366, 'height': 768})
            with studio(engine, data, evidence) as (url, api):
                page.goto(url)
                if turn == 0:
                    page.get_by_role('link', name='数据与共享', exact=True).click()
                    import_from_ui(page, api, package, result.setdefault('import_progress', []))
                    page.get_by_role('button', name='打开导入归档').first.click(timeout=150000)
                else:
                    page.get_by_role('link', name='历史与对比', exact=True).click()
                    page.get_by_label('归档 ' + src.name, exact=True).get_by_role('button', name='打开结果', exact=True).click()
                page.get_by_role('link', name='OpenCode 复核', exact=True).click()
                endpoint = '/scans/' + src.name + '/ai'
                before = api(endpoint)
                page.get_by_label('查找复核变量或文件').fill(fid)
                with page.expect_response(lambda r: urlsplit(r.url).path == '/api' + endpoint
                                          and parse_qs(urlsplit(r.url).query).get('search') == [fid]) as fetched:
                    page.get_by_role('button', name='搜索复核结果', exact=True).click()
                assert fetched.value.ok
                item, = fetched.value.json()['items']
                assert item['finding_id'] == fid and item['state'] == 'TECH_FAILED' and item['outcome'] == 'unresolved'
                page.locator('.ai-table tbody').get_by_role('button', name=item['name'] or fid, exact=True).click()
                detail = page.locator('.inspector-detail')
                expect(detail).to_contain_text('本项尚无当前有效的复核结论，不能判定安全。')
                history = detail.locator('details').filter(has=page.get_by_text('历史答复（不作为当前结论）', exact=True))
                history.locator('summary').click(timeout=30000)
                expect(history.locator('pre')).to_have_count(len(old_answers))
                actual = [json.loads(pre.inner_text()) for pre in history.locator('pre').all()]
                assert actual == list(reversed(old_answers))
                page.screenshot(path=evidence / f'0{turn+1}-signed-history.png')
                history.locator('summary').click()
                expect(history.locator('pre').first).to_be_hidden()
                after = api(endpoint)
                assert after['groups'] == before['groups'] and after['progress'] == before['progress']
                result['observations'].append(dict(launch=turn+1, state=item['state'], outcome=item['outcome'],
                                                   groups=after['groups'], progress=after['progress'], original_answers_match=True))
                save()
            page.close()
        browser.close()
    dest = data / 'scans' / src.name
    assert sha(dest / 'scan.db') == result['static_sha256'] == sha(src / 'scan.db')
    for scan in (src, dest):
        assert [(seq, ident, digest) for seq, ident, _, digest, _ in ledger(scan)] == source_hashes
    result.update(passed=True, ledger_unchanged=True, checked_controls=['F09-ReviewCenter-020'])
    save()


if __name__ == '__main__':
    main()
