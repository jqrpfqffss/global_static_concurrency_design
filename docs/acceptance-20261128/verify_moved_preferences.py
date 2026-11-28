"""Select a data slot, restart, move an isolated installation, and recover an invalid preference in the GUI."""
import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time
import traceback
import urllib.request
import uuid
import zipfile

import psutil
from playwright.sync_api import expect, sync_playwright


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


@contextmanager
def launch_default(engine, selected, evidence, local):
    session=selected/"work"/("test-"+uuid.uuid4().hex+".json")
    args=[engine/"ECRA.cmd","--no-browser","--session-file",session]
    command=subprocess.list2cmdline(list(map(str,args)))
    env={k:v for k,v in os.environ.items() if k.upper() not in {"ECRA_DATA_ROOT","ECRA_PORTABLE_ROOT","PYTHONPATH","PYTHONHOME"}}
    env.update(LOCALAPPDATA=str(local),PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="1")
    if (engine/"runtime/python.exe").is_file():
        windows=Path(os.environ["SystemRoot"]);env["PATH"]=str(windows/"System32")+";"+str(windows)
    log=evidence/("launcher-"+uuid.uuid4().hex[:8]+".log")
    with log.open("xb") as stream:
        p=subprocess.Popen('cmd.exe /d /s /c "'+command+'"',cwd=evidence,env=env,
                           stdout=stream,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            start=time.monotonic()
            while time.monotonic()-start<60 and p.poll() is None:
                if session.is_file():
                    info=read(session)
                    def api(path):
                        req=urllib.request.Request("http://"+info["authority"]+"/api"+path,headers={"X-ECRA-Session":info["token"]})
                        with urllib.request.urlopen(req,timeout=12) as res:return json.load(res)
                    try:boot=api("/bootstrap")
                    except OSError:time.sleep(.15);continue
                    assert Path(boot["data_root"]).resolve()==selected.resolve()
                    yield info["url"],api,boot
                    return
                time.sleep(.15)
            raise RuntimeError("Could not launch from saved preference at "+str(selected)+", see "+str(log))
        finally:
            if p.poll() is None:
                descendants=psutil.Process(p.pid).children(recursive=True)
                for child in reversed(descendants):
                    try:child.terminate()
                    except psutil.NoSuchProcess:pass
                psutil.wait_procs(descendants,timeout=4)
                if p.poll() is None:p.terminate()
                p.wait(timeout=12)
            session.unlink(missing_ok=True)


def historical_copy(root,scan):
    archive=root/"scans"/scan
    db=archive/"scan.db"
    with closing(sqlite3.connect((archive/"reviews.db").resolve().as_uri()+"?mode=ro",uri=True)) as conn:
        events=list(conn.execute("SELECT event_id, payload FROM events ORDER BY event_id"))
    assert events
    return dict(sha256=hashlib.sha256(db.read_bytes()).hexdigest(),events_sha256=hashlib.sha256(json.dumps(events).encode()).hexdigest(),events=len(events))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("archive","package","work","evidence"):parser.add_argument("--"+name,type=Path,required=True)
    args=parser.parse_args()
    parent=args.work.resolve();parent.mkdir(parents=True,exist_ok=False)
    folder=args.evidence.resolve();folder.mkdir(parents=True,exist_ok=False)
    private=parent/"test-local-appdata";private.mkdir()
    r=dict(archive=str(args.archive),sha256=hashlib.sha256(args.archive.read_bytes()).hexdigest(),steps=[],passed=False)
    def step(msg):
        r["steps"].append(msg);(folder/"receipt.json").write_text(json.dumps(r,ensure_ascii=False,indent=2),"utf8")
    try:
        with zipfile.ZipFile(args.archive) as z:z.extractall(parent)
        engine=next(p for p in parent.iterdir() if (p/"ECRA.cmd").is_file())
        workspace=engine/"workspace";chosen=workspace/"data-roots"/"保留历史 位置"
        occupied=workspace/"data-roots"/"保留资料.txt";occupied.parent.mkdir(parents=True,exist_ok=True)
        sentinel="孤立测试文件，内容须保留。".encode("utf8");occupied.write_bytes(sentinel)
        chosen.mkdir()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel="chrome");page=browser.new_page(viewport=dict(width=1280,height=780))
            page.set_default_timeout(25000)
            btn=lambda name:page.get_by_role("button",name=name,exact=True)
            def open_settings(url):
                page.goto(url);page.get_by_role("link",name="设置与验收状态",exact=True).click()
                group=page.get_by_role("region",name="工具数据目录设置")
                expect(group).to_be_visible()
                return group
            with launch_default(engine,workspace,folder,private) as (url,api,boot):
                assert boot["data_root_source"]=="TOOL_DEFAULT"
                group=open_settings(url)
                for title in ["整套迁移与恢复","存储策略","数据位置"]:
                    group.get_by_role("tab",name=title).click()
                    expect(group.get_by_role("tab",name=title)).to_have_attribute("aria-selected","true")
                inp=group.get_by_role("textbox")
                inp.fill(str(occupied));btn("检查数据目录").click()
                expect(group.get_by_role("alert")).to_contain_text("文件占用")
                assert occupied.read_bytes()==sentinel
                btn("浏览数据目录").click();dlg=page.get_by_role("dialog",name="选择下次启动数据目录")
                dlg.get_by_label("要浏览的绝对目录").fill(str(chosen));dlg.get_by_role("button",name="打开目录",exact=True).click()
                expect(dlg.locator(".directory-selection")).to_contain_text(str(chosen))
                dlg.get_by_role("button",name="使用此目录").click();expect(inp).to_have_value(str(chosen))
                btn("检查数据目录").click();btn("保存为下次启动目录").click()
                expect(group.get_by_role("status").filter(has_text="再次双击")).to_be_visible()
                state=api("/settings/data-root")
                assert Path(state["selected_root"])==chosen and Path(state["current_root"])==workspace
                pref=Path(state["preference_file"]);assert pref.is_relative_to(workspace)
                valid=read(pref);assert valid["workspace_relative"] and not Path(valid["workspace_relative"]).is_absolute()
                r["preference_relative"]=pref.relative_to(engine).as_posix();step("当前会话保留原数据，目标目录以相对路径保存；错误路径可在当前设置页直接改正。")
            with launch_default(engine,chosen,folder,private) as (url,api,boot):
                assert boot["data_root_source"]=="GUI_DEFAULT"
                page.goto(url);page.get_by_role("link",name="数据与共享",exact=True).click()
                page.locator('input[accept=".ecra-report"]').set_input_files(args.package)
                btn("打开导入归档").first.click(timeout=150000)
                manifests=list((chosen/"scans").glob("*/manifest.json"));assert len(manifests)==1
                scan=manifests[0].parent.name;before=historical_copy(chosen,scan)
                r["scan"]=scan;r["history_before"]=before;step("重开自动选择新位置，真实导入的原生归档和具名人工事件可读。")
            moved=parent/"移动后 中文工具"
            if engine.resolve().parent!=parent or moved.exists():raise ValueError("Unsafe private move")
            engine.rename(moved)
            chosen=moved/chosen.relative_to(engine);workspace=moved/"workspace";pref=moved/r["preference_relative"]
            with launch_default(moved,chosen,folder,private) as (url,api,boot):
                assert boot["data_root_source"]=="GUI_DEFAULT"
                page.goto(url);page.get_by_role("link",name="历史与对比",exact=True).click()
                page.get_by_label("归档 "+scan,exact=True).get_by_role("button",name="打开结果").click()
                page.get_by_role("link",name="变量与风险",exact=True).click();expect(page.locator(".symbol").first).to_be_visible()
                assert historical_copy(chosen,scan)==before
                r["relocated_engine"]=str(moved);page.screenshot(path=folder/"01-moved-history.png");step("改名并移动工具根后，正式入口自动解析原数据，静态 SHA 和所有人工事件仍一致。")
            corrupt=b'{"fixture":"truncated isolated preference",';pref.write_bytes(corrupt)
            with launch_default(moved,workspace,folder,private) as (url,api,boot):
                assert boot["data_root_source"]=="RECOVERY_DEFAULT"
                g=open_settings(url);inp=g.get_by_role("textbox");inp.fill(str(chosen));btn("检查数据目录").click()
                repair=g.get_by_role("checkbox",name="备份损坏启动设置后保存新目录")
                expect(repair).to_be_visible();expect(btn("保存为下次启动目录")).to_be_disabled()
                repair.check();btn("保存为下次启动目录").click();expect(g.get_by_role("status").filter(has_text="再次双击")).to_be_visible()
                preserved=[p.name for p in (pref.parent/"preferences-backups").glob("*.json") if p.is_file() and p!=pref and p.read_bytes()==corrupt]
                assert len(preserved)==1,preserved
                r["invalid_backup"]=preserved[0];step("损坏偏好先回到可用首页，再从设置原位恢复，故障原件的精确字节进入备份。")
            with launch_default(moved,chosen,folder,private) as (url,api,boot):
                assert boot["data_root_source"]=="GUI_DEFAULT" and historical_copy(chosen,scan)==before
                assert not (private/"ECRAStudio").exists() and (moved/occupied.relative_to(engine)).read_bytes()==sentinel
                r["passed"]=True;step("四次重开后原扫描和人工历史一致，测试用户目录未出现 ECRAStudio。")
            browser.close()
    except BaseException:
        r["error"]=traceback.format_exc();step("记录实际停止步骤");raise


if __name__=="__main__":
    main()
