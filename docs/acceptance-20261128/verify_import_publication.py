"""Exercise a real Windows sharing violation, retry, and reopen using Studio's import UI."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
import traceback
import uuid
import zipfile

from playwright.sync_api import expect, sync_playwright


def digest(path):
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
        return h.hexdigest()


@contextmanager
def deny_directory_rename(work):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    release = threading.Event()
    held = {}
    previous = set(work.glob("import-*"))

    def watch():
        deadline = time.monotonic() + 150
        while not release.wait(.025) and time.monotonic() < deadline:
            for entry in set(work.glob("import-*")) - previous:
                if not re.fullmatch(r"import-[a-z0-9_]+", entry.name) or not entry.is_dir():
                    continue
                handle = kernel.CreateFileW(str(entry), 1, 3, None, 3, 0x02000000, None)
                if handle == ctypes.c_void_p(-1).value:
                    continue
                held.update(stage=str(entry), opened=time.monotonic())
                try:
                    if not release.wait(180):
                        raise TimeoutError("本次目录占用已达 180 秒")
                finally:
                    if not kernel.CloseHandle(handle):
                        raise ctypes.WinError(ctypes.get_last_error())
                held.update(released=time.monotonic())
                return
        if not held:
            raise RuntimeError("未观察到本次上传新建的暂存目录")

    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(watch)
        try:
            yield held
        except BaseException:
            release.set()
            try:
                worker.result(timeout=8)
            except Exception as error:
                held["observer_error"] = str(error)
            raise
        else:
            release.set()
            worker.result(timeout=8)


def verify(args):
    engine = args.engine.resolve(strict=True)
    scripts = args.scripts.resolve(strict=True)
    sys.path[:0] = [str(scripts), str(engine)]
    from validate_release_workflow import import_from_ui, studio
    from ecra.scan_store import EvidenceProvider

    out = args.evidence.resolve()
    out.mkdir(parents=True, exist_ok=False)
    data = engine / "workspace/data-roots" / ("import-lock-" + uuid.uuid4().hex)
    packages = [args.history.resolve(strict=True), args.package.resolve(strict=True)]
    rows = []
    for package in packages:
        with zipfile.ZipFile(package) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["format"] == "ECRA_REPORT"
            rows.append({"file": str(package), "sha256": digest(package), "scan": manifest["scan_id"],
                         "static": manifest["files"]["scan.db"]["sha256"]})
    history, incoming = rows
    assert history["scan"] != incoming["scan"]
    record = {"engine": str(engine), "data": str(data), "inputs": rows,
              "zip_sha256": args.zip_sha256, "passed": False}
    progress = out / "receipt.json"

    def save():
        pending = progress.with_suffix(".pending")
        pending.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(progress)

    def archive_state(row):
        archive = data / "scans" / row["scan"]
        assert digest(archive / "scan.db") == row["static"]
        provider = EvidenceProvider(archive / "scan.db")
        binding = provider.validate(deep=True)
        assert binding["scan_id"] == row["scan"]
        with closing(sqlite3.connect((archive / "reviews.db").as_uri() + "?mode=ro", uri=True)) as conn:
            events = [json.loads(payload) for payload, in conn.execute("SELECT payload FROM events ORDER BY event_id")]
        assert events, "输入归档需要至少一项真实人工判定"
        return {"roots": {row["name"]: row["hash"] for row in provider.roots()}, "events": events}

    def nav(page, name):
        page.get_by_role("link", name=name, exact=True).click()

    def await_picker(page):
        picker = page.locator('input[accept=".ecra-report"]')
        expect(picker).to_be_visible()
        expect(picker).to_be_enabled(timeout=45000)
        return picker

    save()
    try:
        with sync_playwright() as pw, studio(engine, data, out) as (url, api):
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1450, "height": 930})
            page.goto(url)
            nav(page, "数据与共享")
            await_picker(page)
            initial = import_from_ui(page, api, packages[0], record.setdefault("initial_trace", []))
            assert initial["result"]["integrity_verified"]
            old = archive_state(history)
            save()
            picker = await_picker(page)
            with deny_directory_rename(data / "work") as held:
                with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/import-jobs"),
                                          timeout=120000) as sent:
                    picker.set_input_files(packages[1])
                assert sent.value.ok
                job_id = sent.value.request.header_value("x-upload-id")
                assert job_id and re.fullmatch("[0-9a-f]{32}", job_id)
                deadline = time.monotonic() + 140
                while time.monotonic() < deadline:
                    job = api("/import-jobs/" + job_id)
                    if job["state"] not in {"UPLOADING", "RUNNING", "CANCELLING"}:
                        break
                    page.wait_for_timeout(250)
                assert job["state"] == "FAILED" and held, job
                assert "释放文件占用" in job["error"] and "RecursionError" not in job["error"]
                expect(page.get_by_role("region", name="导入进度", exact=True).get_by_role("status").filter(
                    has_text="释放文件占用")).to_be_visible(timeout=30000)
                page.screenshot(path=out / "01-import-locked.png")
                assert not (data / "scans" / incoming["scan"]).exists()
                assert archive_state(history) == old
                record.update(failed_job=job, kernel=held, previous_intact=True)
                save()
            stage = Path(held["stage"])
            receipt = data / "work/report-import-cleanup" / (stage.name + ".json")
            assert json.loads(receipt.read_text("utf-8"))["stage"] == stage.name
            sentinel = stage / "用户后来放入的文件.txt"
            with sentinel.open("xb") as stream:
                stream.write(b"belongs to the acceptance user")
            note = digest(sentinel)
            await_picker(page)
            retry = import_from_ui(page, api, packages[1], record.setdefault("retry_trace", []))
            assert retry["result"]["integrity_verified"] and retry["result"]["scan_id"] == incoming["scan"]
            warnings = retry["result"].get("cleanup_warnings", [])
            assert warnings and digest(sentinel) == note
            record.update(retry_job=retry, foreign_file_preserved=True, new_archive=archive_state(incoming))
            save()
            panel = page.get_by_role("region", name="导入进度", exact=True)
            recovered = panel.locator("article").filter(has_text=packages[1].name).filter(
                has=page.get_by_role("button", name="打开导入归档", exact=True))
            expect(recovered).to_be_visible(timeout=30000)
            record["warnings_visible"] = all(w in recovered.inner_text() for w in warnings)
            page.screenshot(path=out / "02-import-recovered.png")
            save()
            sentinel.unlink()  # This exact file was created by this test.
            await_picker(page)
            duplicate = import_from_ui(page, api, packages[1], record.setdefault("duplicate_trace", []))
            assert duplicate["result"]["repeated"] and duplicate["result"]["imported_events"] == 0
            assert not stage.exists() and not receipt.exists() and archive_state(history) == old
            assert archive_state(incoming) == record["new_archive"]
            record["owned_stage_reclaimed"] = True
            browser.close()
        with sync_playwright() as pw, studio(engine, data, out) as (url, api):
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1450, "height": 930})
            page.goto(url)
            nav(page, "历史与对比")
            expect(page.get_by_role("button", name="查询历史", exact=True)).to_be_enabled(timeout=60000)
            for row in rows:
                expect(page.get_by_label("归档 " + row["scan"], exact=True)).to_be_visible(timeout=30000)
            page.screenshot(path=out / "03-two-archives-reopened.png")
            assert archive_state(history) == old and archive_state(incoming) == record["new_archive"]
            assert {job["id"] for job in api("/import-jobs")["items"]} == {
                initial["id"], job_id, retry["id"], duplicate["id"]}
            browser.close()
        assert all(digest(p) == r["sha256"] for p, r in zip(packages, rows))
        record.update(reopened=True, original_files_intact=True)
        assert record["warnings_visible"], "恢复完成，但归档页面没有显示已记录的待清理项"
        record["passed"] = True
    except Exception:
        record["error"] = traceback.format_exc()
        raise
    finally:
        save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("engine", "scripts", "history", "package", "evidence"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--zip-sha256", help="解压包来源，记录正式 ZIP 的校验值")
    verify(parser.parse_args())
