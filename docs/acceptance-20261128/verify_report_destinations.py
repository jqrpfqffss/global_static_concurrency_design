"""Verify explicit full-report and review-delta destinations with a published report."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import uuid
import zipfile


def file_hash(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--input-report", type=Path, required=True,
                        help="完整报告包，需含至少一项人工判定")
    parser.add_argument("--output-dir", type=Path, action="append", required=True,
                        help="可重复指定，每个目录中只创建本次专属子目录")
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    engine = args.engine.resolve(strict=True)
    sys.path.insert(0, str(engine))
    from ecra import report_package
    from ecra.human_reviews import ReviewStore
    from ecra.scan_store import EvidenceProvider
    from ecra.workspace import managed_root

    if not Path(report_package.__file__).resolve().is_relative_to(engine):
        parser.error("未从指定工具目录加载报告模块")
    source = args.input_report.resolve(strict=True)
    evidence = args.evidence.resolve()
    token = uuid.uuid4().hex
    evidence.mkdir(parents=True, exist_ok=True)
    receipt = evidence / f"report-output-{token}.json"
    workspace = managed_root()
    donor = workspace / "data-roots" / ("report-output-donor-" + token)
    expected_input = file_hash(source)
    state = {"engine": str(engine), "runtime": sys.executable, "workspace": str(workspace),
             "input": str(source), "input_sha256": expected_input,
             "outputs": [], "passed": False}

    def save():
        temp = receipt.with_suffix(".pending")
        temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(receipt)

    def database_state(archive):
        provider = EvidenceProvider(archive / "scan.db")
        binding = provider.validate(deep=True)
        history = ReviewStore(archive / "reviews.db", binding).history()
        return {"scan_sha256": file_hash(archive / "scan.db"),
                "roots": {item["name"]: item["hash"] for item in provider.roots()},
                "events": sorted(history, key=lambda event: event["event_id"])}

    save()
    try:
        first = report_package.import_report(source, donor)
        assert first["integrity_verified"], first
        scan = donor / "scans" / first["scan_id"]
        initial = database_state(scan)
        if not initial["events"]:
            raise ValueError("请提供含人工判定的完整报告包并重试")
        state.update(scan=first["scan_id"], scan_sha256=initial["scan_sha256"],
                     event_ids=[v["event_id"] for v in initial["events"]])
        for index, parent in enumerate(args.output_dir):
            base = parent.resolve() / ("ECRA-export-check-" + token + "-" + str(index))
            base.mkdir(parents=True, exist_ok=False)
            note = base / "已有文件 保留.txt"
            note.write_text("keep this unrelated user file\n", encoding="utf-8")
            note_hash = file_hash(note)
            targets = base / "所选报告 交付"
            full = targets / "完整.ecra-report"
            delta = targets / "人工.ecra-review-delta"
            try:
                report_package.export_report(scan, note / full.name)
            except OSError as error:
                invalid_path_error = str(error)
                assert str(note) in invalid_path_error
            else:
                raise AssertionError("普通文件不能作为输出文件夹")
            report_package.export_report(scan, full)
            report_package.export_delta(scan, delta)
            files = {p.name: file_hash(p) for p in targets.iterdir()}
            assert set(files) == {full.name, delta.name}
            for operation, file in ((report_package.export_report, full),
                                    (report_package.export_delta, delta)):
                try:
                    operation(scan, file)
                except FileExistsError:
                    pass
                else:
                    raise AssertionError(f"同名文件意外被替换 {file}")
            recipient = workspace / "data-roots" / f"report-output-receiver-{token}-{index}"
            reread = report_package.import_report(full, recipient)
            assert reread["integrity_verified"] and reread["scan_id"] == first["scan_id"]
            restored = recipient / "scans" / first["scan_id"]
            merged = report_package.import_delta(delta, restored)
            assert merged["imported_events"] == 0, merged
            observed = database_state(restored)
            assert database_state(scan) == initial
            assert observed["roots"] == initial["roots"] and observed["events"] == initial["events"]
            with zipfile.ZipFile(full) as archive:
                manifest = json.loads(archive.read("manifest.json"))
            assert observed["scan_sha256"] == manifest["files"]["scan.db"]["sha256"]
            assert {p.name: file_hash(p) for p in targets.iterdir()} == files
            assert file_hash(note) == note_hash and file_hash(source) == expected_input
            assert managed_root() == workspace
            state["outputs"].append({"folder": str(targets), "volume_id": targets.stat().st_dev,
                                     "hashes": files, "invalid_path_error": invalid_path_error,
                                     "import": reread, "delta": merged})
            save()
        state["passed"] = True
        save()
        print(receipt)
    except Exception as error:
        state["error"] = repr(error)
        save()
        raise


if __name__ == "__main__":
    main()
