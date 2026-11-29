"""Resume a saved review while a genuine summary and pending-list read overlap."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import traceback
from urllib.parse import parse_qs, urlsplit
import uuid

from playwright.async_api import async_playwright, expect
from verify_catalog_history_pages import copy_archive, digest


async def exercise(url, scan, folder, result, old):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel='chrome')
        page = await browser.new_page(viewport={'width': 1280, 'height': 800})
        page.set_default_timeout(60000)
        summary_seen, release_summary = asyncio.Event(), asyncio.Event()
        list_seen, other_list = asyncio.Event(), asyncio.Event()
        release_first, release_other = asyncio.Event(), asyncio.Event()
        try:
            await page.goto(url)
            await page.get_by_role('link', name='历史与对比', exact=True).click()
            await page.get_by_label('归档 '+scan, exact=True).get_by_role('button', name='打开结果').click()
            await expect(page.get_by_role('heading', name='按优先级查看与处理')).to_be_visible()
            await page.get_by_role('link', name='变量与风险', exact=True).click()
            async with page.expect_response(lambda r: r.url.endswith('/position') and r.request.method == 'PUT') as location:
                await page.locator('.symbol').filter(has_text='g_counter').click()
            assert (await location.value).ok
            await expect(page.locator('.detail-heading h2')).to_have_text('g_counter')
            await page.get_by_role('link', name='项目概览', exact=True).click()
            await expect(page.get_by_role('heading', name='按优先级查看与处理')).to_be_visible()
            await page.wait_for_load_state('networkidle')
            async def summary(route):
                response = await route.fetch()
                body = await response.json()
                assert response.ok and body['binding']['scan_id'] == scan
                result['summary_revision'] = body['result_revision']
                summary_seen.set()
                await release_summary.wait()
                await route.fulfill(response=response)
            async def pending(route):
                query = parse_qs(urlsplit(route.request.url).query)
                if (not summary_seen.is_set() or query.get('review_scope') != ['pending']
                        or query.get('limit') != ['50']):
                    return await route.continue_()
                number = len(result['list_requests'])
                row = {'number': number+1}
                result['list_requests'].append(row)
                response = await route.fetch()
                body = await response.json()
                row.update(status=response.status, revision=body['result_revision'],
                           ids=[obj['symbol_id'] for obj in body['items']])
                assert response.ok and 'c:@g_counter' in row['ids']
                if number:
                    other_list.set()
                    await release_other.wait()
                else:
                    list_seen.set()
                    await release_first.wait()
                await route.fulfill(response=response)
            await page.route('**/scans/'+scan+'/summary', summary, times=1)
            await page.route('**/scans/'+scan+'/symbols?**', pending)
            await page.get_by_role('link', name='人工确认', exact=True).click()
            await asyncio.wait_for(summary_seen.wait(), 60)
            async with page.expect_response(lambda r: r.url.endswith('/position') and r.request.method == 'GET') as saved:
                await page.get_by_role('button', name='继续上次位置').click()
            position = await (await saved.value).json()
            assert position['symbol_id'] == 'c:@g_counter', position
            result['saved_symbol'] = position['symbol_id']
            await asyncio.wait_for(list_seen.wait(), 60)
            async with page.expect_request_finished(lambda r: r.url.endswith('/summary')):
                release_summary.set()
            if old:
                await asyncio.wait_for(other_list.wait(), 60)
            async with page.expect_request_finished(lambda r: '/symbols?' in r.url and 'review_scope=pending' in r.url):
                release_first.set()
            await page.evaluate('() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))')
            release_other.set()
            await expect(page.locator('.symbol').filter(has_text='g_counter')).to_be_visible()
            if old:
                await expect(page.get_by_role('heading', name='选择左侧对象查看完整证据')).to_be_visible()
            else:
                await expect(page.locator('.detail-heading h2')).to_have_text('g_counter')
            await expect(page.get_by_role('button', name='继续上次位置')).to_be_enabled()
            selected = await page.locator('.detail-heading h2').all_inner_texts()
            result.update(selected=selected, reproduced=not selected, resumed=selected==['g_counter'])
            assert all(r['revision'] == result['summary_revision'] for r in result['list_requests'])
            await page.screenshot(path=folder/'after-resume.png')
        finally:
            release_summary.set()
            release_first.set()
            release_other.set()
            await browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scripts', 'archive', 'evidence'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--expect-old', action='store_true')
    args = parser.parse_args()
    engine, source = args.engine.resolve(strict=True), args.archive.resolve(strict=True)
    dest = args.evidence.resolve()
    dest.mkdir(parents=True, exist_ok=False)
    data = engine/'workspace/data-roots'/('resume-list-'+uuid.uuid4().hex)
    archive = data/'scans'/source.name
    archive.parent.mkdir(parents=True)
    original = copy_archive(source, archive)
    sys.path.insert(0, str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import studio
    result = dict(passed=False, engine=str(engine), data=str(data), original=str(source),
                  scan=source.name, expect_old=args.expect_old, list_requests=[])
    try:
        with studio(engine, data, dest) as (url, unused_api):
            asyncio.run(exercise(url, source.name, dest, result, args.expect_old))
        result['static_before'] = original['scan.db']
        result['static_after'] = digest(archive/'scan.db')
        assert result['static_after'] == result['static_before'] == digest(source/'scan.db')
        result['passed'] = result['resumed'] and not args.expect_old
        return int(not (result['reproduced'] if args.expect_old else result['passed']))
    except Exception:
        result['error'] = traceback.format_exc()
        raise
    finally:
        (dest/'receipt.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), 'utf8')


if __name__ == '__main__':
    raise SystemExit(main())
