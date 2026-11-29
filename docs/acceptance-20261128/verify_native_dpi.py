"""Observe actual Windows window DPI and exercise a native-size Studio dialog on each requested scale."""
import argparse
import ctypes
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import sys
import shutil
import stat
import time
import traceback
import uuid
from playwright.sync_api import expect,sync_playwright


def window_for(browser_pid):
    user=ctypes.windll.user32;found=[]
    callback=ctypes.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
    @callback
    def visit(hwnd,_):
        owner=W.DWORD();user.GetWindowThreadProcessId(hwnd,ctypes.byref(owner))
        if owner.value==browser_pid and user.IsWindowVisible(hwnd):
            buf=ctypes.create_unicode_buffer(128);user.GetClassNameW(hwnd,buf,len(buf))
            title=ctypes.create_unicode_buffer(400);user.GetWindowTextW(hwnd,title,len(title))
            if buf.value=="Chrome_WidgetWin_1" and "ECRA Studio" in title.value:found.append(hwnd)
        return True
    user.EnumWindows(visit,0)
    if len(found)!=1:raise RuntimeError(f"Expected one visible test Chrome window for {browser_pid}, got {found}")
    return found[0]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("engine","scripts","evidence","package"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--large-window",action="store_true")
    p.add_argument("--closed-scan",type=Path,help="Use a verified, closed native test scan for this display check")
    args=p.parse_args()
    engine=args.engine.resolve();folder=args.evidence.resolve();folder.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(engine))
    from ecra.common import replace_file
    sys.path.insert(0,str(args.scripts.resolve()))
    from validate_release_workflow import studio
    data=engine/"workspace/data-roots"/("display-"+uuid.uuid4().hex[:10])
    r=dict(engine=str(engine),data=str(data),initial_dpi=None,readings={},passed=False,complete=False)
    def save():
        path=folder/"receipt.json"
        tmp=path.with_suffix(".new")
        tmp.write_text(json.dumps(r,ensure_ascii=False,indent=2),"utf8")
        replace_file(tmp,path)
    if args.closed_scan is not None:
        archive=args.closed_scan.resolve(strict=True)
        manifest=json.loads((archive/"manifest.json").read_text("utf8"))
        if manifest["scan_id"]!=archive.name or manifest.get("state")!="STATIC_VALIDATED":
            raise ValueError("Choose a published native archive")
        if any(p.lstat().st_file_attributes&stat.FILE_ATTRIBUTE_REPARSE_POINT for p in archive.rglob("*")):
            raise ValueError("Choose a standalone closed archive")
        shutil.copytree(archive,data/"scans"/archive.name)
    try:
        with studio(engine,data,folder) as (url,api),sync_playwright() as pw:
            dims="1366,850" if args.large_window else "1150,740"
            browser=pw.chromium.launch(channel="chrome",headless=False,args=["--window-size="+dims,"--window-position=45,45"])
            page=browser.new_context(no_viewport=True).new_page();page.set_default_timeout(25000)
            page.goto(url)
            if args.closed_scan is None:
                page.get_by_role("link",name="数据与共享",exact=True).click()
                page.locator('input[accept=".ecra-report"]').set_input_files(args.package)
                page.get_by_role("button",name="打开导入归档",exact=True).first.click(timeout=150000)
            else:
                page.get_by_role("link",name="历史与对比",exact=True).click()
                page.get_by_label("归档 "+archive.name,exact=True).get_by_role("button",name="打开结果").click()
            page.get_by_role("link",name="项目概览",exact=True).click()
            scan=next((data/"scans").glob("*/manifest.json")).parent.name
            btn=page.get_by_role("button",name="查看当前工程与构建身份",exact=True)
            tab=browser.new_browser_cdp_session();proc=next(x for x in tab.send("SystemInfo.getProcessInfo")["processInfo"] if x["type"]=="browser")
            hwnd=window_for(proc["id"]);user=ctypes.windll.user32
            user.GetDpiForWindow.argtypes=[W.HWND];user.GetDpiForWindow.restype=W.UINT
            r.update(hwnd=hwnd,pid=proc["id"],scan=scan,initial_dpi=user.GetDpiForWindow(hwnd),initial_ratio=page.evaluate("devicePixelRatio"))
            r["ready"]=True;save()
            deadline=time.monotonic()+2100
            while time.monotonic()<deadline:
                dpi=user.GetDpiForWindow(hwnd)
                if dpi in (96,120,144,168) and str(dpi) not in r["readings"] and abs(page.evaluate("devicePixelRatio")-dpi/96)<0.03:
                    btn.click();dlg=page.get_by_role("dialog",name="当前工程与构建身份")
                    expect(dlg).to_contain_text(scan)
                    def bounds():
                        box=dlg.bounding_box();viewport=page.evaluate("({w:innerWidth,h:innerHeight,ratio:devicePixelRatio})")
                        assert box["x"]>=-1 and box["y"]>=-1 and box["x"]+box["width"]<=viewport["w"]+1 and box["y"]+box["height"]<=viewport["h"]+1,(box,viewport)
                        return dict(dialog=box,window=viewport)
                    size=bounds();dlg.get_by_role("button",name="最大化窗口").click();expanded=bounds()
                    dlg.get_by_role("button",name="还原窗口").click();dlg.get_by_role("button",name="关闭身份详情").scroll_into_view_if_needed()
                    expect(dlg.get_by_role("button",name="关闭身份详情")).to_be_in_viewport()
                    page.screenshot(path=folder/("physical-"+str(dpi)+".png"))
                    dlg.get_by_role("button",name="关闭身份详情").click();expect(dlg).to_have_count(0)
                    assert user.GetDpiForWindow(hwnd)==dpi
                    r["readings"][str(dpi)]=dict(scale=100*dpi/96,normal=size,expanded=expanded,reached_footer=True);save()
                if all(str(q) in r["readings"] for q in (96,120,144)):
                    r["passed"]=True;break
                if (folder/"finish-observation").exists():break
                page.wait_for_timeout(600)
            r["complete"]=True;save();browser.close()
    except BaseException:
        r["error"]=traceback.format_exc();save();raise
    return int(not r["passed"])


if __name__=="__main__":
    raise SystemExit(main())
