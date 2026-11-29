"""Reorder two genuine migration-list responses and check the user's latest navigation."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import traceback
import uuid
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright, expect
from verify_catalog_history_pages import copy_archive

def digest_rows(path):
    with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
        assert db.execute('PRAGMA quick_check').fetchone() == ('ok',)
        rows = db.execute('SELECT id,started,state,payload FROM jobs ORDER BY started DESC').fetchall()
    assert len(rows) == len({r[0] for r in rows}) == 51
    assert all(row[2] == 'COMPLETE' for row in rows)
    return rows, hashlib.sha256(json.dumps(rows, ensure_ascii=True).encode('ascii')).hexdigest()

async def check(url, folder, rows, result, expect_old):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel='chrome')
        page = await browser.new_page(viewport={'width':1280,'height':800})
        try:
            await page.goto(url)
            await page.get_by_role('link',name='数据与共享',exact=True).click()
            await page.get_by_role('tab',name='旧结果迁移',exact=True).click()
            panel = page.get_by_role('region',name='旧结果只读迁移',exact=True)
            await panel.locator('summary').filter(has_text='迁移历史与中断诊断').click()
            displayed = panel.locator('.history-row')
            await expect(displayed).to_have_count(50,timeout=120000)
            await expect(displayed.first).to_contain_text(rows[0][1])
            captured, release, fulfilled = asyncio.Event(), asyncio.Event(), asyncio.Event()
            route_info = {}
            async def hold_first(route):
                response = await route.fetch()
                payload = await response.json()
                route_info.update(status=response.status,offset=payload['offset'],first=payload['items'][0]['id'],total=payload['total'])
                captured.set()
                await release.wait()
                await route.fulfill(response=response)
                fulfilled.set()
            await page.route('**/api/migrations?offset=0',hold_first,times=1)
            await panel.get_by_role('button',name='刷新迁移历史').click()
            await asyncio.wait_for(captured.wait(),120)
            assert route_info == {'status':200,'offset':0,'first':rows[0][0],'total':51}, route_info
            def migration_page(response,offset):
                u=urlsplit(response.url)
                return u.path=='/api/migrations' and parse_qs(u.query).get('offset')==[str(offset)]
            async with page.expect_response(lambda r:migration_page(r,50),timeout=120000) as last:
                await panel.get_by_role('button',name='下一页迁移').click()
            packet = await (await last.value).json()
            assert packet['total']==51 and [v['id'] for v in packet['items']]==[rows[-1][0]]
            await expect(displayed).to_have_count(1,timeout=120000)
            await expect(displayed.first).to_contain_text(rows[-1][1])
            await page.screenshot(path=folder/'latest-page.png')
            async with page.expect_request_finished(lambda req:urlsplit(req.url).path=='/api/migrations' and parse_qs(urlsplit(req.url).query).get('offset')==['0'],timeout=120000):
                release.set()
            await asyncio.wait_for(fulfilled.wait(),120)
            await page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
            if expect_old:
                await expect(displayed).to_have_count(50,timeout=15000)
            else:
                await expect(displayed).to_have_count(1,timeout=15000)
                await expect(displayed.first).to_contain_text(rows[-1][1])
            count=await displayed.count()
            result.update(earlier=route_info,newer={'status':200,'offset':50,'id':rows[-1][0]},after_late_response=count,
                          reproduced_stale_page=count==50,latest_page_preserved=count==1)
            await page.screenshot(path=folder/'after-earlier-response.png')
            if not expect_old:
                async with page.expect_response(lambda r:migration_page(r,0),timeout=120000):
                    await panel.get_by_role('button',name='上一页迁移').click()
                await expect(displayed).to_have_count(50,timeout=120000)
                await expect(displayed.first).to_contain_text(rows[0][1])
        finally:
            await browser.close()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('engine','scripts','source','evidence'):
        p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--expect-old',action='store_true')
    args=p.parse_args()
    engine=args.engine.resolve(strict=True)
    original=args.source.resolve(strict=True)/'work/migration-jobs'
    base=args.evidence.resolve();base.mkdir(parents=True,exist_ok=False)
    data=engine/'workspace/data-roots'/('migration-order-'+uuid.uuid4().hex)
    rows,before=digest_rows(original/'jobs.db')
    (data/'work').mkdir(parents=True)
    copy_archive(original,data/'work/migration-jobs')
    sys.path.insert(0,str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import studio
    result=dict(engine=str(engine),original=str(original),data=str(data),passed=False,expect_old=args.expect_old)
    try:
        with studio(engine,data,base) as (url,api):
            asyncio.run(check(url,base,rows,result,args.expect_old))
        _,after=digest_rows(original/'jobs.db')
        _,copy=digest_rows(data/'work/migration-jobs/jobs.db')
        result.update(before=before,after=after,copy=copy,original_unchanged=before==after==copy)
        assert result['original_unchanged']
        result['passed']=result['latest_page_preserved'] and not args.expect_old
        if result['passed']:result['checked_controls']=['F10-MigrationCenter-010','F10-MigrationCenter-011']
        return int(not (result['reproduced_stale_page'] if args.expect_old else result['passed']))
    except Exception:
        result['error']=traceback.format_exc()
        raise
    finally:
        (base/'receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')

if __name__=='__main__':
    raise SystemExit(main())
