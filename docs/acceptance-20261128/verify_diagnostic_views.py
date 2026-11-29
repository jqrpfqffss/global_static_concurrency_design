"""Exercise diff navigation and native TU/coverage filters on isolated copies of published scans."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import sys
import traceback
from urllib.parse import urlencode
import uuid

from playwright.sync_api import expect, sync_playwright


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ("engine","archive","scripts","evidence"):
        parser.add_argument("--"+field,type=Path,required=True)
    parser.add_argument("--mode",choices=["coverage","diff"],required=True)
    args=parser.parse_args()
    engine,scan,folder=(p.resolve() for p in (args.engine,args.archive,args.evidence))
    folder.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(args.scripts.resolve()))
    from validate_release_workflow import studio
    sys.path.insert(0,str(engine))
    from ecra.scan_store import EvidenceProvider
    data=engine/"workspace/data-roots"/("reader-"+uuid.uuid4().hex[:10])
    original=hashlib.sha256((scan/"scan.db").read_bytes()).hexdigest()
    if any(p.lstat().st_file_attributes&stat.FILE_ATTRIBUTE_REPARSE_POINT for p in scan.rglob("*")):
        raise ValueError("Choose a closed archive without external reparse targets")
    target=data/"scans"/scan.name
    shutil.copytree(scan,target)
    receipt=dict(engine=str(engine),data=str(data),scan=scan.name,source=str(scan),static_sha256=original,
                 mode=args.mode,controls=[],observations={},passed=False)
    def save():
        (folder/"receipt.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2),"utf8")
    def note(ids,key,value):
        receipt["controls"]=sorted(set(receipt["controls"])|set(ids))
        receipt["observations"][key]=value
        save()
    try:
        provider=EvidenceProvider(target/"scan.db")
        provider.validate(deep=True)
        facts=provider.load("facts")
        units={u["source_file"]:u for u in facts["translation_units"]}
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel="chrome")
            page=browser.new_page(viewport=dict(width=1366,height=825))
            page.set_default_timeout(20000)
            btn=lambda name:page.get_by_role("button",name=name,exact=True)
            nav=lambda name:page.get_by_role("link",name=name,exact=True).click()
            def current(url):
                page.goto(url);nav("历史与对比")
                page.get_by_label("归档 "+scan.name,exact=True).get_by_role("button",name="打开结果").click()
                page.wait_for_url(re.compile(r"#/overview$"), timeout=120000)
                expect(page.get_by_role("button",name="查看当前工程与构建身份",exact=True)).to_be_visible()
            with studio(engine,data,folder) as (url,api):
                current(url)
                if args.mode=="diff":
                    nav("项目概览")
                    base="/scans/"+scan.name+"/diff-changes?"
                    original_rows=api(base+"kind=objects")
                    assert original_rows["total"]>0
                    first=original_rows["items"][0]
                    nav("变量与风险");btn("查看差异结果").click()
                    dlg=page.get_by_role("dialog",name="Git 差异结果")
                    expect(dlg.locator(".comparison-row").first.locator("h3")).to_contain_text(first["name"])
                    dlg.get_by_role("button",name="关闭窗口").click();nav("项目概览")
                    btn("查看差异结果").click()
                    expect(dlg.locator(".comparison-row")).to_have_count(len(original_rows["items"]))
                    note([1,2],"initial",{"names":[x["name"] for x in original_rows["items"]],"total":original_rows["total"]})
                    for title,qs,field in [("影响归属","impact","impact_class"),("静态风险变化","risk","risk_case"),("对象变化","event","object_event")]:
                        label=dlg.locator(".diff-filters label").filter(has_text=re.compile("^"+title))
                        chooser=label.locator("select");expect(chooser).to_be_visible()
                        options=[v for v in chooser.locator("option").evaluate_all("(items)=>items.map(x=>x.value)") if v]
                        value=first.get(field) if first.get(field) in options else options[0]
                        negative=next((v for v in options if not api(base+urlencode({"kind":"objects",qs:v}))["items"]),None)
                        counts=[]
                        for v in dict.fromkeys([value,*([negative] if negative else []),""]):
                            expected=api(base+urlencode({"kind":"objects",qs:v}))
                            chooser.select_option(v)
                            expect(dlg.locator(".comparison-row")).to_have_count(len(expected["items"]))
                            if len(expected["items"]):
                                names=dlg.locator(".comparison-row h3").all_inner_texts()
                                assert all(x["name"] in shown for x,shown in zip(expected["items"],names))
                            else:expect(dlg).to_contain_text("此范围没有匹配项")
                            counts.append([v,expected["total"]])
                        note([{"impact":5,"risk":6,"event":7}[qs]],qs,counts)
                    marker="**/diff-changes?*kind=files*"
                    page.route(marker,lambda route:route.abort(),times=1)
                    dlg.get_by_role("button",name="变更文件",exact=True).click()
                    dlg.get_by_role("button",name="重试读取",exact=True).click()
                    files=api(base+"kind=files")
                    assert files["items"]
                    for item in files["items"]:
                        expect(dlg).to_contain_text(item.get("new_path") or item["old_path"])
                    note([4,8],"changed_files",files["items"])
                    if dlg.get_by_role("button",name="覆盖缺口",exact=True).count():
                        dlg.get_by_role("button",name="覆盖缺口",exact=True).click()
                        gaps=api(base+"kind=regional_gaps")
                        if not gaps["total"]:expect(dlg).to_contain_text("未记录区域性缺口")
                        note([],"regional_gaps",gaps["total"])
                    dlg.get_by_role("button",name="差异变量与风险变化",exact=True).click()
                    row=dlg.locator(".comparison-row").first
                    row.get_by_role("button",name="查看该侧证据与人工记录",exact=True).click()
                    expect(page.locator(".detail-heading h2")).to_have_text(first["name"])
                    note([9],"first_object",{"name":first["name"],"symbol_id":first["symbol_id"],"side":first["evidence_side"]})
                    nav("项目概览");btn("查看差异变量").click()
                    expect(page.get_by_role("button",name="查看差异结果",exact=True)).to_be_visible()
                    btn("查看差异结果").click();dlg.get_by_role("button",name="查看差异变量",exact=True).click()
                    expect(dlg).to_have_count(0);expect(page.locator(".symbol").first).to_be_visible()
                    note([3,12],"variable_list",page.locator(".symbol").all_inner_texts())
                else:
                    base="/scans/"+scan.name+"/coverage"
                    route="**/api/scans/"+scan.name+"/coverage"
                    page.route(route,lambda r:r.abort(),times=1);nav("覆盖与诊断")
                    btn("重新读取覆盖诊断").click()
                    rows=page.locator(".coverage-table tbody tr")
                    statline=page.get_by_role("region",name="覆盖状态")
                    expect(statline).to_contain_text("TU记录 "+str(len(units)))
                    btn("全部归档索引").click()
                    dlg=page.get_by_role("dialog",name="归档全部事实与报告索引")
                    expect(dlg).to_contain_text("完整事实");dlg.get_by_role("button",name="关闭窗口").click()
                    note([1,2],"tu_total",len(units))
                    page.get_by_role("tab",name="解析/别名/硬件记录",exact=True).click()
                    issues=api(base+"/issues?limit=50")
                    assert issues["total"]==len(facts["unknowns"])
                    expect(rows).to_have_count(len(issues["items"]))
                    if issues["next_offset"] is not None:
                        btn("下一页记录").click();more=api(base+"/issues?offset=50&limit=50")
                        expect(rows).to_have_count(len(more["items"]))
                        expect(rows.first).to_contain_text(more["items"][0]["summary"]["kind"])
                        btn("上一页记录").click();expect(rows.first).to_contain_text(issues["items"][0]["summary"]["kind"])
                        note([15,16],"issue_pages",[len(issues["items"]),len(more["items"]),issues["total"]])
                    page.get_by_role("button",name=re.compile("^选择缺口类型")).click()
                    groups=api(base+"/groups")
                    group=groups["items"][0]
                    gd=page.get_by_role("dialog",name="按缺口类型筛选")
                    gd.locator(".coverage-groups button").nth(1).click()
                    expect(gd.locator(".coverage-groups button").nth(1)).to_have_attribute("aria-pressed","true")
                    gd.get_by_role("button",name="关闭窗口").click()
                    expect(rows.first).to_contain_text(group["raw"])
                    page.get_by_role("button",name=re.compile("^选择缺口类型")).click()
                    gd.get_by_role("button",name="全部原始缺口").click()
                    gd.get_by_role("button",name="关闭窗口").click()
                    expect(rows).to_have_count(len(issues["items"]))
                    note([4,5,6],"gap_kind",{"raw":group["raw"],"count":group["records"]})
                    page.get_by_role("tab",name="编译单元",exact=True).click()
                    expect(rows).to_have_count(min(50,len(units)))
                    page.locator("summary").filter(has_text="关联计数说明").click()
                    expect(page.locator(".coverage-help")).to_contain_text("含容器和非存储对象")
                    selector=page.get_by_label("TU解析状态",exact=True)
                    options=selector.locator("option").evaluate_all("(items)=>items.map(x=>x.value).slice(1)")
                    assert options
                    selector.select_option(options[0]);source=sorted(units)[0]
                    page.get_by_label("源文件包含",exact=True).fill(source)
                    btn("筛选编译单元").click();expect(rows).to_have_count(1);expect(rows.first).to_contain_text(source)
                    rows.first.get_by_role("button",name="查看完整证据").click()
                    detail=page.get_by_role("region",name="当前覆盖证据")
                    expect(detail).to_contain_text("实际解析参数")
                    detail.get_by_role("button",name="查看归档位置代码").click()
                    expect(detail.get_by_role("region",name="带行号的归档源码")).to_contain_text(Path(source).name)
                    detail.get_by_role("button",name="收起归档位置代码").click()
                    detail.get_by_role("button",name="关闭当前证据").click();expect(detail).to_have_count(0)
                    note([3,9,10,11,12,14,17,18],"selected_tu",dict(source=source,tu_id=units[source]["tu_id"],state=units[source]["parse_status"]))
                    zero=page.get_by_label("仅零归档关联对象TU")
                    if zero.is_enabled():
                        page.get_by_label("源文件包含",exact=True).fill("")
                        btn("筛选编译单元").click()
                        zero.check()
                        target_rows=api(base+"/tus?"+urlencode(dict(limit=50,status_node=options[0],zero_only="true")))
                        expect(rows).to_have_count(len(target_rows["items"]))
                        assert all(v["association_complete"] and v["associated_objects"]==0 for v in target_rows["items"])
                        note([13],"zero_tus",target_rows["total"])
                        zero.uncheck()
                    page.get_by_label("源文件包含",exact=True).fill(source)
                    btn("筛选编译单元").click();expect(rows).to_have_count(1)
                page.screenshot(path=folder/"01-results.png")
            with studio(engine,data,folder) as (url,api):
                current(url)
                if args.mode=="diff":
                    nav("项目概览");btn("查看差异结果").click()
                    expect(page.locator(".comparison-row h3").first).to_contain_text(first["name"])
                else:
                    nav("覆盖与诊断")
                    expect(page.get_by_label("源文件包含",exact=True)).to_have_value(source)
                    expect(page.locator(".coverage-table tbody tr")).to_have_count(1)
                for db in (scan/"scan.db",target/"scan.db"):
                    assert hashlib.sha256(db.read_bytes()).hexdigest()==original
                receipt["passed"]=True;note([],"reopened",True)
            browser.close()
    except BaseException:
        receipt["error"]=traceback.format_exc();save();raise


if __name__=="__main__":
    main()
