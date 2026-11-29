"""Open two isolated real Studio instances, merge conflicting human decisions and exercise storage recovery."""
import argparse
from contextlib import ExitStack, closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import traceback
import uuid
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright
from validate_release_workflow import studio


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read_events(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        return [json.loads(payload) for (payload,) in conn.execute('SELECT payload FROM events ORDER BY rowid')]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('engine', 'package', 'evidence'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    engine, package, evidence = [x.resolve() for x in (args.engine, args.package, args.evidence)]
    evidence.mkdir(parents=True, exist_ok=False)
    slot = engine / 'workspace/data-roots' / ('review-pair-' + uuid.uuid4().hex[:10])
    roots = [slot / label for label in ('first', 'second')]
    result = dict(passed=False, engine=str(engine), input_sha256=digest(package), roots=list(map(str, roots)), steps=[])
    def save(step=None):
        if step:
            result['steps'].append(step)
        (evidence / 'receipt.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), 'utf-8')

    def link(page, name):
        page.get_by_role('link', name=name, exact=True).click()

    def button(area, name):
        return area.get_by_role('button', name=name, exact=True)

    def variable(page):
        link(page, '变量与风险')
        page.get_by_label('查找变量、文件或规范身份', exact=True).fill('g_counter')
        button(page, '搜索').click()
        page.locator('.symbol').filter(has_text='g_counter').first.click()
        expect(page.locator('.detail-heading h2')).to_have_text('g_counter')

    def decide(page, reviewer, label):
        form = page.get_by_label('依据 / 修改或撤销理由', exact=True)
        if not form.is_visible():
            page.locator('.review-toggle button').click()
        page.get_by_label('确认者', exact=True).fill(reviewer)
        form.fill('隔离样例的多人冲突与归档验收，记录由 ' + reviewer + ' 提交。')
        button(page, label).click()
        expect(page.locator('.activity')).to_have_count(0)

    def download(page, name, dest):
        link(page, '数据与共享')
        page.get_by_role('tab', name='结果交接').click()
        button(page, name).click()
        with page.expect_download(timeout=90000) as pending:
            button(page, '下载结果包').first.click(timeout=90000)
        pending.value.save_as(dest)
        return dest

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        pages = []
        try:
            with ExitStack() as services:
                for root in roots:
                    url, _ = services.enter_context(studio(engine, root, evidence))
                    page = browser.new_page(viewport={'width': 1366, 'height': 768}, accept_downloads=True)
                    pages.append(page)
                    page.goto(url)
                    link(page, '数据与共享')
                    page.get_by_label('选择 .ecra-report', exact=True).set_input_files(package)
                    button(page, '打开导入归档').first.click(timeout=90000)
                    variable(page)
                scans = [next((root / 'scans').glob('*/scan.db')).parent for root in roots]
                ledgers = [scan / 'reviews.db' for scan in scans]
                original_events = read_events(ledgers[0])
                assert len(original_events) == 1 and original_events == read_events(ledgers[1])
                static = digest(scans[0] / 'scan.db')
                assert digest(scans[1] / 'scan.db') == static
                for page, author, label in zip(pages, ('甲', '乙'), ('确认有风险', '确认无风险')):
                    decide(page, author, label)
                forks = [read_events(path) for path in ledgers]
                assert all(len(branch) == 2 and branch[0] == original_events[0] for branch in forks)
                assert forks[0][-1]['parents'] == forks[1][-1]['parents'] == [original_events[0]['event_id']]
                save('两个独立服务签署同一原事件的两个分支，两份原始静态库一致')
                link(pages[0],'项目概览')
                button(pages[0],'人工确认有风险 1').click()
                expect(pages[0].locator('.symbol')).to_have_count(1)
                expect(pages[0].locator('.symbol').first).to_contain_text('g_counter')
                delta = download(pages[0], '导出人工确认增量', evidence / 'branch.ecra-review-delta')
                second = pages[1]
                link(second, '数据与共享')
                second.locator('input[accept=".ecra-review-delta"]').set_input_files(delta)
                expect(second.get_by_text('人工确认已合并', exact=True).first).to_be_visible(timeout=90000)
                link(second,'项目概览')
                button(second,'人工记录冲突 1').click()
                expect(second.locator('.symbol')).to_have_count(1)
                expect(second.locator('.symbol').first).to_contain_text('g_counter')
                variable(second)
                form = second.get_by_label('依据 / 修改或撤销理由', exact=True)
                if not form.is_visible():
                    second.locator('.review-toggle button').click()
                expect(button(second, '合并冲突并保留待核实')).to_be_visible()
                second.screenshot(path=evidence / '01-conflict.png')
                assert len(read_events(ledgers[1])) == 3
                decide(second, '联合核对', '合并冲突并保留待核实')
                merged = read_events(ledgers[1])
                assert len(merged) == 4 and set(merged[-1]['parents']) == {branch[-1]['event_id'] for branch in forks}
                assert merged[-1]['decision'] == 'NEED_MORE_EVIDENCE'
                assert read_events(ledgers[0]) == forks[0]
                save('合并真实增量后保留双头冲突，显式和解事件引用两份父事件')
                # Only test-generated, unreferenced object bytes are eligible for this operation.
                payload = (b'ECRA unreferenced acceptance object\n' * 60000)
                name = sha256(payload).hexdigest()
                extras = [scan / 'evidence' / name for scan in scans]
                protected = {p.name: digest(p) for p in (scans[1] / 'evidence').iterdir() if p.is_file()}
                for path in extras:
                    with path.open('xb') as stream:
                        stream.write(payload)
                extra_bytes={name:len(payload)}
                for i in range(52):
                    raw=f'Unreferenced private acceptance attachment {i:02d}.'.encode()
                    ident=sha256(raw).hexdigest()
                    with (scans[1]/'evidence'/ident).open('xb') as stream:
                        stream.write(raw)
                    extra_bytes[ident]=len(raw)
                link(second, '数据与共享')
                second.get_by_role('tab', name='空间与清理').click()
                with second.expect_response(lambda resp:resp.url.endswith('/api/storage') and resp.ok):
                    button(second,'更新空间占用').click()
                expect(second.get_by_text('采样时间',exact=False).first).not_to_contain_text('尚未读取')
                panel = second.get_by_role('region', name='安全空间整理')
                def preview():
                    button(panel, '生成回收预览').click()
                    entries=panel.locator('.cleanup-files article')
                    expect(entries).to_have_count(50,timeout=90000)
                    current=lambda:set(entries.locator('p.identity').filter(has_text='SHA-256：').all_text_contents())
                    first=current()
                    button(panel,'下一页候选').click()
                    expect(entries).to_have_count(3)
                    assert first|current()=={'SHA-256：'+x for x in extra_bytes}
                    button(panel,'上一页候选').click()
                    expect(entries).to_have_count(50)
                    assert current()==first
                def quarantine():
                    panel.get_by_role('checkbox').check()
                    button(panel, '确认隔离暂存').click()
                    expect(button(panel, '恢复原路径')).to_be_visible(timeout=90000)
                    assert not extras[1].exists() and digest(extras[0]) == name
                preview()
                quarantine()
                button(panel, '恢复原路径').click()
                expect(panel.get_by_role('heading', name='已恢复', exact=True)).to_be_visible(timeout=90000)
                assert digest(extras[1]) == name
                assert all(digest(scans[1]/'evidence'/key)==key for key in extra_bytes)
                save('53 个无引用测试对象跨页逐一核对，隔离后恢复的全部字节一致，另一数据根的同名文件保留')
                preview()
                quarantine()
                panel.get_by_role('checkbox').check()
                button(panel, '确认永久释放').click()
                expect(panel.get_by_role('heading', name='释放结束', exact=True)).to_be_visible(timeout=90000)
                second.screenshot(path=evidence / '02-after-purge.png')
                assert not extras[1].exists() and digest(extras[0]) == name
                assert all(digest(scans[1] / 'evidence' / key) == value for key, value in protected.items())
                assert all(not (scans[1]/'evidence'/key).exists() for key in extra_bytes)
                panel.get_by_text('整理历史与故障恢复',exact=True).click()
                button(panel,'刷新整理历史').click()
                history=panel.locator('.history-row').filter(has_text='永久释放')
                button(history.first,'查看计划与恢复').click()
                expect(panel.get_by_role('heading',name='释放结束')).to_be_visible()
                result['checked_controls']=['F08-App-001','F08-App-002','F07-App-060','F11-CleanupCenter-002','F11-CleanupCenter-003','F11-CleanupCenter-008','F11-CleanupCenter-009','F11-CleanupCenter-010']
                result.update(released_bytes=sum(extra_bytes.values()),release_count=len(extra_bytes), kept_evidence_files=len(protected), static_sha256=static,
                              object_sha256=name, merged_events=len(merged))
                save('永久释放仅移除被验证为无引用的样例对象，其余归档证据保持逐字节一致')
            with studio(engine, roots[1], evidence) as (url, _):
                second.goto(url)
                link(second, '历史与对比')
                button(second, '打开结果').first.click()
                variable(second)
                expect(second.locator('.conclusion')).to_contain_text('暂无法确认')
                assert read_events(ledgers[1]) == merged and digest(scans[1] / 'scan.db') == static
                package_after = download(second, '导出标准完整包', evidence / 'resolved.ecra-report')
                with ZipFile(package_after) as z:
                    assert sha256(z.read(next(k for k in z.namelist() if k.split('/')[-1] == 'scan.db'))).hexdigest() == static
                    assert z.testzip() is None
                result['passed'] = True
                save('关闭服务后重开，和解记录、变量详情与导出的静态库一致')
        except BaseException:
            result['error'] = traceback.format_exc()
            for page in pages:
                try:
                    page.screenshot(path=evidence / ('error-' + str(pages.index(page)) + '.png'))
                    (evidence / ('error-' + str(pages.index(page)) + '.txt')).write_text(page.locator('body').inner_text(), 'utf8')
                except Exception:
                    pass
            save()
            raise
        finally:
            browser.close()


if __name__ == '__main__':
    main()
