"""Compare overview card and filter drilldowns against the unmodified native demo and its signed decision."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time
from urllib.parse import parse_qs
import traceback
import uuid

from playwright.sync_api import expect, sync_playwright


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ('engine','archive','scripts','evidence'):
        parser.add_argument('--'+field,type=Path,required=True)
    args=parser.parse_args()
    engine=args.engine.resolve();source=args.archive.resolve(strict=True);dest=args.evidence.resolve()
    dest.mkdir(parents=True,exist_ok=False)
    data=engine/'workspace/data-roots'/('result-cards-'+uuid.uuid4().hex[:10]);archive=data/'scans'/source.name
    shutil.copytree(source,archive,ignore=shutil.ignore_patterns('reviews.db*'))
    with closing(sqlite3.connect((source/'reviews.db').as_uri()+'?mode=ro',uri=True)) as before, closing(sqlite3.connect(archive/'reviews.db')) as private:
        before.backup(private)
    sys.path.insert(0,str(args.scripts.resolve()))
    from validate_release_workflow import studio
    sys.path.insert(0,str(engine))
    from ecra.scan_store import EvidenceProvider
    provider=EvidenceProvider(archive/'scan.db')
    facts=provider.load('facts');symbols={s['symbol_id']:s for s in facts['variables']}
    assert len(symbols)==16 and Counter(x['static_classification'] for x in symbols.values())=={'SUSPECT':6,'CONTAINER':2,'SAFE_PROVEN':8}
    accesses=facts['accesses']
    with closing(sqlite3.connect(archive/'reviews.db')) as conn:
        events=[json.loads(x[0]) for x in conn.execute('SELECT payload FROM events')]
    assert len(events)==1 and events[0]['symbol_id']=='c:@g_counter' and events[0]['decision']=='NEED_MORE_EVIDENCE'
    evidence_hash=hashlib.sha256((archive/'scan.db').read_bytes()).hexdigest()
    expect_map={k:{sid for sid,v in symbols.items() if v['static_classification']==vtype} for k,vtype in [('risk','SUSPECT'),('safe','SAFE_PROVEN'),('container','CONTAINER')]}
    func='USART1_IRQHandler'
    by_function={a['symbol_id'] for a in accesses if func in a['function_id']}
    contexts=sorted({cid for a in accesses if func in a['function_id'] for cid in a.get('contexts',[]) if cid})
    assert by_function and contexts, (by_function,contexts)
    context=next((x for x in contexts if 'usart' in x.lower()),contexts[0])
    by_context={a['symbol_id'] for a in accesses if context in a.get('contexts',[])}
    r=dict(engine=str(engine),data=str(data),scan=source.name,static_sha256=evidence_hash,passed=False,steps=[],observed={})
    def save():
        t=dest/'receipt.new';t.write_text(json.dumps(r,ensure_ascii=False,indent=2),'utf8');t.replace(dest/'receipt.json')
    def done(msg):r['steps'].append(msg);save()
    save()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        c=browser.new_context(viewport=dict(width=1380,height=820),permissions=['clipboard-read','clipboard-write'])
        page=c.new_page();page.set_default_timeout(25000)
        lists=[]
        checked_lists=0
        def actual_list(response):
            if '/symbols?' not in response.url or 'limit=5&review_scope=pending' in response.url or response.status!=200:return
            body=response.json()
            if 'items' in body and 'total' in body:
                lists.append(dict(ids={v['symbol_id'] for v in body['items']}, total=body['total'], query=response.url.split('?',1)[1]))
        page.on('response',actual_list)
        def btn(name,scope=None):return (scope or page).get_by_role('button',name=name,exact=True)
        def nav(title):page.get_by_role('link',name=title,exact=True).click()
        def open_archive(url):
            page.goto(url);nav('历史与对比')
            page.get_by_label('归档 '+source.name,exact=True).get_by_role('button',name='打开结果').click()
            expect(page.get_by_role('heading',name='按优先级查看与处理')).to_be_visible(timeout=60000)
        def matches(name, ids, requested=None):
            nonlocal checked_lists
            # The UI lists names and definition positions. Together they separate both same-name static variables.
            expect(page.locator('.list-panel .page-controls')).to_contain_text(f'匹配 {len(ids)} 项 · ',timeout=30000)
            cards=page.locator('.symbol');expect(cards).to_have_count(len(ids))
            until=time.monotonic()+15
            while not any(reply['ids']==ids and reply['total']==len(ids) and
                          (requested is None or any(requested in values for values in parse_qs(reply['query']).values()))
                          for reply in lists[checked_lists:]):
                if time.monotonic()>until:
                    raise AssertionError((name, lists[checked_lists:], ids))
                page.wait_for_timeout(100)
            checked_lists=len(lists)
            def display(key):return symbols[key].get('qualified_name') or symbols[key]['name']
            expected=sorted((display(k),symbols[k]['definition_file'],symbols[k]['definition_line']) for k in ids)
            actual=[]
            for card in cards.all():
                text=card.inner_text();n=card.locator('strong').inner_text()
                positions=[(fn,line) for key in ids if display(key)==n for fn,line in [(symbols[key]['definition_file'],symbols[key]['definition_line'])] if f'{fn}:{line}' in text]
                assert len(set(positions))==1,(name,n,text,positions)
                actual.append((n,*positions[0]))
            assert sorted(actual)==expected,(name,actual,expected)
            r['observed'][name]=sorted(ids);save()
        def filters():btn('筛选').click();return page.get_by_role('dialog',name='筛选变量与风险',exact=True)
        def apply_case(label,value,ids,kind='select'):
            btn('清空').click();view=filters();f=view.get_by_label(label,exact=True)
            if kind=='select':f.select_option(value)
            else:
                f.fill(value);f.press('Enter')
            if view.is_visible():btn('查看结果',view).click()
            matches(label,ids,requested=value)
        try:
            with studio(engine,data,dest) as (url,api):
                open_archive(url)
                for pattern,key,ids in [('风险 / 疑似','risk',expect_map['risk']),('无法判断','unknown',set()),('安全（静态 / OpenCode）','safe',expect_map['safe']),('人工待确认','pending',expect_map['risk'])]:
                    nav('项目概览')
                    b=page.locator('.cards button').filter(has=page.get_by_text(pattern,exact=True))
                    expect(b.locator('strong')).to_have_text(str(len(ids)))
                    b.click();matches('overview-'+key,ids)
                done('四张概览卡的原始数字与落入列表的逐项名称、文件和行号一致，同名 static 可分别核对。')
                nav('项目概览');btn('查看证据').first.click();expect(page.locator('.detail-heading h2')).to_be_visible()
                nav('项目概览');btn('查看覆盖缺口').click();expect(page.get_by_role('region',name='覆盖状态')).to_be_visible()
                nav('变量与风险');btn('清空').click();matches('all',set(symbols))
                apply_case('当前分析结论','CONTAINER',expect_map['container'])
                apply_case('人工状态','NEED_MORE_EVIDENCE',{'c:@g_counter'})
                apply_case('访问函数身份包含',func,by_function,'text')
                apply_case('执行上下文 / IRQ 身份',context,by_context,'text')
                apply_case('AI 复核状态','TECH_FAILED',set())
                apply_case('风险处理状态','ACCEPTED_RISK',set())
                apply_case('对象覆盖状态','FAILED',set())
                v=filters();btn('清空筛选',v).click();btn('查看结果',v).click();matches('clear',set(symbols))
                done('现行结论、人工状态、函数、IRQ、AI、处理和覆盖各筛选按原库保留的访问或事件核对，清空恢复全部 16 项。')
                cards=page.locator('.symbol');names=cards.locator('strong').all_inner_texts()
                cards.first.click();h=page.locator('.detail-heading h2')
                expect(h).to_have_text(names[0]);btn('下一项').click();expect(h).to_have_text(names[1]);btn('上一项').click();expect(h).to_have_text(names[0])
                btn('复制全名').click();assert page.evaluate('navigator.clipboard.readText()')==names[0]
                # This action belongs to the compact layout, where the list and detail share a pane.
                page.set_viewport_size(dict(width=900,height=780))
                btn('返回列表').click();expect(h).to_have_count(0)
                expect(page.locator('.list-panel')).to_be_visible()
                page.set_viewport_size(dict(width=1380,height=820))
                page.get_by_label('查找变量、文件或规范身份',exact=True).fill('g_counter');btn('搜索').click()
                page.locator('.symbol').filter(has_text='g_counter').click();expect(h).to_have_text('g_counter')
                page.get_by_role('tab',name='调用与保护').click()
                page.get_by_text('追溯调用入口 · 谁调用了这些访问函数',exact=True).click()
                expect(page.locator('details.evidence-section[open]')).to_contain_text(re.compile('Work|USART1_IRQHandler'),timeout=30000)
                page.get_by_text('更多技术证据与原始字段',exact=True).click()
                expect(page.locator('details.advanced-evidence[open]')).to_contain_text('完整规范对象')
                page.screenshot(path=dest/'relations.png')
                done('详情前后相邻对象与顺序相符，复制的全名与剪贴板相符，返回列表、追溯调用及规范对象均在对应对象下读取。')
                nav('人工确认')
                with page.expect_response(lambda response: response.request.method == 'GET'
                                          and response.url.endswith('/position'), timeout=60000) as stored:
                    btn('继续上次位置').click()
                position=stored.value.json()
                assert stored.value.ok and position.get('symbol_id'),position
                expect(h).to_be_visible(timeout=60000)
                r['resumed_object']=h.inner_text()
                r['position_read_on_resume']=position
                done('从人工确认页继续定位已记录的对象。')
            with studio(engine,data,dest) as (url,api):
                open_archive(url);nav('变量与风险');btn('清空').click();matches('after-reopen',set(symbols))
                assert hashlib.sha256((archive/'scan.db').read_bytes()).hexdigest()==evidence_hash
                with closing(sqlite3.connect(archive/'reviews.db')) as conn:
                    assert [json.loads(x[0]) for x in conn.execute('SELECT payload FROM events')]==events
                r['passed']=True;done('关闭服务后重开，16 个身份地点、原生库字节和原签署事件保持一致。')
        except BaseException:
            r['error']=traceback.format_exc();save()
            if not page.is_closed():page.screenshot(path=dest/'failure.png')
            raise
        finally:browser.close()


if __name__=='__main__':
    main()
