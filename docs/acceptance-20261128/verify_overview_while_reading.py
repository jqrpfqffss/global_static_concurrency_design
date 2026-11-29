"""A real overview evidence click while the same archive is being reopened."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import traceback
import uuid

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("engine", "scripts", "evidence"):
        parser.add_argument("--"+field, type=Path, required=True)
    args = parser.parse_args()
    engine, scripts, folder = (getattr(args, key).resolve() for key in ("engine", "scripts", "evidence"))
    sys.path.insert(0, str(scripts))
    from validate_release_workflow import studio

    folder.mkdir(parents=True, exist_ok=False)
    data = engine/"workspace"/"data-roots"/("overview-read-"+uuid.uuid4().hex[:10])
    proof = dict(engine=str(engine), data=str(data), passed=False)
    try:
        with studio(engine, data, folder) as (url, api), sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1260, "height": 850})
            page.goto(url)
            sample = page.get_by_role("button", name="打开示例", exact=True)
            with page.expect_response(lambda r: r.url.endswith("/api/sample/open") and r.request.method=="POST", timeout=90000) as opened:
                sample.click()
            assert opened.value.ok, opened.value.text()
            scan = opened.value.json()["scan_id"]
            expect(sample).to_be_enabled(timeout=90000)
            db = data/"scans"/scan/"scan.db"
            digest = hashlib.sha256(db.read_bytes()).hexdigest()
            expect(page.get_by_role("heading", name="先处理需要核实的变量")).to_be_visible()
            row = page.get_by_text("g_counter", exact=True).locator("../..")
            evidence = row.get_by_role("button", name="查看证据", exact=True)
            expect(evidence).to_have_count(1)
            pending = []
            page.route("**/api/sample/open", lambda route: pending.append(route), times=1)
            with page.expect_request(lambda r: r.url.endswith("/api/sample/open") and r.method=="POST"):
                sample.click()
            expect(page.locator(".activity")).to_be_visible()
            try:
                evidence.click()
                expect(page.get_by_role("heading", name="变量与风险", exact=True)).to_be_visible()
                proof["during_refresh"] = page.locator("main").inner_text()
                page.screenshot(path=folder/"01-evidence-click-during-refresh.png")
            finally:
                assert len(pending)==1, pending
                with page.expect_response(lambda r: r.url.endswith("/api/sample/open") and r.request.method=="POST", timeout=90000) as refreshed:
                    pending[0].continue_()
            assert refreshed.value.ok and refreshed.value.json()["scan_id"]==scan
            expect(page.locator(".activity")).to_have_count(0, timeout=90000)
            proof["after_refresh"] = page.locator("main").inner_text()
            expect(page.locator(".detail-heading h2")).to_have_text("g_counter")
            expect(page.locator("main")).to_contain_text("main.c")
            assert "上一项操作仍在进行" not in page.locator("body").inner_text()
            page.screenshot(path=folder/"02-same-archived-object.png")
            assert hashlib.sha256(db.read_bytes()).hexdigest()==digest
            proof.update(passed=True, scan=scan, static_sha256=digest, checked_controls=["F07-App-011"])
            browser.close()
    except Exception:
        proof["error"] = traceback.format_exc()
        raise
    finally:
        (folder/"receipt.json").write_text(json.dumps(proof, ensure_ascii=False, indent=2),"utf8")


if __name__=="__main__":
    main()
