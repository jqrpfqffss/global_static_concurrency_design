"""Check every real finding shown across an archived review queue; a single controlled read fault leaves the queue unchanged."""
import argparse
from collections import Counter
from pathlib import Path
import json
import sys
import uuid
from urllib.parse import parse_qs, urlsplit
from playwright.sync_api import expect,sync_playwright

from verify_coverage_drill import digest
from verify_progress_controls import clone_closed_scan


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for n in ('engine','scripts','archive','evidence'):
        parser.add_argument('--'+n,type=Path,required=True)
    args=parser.parse_args()
    engine,archive,ev=(v.resolve() for v in (args.engine,args.archive,args.evidence))
    sys.path.insert(0,str(args.scripts.resolve(strict=True)));sys.path.insert(0,str(engine))
    from validate_release_workflow import studio
    from ecra.scan_persistence import runtime
    ev.mkdir(parents=True,exist_ok=False)
    data=engine/'workspace/data-roots'/('ai-queue-'+uuid.uuid4().hex[:10]);scan=data/'scans'/archive.name
    clone_closed_scan(archive,scan)
    static=digest(archive/'scan.db')
    origin=runtime(scan)['reviews'];expected={v['finding_id']:v['state'] for v in origin}
    assert len(expected)==len(origin)>150
    proof=dict(engine=str(engine),data=str(data),input=str(archive),static_sha256=static,scan=archive.name,
               expected=expected,pages=[],steps=[],checked_controls=[],passed=False)
    def save():(ev/'receipt.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf8')
    def note(msg,*controls):
        proof['steps'].append(msg);proof['checked_controls'].extend(x for x in controls if x not in proof['checked_controls']);save()
    save()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome');page=browser.new_page(viewport={'width':1440,'height':900})
        page.set_default_timeout(25000)
        def button(name):return page.get_by_role('button',name=name,exact=True)
        def go(url):
            page.goto(url);page.get_by_role('link',name='历史与对比',exact=True).click()
            page.get_by_label('归档 '+archive.name,exact=True).get_by_role('button',name='打开结果',exact=True).click()
            page.get_by_role('link',name='OpenCode 复核',exact=True).click()
        try:
            with studio(engine,data,ev) as (url,api):
                go(url)
                path='/scans/'+archive.name+'/ai';base=api(path+'?offset=0')
                assert base['total']==len(origin) and base['all_total']==len(origin)
                rows=page.locator('.ai-table tbody tr')
                expect(rows).to_have_count(len(base['items']))
                def page_matches(result):
                    shown=result['items']
                    expect(rows).to_have_count(len(shown))
                    expect(page.get_by_text('显示 '+str(result['offset']+1)+'–'+str(result['offset']+len(shown))+' / '+str(len(origin)),exact=True)).to_be_visible()
                    expected_names=[v.get('name') or v['finding_id'] for v in shown]
                    assert rows.locator('td:first-child button').all_text_contents()==expected_names
                    return shown
                def verify_items(result):
                    shown=page_matches(result);ids=[]
                    for idx,item in enumerate(shown):
                        rows.nth(idx).get_by_role('button').first.click()
                        ident=item['finding_id']
                        inspector=page.locator('section.inspector-detail')
                        expect(inspector.locator('h2')).to_have_text(item.get('name') or '独立证据缺口')
                        receipts=inspector.locator('details').filter(has=page.locator('summary',has_text='复核身份、执行与阅读收据'))
                        if receipts.get_attribute('open') is None:
                            receipts.locator('summary').click()
                        expect(receipts.locator('p.identity')).to_contain_text(ident)
                        expect(receipts.locator('p.identity')).to_be_visible()
                        assert expected[ident]==item['state']
                        ids.append(ident)
                    proof['pages'].append(dict(offset=result['offset'],identities=ids,states=dict(Counter(v['state'] for v in shown))));save()
                verify_items(base);offset=base['next_offset'];assert offset==50
                failures=[]
                # Polling can legitimately reconnect in the time it takes to render the banner.
                # Keep this one simulated outage active until the user's retry gesture is observed.
                page.evaluate('''() => {
                    window.queueRetryClicked = false;
                    document.addEventListener("click", event => {
                        const button=event.target.closest("button");
                        if (button && button.textContent.trim()==="重试读取") window.queueRetryClicked=true;
                    }, true);
                }''')
                def fail_once(route):
                    query=parse_qs(urlsplit(route.request.url).query)
                    if query.get('offset')==['50'] and not page.evaluate('window.queueRetryClicked'):
                        failures.append(50)
                        route.fulfill(status=503,content_type='application/json',body='{"detail":"controlled archive read"}')
                    else:route.continue_()
                pattern='**/api/scans/'+archive.name+'/ai?*'
                page.route(pattern,fail_once)
                button('下一页').click()
                expect(button('重试读取')).to_be_visible();assert failures and set(failures)=={50}
                button('重试读取').click()
                assert page.evaluate('window.queueRetryClicked')
                proof['failed_reads_before_retry']=len(failures)
                while offset is not None:
                    result=api(path+'?offset='+str(offset))
                    if offset!=50:button('下一页').click()
                    verify_items(result);offset=result['next_offset']
                expect(button('下一页')).to_be_disabled()
                flat=[i for v in proof['pages'] for i in v['identities']]
                assert len(flat)==len(set(flat)) and set(flat)==set(expected)
                for previous in reversed(proof['pages'][:-1]):
                    button('上一页').click()
                    page_matches(api(path+'?offset='+str(previous['offset'])))
                expect(button('上一页')).to_be_disabled()
                page.unroute(pattern,fail_once)
                page.screenshot(path=ev/'returned-first-queue.png')
                note(f'逐一打开 {len(flat)} 项真实归档详情并核对身份和状态，尾页、返回首页及一次读取故障后的重试均已实际操作',
                     'F09-ReviewCenter-008','F09-ReviewCenter-023','F09-ReviewCenter-024')
            with studio(engine,data,ev) as (url,api):
                go(url);page_matches(api(path+'?offset=0'))
                assert runtime(scan)['reviews']==origin and digest(scan/'scan.db')==digest(archive/'scan.db')==static
                assert not api('/tasks')['items']
                note('重开后所有候选、状态和静态库保持一致，页面浏览没有启动模型或改写复核结果')
            proof['passed']=True
        except BaseException as ex:
            proof['error']=repr(ex);page.screenshot(path=ev/'failure.png')
            (ev/'failure.txt').write_text(page.locator('body').inner_text(),'utf8');raise
        finally:
            save();browser.close()


if __name__=='__main__':
    main()
