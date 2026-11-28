"""Resume the exact interrupted native scan after its work volume has room again."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time
import traceback
from playwright.sync_api import expect,sync_playwright


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for n in ('interrupted','scripts','evidence'):
        ap.add_argument('--'+n,type=Path,required=True)
    args=ap.parse_args()
    old=json.loads(args.interrupted.read_text('utf8'))
    data=Path(old['data']);engine=Path(old['engine']);folder=args.evidence.resolve()
    folder.mkdir(parents=True,exist_ok=False)
    profile=Path(old['profile'])
    assert hashlib.sha256(profile.read_bytes()).hexdigest()==old['profile_sha256']
    sys.path.insert(0,str(args.scripts.resolve()))
    from validate_release_workflow import studio
    sys.path.insert(0,str(engine))
    from ecra.scan_store import EvidenceProvider
    proof={'passed':False,'data':str(data),'engine':str(engine),'profile_sha256':old['profile_sha256'],'free_after_external_recovery':shutil.disk_usage(data).free}
    def save(): (folder/'receipt.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf8')
    save()
    try:
        with studio(engine,data,folder) as (url,api),sync_playwright() as pw:
            browser=pw.chromium.launch(channel='chrome')
            page=browser.new_page(viewport={'width':1350,'height':830});page.goto(url)
            before=api('/tasks')['items'];assert len(before)==1 and before[0]['state']=='INTERRUPTED' and '512 MiB' in before[0]['error']
            first=before[0]['id'];proof.update(interrupted_task=first,original_error=before[0]['error'])
            assert not list((data/'scans').glob('*/manifest.json'))
            page.get_by_role('link',name='扫描任务',exact=True).click()
            retry=page.get_by_role('button',name='校验输入并重试扫描',exact=True);expect(retry).to_be_enabled(timeout=30000)
            page.screenshot(path=folder/'interrupted-task.png')
            retry.click();start=time.monotonic()
            while time.monotonic()-start<600:
                jobs=api('/tasks')['items'];sub=[r for r in jobs if r['id']!=first]
                if sub:
                    assert len(sub)==1
                    task=sub[0]
                    if task['state']=='COMPLETE':break
                    if task['state'] in ('INTERRUPTED','FAILED','TECH_FAILED','CANCELLED'):raise ValueError(str(task))
                page.wait_for_timeout(650)
            else:raise TimeoutError('Retry did not finish')
            pub=next((data/'scans').glob('*/manifest.json')).parent
            q=EvidenceProvider(pub/'scan.db')
            syms={s['symbol_id'] for s in q.symbols(limit=100)['items']}
            assert old['independent_expectation']['retained_private_symbol'] in syms and old['independent_expectation']['absent_private_symbol'] not in syms
            assert any(item['function_id']=='c:@F@USART1_IRQHandler' and item['summary']['access_kind']=='RMW' for item in q.records('accesses',symbol_id='c:@g_counter')['items'])
            assert sorted(u['source_file'] for u in q.load('facts',('translation_units',)))==['main.c','other.c']
            assert hashlib.sha256(profile.read_bytes()).hexdigest()==old['profile_sha256']
            proof.update(retried_task=task['id'],published=pub.name,variables=len(syms),seconds=round(time.monotonic()-start,1),passed=True)
            page.get_by_role('button',name='打开扫描结果',exact=True).click()
            expect(page.locator('body')).to_contain_text(pub.name,timeout=30000)
            page.screenshot(path=folder/'same-profile-recovered.png')
            browser.close();save()
    except BaseException:
        proof['passed']=False;proof['error']=traceback.format_exc();save();raise

if __name__=='__main__':main()