"""Check first launch, legacy browser preferences, archive selection, and a moved workspace on one actual origin."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import socket
import sys
import traceback
import uuid
import zipfile

from playwright.sync_api import expect, sync_playwright


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def verify(args):
    engine = args.engine.resolve(strict=True)
    legacy = args.legacy_engine.resolve(strict=True)
    scripts = args.scripts.resolve(strict=True)
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(scripts))
    from validate_release_workflow import import_from_ui, studio

    sample = "builtin-stm32-demo-v1"
    with zipfile.ZipFile(args.report) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    incoming = manifest["scan_id"]
    assert incoming != sample
    tag = uuid.uuid4().hex[:12]
    old_data = legacy / "workspace/data-roots" / ("old-selection-" + tag)
    first = engine / "workspace/data-roots" / ("new-selection-" + tag)
    moved = engine / "workspace/data-roots" / ("复制后的工作区 " + tag)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    record = dict(engine=str(engine), previous_engine=str(legacy), observed_port=port,
                  inputs=dict(report=str(args.report), sha256=digest(args.report), scan=incoming),
                  roots=list(map(str, (old_data, first, moved))), steps=[], passed=False, expected=args.expect,
                  zip_sha256=args.zip_sha256)
    receipt = evidence / "receipt.json"

    def save():
        tmp = receipt.with_suffix(".pending")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf8")
        tmp.replace(receipt)

    def witnessed(step, **details):
        record["steps"].append(dict(step=step, **details))
        save()

    def shown(page, scan):
        expect(page.get_by_text("当前归档 " + scan, exact=False).first).to_be_visible(timeout=45000)
        expect(page.get_by_role("button", name="打开示例", exact=True)).to_be_enabled(timeout=45000)

    def select(page, scan):
        page.get_by_role("link", name="历史与对比", exact=True).click()
        row = page.get_by_label("归档 " + scan, exact=True)
        expect(row).to_be_visible(timeout=45000)
        row.get_by_role("button", name="打开结果", exact=True).click()
        shown(page, scan)

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            @contextmanager
            def launch(target, data):
                with studio(target, data, evidence, port=port) as (url, api):
                    bootstrap = api("/bootstrap")
                    assert Path(bootstrap["data_root"]).samefile(data)
                    page.goto(url)
                    yield api
                    page.goto("about:blank")

            with launch(legacy, old_data):
                sample_button = page.get_by_role("button", name="打开示例", exact=True)
                expect(sample_button).to_be_enabled(timeout=45000)
                sample_button.click()
                shown(page, sample)
                assert page.evaluate("localStorage.getItem('ecra-scan')") == sample
                old_hash = digest(old_data / "scans" / sample / "scan.db")
                witnessed("legacy_user_opened_real_sample", scan=sample, static_sha256=old_hash)
            with launch(engine, first) as api:
                assert not api("/scans")["items"]
                if args.expect == "broken":
                    expect(page.get_by_text("当前结果未能读取", exact=True)).to_be_visible(timeout=45000)
                    expect(page.get_by_role("button", name="打开示例", exact=True)).to_have_count(0)
                    page.screenshot(path=evidence / "01-stale-selection.png")
                    witnessed("reproduced_missing_archive_at_first_start", message="扫描不存在", installed_catalog=[])
                    record["reproduced"] = True
                    return
                welcome = page.get_by_role("heading", name="开始使用 ECRA Studio", exact=True)
                expect(welcome).to_be_visible(timeout=45000)
                expect(page.get_by_role("button", name="打开示例", exact=True)).to_be_enabled(timeout=45000)
                page.screenshot(path=evidence / "01-new-data-start.png")
                witnessed("other_data_starts_with_valid_choices", catalog_count=0)
                page.get_by_role("link", name="数据与共享", exact=True).click()
                expect(page.locator('input[accept=".ecra-report"]')).to_be_enabled(timeout=45000)
                trace = []
                job = import_from_ui(page, api, args.report, trace)
                assert job["result"]["integrity_verified"] and job["result"]["scan_id"] == incoming
                select(page, incoming)
                assert digest(first / "scans" / incoming / "scan.db") == manifest["files"]["scan.db"]["sha256"]
                page.get_by_role("button", name="打开示例", exact=True).click()
                shown(page, sample)
                assert {x["scan_id"] for x in api("/scans")["items"]} == {sample, incoming}
                witnessed("saved_actual_active_sample_among_two_archives", import_job=job["id"], stages=trace,
                          catalog=[incoming, sample], active=sample)
            # Both test roots are private. Copy the complete closed data directory, including the durable device claim.
            shutil.copytree(first, moved)
            with launch(engine, moved) as api:
                shown(page, sample)
                assert digest(moved / "scans" / sample / "scan.db") == old_hash
                select(page, incoming)
                page.screenshot(path=evidence / "02-moved-chosen-report.png")
                witnessed("complete_copy_restores_saved_batch_then_changes_only_its_own_active_batch", active=incoming,
                          storage_device=api("/bootstrap").get("device_id"))
            with launch(engine, first):
                shown(page, sample)
                witnessed("first_directory_keeps_its_own_selection", active=sample)
            # Corrupt a separate, disposable copy only. Restore its original bytes before asking the UI to retry.
            database = moved / "scans" / incoming / "scan.db"
            preserved = database.with_name("qa-preserved-" + tag + ".db")
            good_hash = digest(database)
            database.rename(preserved)
            try:
                with database.open("xb") as damaged:
                    damaged.write(b"ECRA isolated invalid scan fixture")
                with launch(engine, moved) as api:
                    catalog = {v["scan_id"]: v for v in api("/scans")["items"]}
                    assert catalog[incoming]["can_open"] is False and catalog[sample]["can_open"] is True
                    expect(page.get_by_text("当前结果未能读取", exact=True)).to_be_visible(timeout=45000)
                    assert incoming in page.locator("main").inner_text()
                    page.screenshot(path=evidence / "03-invalid-archive-remains-visible.png")
                    preserved.replace(database)
                    page.get_by_role("button", name="重试读取", exact=True).click()
                    shown(page, incoming)
                    assert digest(database) == good_hash == manifest["files"]["scan.db"]["sha256"]
                    witnessed("previously_selected_damaged_archive_reports_error_then_recovers_in_place",
                              scan=incoming, static_sha256=good_hash)
            finally:
                if preserved.is_file():
                    preserved.replace(database)
            browser.close()
        assert digest(old_data / "scans" / sample / "scan.db") == old_hash
        record["passed"] = True
    except BaseException:
        record["error"] = traceback.format_exc()
        raise
    finally:
        save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("engine", "legacy-engine", "scripts", "evidence", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--expect", choices=("broken", "fixed"), default="fixed")
    parser.add_argument("--zip-sha256", help="SHA-256 of the ZIP used to install the target")
    verify(parser.parse_args())
