"""Reopen a signed native archive and resume the actual third-page pending identity."""
import argparse
import json
from pathlib import Path
import sys
import traceback
import uuid

from playwright.sync_api import expect, sync_playwright
from verify_catalog_history_pages import copy_archive, digest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('engine','scripts','archive','evidence'):
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--expect-old',action='store_true')
    a=parser.parse_args()
    engine=a.engine.resolve(strict=True);source=a.archive.resolve(strict=True);folder=a.evidence.resolve()
    folder.mkdir(parents=True,exist_ok=False)
    data=engine/'workspace/data-roots'/('resume-pages-'+uuid.uuid4().hex)
    archive=data/'scans'/source.name
    archive.parent.mkdir(parents=True)
    original=copy_archive(source,archive)
    sys.path.insert(0,str(a.scripts.resolve(strict=True)))
    from validate_release_workflow import studio
    doc=dict(engine=str(engine),original=str(source),scan=source.name,data=str(data),passed=False)
    def open_queue(page,url):
        page.goto(url)
        page.get_by_role('link',name='历史与对比',exact=True).click()
        page.get_by_label('归档 '+source.name,exact=True).get_by_role('button',name='打开结果').click()
        expect(page.get_by_role('heading',name='按优先级查看与处理')).to_be_visible()
        page.get_by_role('link',name='人工确认',exact=True).click()
        expect(page.locator('.list-panel .page-controls')).to_contain_text('1–50')
        page.wait_for_load_state('networkidle')
    def position_write(response):
        return (response.url.endswith('/position') and response.request.method=='PUT'
                and bool(response.request.post_data_json.get('symbol_id')))
    try:
        expect.set_options(timeout=90000)
        with sync_playwright() as pw:
            for restart in (False,True):
                with studio(engine,data,folder) as (url,unused_api):
                    browser=pw.chromium.launch(channel='chrome')
                    try:
                        page=browser.new_page(viewport={'width':1360,'height':820})
                        page.set_default_timeout(90000)
                        open_queue(page,url)
                        if not restart:
                            for low in (51,101):
                                page.get_by_role('button',name='下一页',exact=True).click()
                                expect(page.locator('.list-panel .page-controls')).to_contain_text(f'{low}–')
                            card=page.locator('.symbol').nth(2)
                            doc['saved_name']=card.locator('strong').inner_text()
                            with page.expect_response(position_write) as saved:
                                card.click()
                            assert saved.value.ok
                            doc['saved']=saved.value.request.post_data_json
                            assert doc['saved']['offset']==100
                            expect(page.locator('.detail-heading h2')).to_have_text(doc['saved_name'])
                            page.screenshot(path=folder/'saved-page-three.png')
                        else:
                            with page.expect_response(position_write) as restored:
                                page.get_by_role('button',name='继续上次位置',exact=True).click()
                            assert restored.value.ok
                            doc['restored']=restored.value.request.post_data_json
                            keys=('symbol_id','evidence_side','offset')
                            same=all(doc['saved'][k]==doc['restored'][k] for k in keys)
                            doc['same_identity_and_page']=same
                            if a.expect_old:
                                assert not same and doc['restored']['offset']==0
                            else:
                                assert same,(doc['saved'],doc['restored'])
                                expect(page.locator('.detail-heading h2')).to_have_text(doc['saved_name'])
                            page.screenshot(path=folder/'reopened-page.png')
                    finally:
                        browser.close()
        doc['static_unchanged']=original['scan.db']==digest(archive/'scan.db')==digest(source/'scan.db')
        assert doc['static_unchanged']
        doc['passed']=same and not a.expect_old
        return 0
    except Exception:
        doc['error']=traceback.format_exc()
        raise
    finally:
        (folder/'receipt.json').write_text(json.dumps(doc,ensure_ascii=False,indent=2),'utf8')


if __name__=='__main__':
    raise SystemExit(main())
