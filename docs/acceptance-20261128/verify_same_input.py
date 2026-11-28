"""Run two engine revisions with the same physical paths, actual firmware and packaged tools."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
import zipfile


def file_hash(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(2 << 20), b""):
            h.update(block)
    return h.hexdigest()


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("archive", "repo", "work", "evidence"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--project", nargs=3, action="append", required=True,
                        metavar=("NAME", "FIRMWARE", "CONFIG"))
    args = parser.parse_args()
    if file_hash(args.archive) != args.sha256:
        raise ValueError("Selected package differs from the release receipt")
    args.evidence.mkdir(parents=True, exist_ok=False)
    args.work.mkdir(parents=True, exist_ok=False)
    tool = args.work / "ECRA-Portable"
    receipt = dict(archive=str(args.archive), release_sha256=args.sha256, stages={},
                   compared={}, passed=False, started=time.time(), work=str(args.work))
    receipt_file = args.evidence / "receipt.json"

    def save():
        temp = receipt_file.with_suffix(".new")
        temp.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), "utf-8")
        temp.replace(receipt_file)

    def move_owned(src, dst):
        if not src.resolve(strict=True).is_relative_to(args.work.resolve()) or dst.exists():
            raise ValueError(f"Unexpected test directory {src} or existing destination {dst}")
        if not dst.parent.resolve(strict=True).is_relative_to(args.work.resolve()):
            raise ValueError(f"Unexpected storage location {dst.parent}")
        src.rename(dst)

    def execute(tag, argv, env=None):
        command = list(map(str, argv))
        start = time.perf_counter()
        with (args.evidence / (tag + ".log")).open("xb") as log:
            code = subprocess.run(command, cwd=args.evidence, env=env, stdout=log,
                                  stderr=subprocess.STDOUT, check=False).returncode
        info = dict(command=command, exit=code, seconds=round(time.perf_counter()-start, 3))
        receipt["stages"][tag] = info
        save()
        return code

    projects = [(label, Path(root).resolve(strict=True), Path(config).resolve(strict=True))
                for label, root, config in args.project]
    if len(set(x[0] for x in projects)) != len(projects) or any(not name.isalnum() for name, *_ in projects):
        raise ValueError("Each project needs a distinct alphanumeric receipt label")
    system = Path(os.environ["SystemRoot"])
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "GIT_", "ECRA_", "OPENCODE_"))
           and k.upper() not in {"CLANG_LIBRARY_PATH", "LIBCLANG_PATH", "CMAKE_PREFIX_PATH", "CC", "CXX"}}
    env.update(PATH=os.pathsep.join(str(p) for p in (system/"System32", system, system/"System32/Wbem")),
               PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0", PYTHONUTF8="1")
    engine_inputs = ["ecra", "run_ecra.py", "ECRA.cmd"]
    try:
        with zipfile.ZipFile(args.archive) as z:
            z.extractall(args.work)
        root = tool.resolve(strict=True)
        hashes = read(root/"FILES.sha256.json")
        files = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
        if files != set(hashes) | {"FILES.sha256.json"}:
            raise ValueError("Extracted file inventory differs from the released inventory")
        for rel, h in hashes.items():
            if file_hash(root/rel) != h.lower():
                raise ValueError(f"Invalid released file {rel}")
        receipt.update(verified_assets=len(hashes), released_version=(root/"VERSION.txt").read_text("utf-8-sig"),
                       baseline=subprocess.check_output(["git", "-C", args.repo, "rev-parse", args.baseline]).decode().strip(),
                       configs={name: dict(path=str(config), sha256=file_hash(config), firmware=str(fw))
                                for name, fw, config in projects},
                       path=env["PATH"], packaged_lock=file_hash(root/"portable-lock.json"))
        save()
        store=args.work/"preserved"
        store.mkdir()
        released=store/"release-engine"
        released.mkdir()
        for part in engine_inputs:
            move_owned(root/part, released/part)
        old=store/"baseline-engine.zip"
        if execute("retrieve-original-code", ["git","-C",args.repo,"archive","--format=zip","--output",
                   old, receipt["baseline"],"--",*engine_inputs]):
            raise RuntimeError("Could not retrieve the recorded original source")
        with zipfile.ZipFile(old) as z:
            z.extractall(root)
        scans = {stage: {} for stage in ("original","release")}
        shipped_workspace={key for key in hashes if key.startswith("workspace/")}
        receipt["shipped_workspace_entries"]=len(shipped_workspace)
        for stage in scans:
            for name, firmware, config in projects:
                tag=stage+"-"+name
                work=root/"workspace/data-roots"/name
                rc=execute(tag,[root/"ECRA.cmd","run","--project",firmware,"--config",config,
                                "--data-root",work,"--no-review"],env)
                manifests=list((work/"scans").glob("*/manifest.json"))
                info=receipt["stages"][tag]
                if rc in (0,2) and len(manifests)==1:
                    m=read(manifests[0])
                    if m["state"]=="STATIC_VALIDATED":
                        scans[stage][name]=manifests[0].parent
                        info.update(scan_id=m["scan_id"], state=m["state"])
                save()
            if stage=="original":
                original=store/"original-engine"
                original.mkdir()
                for part in engine_inputs:
                    move_owned(root/part,original/part)
                    move_owned(released/part,root/part)
                for name,directory in list(scans[stage].items()):
                    scans[stage][name]=store/"original-workspace"/directory.relative_to(root/"workspace")
                move_owned(root/"workspace", store/"original-workspace")
                with zipfile.ZipFile(args.archive) as z:
                    for rel in sorted(shipped_workspace):
                        z.extract("ECRA-Portable/"+rel,args.work)
                for rel,h in hashes.items():
                    if (rel.split("/")[0] in engine_inputs or rel in shipped_workspace) and file_hash(root/rel)!=h.lower():
                        raise ValueError(f"Released source and original data reset failed for {rel}")
                receipt["restored_released_engine_files"]=sum(s.split("/")[0] in engine_inputs for s in hashes)
                save()
        for name, *_ in projects:
            if name not in scans["original"] or name not in scans["release"]:
                receipt["compared"][name]=dict(passed=False, reason="One of the real runs did not publish a validated native archive")
                save()
                continue
            before, after = [scans[stage][name] for stage in ("original","release")]
            record=args.evidence/(name+"-records.json")
            index=args.evidence/(name+"-index.json")
            execute(name+"-records",[sys.executable, "-B", args.repo/"scripts/compare_release_objects.py",before,after,record])
            if execute(name+"-index",[sys.executable, "-B", args.repo/"scripts/compare_archive_indexes.py",before,after,index]):
                raise ValueError(f"Could not read both native archives for {name}")
            r,i=read(record),read(index)
            changes={str(tuple(u["identity"])):u["changed_fields"] for u in i["units"] if u["changed_fields"]!=[]}
            counts_equal=(r["classification_counts"][0]==r["classification_counts"][1] and
                          i["record_counts"][0]==i["record_counts"][1])
            result=dict(before=str(before),after=str(after), count=r["variable_counts"],tu=i["unit_counts"],
                        classes=r["classification_counts"], total_datasets=len(r["datasets"]),
                        symbol_counts={k:len(r[k]) for k in ("added","removed","changed")}, record_deltas=len(r["field_differences"]),
                        unexplained=r["unexplained"], unmet_inputs=i["input_manifest_changes"],
                        unit_changes=changes, environment=i["environment_digests"],
                        file_hashes={n.name:file_hash(n) for n in (record,index)},counts_equal=counts_equal,
                        passed=False)
            result["passed"]=bool(not any(result["symbol_counts"].values()) and not result["unexplained"]
                                  and not changes and not result["unmet_inputs"] and counts_equal and r["tu_status_and_macros_equal"]
                                  and i["environment_digests"][0]==i["environment_digests"][1])
            receipt["compared"][name]=result
            save()
        receipt["passed"]=all(v["passed"] for v in receipt["compared"].values()) and len(receipt["compared"])==len(projects)
    except BaseException:
        receipt["error"]=traceback.format_exc()
        raise
    finally:
        receipt["elapsed"]=round(time.time()-receipt["started"],2)
        save()
    return int(not receipt["passed"])


if __name__=="__main__":
    raise SystemExit(main())
