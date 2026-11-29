"""Check that navigating away during a real detail response keeps the selected review identity."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import sys
import traceback
from urllib.parse import parse_qs, urlsplit
import uuid

from playwright.async_api import async_playwright, expect
from verify_catalog_history_pages import copy_archive, digest


async def open_archive(page, url, scan):
    await page.goto(url)
    await page.get_by_role('link', name='历史与对比', exact=True).click()
    await page.get_by_label('归档 '+scan, exact=True).get_by_role('button', name='打开结果').click()
    await expect(page.get_by_role('heading', name='按优先级查看与处理')).to_be_visible()


async def resume(page):
    button = page.get_by_role('button', name='继续上次位置')
    await expect(button).to_be_enabled()
    async with page.expect_response(lambda response: response.request.method == 'GET'
                                    and response.url.endswith('/position')) as response:
        await button.click()
    position = await response.value
    assert position.ok
    heading = page.locator('.detail-heading h2')
    await expect(heading).to_be_visible()
    return {'saved': await position.json(), 'selected': await heading.inner_text()}


async def operate(url, scan, folder, result, reopen=False):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel='chrome')
        page = await browser.new_page(viewport={'width': 1360, 'height': 820})
        page.set_default_timeout(60000)
        held, release = asyncio.Event(), asyncio.Event()
        try:
            await open_archive(page, url, scan)
            if reopen:
                await page.get_by_role('link', name='人工确认', exact=True).click()
                result['after_reopen'] = await resume(page)
                await page.screenshot(path=folder/'reopened.png')
                return

            await page.get_by_role('link', name='变量与风险', exact=True).click()
            def first_saved(response):
                return (response.request.method == 'PUT' and response.url.endswith('/position')
                        and response.request.post_data_json.get('symbol_id') == 'c:@g_counter')
            async with page.expect_response(first_saved) as first:
                await page.locator('.symbol').filter(has=page.get_by_text('g_counter', exact=True)).click()
            assert (await first.value).ok
            result['previous'] = 'c:@g_counter'

            async def hold_detail(route):
                response = await route.fetch()
                symbol = parse_qs(urlsplit(route.request.url).query).get('symbol_id')
                if symbol == ['c:@g_msgSP']:
                    assert response.ok
                    body = await response.body()
                    result['held_reply'] = {'status': response.status, 'bytes': len(body),
                                            'sha256': hashlib.sha256(body).hexdigest()}
                    held.set()
                    await release.wait()
                await route.fulfill(response=response)

            await page.route('**/scans/'+scan+'/human?**', hold_detail)
            await page.locator('.symbol').filter(has=page.get_by_text('g_msgSP', exact=True)).click()
            await expect(page.locator('.detail-heading h2')).to_have_text('g_msgSP')
            await asyncio.wait_for(held.wait(), 60)
            await page.screenshot(path=folder/'selected-during-read.png')
            await page.get_by_role('link', name='人工确认', exact=True).click()
            await expect(page.get_by_role('button', name='继续上次位置')).to_be_visible()
            release.set()
            result['after_switch'] = await resume(page)
            await page.screenshot(path=folder/'resumed.png')
        finally:
            release.set()
            await browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'archive', 'scripts', 'evidence'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    engine = args.engine.resolve(strict=True)
    source = args.archive.resolve(strict=True)
    folder = args.evidence.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    data = engine/'workspace/data-roots'/('quick-position-'+uuid.uuid4().hex)
    archive = data/'scans'/source.name
    archive.parent.mkdir(parents=True)
    original = copy_archive(source, archive)
    sys.path.insert(0, str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import studio
    result = {'engine': str(engine), 'original': str(source), 'scan': source.name,
              'data': str(data), 'expected': 'c:@g_msgSP', 'passed': False}
    try:
        with studio(engine, data, folder) as (url, _):
            asyncio.run(operate(url, source.name, folder, result))
        with studio(engine, data, folder) as (url, _):
            asyncio.run(operate(url, source.name, folder, result, reopen=True))
        result['static_unchanged'] = digest(archive/'scan.db') == original['scan.db'] == digest(source/'scan.db')
        result['passed'] = result['static_unchanged'] and all(
            result[key]['saved']['symbol_id'] == result['expected'] and result[key]['selected'] == 'g_msgSP'
            for key in ('after_switch', 'after_reopen'))
    except Exception:
        result['error'] = traceback.format_exc()
    finally:
        (folder/'receipt.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), 'utf8')
    return int(not result['passed'])


if __name__ == '__main__':
    raise SystemExit(main())
