"""Edit review materials only in a newly extracted installation and verify originals, backups and reopening."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import uuid
import zipfile

from playwright.sync_api import expect, sync_playwright


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('archive','install','evidence','scripts'):
        p.add_argument('--'+key,type=Path,required=True)
    args=p.parse_args()
    install=args.install.resolve()
    install.mkdir(parents=True,exist_ok=False)
    folder=args.evidence.resolve()
    folder.mkdir(parents=True,exist_ok=False)
    with zipfile.ZipFile(args.archive) as z:
        z.extractall(install)
    engine=next(child for child in install.iterdir() if (child/'ECRA.cmd').is_file())
    sys.path.insert(0,str(args.scripts.resolve()))
    from validate_release_workflow import studio
    data=engine/'workspace/data-roots'/'materials'
    title='H745 中断读改写 · 验收记录'
    original_files={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (engine/'config').glob('*.md')}
    result=dict(engine=str(engine),archive=str(args.archive),passed=False,steps=[],saved={})
    def save(message):
        result['steps'].append(message)
        (folder/'receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')
    def open_form(page):
        page.get_by_role('link',name='工程配置',exact=True).click()
        page.get_by_role('button',name='案例库与工程背景',exact=True).click()
        diag=page.get_by_role('dialog',name='案例库与工程背景')
        expect(diag.get_by_role('button',name='新增案例')).to_be_enabled()
        return diag
    with studio(engine,data,folder) as (url,api),sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome');page=b.new_page(viewport={'width':1366,'height':768})
        page.goto(url);dialog=open_form(page)
        before=api('/review-materials')['documents']
        orig=before['concurrency_cases.md']
        assert orig['entries'] and orig['editable']
        button=lambda n:dialog.get_by_role('button',name=n,exact=True)
        button('新增案例').click();expect(button('保存当前案例')).to_be_disabled()
        dialog.get_by_label('案例名称',exact=True).fill(title)
        dialog.get_by_label('问题描述',exact=True).fill('主循环及 TIM2_IRQHandler 均可对共享计数器执行读改写。')
        dialog.get_by_text('分类、识别线索与来源（可选）',exact=True).click()
        dialog.get_by_label('案例识别线索',exact=True).fill('counter 和 TIM2_IRQHandler')
        dialog.locator('summary').filter(has_text='代码示例').click()
        dialog.get_by_label('代码示例',exact=True).fill('++counter;')
        case_list=dialog.get_by_label('案例清单',exact=True)
        case_list.get_by_role('button',name=re.compile(re.escape(orig['entries'][0]['id']))).first.click()
        expect(dialog.get_by_label('案例名称',exact=True)).not_to_have_value(title)
        case_list.get_by_role('button',name=re.compile(re.escape(title)+'.*待保存')).click()
        expect(dialog.get_by_label('案例名称',exact=True)).to_have_value(title)
        assert len(api('/review-materials')['documents']['concurrency_cases.md']['entries'])==len(orig['entries'])
        result['checked_controls']=['F09-ReviewMaterials-010']
        button('关闭').click();expect(dialog.get_by_role('alert')).to_contain_text('未保存')
        button('继续编辑').click();expect(dialog.get_by_label('案例名称',exact=True)).to_have_value(title)
        button('保存当前案例').click()
        expect(dialog.get_by_text(re.compile('已保存|已经保存|已备份')).first).to_be_visible(timeout=30000)
        current=api('/review-materials')['documents']['concurrency_cases.md']
        entry=next(x for x in current['entries'] if x['form']['title']==title)
        assert len(current['entries'])==len(orig['entries'])+1 and entry['form']['sections']['2'].strip()=='++counter;'
        result['saved']['case_id']=entry['id']
        dialog.get_by_placeholder('搜索名称或编号').fill(entry['id'])
        dialog.get_by_role('button',name=re.compile(re.escape(title))).click()
        expect(dialog.get_by_label('问题描述',exact=True)).to_have_value(re.compile('TIM2_IRQHandler'))
        dialog.locator('summary').filter(has_text='文件位置与保存信息').click()
        page.screenshot(path=folder/'01-saved-search.png')
        save('有必填保护，关闭草稿可继续编辑；完整案例、自动编号、代码段及识别线索写入独立安装')
        dialog.get_by_role('tab',name='工程背景（可留空）').click()
        field=dialog.get_by_label('工程背景正文')
        field.fill('本测试工程的 TIM2 为异步上下文。');button('保存工程背景').click()
        expect(dialog.get_by_text(re.compile('已保存|已经保存|已备份')).first).to_be_visible(timeout=30000)
        bg=api('/review-materials')['documents']['review_context.md']
        assert '本测试工程的 TIM2' in bg['content']
        field.fill('不应落盘的草稿');button('重新读取原文件').click()
        button('放弃草稿并重新读取').click();expect(field).to_have_value(bg['content'])
        dialog.get_by_role('tab',name='并发案例库').click()
        button('关闭').click();b.close()
        save('工程背景单独保存，放弃再次修改后恢复已保存正文')
    with studio(engine,data,folder) as (url,api),sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome');page=b.new_page();page.goto(url);dialog=open_form(page)
        dialog.get_by_placeholder('搜索名称或编号').fill(entry['id'])
        dialog.get_by_role('button',name=re.compile(re.escape(title))).click()
        expect(dialog.get_by_label('案例名称',exact=True)).to_have_value(title)
        now=api('/review-materials')['documents']
        for fname,d in [('concurrency_cases.md',current),('review_context.md',bg)]:
            assert now[fname]['sha256']==d['sha256']
            assert hashlib.sha256(Path(d['path']).read_bytes()).hexdigest()==d['sha256']
            result['saved'][fname]=dict(path=d['path'],sha256=d['sha256'])
        assert original_files=={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (engine/'config').glob('*.md')}
        result['backups']=[p.relative_to(data).as_posix() for p in (data/'settings/review-materials-history').rglob('*') if p.is_file()]
        assert result['backups']
        b.close();result['passed']=True;save('重开后案例和工程背景逐字节一致。两份模板保持原样，已检出备份记录。')


if __name__=='__main__':
    main()
