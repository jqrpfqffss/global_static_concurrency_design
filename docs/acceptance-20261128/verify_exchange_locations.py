"""Exercise first-use import, Windows folder opening, archive compression and disk usage in the shipped UI."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import uuid
import zipfile

from playwright.sync_api import expect, sync_playwright


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def shell_folder(path, close=None):
    # Inspect and close only Explorer windows showing this test's unique directory.
    script = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$wanted = [IO.Path]::GetFullPath($env:ECRA_LOCATION_PROBE).TrimEnd([IO.Path]::DirectorySeparatorChar)
$rows = @()
foreach ($window in (New-Object -ComObject Shell.Application).Windows()) {
    try {
        if ([IO.Path]::GetFileName($window.FullName) -ine 'explorer.exe') {continue}
        $raw = [string]$window.Document.Folder.Self.Path
        if ([string]::IsNullOrWhiteSpace($raw) -or $raw.TrimEnd([IO.Path]::DirectorySeparatorChar) -ine $wanted) {continue}
        $shown = [IO.Path]::GetFullPath($raw).TrimEnd([IO.Path]::DirectorySeparatorChar)
        if ($shown -ine $wanted) {continue}
        $rows += [pscustomobject]@{path=$shown;hwnd=[int64]$window.HWND}
        if ($env:ECRA_CLOSE_HWND -and [string]$window.HWND -eq $env:ECRA_CLOSE_HWND) {$window.Quit()}
    } catch [System.Runtime.InteropServices.COMException] {continue}
      catch [System.ArgumentException] {continue}
}
ConvertTo-Json -Compress -InputObject $rows
"""
    values = dict(os.environ, ECRA_LOCATION_PROBE=str(path), ECRA_CLOSE_HWND='' if close is None else str(close))
    encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
    executable = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    run = subprocess.run([str(executable), '-NoProfile', '-EncodedCommand', encoded], env=values,
                         capture_output=True, encoding='utf8', timeout=20, check=True)
    return json.loads(run.stdout)


def verify_folder(page, button, endpoint, folder, file=None):
    initial = {v['hwnd'] for v in shell_folder(folder)}
    with page.expect_response(lambda r: r.request.method=='POST' and r.url.endswith(endpoint)) as response:
        button.click()
    assert response.value.ok, response.value.status
    reply = response.value.json()
    assert Path(reply['path']).samefile(folder), reply
    if file is not None:
        assert Path(reply['file']).samefile(file), reply
    until = time.monotonic() + 20
    while time.monotonic() < until:
        rows = shell_folder(folder)
        if rows:
            break
        page.wait_for_timeout(300)
    assert rows, f'Explorer did not display {folder}'
    for row in rows:
        if row['hwnd'] not in initial:
            shell_folder(folder, close=row['hwnd'])
    return dict(reply=reply, actual_explorer=rows, already_open=list(initial))


