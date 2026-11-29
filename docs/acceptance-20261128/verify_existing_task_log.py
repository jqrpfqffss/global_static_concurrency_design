"""Read genuine Studio log pages in the live or reopened task by its recorded identity."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit
from playwright.sync_api import expect,sync_playwright


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('receipt','evidence','scripts'):
        p.add_argument('--'+name,required=True,type=Path)
    p.add_argument('--live',action='store_true')
    args=p.parse_args()
    src=json.loads(args.receipt.read_text('utf-8-sig'))
    data=Path(src['data']).resolve(strict=True)
    engine=Path(src['engine']).resolve(strict=True)
    ident=src['task_id']
    folder=args.evidence.resolve()
    folder.mkdir(parents=True,exist_ok=False)
    src_log=data/'work/tasks'/ident/'console.log'
    raw=src_log.read_bytes()
    raw.decode('utf8')
    assert len(raw)>131072
    sys.path.insert(0,str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import studio
    @contextmanager
    def connect():
        if args.live:
            import psutil
            s=json.loads((data/'work/session.json').read_text('utf8'))
            assert urlsplit(s['url']).hostname in ('localhost','127.0.0.1','::1')
            pids = {row.pid for row in psutil.net_connections('inet') if row.status=='LISTEN' and row.laddr.port==urlsplit(s['url']).port and row.laddr.ip in ('127.0.0.1','::1')}
            assert len(pids)==1
            assert str(data).lower() in ' '.join(psutil.Process(pids.pop()).cmdline()).lower()
            yield s['url']
        else:
            with studio(engine,data,folder) as (url,api):
                task=api('/tasks/'+ident)
                assert task['state'] in ('FAILED','COMPLETE','INTERRUPTED')
                yield url
    with connect() as url,sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome')
        page=browser.new_page(viewport=dict(width=1280,height=800))
        page.goto(url)
        def request(off):
            def match(r):
                from urllib.parse import parse_qs
                u=urlsplit(r.url)
                return u.path=='/api/tasks/'+ident and parse_qs(u.query).get('offset')==[str(off)]
            return page.expect_response(match,timeout=120000)
        with request(0) as res:
            page.get_by_role('link',name='扫描任务',exact=True).click()
        detail=res.value.json()
        pre=page.locator('pre.task-log');footer=page.locator('.task-log-footer p')
        states=[detail['state']]
        pages=[]
        limit=131072 if args.live else len(raw)
        for off in range(0,limit,65536):
            if off:
                with request(off) as res:
                    page.get_by_role('button',name='下一段',exact=True).click()
                detail=res.value.json()
            states.append(detail['state'])
            expected=detail['log']['text']
            expect(footer).to_contain_text(f'{off}–{min(off+65536,limit)} /',timeout=60000)
            assert pre.text_content()==expected
            pages.append(expected)
            page.screenshot(path=folder/f'{off}-log.png')
        for off in reversed(range(0,limit-65536,65536)):
            with request(off):
                page.get_by_role('button',name='上一段',exact=True).click()
            expect(footer).to_contain_text(f'{off}–{min(off+65536,limit)} /',timeout=60000)
            assert pre.text_content()==pages[off//65536]
        joined=''.join(pages);encoded=joined.encode()
        actual=src_log.read_bytes()
        assert raw[:limit]==actual[:limit] and b'\xef\xbf\xbd' not in raw[:limit]
        if args.live:
            assert actual.startswith(encoded) and abs(len(encoded)-limit)<=3
        else:
            assert actual==raw and encoded==raw
        assert joined.startswith('工具目录：') and '\ufffd' not in joined
        with request(0):
            page.reload()
        expect(footer).to_contain_text('0–65536 /',timeout=60000)
        assert pre.text_content()==pages[0]
        browser.close()
    doc=dict(passed=True,engine=str(engine),data=str(data),task=ident,live=args.live,states=states,
             log=str(src_log),snapshot_bytes=len(raw),verified_utf8_bytes=len(encoded),verified_bytes_sha256=hashlib.sha256(encoded).hexdigest(),
             split_inside_utf8=[i for i in range(65536,limit,65536) if raw[i]&0xc0==0x80],
             controls=['F04-TaskCenter-019','F04-TaskCenter-020'])
    assert doc['split_inside_utf8']
    doc['checked_controls']=doc['controls']
    (folder/'receipt.json').write_text(json.dumps(doc,ensure_ascii=False,indent=2),'utf8')


if __name__=='__main__':
    main()