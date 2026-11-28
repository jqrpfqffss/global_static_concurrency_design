"""Drive real export/import jobs and recovery from an interrupted summary read in an isolated Studio."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time
import traceback
import uuid
import zipfile

from playwright.sync_api import expect, sync_playwright


def digest(file):
    with file.open('rb') as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
        return h.hexdigest()


def archived_hash(package):
    with zipfile.ZipFile(package) as z:
        member, = [name for name in z.namelist() if name.rsplit('/', 1)[-1] == 'scan.db']
        return hashlib.sha256(z.read(member)).hexdigest()


def clone_closed_scan(source, target):
    if not (source / 'manifest.json').is_file():
        raise ValueError(f'No published fixture at {source}')
    shutil.copytree(source, target, ignore=shutil.ignore_patterns('reviews.db*'))
    if (source / 'reviews.db').is_file():
        with closing(sqlite3.connect((source / 'reviews.db').as_uri() + '?mode=ro', uri=True)) as original:
            with closing(sqlite3.connect(target / 'reviews.db')) as private:
                original.backup(private)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scripts', 'package', 'evidence'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--large-scan', type=Path)
    parser.add_argument('--mode', choices=('jobs', 'recovery'), required=True)
    args = parser.parse_args()
    engine, out, package = (p.resolve() for p in (args.engine, args.evidence, args.package))
    out.mkdir(parents=True, exist_ok=False)
    data = engine / 'workspace/data-roots' / ('progress-' + uuid.uuid4().hex[:10])
    sys.path.insert(0, str(args.scripts.resolve()))
    from validate_release_workflow import studio

    r = dict(engine=str(engine), data=str(data), mode=args.mode, input=str(package),
             input_sha256=digest(package), actions=[], transitions=[], passed=False)
    static = archived_hash(package)
    large = args.large_scan.resolve() if args.large_scan else None
    if args.mode == 'jobs':
        if large is None:
            parser.error('--large-scan is needed for the cancellation test')
        large_hash = digest(large / 'scan.db')
        clone_closed_scan(large, data / 'scans' / large.name)

    def save():
        temp = out / 'receipt.tmp'
        temp.write_text(json.dumps(r, ensure_ascii=False, indent=2), 'utf-8')
        temp.replace(out / 'receipt.json')

    def record(controls, observed, **details):
        r['actions'].append(dict(controls=controls, observed=observed, **details))
        save()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page(viewport=dict(width=1280, height=800), accept_downloads=True)
        page.set_default_timeout(25000)

        def button(scope, title):
            return scope.get_by_role('button', name=title, exact=True)

        def link(title):
            nav = page.get_by_role('navigation', name='主导航')
            if not nav.is_visible():
                button(page, '展开导航').click()
            nav.get_by_role('link', name=title, exact=True).click()

        def wait_job(api, kind, previous, expected):
            before, last, trace = time.monotonic(), None, []
            while time.monotonic() - before < 900:
                new = [row for row in api('/' + kind + '-jobs')['items'] if row['id'] not in previous]
                if len(new) > 1:
                    raise AssertionError(f'One action created several {kind} jobs')
                if new:
                    job = new[0]
                    step = job['state'], job['stage']
                    if step != last:
                        trace.append(dict(id=job['id'], state=step[0], stage=step[1],
                                          elapsed=round(time.monotonic() - before, 2)))
                        last = step
                    if job['state'] in ('FAILED', 'COMPLETE', 'CANCELLED', 'INTERRUPTED'):
                        r['transitions'].append(trace)
                        save()
                        assert job['state'] == expected, (job['id'], job['state'], job.get('error'))
                        return job
                page.wait_for_timeout(350)
            raise TimeoutError(f'{kind} job did not reach {expected}: {trace[-2:]}')

        def ids(api, kind):
            return {x['id'] for x in api('/' + kind + '-jobs')['items']}

        def show_history(kind, name, control_prefix):
            box = page.get_by_role('region', name=name + '进度')
            button(box, '更新进度').click()
            button(box, '隐藏' + name + '进度').click()
            expect(box.locator('article')).to_have_count(0)
            button(box, '显示' + name + '进度').click()
            expect(box.locator('article')).to_have_count(1)
            button(box, '查看' + name + '记录').click()
            expect(box.locator('article')).to_have_count(2)
            page.screenshot(path=out / (kind + '-two-jobs.png'))
            button(box, '收起' + name + '记录').click()
            expect(box.locator('article')).to_have_count(1)
            record([control_prefix + '-' + n for n in ('001', '002', '003', '004')],
                   '手动更新后隐藏、显示并展开两条不同已完成记录，再收起为最新一条。')

        try:
            with studio(engine, data, out) as (url, api):
                page.goto(url)
                link('数据与共享')
                reports = page.locator('input[accept=".ecra-report"]')
                import_box = page.get_by_role('region', name='导入进度')
                export_box = page.get_by_role('region', name='导出进度')
                prev = ids(api, 'import')
                reports.set_input_files(package)
                completed = wait_job(api, 'import', prev, 'COMPLETE')
                sid = completed['result']['scan_id']
                target = data / 'scans' / sid / 'scan.db'
                assert digest(target) == static and completed['result']['integrity_verified']
                r.update(scan=sid, static_sha256=static)
                open_import = button(import_box, '打开导入归档')
                open_import.first.click()
                expect(page.locator('.header-scan')).to_contain_text(sid)
                expect(page.get_by_role('heading', name='先处理需要核实的变量')).to_be_visible()
                record(['F10-ImportProgress-006'], '从已校验完整包打开正确批次，概览和原数据库摘要一致。')
                if args.mode == 'jobs':
                    link('数据与共享')
                    prev = ids(api, 'import')
                    reports.set_input_files(package)
                    again = wait_job(api, 'import', prev, 'COMPLETE')
                    assert again['result']['repeated'] and again['result']['scan_id'] == sid
                    show_history('import', '导入', 'F10-ImportProgress')
                    button(import_box, '继续人工确认').first.click()
                    expect(page.get_by_role('link', name='人工确认', exact=True)).to_have_attribute('aria-current', 'page')
                    expect(page.locator('.detail-heading h2').first).to_be_visible()
                    expect(page.locator('.header-scan')).to_contain_text(sid)
                    record(['F10-ImportProgress-007'], '从导入任务进入同批次的人工确认，并读取一个待办对象。')
                    link('数据与共享')
                    artifacts = {}
                    for kind, title in [('full', '导出标准完整包'), ('delta', '导出人工确认增量')]:
                        prev = ids(api, 'export')
                        button(page, title).click()
                        item = wait_job(api, 'export', prev, 'COMPLETE')
                        assert item['scan_id'] == sid and item['kind'] == kind
                        built = Path(item['result']['path'])
                        artifacts[kind] = (built, digest(built))
                    show_history('export', '导出', 'F07-ExportProgress')
                    with page.expect_download() as download:
                        button(export_box, '下载结果包').click()
                    downloaded = out / 'downloaded.ecra-review-delta'
                    download.value.save_as(downloaded)
                    assert digest(downloaded) == artifacts['delta'][1]
                    assert archived_hash(artifacts['full'][0]) == static
                    record(['F07-ExportProgress-006'], '浏览器实际下载的增量与生成文件字节一致，完整包中的扫描数据库与输入相同。')
                    link('历史与对比')
                    row = page.get_by_label('归档 ' + large.name, exact=True)
                    button(row, '打开结果').click()
                    expect(page.locator('.header-scan')).to_contain_text(large.name)
                    link('数据与共享')
                    prev = ids(api, 'export')
                    button(page, '导出标准完整包').click()
                    button(export_box, '取消导出').first.click()
                    cancelled = wait_job(api, 'export', prev, 'CANCELLED')
                    assert cancelled['scan_id'] == large.name
                    assert all(digest(p) == h for p, h in artifacts.values())
                    record(['F07-ExportProgress-005'], '取消活动千项归档导出，后台记录 CANCELLED，两份有效交付内容保持一致。', job=cancelled['id'])
                    prev = ids(api, 'export')
                    page.get_by_label('完整包压缩').select_option('deflate')
                    button(page, '导出标准完整包').click()
                    large_export = wait_job(api, 'export', prev, 'COMPLETE')
                    large_zip = Path(large_export['result']['path'])
                    assert archived_hash(large_zip) == large_hash
                    prev = ids(api, 'import')
                    reports.set_input_files(large_zip)
                    cancel = import_box.get_by_role('button', name=re.compile('^取消导入$'))
                    cancel.first.click()
                    stopped = wait_job(api, 'import', prev, 'CANCELLED')
                    assert digest(data / 'scans' / large.name / 'scan.db') == large_hash
                    record(['F10-ImportProgress-005'], '真实后端核验中取消千项结果包导入；原批次内容与输入仍一致。', job=stopped['id'])
                else:
                    page.set_viewport_size(dict(width=650, height=720))
                    menu = button(page, '展开导航')
                    nav = page.get_by_role('navigation', name='主导航')
                    expect(nav).to_be_hidden()
                    menu.click()
                    expect(nav).to_be_visible()
                    close_menu = button(page, '收起导航')
                    expect(close_menu).to_have_attribute('aria-expanded', 'true')
                    close_menu.click()
                    expect(nav).to_be_hidden()
                    page.set_viewport_size(dict(width=1280, height=800))
                    record(['F07-App-002'], '窄窗口打开并收回主导航；恢复桌面宽度后仍停留在原批次。')
                    button(page, '继续人工确认').first.click()
                    expect(page.get_by_role('link', name='人工确认', exact=True)).to_have_attribute('aria-current', 'page')
                    expect(page.locator('.detail-heading h2').first).to_be_visible()
                    selected_name = page.locator('.detail-heading h2').first.inner_text()
                    page.set_viewport_size(dict(width=650, height=720))
                    menu.click()
                    page.keyboard.press('Escape')
                    expect(menu).to_have_attribute('aria-expanded', 'false')
                    expect(page.locator('.detail-heading h2').first).to_have_text(selected_name)
                    page.set_viewport_size(dict(width=1280, height=800))
                    record(['F07-App-004'], '从概览继续人工确认后打开真实待办变量。')
                    pattern = '**/api/scans/*/summary'
                    rejected = []
                    def blocked(route):
                        rejected.append(route.request.url.rsplit('/', 2)[-2])
                        route.fulfill(status=503, content_type='application/json',
                                      body=json.dumps({'error': '验收专用的瞬时读取故障'}))
                    for route_name, slug, retry_id, history_id in [
                        ('项目概览', 'overview', 'F07-App-005', 'F07-App-006'),
                        ('变量与风险', 'variables', 'F07-App-014', 'F07-App-015'),
                    ]:
                        link(route_name)
                        page.route(pattern, blocked)
                        page.reload()
                        expect(page.get_by_role('heading', name='当前结果未能读取')).to_be_visible()
                        assert api('/scans/' + sid + '/summary')['binding']['scan_id'] == sid
                        button(page, '选择其他历史结果').click()
                        old = page.get_by_label('归档 ' + sid, exact=True)
                        expect(old).to_be_visible()
                        record([history_id], '摘要读取故障后可直接选择历史；真实后端仍能按原身份读取归档。')
                        link(route_name)
                        expect(page.get_by_role('heading', name='当前结果未能读取')).to_be_visible()
                        page.unroute(pattern, blocked)
                        button(page, '重试读取').click()
                        expect(page.get_by_role('heading', name='当前结果未能读取')).to_have_count(0)
                        expect(page.get_by_role('link', name=route_name, exact=True)).to_have_attribute('aria-current', 'page')
                        expect(page.locator('.header-scan')).to_contain_text(sid)
                        if slug == 'variables':
                            expect(page.locator('.symbol').first).to_be_visible()
                        else:
                            expect(page.get_by_role('heading', name='先处理需要核实的变量')).to_be_visible()
                        page.screenshot(path=out / (slug + '-recovered.png'))
                        record([retry_id], '重试后重新读取正确批次和当前页内容，数据库摘要未变化。', scan=sid)
                    assert rejected and set(rejected) == {sid}
            with studio(engine, data, out) as (url, api):
                page.goto(url)
                link('历史与对比')
                button(page.get_by_label('归档 ' + sid, exact=True), '打开结果').click()
                expect(page.locator('.header-scan')).to_contain_text(sid)
                assert digest(target) == static and digest(package) == r['input_sha256']
                if args.mode == 'jobs':
                    assert digest(large / 'scan.db') == large_hash
                    for kind, job_id in [('export', cancelled['id']), ('import', stopped['id'])]:
                        assert any(j['id'] == job_id and j['state'] == 'CANCELLED' for j in api('/' + kind + '-jobs')['items'])
                    assert all(digest(p) == h for p, h in artifacts.values())
                r['restart'] = '正式入口重开，可从历史读取原批次。原输入与静态扫描 SHA-256 均一致。'
                r['passed'] = True
        except Exception:
            r['error'] = traceback.format_exc()
            if not page.is_closed():
                page.screenshot(path=out / 'interrupted.png', timeout=12000)
                (out / 'interrupted.txt').write_text(page.locator('body').inner_text(), 'utf-8')
            raise
        finally:
            save()
            browser.close()


if __name__ == '__main__':
    main()