def event_rows(path):
    with sqlite3.connect(path.as_uri()+'?mode=ro', uri=True) as db:
        return db.execute('SELECT event_id,payload FROM events ORDER BY event_id').fetchall()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('engine','scripts','package','evidence'):
        parser.add_argument('--'+field, type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import import_from_ui, studio
    engine, package = (v.resolve(strict=True) for v in (args.engine,args.package))
    data = engine/'workspace/data-roots'/('exchange-locations-'+uuid.uuid4().hex[:10])
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    record = dict(engine=str(engine), data=str(data), input=str(package), input_sha256=digest(package),
                  checked_controls=[], steps=[], exports=[], passed=False)
    def save():
        (evidence/'receipt.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf8')
    def success(note, *controls):
        record['steps'].append(note)
        record['checked_controls'].extend(c for c in controls if c not in record['checked_controls'])
        save()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page(viewport={'width':1280,'height':880}, accept_downloads=True)
        page.set_default_timeout(30000)
        def nav(name):
            page.get_by_role('link',name=name,exact=True).click()
        def btn(name):
            return page.get_by_role('button',name=name,exact=True)
        try:
            with studio(engine,data,evidence) as (url,api):
                page.goto(url)
                btn('导入历史结果').click()
                expect(page.get_by_role('heading',name='数据与共享',exact=True)).to_be_visible()
                trace = record['import_progress'] = []
                job = import_from_ui(page,api,package,trace)
                scan_id = job['result']['scan_id']
                btn('打开导入归档').first.click()
                scan = data/'scans'/scan_id/'scan.db'
                static = digest(scan)
                events = event_rows(scan.with_name('reviews.db'))
                assert len(events)==1
                with zipfile.ZipFile(package) as z:
                    assert hashlib.sha256(z.read('scan.db')).hexdigest()==static
                success('从空白首页导入历史结果，原包静态数据库摘要及唯一人工事件匹配',
                        'F07-App-013','F07-App-055')
                nav('设置与验收状态')
                record['open_data'] = verify_folder(page,btn('打开数据目录'),'/settings/open-data-root',data)
                success('Windows 资源管理器显示工具本次启动的确切数据目录','F11-DataRootSettings-002')
                nav('数据与共享')
                for mode,method in [('deflate',zipfile.ZIP_DEFLATED),('compact',zipfile.ZIP_BZIP2)]:
                    page.get_by_label('完整包压缩',exact=True).select_option(mode)
                    with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/export-jobs')) as start:
                        btn('导出标准完整包').click()
                    assert start.value.ok, start.value.status
                    j = start.value.json()
                    assert j['scan_id']==scan_id
                    until = time.monotonic()+180
                    while j['state'] in ('RUNNING','CANCELLING') and time.monotonic()<until:
                        page.wait_for_timeout(300)
                        j = api('/export-jobs/'+j['id'])
                    assert j['state']=='COMPLETE', (j['state'],j.get('error'))
                    result = j['result']
                    produced = Path(result['path']).resolve(strict=True)
                    row = page.locator('.export-progress article').filter(has_text=str(produced))
                    expect(row).to_be_visible(timeout=30000)
                    with page.expect_download() as downloaded:
                        row.get_by_role('button',name='下载结果包',exact=True).click()
                    copied = evidence/(mode+'.ecra-report')
                    downloaded.value.save_as(copied)
                    assert digest(copied)==digest(produced)
                    with zipfile.ZipFile(copied) as z:
                        assert z.testzip() is None
                        compression = z.getinfo('scan.db').compress_type
                        assert compression==method or (mode=='compact' and result.get('compression_fallback') and compression==zipfile.ZIP_DEFLATED)
                        assert hashlib.sha256(z.read('scan.db')).hexdigest()==static
                        events_db = evidence/(mode+'-human.db')
                        events_db.write_bytes(z.read('reviews.db'))
                        assert event_rows(events_db)==events
                        file_hashes = {name:hashlib.sha256(z.read(name)).hexdigest() for name in z.namelist()}
                    folder = verify_folder(page,row.get_by_role('button',name=re.compile('^打开结果包所在目录')),
                                           '/show',produced.parent,produced)
                    record['exports'].append(dict(choice=mode,actual=result['compression'],filename=produced.name,
                        bytes=produced.stat().st_size,sha256=digest(copied),member_sha256=file_hashes,explorer=folder))
                    save()
                assert set(record['exports'][0]['member_sha256'])==set(record['exports'][1]['member_sha256'])
                success('两种压缩选项均生成可校验和下载的完整包，静态数据库、人工事件及成员名单一致',
                        'F07-App-057','F07-App-058','F07-ExportProgress-006','F07-ExportProgress-008')
                page.get_by_role('tab',name='空间与清理',exact=True).click()
                with page.expect_response(lambda r:r.request.method=='GET' and r.url.endswith('/api/storage')) as storage:
                    btn('更新空间占用').click()
                assert storage.value.ok
                totals = storage.value.json()
                for name, title in [('exports','导出'),('scans','扫描归档')]:
                    bytes_value = totals['bytes'][name]
                    assert isinstance(bytes_value,int) and bytes_value>0
                    entry = page.get_by_role('row').filter(has=page.get_by_role('rowheader',name=title,exact=True))
                    expect(entry.locator('td').first.locator('small')).to_have_text(str(bytes_value)+' B')
                assert totals['bytes']['scans']>=scan.stat().st_size
                assert totals['bytes']['exports']>=max(v['bytes'] for v in record['exports'])
                record['storage'] = dict(bytes=totals['bytes'], sample=totals.get('sampled_at'))
                page.screenshot(path=evidence/'disk-usage.png')
                success('空间与清理页的扫描和导出字节数逐项与后台采样及实际文件大小核对',
                        'F07-App-054','F07-App-060')
            with studio(engine,data,evidence) as (url,api):
                page.goto(url)
                nav('历史与对比')
                btn('打开结果').first.click()
                nav('变量与风险')
                expect(page.locator('.symbol').first).to_be_visible()
                assert digest(scan)==static and event_rows(scan.with_name('reviews.db'))==events
                assert digest(package)==record['input_sha256']
                assert all((data/'exports'/r['filename']).is_file() for r in record['exports'])
                success('重开原归档后变量列表可读，原包、归档和人工数据保持一致，已生成的结果包仍可读取')
            record.update(passed=True,scan_id=scan_id,scan_sha256=static,human_events=len(events))
        except BaseException as exc:
            record['error']=repr(exc)
            page.screenshot(path=evidence/'failure.png')
            (evidence/'failure.txt').write_text(page.locator('body').inner_text(),'utf8')
            raise
        finally:
            save()
            browser.close()


if __name__=='__main__':
    main()
