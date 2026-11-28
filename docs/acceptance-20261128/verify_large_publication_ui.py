"""Trace a completed INAV publisher through real UI evidence, export, import and reopening."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import time
import traceback
import uuid
import zipfile
from playwright.sync_api import expect,sync_playwright


def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(4<<20),b""):h.update(block)
    return h.hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("engine","data","evidence","scripts"):parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--scan",required=True)
    args=parser.parse_args()
    engine,data,evidence=[p.resolve() for p in (args.engine,args.data,args.evidence)]
    evidence.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(args.scripts.resolve()))
    from validate_release_workflow import studio
    sys.path.insert(0,str(engine))
    from ecra.scan_store import EvidenceProvider
    scan=data/"scans"/args.scan
    manifest=json.loads((scan/"manifest.json").read_text("utf8"))
    assert manifest["state"]=="STATIC_VALIDATED" and manifest["scan_id"]==args.scan
    r=dict(phase="read_final_native_sqlite",scan=args.scan,engine=str(engine),data=str(data),steps=[],operations={},passed=False)
    def save():
        t=evidence/"receipt.new";t.write_text(json.dumps(r,ensure_ascii=False,indent=2),"utf8");t.replace(evidence/"receipt.json")
    def done(step):r["steps"].append(step);save()
    try:
        provider=EvidenceProvider(scan/"scan.db")
        binding=provider.metadata()
        assert all(binding[k]==manifest[k] for k in ("scan_id","project_id","facts_hash","report_hash"))
        counts=provider.counts()
        assert sum(counts.values())==16566,counts
        symbol="tu::src/main/drivers/time.c::c:time.c@sysTickUptime"
        target=next(x for x in provider.symbols(search=symbol,limit=50)["items"] if x["symbol_id"]==symbol)
        access=provider.records("accesses",symbol_id=symbol,limit=200)
        assert any(x["function_id"]=="c:@F@SysTick_Handler" and x["summary"]["access_kind"]=="RMW" for x in access["items"])
        closure=json.loads((scan/"input_closure.json").read_text("utf8"));tu=closure["units"]
        assert len({(u["tu_id"],u["source_file"]) for u in tu})==len(tu)==388
        r.update(counts=counts,tu=len(tu),source=target.get("definition_file"),variable=target.get("name"),symbol_id=symbol,
                 searched_static_class=target.get("static_classification"),static_bytes=(scan/"scan.db").stat().st_size)
        done("原生 manifest 与数据库身份一致，16,566 个对象、388 个独立 TU，SysTick_Handler 的 RMW 可独立定位。")
        incoming=engine/"workspace/data-roots"/("large-report-"+uuid.uuid4().hex[:8]);r["imported_data"]=str(incoming);save()
        def watch_job(api,endpoint,select,page):
            start=time.monotonic();events=[];last=None;job=None;quiet=time.monotonic()
            while True:
                fresh=next((v for v in api(endpoint)["items"] if select(v)),None)
                if fresh is not None:
                    job=fresh
                    state=(job.get("state"),job.get("stage"))
                    progress=(state,job.get("completed"),job.get("graph_completed"))
                    if last!=progress:quiet=time.monotonic();last=progress
                    if not events or events[-1]["stage"]!=list(state):
                        events.append(dict(elapsed=round(time.monotonic()-start,1),stage=list(state),message=job.get("message")));r["operations"][endpoint]=events;save()
                    if job["state"]=="COMPLETE":return job
                    if job["state"] in ("FAILED","CANCELLED","INTERRUPTED"):raise RuntimeError(str(job))
                elif time.monotonic()-start>240:raise RuntimeError("The UI did not create "+endpoint)
                if time.monotonic()-quiet>1800:
                    # Record a stage with no measurable increments. A large VERIFY_ALL may have additional node counts.
                    r["last_slow_operation"]={"endpoint":endpoint,"job":job,"seconds_without_published_counters":round(time.monotonic()-quiet)};save();quiet=time.monotonic()
                page.wait_for_timeout(3500)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel="chrome");page=browser.new_page(viewport=dict(width=1440,height=900))
            page.set_default_timeout(90000)
            def nav(n):page.get_by_role("link",name=n,exact=True).click()
            def btn(n):return page.get_by_role("button",name=n,exact=True)
            def pick(url):
                page.goto(url);nav("历史与对比");page.get_by_label("归档 "+args.scan,exact=True).get_by_role("button",name="打开结果").click(timeout=300000)
            def find_symbol():
                nav("变量与风险");page.get_by_label("查找变量、文件或规范身份",exact=True).fill(symbol);btn("搜索").click()
                cell=page.locator(".symbol").filter(has_text=target["name"]).first;cell.click(timeout=300000)
                expect(page.locator(".detail-heading h2")).to_have_text(target["name"],timeout=180000)
            with studio(engine,data,evidence) as (url,api):
                pick(url);find_symbol();page.get_by_role("tab",name="时序与访问").click()
                expect(page.locator("body")).to_contain_text("SysTick_Handler",timeout=120000)
                page.screenshot(path=evidence/"01-native-reader.png")
                nav("覆盖与诊断");expect(page.get_by_role("region",name="覆盖状态")).to_contain_text("TU记录 388",timeout=150000)
                nav("数据与共享");seen={x["id"] for x in api("/export-jobs")["items"]}
                btn("导出标准完整包").click()
                export=watch_job(api,"/export-jobs",lambda j:j["id"] not in seen and j.get("scan_id")==args.scan,page)
                package=Path(export["result"]["path"]);assert package.is_file()
                r.update(package=str(package),package_bytes=package.stat().st_size,export_seconds=export["elapsed_seconds"]);save()
                with zipfile.ZipFile(package) as z:
                    meta=json.loads(z.read("manifest.json"))
                    assert meta["scan_id"]==args.scan and meta["facts_hash"]==binding["facts_hash"] and meta["files"]["scan.db"]["size"]==(scan/"scan.db").stat().st_size
                done("在界面打开指定大批次、读取中断 RMW 与覆盖数，正式导出包含该库的完整结果包。")
            with studio(engine,incoming,evidence) as (url,api):
                page.goto(url);nav("数据与共享")
                page.locator('input[accept=".ecra-report"]').set_input_files(package,timeout=300000)
                imported=watch_job(api,"/import-jobs",lambda j:j.get("kind") in (None,"full"),page)
                r.update(import_id=imported["id"],import_seconds=imported.get("elapsed_seconds"));save()
                btn("打开导入归档").first.click(timeout=300000);find_symbol()
                page.screenshot(path=evidence/"02-imported-reader.png")
            with studio(engine,incoming,evidence) as (url,api):
                pick(url);find_symbol()
                check=EvidenceProvider(incoming/"scans"/args.scan/"scan.db").metadata()
                assert all(check[k]==binding[k] for k in ("scan_id","project_id","facts_hash","report_hash"))
                r["static_hash_original"]=digest(scan/"scan.db");r["static_hash_imported"]=digest(incoming/"scans"/args.scan/"scan.db")
                assert r["static_hash_original"]==r["static_hash_imported"]==meta["files"]["scan.db"]["sha256"]
                r.update(passed=True,phase="complete");done("导入新的独立数据槽并关闭重开，同一变量、静态原库的 SHA-256 及两棵证据根一致。")
            browser.close()
    except BaseException:
        r["error"]=traceback.format_exc();save();raise


if __name__=="__main__":main()
