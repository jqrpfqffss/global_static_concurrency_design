"""Check real native graph cursors against SQLite and the predeclared STM32 reader fixture."""
import argparse
from collections import deque
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys
import traceback
import uuid

from playwright.sync_api import expect, sync_playwright
from verify_progress_controls import clone_closed_scan, digest


def text_path(conn):
    """Return the shortest ordered root-to-source path without trusting labels from the UI."""
    rec = conn.execute("SELECT id FROM nodes WHERE kind='str' AND length>16384 AND instr(value,?)>0 ORDER BY length LIMIT 1",
                       (b'source-segment-0000',)).fetchone()
    if rec is None:
        raise ValueError('Fixture did not archive the complete multi-page source text')
    pending = deque([(rec[0], [])])
    seen = {rec[0]}
    roots = {v: k for k, v in conn.execute('SELECT name,node FROM roots')}
    while pending:
        node, path = pending.popleft()
        if node in roots:
            return roots[node], path
        for par, ordinal in conn.execute('SELECT parent,ordinal FROM edges WHERE child=? ORDER BY ordinal,parent', (node,)):
            if par not in seen:
                seen.add(par)
                pending.append((par, [(ordinal, node), *path]))
    raise AssertionError('Archived text is not reachable from the canonical evidence roots')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('engine','scripts','fixture','evidence'):
        p.add_argument('--'+name, type=Path, required=True)
    args = p.parse_args()
    engine, out, fixture = (x.resolve() for x in (args.engine,args.evidence,args.fixture))
    out.mkdir(parents=True, exist_ok=False)
    original = json.loads((fixture/'receipt.json').read_text('utf8'))
    expected = json.loads((fixture/'expected-before-run.json').read_text('utf8'))
    prior = Path(original['archive'])
    data = engine / 'workspace/data-roots' / ('paged-read-' + uuid.uuid4().hex[:8])
    scan = data/'scans'/prior.name
    clone_closed_scan(prior,scan)
    db = scan/'scan.db'
    sys.path.insert(0,str(args.scripts.resolve()))
    from validate_release_workflow import studio

    r = dict(engine=str(engine),source=str(prior),data=str(data),scan=scan.name,actions=[],passed=False)
    def save():
        f=out/'receipt.tmp'
        f.write_text(json.dumps(r,ensure_ascii=False,indent=2),'utf8')
        f.replace(out/'receipt.json')
    def record(ids,observed,**data):
        r['actions'].append(dict(controls=ids,observed=observed,**data))
        save()

    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as conn:
        roots=dict(conn.execute('SELECT name,node FROM roots'))
        root_name, path=text_path(conn)
        original_text=conn.execute('SELECT value FROM nodes WHERE id=?',(path[-1][1],)).fetchone()[0]
        variables=conn.execute("SELECT child FROM edges WHERE parent=? AND key='variables'",(roots['facts'],)).fetchone()[0]
        fmt_names={'facts':'完整事实','provenance':'输入与来源记录','report':'静态报告与覆盖诊断'}
        accessed={id_:name for id_,name in conn.execute("SELECT symbol_id,name FROM symbols")}
        symbol=next(k for k,v in accessed.items() if v=='shared_drive')
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='chrome')
            page=browser.new_page(viewport=dict(width=1440,height=950))
            page.set_default_timeout(35000)
            def button(scope,name):return scope.get_by_role('button',name=name,exact=True)
            def nav(name):page.get_by_role('link',name=name,exact=True).click()
            def select():
                nav('变量与风险')
                page.get_by_label('查找变量、文件或规范身份',exact=True).fill('shared_drive')
                button(page,'搜索').click()
                page.locator('.symbol').filter(has_text='shared_drive').first.click()
                expect(page.locator('.detail-heading h2').first).to_have_text('shared_drive')
            def failure(route):
                route.fulfill(status=503,content_type='application/json',body='{"error":"acceptance transient read interruption"}')
            def inspect_node(scope,ident):
                h=conn.execute('SELECT hash FROM nodes WHERE id=?',(ident,)).fetchone()[0]
                expect(scope.locator(':scope > .node-content > .reference')).to_contain_text('#'+str(ident)+' · SHA-256 '+h)
            def open_root(dialog,key):
                el=dialog.locator('details.evidence-node').filter(has=page.locator('summary').filter(has_text=fmt_names[key])).first
                heading=el.locator(':scope > summary')
                if el.get_attribute('open') is None:heading.click()
                inspect_node(el,roots[key])
                return el
            try:
                with studio(engine,data,out) as (url,api):
                    page.goto(url)
                    nav('历史与对比')
                    button(page.get_by_label('归档 '+scan.name,exact=True),'打开结果').click()
                    nav('覆盖与诊断')
                    button(page,'全部归档索引').click()
                    dlg=page.get_by_role('dialog',name='归档全部事实与报告索引')
                    root=open_root(dlg,'facts')
                    var=root.locator(':scope > .node-content > details.evidence-node').filter(has=page.locator('summary').filter(has_text='完整对象清单')).first
                    var.locator('summary').first.click()
                    inspect_node(var,variables)
                    controls=var.locator(':scope > .node-content > .page-controls')
                    expect(controls).to_contain_text('1–50 / 57')
                    button(controls,'继续读取证据').click()
                    expect(controls).to_contain_text('51–57 / 57')
                    node=conn.execute('SELECT child FROM edges WHERE parent=? AND ordinal=50',(variables,)).fetchone()[0]
                    child=var.locator(':scope > .node-content > details.evidence-node').first
                    child.locator(':scope > summary').click()
                    inspect_node(child,node)
                    button(controls,'上一页证据').click()
                    expect(controls).to_contain_text('1–50 / 57')
                    record(['F07-EvidenceNode-003','F07-EvidenceNode-004'],'对象索引逐页读取，第二页首项的原生节点号、哈希及返回后的首屏与数据库一致。',second_first=node)
                    node_el=open_root(dlg,root_name)
                    for ordinal,ident in path:
                        for _ in range(ordinal//50):
                            button(node_el.locator(':scope > .node-content > .page-controls'),'继续读取证据').click()
                        child=node_el.locator(':scope > .node-content > .evidence-node, :scope > .node-content > .fact-line').nth(ordinal%50)
                        child.locator(':scope > summary').click()
                        inspect_node(child,ident)
                        node_el=child
                    raw=node_el.locator(':scope > .node-content > pre')
                    first=raw.text_content().encode()
                    assert first==original_text[:len(first)] and len(first)==8192
                    button(node_el,'继续读取文本').click()
                    expect(raw).not_to_have_text(first.decode())
                    second=raw.text_content().encode()
                    assert second==original_text[len(first):len(first)+len(second)]
                    button(node_el,'上一段文本').click()
                    expect(raw).to_have_text(first.decode(),use_inner_text=False)
                    page.screenshot(path=out/'01-source-bytes.png')
                    record(['F07-EvidenceNode-005','F07-EvidenceNode-006'],'沿真实证据索引打开固件原文，两段 UTF-8 字节与 SQLite 逐字相等，返回首段仍一致。',size=len(original_text),root=root_name,path=path)
                    button(dlg,'关闭窗口').click()
                    # Only the transient reads fail. Every value displayed after retry is served by Studio.
                    page.route('**/api/scans/*/symbol-functions?*',failure)
                    page.route('**/api/scans/*/records/functions?function_id=*',failure)
                    select()
                    page.get_by_role('tab',name='时序与访问').click()
                    fn=page.locator('.access-row .evidence-identity').first
                    expect(button(fn,'重试名称')).to_be_visible()
                    page.unroute('**/api/scans/*/records/functions?function_id=*',failure)
                    button(fn,'重试名称').click()
                    expect(button(fn,'重试名称')).to_have_count(0)
                    expect(fn.locator('strong')).to_have_text(re.compile('^(?:'+'|'.join(map(re.escape, expected['shared_readers']))+r')(?:\(\))?$'))
                    record(['F07-EvidenceIdentity-001'],'对单条访问重试真实函数名称，身份和归属在预先列出的函数中。')
                    access=page.locator('.access-row')
                    expect(access).to_have_count(50)
                    button(page,'继续读取访问').click()
                    native=api('/scans/'+scan.name+'/records/accesses?symbol_id='+symbol+'&limit=200')
                    expect(access).to_have_count(native['total'])
                    assert [row['summary']['line'] for row in native['items']]==[int(v.rsplit(':',1)[1]) for v in access.locator('strong:first-child').evaluate_all("(items)=>items.filter(x=>x.parentElement.classList.contains('access-row')).map(x=>x.innerText)")]
                    record(['F07-App-048'],'访问列表追加第二页后，全部文件行号和顺序逐项等于原生记录。',count=native['total'])
                    pairs=page.locator('.conflict-pairs').first
                    later=button(pairs,'后10组关系')
                    expect(later).to_be_enabled()
                    first_pair=pairs.locator('.conflict-pair').first
                    before_pair=first_pair.locator(':scope > strong').inner_text()
                    later.click()
                    expect(first_pair.locator(':scope > strong')).to_contain_text('关系 11')
                    button(pairs,'前10组关系').click()
                    expect(first_pair.locator(':scope > strong')).to_have_text(before_pair)
                    record(['F07-ConflictPairs-002','F07-ConflictPairs-003'],'同一变量的第 1 和第 11 组并发关系可双向翻页。')
                    loc=first_pair.get_by_role('button',name=re.compile('main.c:.*定位代码')).first
                    clicked=loc.inner_text()
                    line=int(re.search(r'main\.c:(\d+)',clicked).group(1))
                    loc.click()
                    source=page.get_by_role('region',name='带行号的归档源码')
                    expect(source).to_contain_text('main.c')
                    expect(source.locator('.source-code .highlight .source-line').first).to_have_text(str(line))
                    record(['F07-ConflictPairs-001'],'从所选关系参与者打开其归档源码位置。',file='main.c',line=line)
                    page.get_by_role('tab',name='调用与保护').click()
                    page.get_by_text('追溯调用入口 · 谁调用了这些访问函数',exact=True).click()
                    tree=page.locator('.call-tree')
                    expect(button(tree,'重试读取访问函数')).to_be_visible()
                    page.unroute('**/api/scans/*/symbol-functions?*',failure)
                    button(tree,'重试读取访问函数').click()
                    expect(tree).to_contain_text('变量完整访问函数 58 个')
                    buttons=tree.locator(':scope > div > .call-node > .call-function')
                    names=lambda view:[v.strip().lstrip('▸▾').strip().removesuffix('()') for v in view.all_inner_texts()]
                    expect(buttons).to_have_count(50)
                    page1=names(buttons)
                    button(tree,'继续完整函数').click()
                    expect(buttons).to_have_count(8)
                    page2=names(buttons)
                    assert sorted(page1+page2)==expected['shared_readers']
                    button(tree,'上一页函数').click()
                    expect(buttons).to_have_count(50)
                    assert names(buttons)==page1
                    if 'common_touch' not in page1:
                        button(tree,'继续完整函数').click()
                    fn_btn=tree.get_by_role('button',name=re.compile(r'^[▸▾]\s*common_touch(?:\(\))?$'))
                    fn_btn.click()
                    group=fn_btn.locator('..').locator(':scope > .call-children')
                    expect(group).to_contain_text('57 条')
                    children=group.locator(':scope > article > .call-node > .call-function')
                    expect(children).to_have_count(50)
                    first=names(children)
                    button(group,'继续完整调用边').click()
                    expect(children).to_have_count(7)
                    assert sorted(first+names(children))==expected['common_callers']
                    button(group,'上一段调用边').click()
                    expect(children).to_have_count(50)
                    assert names(children)==first
                    page.screenshot(path=out/'02-real-call-pages.png')
                    record(['F07-CallTree-004','F07-CallTree-005','F07-CallTree-006','F07-CallNode-003','F07-CallNode-004'],
                           '从中断读取恢复后，58 个访问函数和 57 个调用者跨页逐名等于预期，并可返回原页。')
                with studio(engine,data,out) as (url,api):
                    page.goto(url)
                    select()
                    expect(page.locator('.header-scan')).to_contain_text(scan.name)
                    assert digest(db)==digest(prior/'scan.db')==original['static_sha256']
                    r.update(passed=True,restart='重开仍可按稳定身份读到原变量；源库和副本的内容哈希均与真实扫描相同。')
            except Exception:
                r['error']=traceback.format_exc()
                if not page.is_closed():
                    page.screenshot(path=out/'interrupted.png')
                    (out/'interrupted.txt').write_text(page.locator('body').inner_text(),'utf8')
                raise
            finally:
                save()
                browser.close()


if __name__=='__main__':
    main()
