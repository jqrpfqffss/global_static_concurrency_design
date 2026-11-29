"""Use an NTFS share lock to exercise both ways of rereading a retained transfer job."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from hashlib import sha256
from pathlib import Path
import time
from urllib.parse import urlsplit

from playwright.sync_api import expect


@contextmanager
def locked(path):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel.CloseHandle(handle)


def check_record_refresh(page, api, engine, failed, evidence, record):
    ident = failed['id']
    job_file = Path(engine) / 'workspace/.ecra/transfer-jobs' / f'job-{ident}.json'
    endpoint = '/api/data-transfers/' + ident
    original = sha256(job_file.read_bytes()).hexdigest()
    reads = []
    writes = []

    def observe(response):
        path = urlsplit(response.url).path
        if path == endpoint and response.request.method == 'GET':
            value = response.json()
            reads.append(dict(id=value['id'], state=value['state']))
        if path.startswith('/api/data-transfers') and response.request.method == 'POST':
            writes.append(path)

    def show_locked():
        page.get_by_role('link', name='历史与对比', exact=True).click()
        page.get_by_role('link', name='设置与验收状态', exact=True).click()
        page.get_by_role('tab', name='整套迁移与恢复', exact=True).click()
        panel = page.get_by_role('region', name='整套数据复制与恢复')
        history = panel.locator('details').filter(has_text='复制与恢复历史')
        if not history.evaluate('element => element.open'):
            history.locator('summary').click()
        item = history.locator('article').filter(has_text='复制记录无法读取')
        expect(item).to_have_count(1, timeout=30000)
        item.get_by_role('button', name='查看此操作').click()
        expect(panel.get_by_role('heading', name='复制记录无法读取')).to_be_visible()
        expect(panel.get_by_role('button', name='重新校验并恢复复制')).to_have_count(0)
        return panel

    def confirmed(panel):
        expect(panel.get_by_role('heading', name='失败，原数据保留')).to_be_visible(timeout=15000)
        expect(panel.get_by_role('button', name='重新校验并恢复复制')).to_be_visible()
        verified = api('/data-transfers/' + ident)
        assert verified['state'] == 'FAILED' and verified['journal'] == failed['journal']
        assert original == sha256(job_file.read_bytes()).hexdigest()
        assert not writes, writes

    page.on('response', observe)
    details = dict(job=ident, job_sha256=original, polls=reads, writes=writes)
    record['metadata_recovery'] = details
    try:
        with locked(job_file):
            panel = show_locked()
            actual = api('/data-transfers/' + ident)
            assert actual['state'] == 'UNREADABLE' and 'journal' not in actual
            details['locked_error'] = actual['error']
            page.screenshot(path=evidence/'record-temporarily-locked.png')
        confirmed(panel)
        details['automatic'] = True

        with locked(job_file):
            start = len(reads)
            panel = show_locked()
            deadline = time.monotonic() + 30
            while sum(row['state'] == 'UNREADABLE' for row in reads[start:]) < 3:
                if time.monotonic() > deadline:
                    raise TimeoutError(f'No bounded recheck of {ident}: {reads[start:]}')
                page.wait_for_timeout(100)
            manual = panel.get_by_role('button', name='重新读取复制记录', exact=True)
            expect(manual).to_be_enabled()
        with page.expect_response(lambda r: urlsplit(r.url).path == endpoint and r.request.method == 'GET') as result:
            manual.click()
        assert result.value.json()['id'] == ident and result.value.json()['state'] == 'FAILED'
        confirmed(panel)
        details['manual'] = True
        page.screenshot(path=evidence/'record-reread-original-journal.png')
    finally:
        page.remove_listener('response', observe)
