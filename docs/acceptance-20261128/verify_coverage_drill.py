"""Read every related identity of an actual archived blocker and use its exact workbench and return links."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import uuid
import time
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(2**20),b''):h.update(b)
    return h.hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for n in ('engine','archive','scripts','evidence'):
        parser.add_argument('--'+n,type=Path,required=True)
    args=parser.parse_args()
    engine,archive,ev=(p.resolve() for p in (args.engine,args.archive,args.evidence))
    sys.path.insert(0,str(args.scripts.resolve(strict=True)))
    sys.path.insert(0,str(engine))
    from validate_release_workflow import studio
    from verify_progress_controls import clone_closed_scan
    from ecra.studio.coverage import CoverageService
    from ecra.human_reviews import ReviewStore
    from ecra.scan_store import EvidenceProvider
    ev.mkdir(parents=True,exist_ok=False)
    data=engine/'workspace/data-roots'/('coverage-links-'+uuid.uuid4().hex[:10])
    scan=data/'scans'/archive.name
    before=digest(archive/'scan.db')
    clone_closed_scan(archive,scan)
    reader=CoverageService(scan/'scan.db')
    meta=EvidenceProvider(scan/'scan.db').metadata()
    records=reader.blockers()['items']
    index,item=next((i,r) for i,r in enumerate(records) if (r.get('archived_symbol_ids_count') or 0)>100)
    node=item['node']
    facts=[]
    offset=0
    while True:
        current=reader.related(node,offset=offset,limit=50)
        facts.append(current);offset=current.get('next_offset')
        if offset is None:break
    wanted=[r['symbol_id'] for p in facts for r in p['items']]
    assert len(wanted)==len(set(wanted))==item['archived_symbol_ids_count']
    total=len(wanted)
    proof=dict(engine=str(engine),data=str(data),source=str(archive),scan=archive.name,static_sha256=before,
               node=node,expected_related=wanted,observed_pages=[],checked_controls=[],steps=[],passed=False)
    def save():(ev/'receipt.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf8')
    def note(s,*controls):
        proof['steps'].append(s);proof['checked_controls'].extend(c for c in controls if c not in proof['checked_controls']);save()
    save()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        page=browser.new_page(viewport={'width':1420,'height':900})
        page.set_default_timeout(30000)
        def nav(title):page.get_by_role('link',name=title,exact=True).click()
        def button(scope,title):return scope.get_by_role('button',name=title,exact=True)
        view=page.get_by_role('region',name='当前覆盖证据')
        def committed(store, key, matches):
            until=time.monotonic()+20
            while time.monotonic()<until:
                saved=store.position(key)
                if saved is not None and matches(saved):return saved
                page.wait_for_timeout(100)
            raise AssertionError(f'{key} did not persist the position shown by the UI')
        def check_page(p):
            actual=[r['symbol_id'] for r in p['items']]
            rows=view.locator('article.history-row')
            expect(rows).to_have_count(len(actual))
            expect(rows.first.locator('.identity')).to_have_text(actual[0])
            assert rows.locator('.identity').all_text_contents()==actual
            return actual
        try:
            with studio(engine,data,ev) as (url,api):
                page.goto(url);nav('历史与对比')
                button(page.get_by_label('归档 '+archive.name,exact=True),'打开结果').click()
                nav('覆盖与诊断')
                page.get_by_role('tab',name='变量覆盖阻断',exact=True).click()
                button(page.locator('.coverage-table tbody tr').nth(index),'查看完整证据').click()
                expect(view.get_by_role('heading',name=f'归档关联身份（{total}）',exact=True)).to_be_visible()
                for i,fact in enumerate(facts):
                    if i:button(view,'下一页关联').click()
                    proof['observed_pages'].append(check_page(fact))
                expect(button(view,'下一页关联')).to_be_disabled()
                for i in range(len(facts)-2,-1,-1):
                    button(view,'上一页关联').click()
                    check_page(facts[i])
                expect(button(view,'上一页关联')).to_be_disabled()
                assert [v for group in proof['observed_pages'] for v in group]==wanted
                note(f'前进及返回逐页查完真实覆盖缺口的 {total} 个归档关联身份，稳定 ID 和顺序逐条相同',
                     'F07-CoverageCenter-020','F07-CoverageCenter-021')
                chosen=next(r for r in facts[0]['items'] if r['available'])
                entry=view.locator('.history-row').filter(has=page.get_by_text(chosen['symbol_id'],exact=True))
                def open_related(row):
                    identity=chosen['symbol_id']
                    def matches(response, endpoint):
                        url=urlsplit(response.url)
                        return (
                            response.request.method=='GET'
                            and url.path==f'/api/scans/{archive.name}/{endpoint}'
                            and parse_qs(url.query).get('symbol_id')==[identity]
                        )
                    started=time.monotonic()
                    record={'symbol_id':identity}
                    proof.setdefault('exact_navigation',[]).append(record)
                    save()
                    def observed(response):
                        for endpoint in ('symbol','symbols'):
                            if matches(response,endpoint):
                                record[endpoint+'_response_seconds']=round(time.monotonic()-started,3)
                    page.on('response',observed)
                    try:
                        with page.expect_response(lambda r:matches(r,'symbols')) as listing:
                            with page.expect_response(lambda r:matches(r,'symbol')) as exact:
                                button(row,'打开关联变量').click()
                        for reply in (exact.value,listing.value):
                            assert reply.ok,(reply.status,urlsplit(reply.url).path)
                        assert exact.value.json()['symbol_id']==identity
                        assert [v['symbol_id'] for v in listing.value.json()['items']]==[identity]
                        expect(page.locator('.detail-heading h2')).to_have_text(chosen['symbol']['name'])
                        record['heading_seconds']=round(time.monotonic()-started,3)
                    finally:
                        page.remove_listener('response',observed)
                        save()
                open_related(entry)
                expect(page.locator('.symbol')).to_have_count(1)
                store=ReviewStore(scan/'reviews.db',meta)
                pos=committed(store,'workbench',lambda v:v.get('symbol_id')==chosen['symbol_id'] and v.get('extra',{}).get('symbol_id')==chosen['symbol_id'])
                assert pos['symbol_id']==chosen['symbol_id'] and pos['extra']['symbol_id']==chosen['symbol_id']
                button(page,'返回覆盖诊断').click()
                expect(view.get_by_role('heading',name=f'归档关联身份（{total}）',exact=True)).to_be_visible()
                assert committed(store,'coverage',lambda v:bool(v.get('selected')) and v['selected'].get('node')==node)['selected']['node']==node
                check_page(facts[0])
                open_related(view.locator('.history-row').filter(has=page.get_by_text(chosen['symbol_id'],exact=True)))
                expect(page.locator('.symbol')).to_have_count(1)
                button(page,'清除精确定位').click()
                expect(button(page,'清除精确定位')).to_have_count(0)
                expect(page.locator('.symbol').nth(1)).to_be_visible()
                assert not committed(store,'workbench',lambda v:not v.get('extra',{}).get('symbol_id'))['extra'].get('symbol_id')
                proof['selected_symbol']=chosen['symbol_id']
                page.screenshot(path=ev/'after-clear-identity.png')
                note('跳转同一规范身份，返回后保留缺口和页首；再次打开并清除精确定位后恢复多变量列表',
                     'F07-CoverageCenter-019','F07-App-030','F07-App-031')
            with studio(engine,data,ev) as (url,api):
                page.goto(url);nav('历史与对比')
                button(page.get_by_label('归档 '+archive.name,exact=True),'打开结果').click()
                nav('覆盖与诊断')
                expect(view.get_by_role('heading',name=f'归档关联身份（{total}）',exact=True)).to_be_visible()
                check_page(facts[0])
                assert digest(archive/'scan.db')==digest(scan/'scan.db')==before
                note('重启后仍定位原缺口，关联名单与原归档完全一致，两份静态数据库均未被修改')
            proof['passed']=True
        except BaseException as ex:
            proof['error']=repr(ex);page.screenshot(path=ev/'failure.png')
            (ev/'failure.txt').write_text(page.locator('body').inner_text(),'utf8')
            raise
        finally:
            save();browser.close()


if __name__=='__main__':
    main()
