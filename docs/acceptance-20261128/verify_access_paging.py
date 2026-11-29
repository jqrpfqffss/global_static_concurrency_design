"""Exercise access pagination during a real selection save, a failed read, and a change of symbol."""
import argparse
import json
import sqlite3
import sys
import traceback
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from verify_progress_controls import clone_closed_scan, digest


OBSERVER = """(() => {
  const original=window.fetch;
  const obs=window.accessObserver={holdSave:false,holdPage:false,failPage:false,seen:0,held:{},calls:[]};
  window.fetch=async (...args)=>{
    const u=new URL(args[0]?.url||String(args[0]),location.href);
    const method=(args[1]?.method||args[0]?.method||'GET').toUpperCase();
    const append=u.pathname.endsWith('/records/accesses')&&Number(u.searchParams.get('offset'))>0;
    if(append){
      obs.seen++;
      obs.calls.push({symbol:u.searchParams.get('symbol_id'),offset:Number(u.searchParams.get('offset'))});
      if(obs.failPage){obs.failPage=false;return new Response(JSON.stringify({error:'acceptance controlled page-read failure'}),{status:503,headers:{'Content-Type':'application/json'}});}
    }
    const response=await original(...args);
    const position=method==='PUT'&&u.pathname.endsWith('/position')&&JSON.parse(args[1]?.body||'{}').symbol_id;
    const key=position&&position===obs.holdSave?'save':append&&obs.holdPage?'page':'';
    if(key){obs[key==='save'?'holdSave':'holdPage']=false;await new Promise(resolve=>obs.held[key]=resolve);delete obs.held[key];}
    return response;
  };
})();"""


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ('engine','scripts','fixture','evidence'):
        parser.add_argument('--'+field,type=Path,required=True)
    args=parser.parse_args()
    engine=args.engine.resolve(strict=True)
    out=args.evidence.resolve()
    out.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import studio
    source=Path(json.loads((args.fixture/'receipt.json').read_text('utf8'))['archive'])
    data=engine/'workspace/data-roots'/('access-pages-'+uuid4().hex)
    scan=data/'scans'/source.name
    clone_closed_scan(source,scan)
    result=dict(engine=str(engine),data=str(data),scan=scan.name,source=str(source),steps=[],passed=False)
    def save():
        tmp=out/'receipt.new'
        tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')
        tmp.replace(out/'receipt.json')
    save()
    try:
        with studio(engine,data,out) as (url,api),sync_playwright() as pw:
            browser=pw.chromium.launch(channel='chrome')
            page=browser.new_page(viewport={'width':1440,'height':1000})
            page.add_init_script(OBSERVER)
            page.goto(url)
            page.get_by_role('link',name='历史与对比',exact=True).click()
            page.get_by_label('归档 '+scan.name,exact=True).get_by_role('button',name='打开结果',exact=True).click()
            page.get_by_role('link',name='变量与风险',exact=True).click()
            def find_row(name):
                page.get_by_label('查找变量、文件或规范身份',exact=True).fill(name)
                page.get_by_role('button',name='搜索',exact=True).click()
                return page.locator('.symbol').filter(has=page.get_by_text(name,exact=True))
            def select(name):
                find_row(name).click()
                expect(page.locator('.detail-heading h2')).to_have_text(name)
            def native(name):
                with sqlite3.connect((scan/'scan.db').resolve().as_uri()+'?mode=ro',uri=True) as con:
                    ident,=con.execute('select symbol_id from symbols where name=?',(name,)).fetchone()
                return api('/scans/'+scan.name+'/records/accesses?'+urlencode({'symbol_id':ident,'limit':200}))
            def real_rows(records):
                rows=page.locator('.access-row')
                expect(rows).to_have_count(records['total'],timeout=30000)
                actual=rows.locator(':scope > strong').all_inner_texts()
                assert len(actual)==len(records['items'])
                assert all(text.endswith(' · '+r['summary']['file']+':'+str(r['summary']['line'])) for text,r in zip(actual,records['items']))
                return len(actual)
            def wait_gate(name,timeout=30000):
                page.wait_for_function('(k)=>Boolean(window.accessObserver.held[k])',arg=name,timeout=timeout)
            def release(name):
                page.evaluate('(k)=>window.accessObserver.held[k]?.()',name)
            def more():
                return page.get_by_role('button',name='继续读取访问',exact=True)
            shared=native('shared_drive')
            other=native('slot_00')
            assert shared['total']==58 and 0<other['total']<50
            opening=time.monotonic()
            row=find_row('shared_drive')
            # This is the initial archive/search transaction, before holding the position write.
            # Wait for the actual selection control to become actionable; trace completed native reads.
            calls=[]
            page.on('requestfinished',lambda req:calls.append(dict(path=urlsplit(req.url).path[-100:],at=round(time.monotonic()-opening,3)))
                    if '/api/' in req.url else None)
            deadline=time.monotonic()+90
            while row.is_disabled():
                page.wait_for_timeout(150)
                if time.monotonic()>deadline:
                    result.update(opening_seconds=round(time.monotonic()-opening,3),opening_requests=calls[-50:])
                    raise RuntimeError('Initial archive/search transaction did not enable selecting the variable')
            result.update(opening_seconds=round(time.monotonic()-opening,3),opening_requests=calls[-50:])
            with sqlite3.connect((scan/'scan.db').resolve().as_uri()+'?mode=ro',uri=True) as con:
                selected,=con.execute('select symbol_id from symbols where name=?',('shared_drive',)).fetchone()
            page.evaluate('(id)=>{window.accessObserver.holdSave=id;window.accessObserver.holdPage=true}',selected)
            row.click()
            wait_gate('save')
            expect(page.locator('.access-row')).to_have_count(50)
            more().dblclick()
            try:
                wait_gate('page',12000)
            except Exception:
                result['feedback']=page.locator('body').inner_text()
                page.screenshot(path=out/'blocked-pagination.png')
                raise
            expect(page.get_by_role('button',name='正在读取访问…',exact=True)).to_be_disabled()
            assert page.evaluate('()=>window.accessObserver.seen')==1
            release('page')
            real_rows(shared)
            result['steps'].append('保存位置仍未返回时，双击仅发出一次 offset=50；原生服务返回最后八条，58 条访问及顺序逐项一致。')
            release('save')
            page.wait_for_function('()=>!window.accessObserver.held.save')
            select('slot_00')
            real_rows(other)
            select('shared_drive')
            expect(page.locator('.access-row')).to_have_count(50)
            page.evaluate('()=>window.accessObserver.failPage=true')
            more().click()
            expect(page.get_by_role('alert').filter(has_text='从第 51 条')).to_be_visible()
            expect(page.locator('.access-row')).to_have_count(50)
            page.get_by_role('button',name='重试读取访问',exact=True).click()
            real_rows(shared)
            result['steps'].append('一次受控 503 后仍显示原先 50 条，原位重试收到原生第二页。')
            select('slot_00')
            real_rows(other)
            select('shared_drive')
            expect(page.locator('.access-row')).to_have_count(50)
            page.evaluate('()=>window.accessObserver.holdPage=true')
            more().click()
            wait_gate('page')
            select('slot_00')
            real_rows(other)
            release('page')
            page.wait_for_function('()=>!window.accessObserver.held.page')
            real_rows(other)
            result['steps'].append('切到 slot_00 后释放上一个变量的真实延迟回包，新列表逐行仍只属于 slot_00。')
            page.screenshot(path=out/'verified-selected-evidence.png')
            result['requests']=page.evaluate('()=>window.accessObserver.calls')
            result.update(checked_controls=['F07-App-048'],shared=shared['total'],other=other['total'],
                          unchanged_archive=digest(scan/'scan.db')==digest(source/'scan.db'))
            assert result['unchanged_archive']
            browser.close()
        result['passed']=True
    except BaseException:
        result['error']=traceback.format_exc()
        raise
    finally:
        save()


if __name__=='__main__':
    main()
