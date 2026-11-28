"""Check declared full/Diff semantics with real ARM firmware, a header switch, a call change, deletion and rename."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
import uuid


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("engine","project","evidence"):
        parser.add_argument("--"+name,type=Path,required=True)
    args=parser.parse_args()
    engine,root,evidence=(p.resolve() for p in (args.engine,args.project,args.evidence))
    root.mkdir(parents=True,exist_ok=False);evidence.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(engine))
    from ecra.portable import tool_path
    from ecra.scan_store import EvidenceProvider
    git=tool_path("git");compiler=tool_path("arm-none-eabi-gcc")
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(("GIT_CONFIG","ECRA_"))}
    env.update(PYTHONUTF8="1",PYTHONDONTWRITEBYTECODE="1",PYTHONHASHSEED="0",GIT_CONFIG_GLOBAL="NUL",GIT_TERMINAL_PROMPT="0")
    if (engine/"runtime/python.exe").is_file():
        win=Path(os.environ["SystemRoot"]);env["PATH"]=str(win/"System32")+";"+str(win)
    data=engine/"workspace/data-roots"/("diff-series-"+uuid.uuid4().hex[:8])
    expected=dict(removed_risk="BASE only; main and IRQ both perform unprotected RMW.",
                  cured="BASE both contexts RMW. HEAD removes IRQ access, retaining the main context.",
                  added_risk="HEAD only; independently visible direct RMW in main and IRQ.",
                  macro_risk="The versioned header enables the declaration, definition and both RMWs only at HEAD.",
                  routed="Existing function RouteWrite gains an IRQ caller at HEAD; upstream main caller remains.",
                  quiet="A separately compiled function with only a main caller stays independent of changed operations.",
                  file_rename="An unmodified translation unit moves from parts/control.c to parts/renamed.c.",
                  no_change="HEAD compared to itself contains no changed files or affected variable IDs.")
    (evidence/"expected-before-execution.json").write_text(json.dumps(expected,indent=2),"utf8")
    r=dict(engine=str(engine),project=str(root),git=str(git),compiler=str(compiler),data=str(data),runs={},passed=False)
    def save():
        (evidence/"receipt.json").write_text(json.dumps(r,ensure_ascii=False,indent=2),"utf8")
    def write(name,text):
        p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,encoding="utf8")
    def cmd(*parts):
        return subprocess.check_output([str(git), "-C",str(root),"-c","user.name=ECRA fixture","-c","user.email=validation@example.invalid","-c","core.autocrlf=false",*parts],env=env,encoding="utf8").strip()
    def source(stage):
        write("board.h","#define FEATURE "+("1" if stage else "0")+"\nvoid Quiet(void);\nvoid RouteWrite(void);\n")
        q="added_risk" if stage else "removed_risk"
        write("app.c",'#include "board.h"\nvolatile unsigned '+q+', cured;\n#if FEATURE\nvolatile unsigned macro_risk;\n#endif\n'
              'void Task(void) {\n  '+q+'++;\n  cured++;\n  RouteWrite();\n#if FEATURE\n  macro_risk++;\n#endif\n}\n'
              'void TIM4_IRQHandler(void) {\n  '+q+'++;\n  '+('RouteWrite();' if stage else 'cured++;')+
              '\n#if FEATURE\n  macro_risk++;\n#endif\n}\nint main(void){ Task(); Quiet(); return 0; }\n')
    cfg=dict(version=1,project=dict(root=str(root),chip="STM32F407",core="Cortex-M4",native_word_bits=32,nvic_priority_bits=4),
        analysis=dict(compile_database="auto",auto_system_includes=True,include_dirs=[],exclude_dirs=[],exclude_files=[],build_closure_only=True,extraction_workers=1,
                      cmake=dict(build_dir="build/ecra",generator="Ninja",target="board.elf",build=True),
                      git_diff=dict(enabled=False,base_ref="base",current_ref="HEAD",cache_enabled=True,verify_against_full=True)),
        contexts=[dict(id="main",kind="MAIN",functions=["main"]),dict(id="irq",kind="IRQ",functions=["TIM4_IRQHandler"],priority=1)],
        review=dict(enabled=False,prepare_packets=False))
    config=evidence/"semantics.yaml"
    def scan(tag,mode):
        config.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),"utf8")
        ids={p.name for p in (data/"scans").glob("*")}
        argv=[engine/"ECRA.cmd","run","--project",root,"--config",config,"--scan-mode",mode,"--data-root",data,"--no-review"]
        start=time.perf_counter()
        with (evidence/(tag+".log")).open("xb") as log:
            rc=subprocess.run(list(map(str,argv)),cwd=evidence,env=env,stdout=log,stderr=subprocess.STDOUT).returncode
        assert rc in (0,1,2),(rc,tag)
        archives=[p.parent for p in (data/"scans").glob("*/manifest.json") if p.parent.name not in ids]
        assert len(archives)==1,archives
        arc=archives[0];m=json.loads((arc/"manifest.json").read_text("utf8"))
        assert m["state"]=="STATIC_VALIDATED"
        provider=EvidenceProvider(arc/"scan.db");provider.validate(deep=True)
        facts=provider.load("facts");report=provider.load("report");diff=report.get("git_diff") or {}
        var={v["name"]:[v["symbol_id"],v["static_classification"]] for v in facts["variables"]}
        record=dict(scan=arc.name,exit=rc,command=list(map(str,argv)),config_sha256=hashlib.sha256(config.read_bytes()).hexdigest(),seconds=round(time.perf_counter()-start,2),variables=var,
                    tu=[(x["source_file"],x["parse_status"]) for x in facts["translation_units"]],
                    selected=diff.get("selected_symbol_ids"), changed_files=diff.get("pin",{}).get("files"),diagnostic_keys=list(diff),
                    verification=diff.get("full_verification"),pin=diff.get("pin"),impacts=diff.get("impact_counts"),comparison=diff.get("comparison_objects"))
        r["runs"][tag]=record;save()
        return facts,diff
    try:
        cmd("init");write(".gitignore","build/\n.ecra*/\n")
        write("CMakeLists.txt",'cmake_minimum_required(VERSION 3.18)\nset(CMAKE_SYSTEM_NAME Generic)\n'
              'set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)\nset(CMAKE_C_COMPILER "'+Path(compiler).as_posix()+'")\nproject(diff_board C)\n'
              'file(GLOB PARTS "parts/*.c")\nadd_executable(board.elf app.c route.c '+chr(36)+'{PARTS})\n'
              'target_compile_options(board.elf PRIVATE -mcpu=cortex-m4 -mthumb -ffreestanding)\n'
              'target_link_options(board.elf PRIVATE -mcpu=cortex-m4 -mthumb -nostdlib -Wl,--entry=main)\n')
        write("parts/control.c","static unsigned quiet;\nvoid Quiet(void){quiet++;}\n")
        write("route.c","volatile unsigned routed;\nvoid RouteWrite(void){routed++;}\n")
        source(False);cmd("add",".");cmd("commit","-m","Initial IRQ and main accesses");cmd("branch","base")
        r["base_sha"]=cmd("rev-parse","HEAD");save()
        base,_=scan("base-full","full")
        source(True);cmd("mv","parts/control.c","parts/renamed.c");cmd("add",".");cmd("commit","-m","Move file, switch shared macro, callbacks and IRQ writes")
        r["head_sha"]=cmd("rev-parse","HEAD");r["git_changes"]=cmd("diff","--name-status","-M","base","HEAD").splitlines();save()
        head,_=scan("head-full","full")
        actual,delta=scan("base-to-head","diff")
        cfg["analysis"]["git_diff"]["base_ref"]="HEAD"
        same,empty=scan("head-to-head","diff")
        def table(f):return {v["name"]:v for v in f["variables"]}
        a,b,c=table(base),table(head),table(actual)
        for name in ("removed_risk","cured"):
            assert a[name]["static_classification"]=="SUSPECT",a[name]
        assert "removed_risk" not in b and not any(x in a for x in ("added_risk","macro_risk"))
        for name in ("added_risk","macro_risk","routed"):assert b[name]["static_classification"]=="SUSPECT",(name,b[name])
        assert b["cured"]["static_classification"]=="SAFE_PROVEN"
        assert a["quiet"]["static_classification"]==b["quiet"]["static_classification"]=="SAFE_PROVEN"
        assert all(v["parse_status"]=="PARSED" for v in actual["translation_units"])
        assert any(x.startswith("R100") and x.endswith("parts/renamed.c") for x in r["git_changes"])
        selected=set(delta["selected_symbol_ids"])
        for name in ("added_risk","cured","macro_risk","routed"):
            assert b[name]["symbol_id"] in selected,(name,selected)
            assert b[name]["static_classification"]==c[name]["static_classification"]
        assert any(x.get("name")=="removed_risk" for x in delta["comparison_objects"])
        assert delta["full_verification"]["state"]=="PASSED",delta["full_verification"]
        assert not empty["selected_symbol_ids"] and not empty["pin"]["files"]
        assert not cmd("status","--porcelain")
        r["passed"]=True;save()
    except BaseException:
        r["error"]=traceback.format_exc();save();raise


if __name__=="__main__":
    main()
