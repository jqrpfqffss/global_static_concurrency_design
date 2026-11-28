"""Save an actual verified Studio export to a chosen Windows path, after cancelling the first dialog."""
import argparse
import ctypes
import hashlib
import shutil
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import time
import uuid
import zipfile
import psutil
from playwright.sync_api import sync_playwright,expect
cli=argparse.ArgumentParser(description=__doc__)
for field in ('engine','closed-scan','scripts','evidence','destination'):
    cli.add_argument('--'+field,type=Path,required=True)
args=cli.parse_args()
engine=args.engine.resolve()
ev=args.evidence.resolve()
ev.mkdir(parents=True,exist_ok=False)
sys.path.insert(0,str(args.scripts.resolve()))
from validate_release_workflow import studio
scan=args.closed_scan.resolve(strict=True)
manifest=json.loads((scan/'manifest.json').read_text('utf8'))
assert manifest['state']=='STATIC_VALIDATED' and manifest['scan_id']==scan.name
data=engine/'workspace/data-roots'/('native-save-'+uuid.uuid4().hex[:10])
shutil.copytree(scan,data/'scans'/scan.name)
result=dict(engine=str(engine),data=str(data),scan=scan.name,native_dialog=[],passed=False)
dest=args.destination.resolve()
if dest.exists():raise FileExistsError(dest)
dest.parent.mkdir(parents=True,exist_ok=True)
def save(): (ev/'receipt.json').write_text(json.dumps(result,indent=2,ensure_ascii=False),'utf-8')
win=ctypes.windll.user32
callback=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
def name(hwnd,kind=False):
    b=ctypes.create_unicode_buffer(480)
    if kind: win.GetClassNameW(hwnd,b,len(b))
    else: win.SendMessageW(hwnd,0x000d,len(b),b)
    return b.value
def windows(parent=None):
    found=[]
    @callback
    def collect(hwnd,param):
        found.append(hwnd);return True
    if parent:win.EnumChildWindows(parent,collect,0)
    else:win.EnumWindows(collect,0)
    return found
def owner(hwnd):
    pid=wintypes.DWORD();win.GetWindowThreadProcessId(hwnd,ctypes.byref(pid));return pid.value
def picker(root_pid):
    end=time.monotonic()+18
    while time.monotonic()<end:
        allowed={root_pid,*[p.pid for p in psutil.Process(root_pid).children(recursive=True)]}
        matches=[]
        for hwnd in windows():
            owned=owner(hwnd) in allowed
            parent=win.GetWindow(hwnd,4)
            if parent and owner(parent) in allowed:owned=True
            if owned and win.IsWindowVisible(hwnd):
                matches.append((owner(hwnd),name(hwnd,True),name(hwnd)))
            if owned and win.IsWindowVisible(hwnd) and name(hwnd,True)=='#32770':
                return hwnd
        time.sleep(.15)
    raise RuntimeError('Chrome windows observed '+repr(matches))
def click_control(hwnd):
    win.SendMessageW(hwnd,0x00f5,0,0)

with sync_playwright() as pw, studio(engine,data,ev) as (url,api):
    browser=pw.chromium.launch(channel='chrome',headless=False)
    cdp=browser.new_browser_cdp_session()
    pid=next(p['id'] for p in cdp.send('SystemInfo.getProcessInfo')['processInfo'] if p['type']=='browser')
    try:
        ctx=browser.new_context(viewport={'width':1366,'height':768})
        page=ctx.new_page();page.goto(url)
        page.get_by_role('link',name='历史与对比',exact=True).click()
        page.get_by_label('归档 '+scan.name,exact=True).get_by_role('button',name='打开结果',exact=True).click()
        expect(page.get_by_role('heading',name='按优先级查看与处理')).to_be_visible(timeout=60000)
        expect(page.locator('body')).to_contain_text(scan.name)
        page.get_by_role('link',name='数据与共享',exact=True).click()
        expect(page.get_by_role('heading',name='数据与共享',exact=True)).to_be_visible()
        page.get_by_role('button',name='导出标准完整包',exact=True).click()
        start=time.monotonic()
        while time.monotonic()-start<600:
            rows=api('/export-jobs')['items']
            if rows:
                assert len(rows)==1 and rows[0]['kind']=='full' and rows[0]['scan_id']==scan.name, rows
                if rows[0]['state'] in ('FAILED','CANCELLED','INTERRUPTED'):raise RuntimeError(str(rows[0]))
                if rows[0]['state']=='COMPLETE':break
            page.wait_for_timeout(650)
        else:raise TimeoutError('The real full export did not publish')
        generated=Path(rows[0]['result']['path'])
        result['generated']=str(generated)
        result['export_seconds']=rows[0]['elapsed_seconds']
        csession=ctx.new_cdp_session(page)
        csession.send('Page.setInterceptFileChooserDialog',{'enabled':False})
        saveas=page.get_by_role('button',name='另存为…',exact=True).first;expect(saveas).to_be_visible(timeout=180000)
        saveas.click(no_wait_after=True);h=picker(pid)
        result['native_dialog'].append(dict(title=name(h),pid=owner(h),action='cancel'))
        cancel=win.GetDlgItem(h,2); assert cancel;click_control(cancel)
        expect(saveas).to_be_enabled()
        assert not dest.exists()
        saveas.click(no_wait_after=True);h=picker(pid)
        controls=windows(h)
        edits=[hw for hw in controls if name(hw,True)=='Edit' and win.IsWindowVisible(hw)]
        target=next((hw for hw in edits if '.ecra-report' in name(hw)),None)
        if not target:
            target=next((hw for hw in edits if win.GetDlgCtrlID(win.GetParent(hw))==0x47c or win.GetDlgCtrlID(hw)==0x480),None)
        if not target:
            result['editable_controls']=[(name(k),name(k,True),win.GetDlgCtrlID(k)) for k in edits];raise ValueError('No owned Save As filename control')
        win.SendMessageW(target,0x000c,0,ctypes.c_wchar_p(str(dest)))
        assert name(target)==str(dest)
        ok=win.GetDlgItem(h,1);assert ok;click_control(ok)
        end=time.monotonic()+75
        while time.monotonic()<end:
            try:
                with zipfile.ZipFile(dest) as z:
                    if z.testzip() is None and any(n.endswith('/scan.db') or n=='scan.db' for n in z.namelist()):break
            except (OSError,zipfile.BadZipFile):pass
            page.wait_for_timeout(250)
        else:raise RuntimeError('No complete file at chosen C: path')
        actual=hashlib.sha256(dest.read_bytes()).hexdigest()
        assert actual==hashlib.sha256(generated.read_bytes()).hexdigest()
        with zipfile.ZipFile(dest) as saved:
            info=json.loads(saved.read('manifest.json'))
            assert info['scan_id']==scan.name and info['facts_hash']==manifest['facts_hash'] and info['report_hash']==manifest['report_hash']
        result['download_sha256']=actual
        result['native_dialog'].append(dict(action='saved',path=str(dest),bytes=dest.stat().st_size))
        result['passed']=True
    except Exception as exc:
        result['error']=str(exc);(ev/'failure.txt').write_text(page.locator('body').inner_text(),encoding='utf-8');page.screenshot(path=ev/'failure.png');raise
    finally:save();browser.close()