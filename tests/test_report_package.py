import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile

import pytest

from ecra.human_reviews import ReviewStore
from ecra.report_package import export_report, import_report, export_delta, import_delta
from ecra.scan_store import publish_scan, EvidenceProvider


@pytest.fixture
def explicit_export(tmp_path, monkeypatch):
    from ecra import workspace
    engine = tmp_path / '工具目录'
    engine.mkdir()
    monkeypatch.setattr(workspace, 'TOOL_ROOT', engine)
    data = engine / 'workspace' / 'data-roots' / '选择工程'
    monkeypatch.setenv('ECRA_DATA_ROOT', str(data))
    scan = data / 'scans' / 'explicit-output'
    publish_scan(scan/'scan.db', {'variables': [{'symbol_id': 's', 'name': 'counter',
                 'static_classification': 'UNKNOWN'}]}, {'findings': []},
                 scan_id=scan.name, project_id='export-fixture')
    provider = EvidenceProvider(scan/'scan.db')
    reviews = ReviewStore(scan/'reviews.db', provider.metadata())
    event = reviews.append('s', provider.fingerprint('s'), decision='NEED_MORE_EVIDENCE',
                           reviewer='导出测试', comment='保留来源')
    return scan, event, tmp_path / '另选的中文 位置', engine


def test_explicit_report_and_delta_destinations_roundtrip(explicit_export):
    scan, event, output, engine = explicit_export
    initial = (scan/'scan.db').read_bytes()
    report = output/'完整.ecra-report'
    delta = output/'人工.ecra-review-delta'
    export_report(scan, report)
    other = output/'其他文件.txt'
    other.write_bytes(b'unrelated')
    export_delta(scan, delta)
    receiver = engine/'workspace/data-roots/receive'
    assert import_report(report, receiver)['integrity_verified']
    restored = receiver/'scans'/scan.name
    assert import_delta(delta, restored)['imported_events'] == 0
    provider = EvidenceProvider(restored/'scan.db')
    assert ReviewStore(restored/'reviews.db', provider.metadata()).history()[0]['event_id'] == event['event_id']
    assert (scan/'scan.db').read_bytes() == initial
    assert other.read_bytes() == b'unrelated'
    assert set(output.iterdir()) == {report, delta, other}


@pytest.mark.parametrize(('producer', 'filename'), [(export_report, '结果.ecra-report'),
                                                    (export_delta, '人工.ecra-review-delta')])
def test_exclusive_export_preserves_concurrent_winner(explicit_export, producer, filename):
    scan, _, output, _ = explicit_export
    target = output/filename
    def concurrent_writer(update):
        if update.get('stage') == 'PUBLISH':
            with target.open('xb') as stream:
                stream.write(b'concurrent winner')
    with pytest.raises(FileExistsError, match=filename):
        producer(scan, target, progress=concurrent_writer)
    with pytest.raises(FileExistsError, match=filename):
        producer(scan, target)
    assert target.read_bytes() == b'concurrent winner' and list(output.iterdir()) == [target]
    from ecra.workspace import control_path
    assert not list(control_path('report-exports').iterdir())


@pytest.mark.skipif(os.name != 'nt', reason='requires Windows directory sharing modes')
@pytest.mark.parametrize('release_on_first_error', [True, False])
def test_new_import_recovers_from_real_windows_directory_lock(explicit_export, monkeypatch,
                                                           release_on_first_error):
    import ctypes
    from ctypes import wintypes

    scan, event, output, engine = explicit_export
    package = output/'source.ecra-report'
    export_report(scan, package)
    receiver = engine/'workspace/data-roots/receiver'
    target = receiver/'scans'/scan.name
    original_package = package.read_bytes()
    original_database = (scan/'scan.db').read_bytes()
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    original_rename = Path.rename
    attempts = []
    errors = []
    handle = None

    def hold_validated_stage(message):
        nonlocal handle
        if message.get('stage') == 'PUBLISH':
            stage, = (receiver/'work').glob('import-*')
            # OPEN_EXISTING + FILE_FLAG_BACKUP_SEMANTICS opens the directory
            # itself. Withhold FILE_SHARE_DELETE until Windows rejects rename.
            handle = kernel.CreateFileW(str(stage), 0x1, 0x3, None, 3, 0x02000000, None)
            assert handle != ctypes.c_void_p(-1).value, ctypes.get_last_error()

    def observe_native_rename(path, destination):
        nonlocal handle
        from ecra.path_io import ordinary_path
        if ordinary_path(destination) != target:
            return original_rename(path, destination)
        attempts.append(path)
        try:
            return original_rename(path, destination)
        except PermissionError as error:
            errors.append(error.winerror)
            if release_on_first_error and handle is not None:
                assert kernel.CloseHandle(handle)
                handle = None
            raise

    monkeypatch.setattr(Path, 'rename', observe_native_rename)
    try:
        if release_on_first_error:
            result = import_report(package, receiver, progress=hold_validated_stage)
        else:
            with pytest.raises(PermissionError, match='释放文件占用') as raised:
                import_report(package, receiver, progress=hold_validated_stage)
            assert str(target) in str(raised.value) and not target.exists()
    finally:
        if handle is not None:
            kernel.CloseHandle(handle)
    assert len(attempts) >= 2 and len(set(attempts)) == 1
    assert errors and set(errors) <= {5, 32, 33}
    if not release_on_first_error:
        assert len(attempts) == 6
        stage = attempts[0]
        unrelated = stage/'later-user-file.txt'
        unrelated.write_bytes(b'keep this file')
        unrelated_receipt = receiver/'work/report-import-cleanup/import-user.json'
        unrelated_receipt.write_bytes(b'{"format":"USER_NOTES"}')
        result = import_report(package, receiver)
        assert result['cleanup_warnings'] and unrelated.read_bytes() == b'keep this file'
        unrelated.unlink()
        assert import_report(package, receiver)['repeated']
        assert not stage.exists() and list(unrelated_receipt.parent.glob('*.json')) == [unrelated_receipt]
        assert unrelated_receipt.read_bytes() == b'{"format":"USER_NOTES"}'
    assert result['integrity_verified'] and result['imported_events'] == 1
    assert package.read_bytes() == original_package
    with zipfile.ZipFile(package) as archive:
        assert (target/'scan.db').read_bytes() == archive.read('scan.db')
    assert (scan/'scan.db').read_bytes() == original_database
    binding = EvidenceProvider(target/'scan.db').validate(deep=True)
    assert ReviewStore(target/'reviews.db', binding).history() == [event]


def test_new_import_keeps_directory_claimed_during_publication(explicit_export):
    scan, _, output, engine = explicit_export
    package = output/'source.ecra-report'
    export_report(scan, package)
    receiver = engine/'workspace/data-roots/receiver'
    target = receiver/'scans'/scan.name
    sentinel = target/'belongs-to-another-publisher.txt'

    def occupy_target(message):
        if message.get('stage') == 'PUBLISH':
            target.mkdir()
            sentinel.write_bytes(b'keep')

    with pytest.raises(FileExistsError):
        import_report(package, receiver, progress=occupy_target)
    assert list(target.iterdir()) == [sentinel] and sentinel.read_bytes() == b'keep'


class ReportPackageTests(unittest.TestCase):
    def test_legacy_and_background_imports_share_publication_barrier(self):
        from ecra.storage_activity import DataActivity, DataBusy
        target=self.base/'locked-receiver'
        with DataActivity(target,exclusive=True,purpose='report-import'):
            with self.assertRaises(DataBusy): import_report(self.package,target)
        self.assertFalse((target/'scans').exists())
        self.assertTrue(import_report(self.package,target)['integrity_verified'])

    def test_rehashed_zip_cannot_add_unhashed_scalar_tail_or_change_existing_human_history(self):
        valid = self.base/'existing-valid'
        import_report(self.package, valid)
        original_static = (valid/'scans/scan-1/scan.db').read_bytes()
        original_reviews = (valid/'scans/scan-1/reviews.db').read_bytes()
        source = self.base/'tail-source'; source.mkdir()
        publish_scan(source/'scan.db', dict(variables=[dict(symbol_id='s', name='g',
            static_classification='UNKNOWN', future_note='')]), dict(findings=[]),
            scan_id='tail-scan', project_id='tail-test')
        provider = EvidenceProvider(source/'scan.db')
        store = ReviewStore(source/'reviews.db', provider.metadata())
        store.append('s', provider.fingerprint('s'), decision='NEED_MORE_EVIDENCE',
            reviewer='自动化完整性验收声明', comment='不作为实际固件结论')
        original = self.base/'tail-original.ecra-report'; export_report(source, original)
        with sqlite3.connect(source/'scan.db') as conn:
            conn.execute('UPDATE nodes SET value=? WHERE id=?', (sqlite3.Binary(b'UNHASHED_TAIL'),
                provider.resolve('facts', ['variables', 0, 'future_note'])))
        forged = self.base/'tail-forged.ecra-report'
        with zipfile.ZipFile(original) as zipped, zipfile.ZipFile(forged, 'w', compression=zipfile.ZIP_DEFLATED) as out:
            changed = (source/'scan.db').read_bytes()
            manifest = json.loads(zipped.read('manifest.json'))
            manifest['files']['scan.db'] = dict(size=len(changed), sha256=hashlib.sha256(changed).hexdigest())
            for name in zipped.namelist():
                out.writestr(name, json.dumps(manifest).encode() if name == 'manifest.json' else
                    changed if name == 'scan.db' else zipped.read(name))
        with self.assertRaisesRegex(ValueError, '字节长度'):
            import_report(forged, valid)
        with self.assertRaisesRegex(ValueError, '字节长度'):
            export_report(source, self.base/'bad-source-export.ecra-report')
        self.assertFalse((valid/'scans/tail-scan').exists())
        self.assertEqual((valid/'scans/scan-1/scan.db').read_bytes(), original_static)
        self.assertEqual((valid/'scans/scan-1/reviews.db').read_bytes(), original_reviews)

    def test_mutating_a_later_convenience_receipt_cannot_mutate_archived_object(self):
        from ecra.scan_persistence import archive_audit
        from ecra.report_package import sha256
        folder=self.scan/'review';folder.mkdir()
        source=folder/'latest.prompt.txt';source.write_text('original immutable receipt',encoding='utf-8')
        before=sha256(source)
        marker=self.scan/'run.json'
        marker.write_text('{"state":"RUNNING"}', encoding='utf-8')
        original=sha256(marker)
        first=archive_audit(self.scan)
        self.assertFalse((self.scan/'evidence'/before).exists())
        self.assertNotIn('review/latest.prompt.txt', json.loads((self.scan/'evidence'/first['audit_index']).read_bytes())['files'])
        marker.write_text('{"state":"DONE"}', encoding='utf-8')
        archive_audit(self.scan)
        self.assertEqual(sha256(self.scan/'evidence'/original),original)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ecra 包 中文 ')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.scan = self.base/'source'; self.scan.mkdir()
        publish_scan(self.scan/'scan.db', dict(variables=[dict(symbol_id='s', name='g', static_classification='UNKNOWN')],
            future_evidence=['<script>alert(1)</script>', [1, 1, True, -0.0]]), dict(findings=[]), scan_id='scan-1', project_id='project-1')
        self.provider = EvidenceProvider(self.scan/'scan.db')
        self.binding = self.provider.validate()
        self.reviews = ReviewStore(self.scan/'reviews.db', self.binding)
        self.event = self.reviews.append('s', self.provider.fingerprint('s'), decision='CONFIRMED_SAFE', reviewer='声明工程师', comment='依据引用')
        self.package = self.base/'完整结果.ecra-report'
        export_report(self.scan, self.package)

    def test_complete_package_offline_roundtrip_can_continue_and_reexport(self):
        target = self.base/'第二电脑'
        self.assertFalse((target/'scans').exists())
        result = import_report(self.package, target)
        dest = target/'scans/scan-1'
        other = EvidenceProvider(dest/'scan.db')
        self.assertEqual(other.load('facts'), self.provider.load('facts'))
        reviews = ReviewStore(dest/'reviews.db', other.validate())
        reviews.append('s', other.fingerprint('s'), decision='CONFIRMED_RISK', reviewer='另一电脑声明', comment='新依据', expected_heads=[self.event['event_id']])
        second = self.base/'再导出.ecra-report'; export_report(dest, second)
        import_report(second, self.base/'第三电脑')
        third = ReviewStore(self.base/'第三电脑/scans/scan-1/reviews.db', self.binding)
        self.assertEqual(len(third.history()), 2)
        self.assertEqual(third.current('s', other.fingerprint('s'))['decision'], 'CONFIRMED_RISK')
        self.assertTrue(import_report(self.package, target)['repeated'])
        self.assertEqual(len(reviews.history()), 2)

    def test_delta_repeated_import_does_not_erase_offline_conflict(self):
        target = self.base/'other'
        import_report(self.package, target)
        other = target/'scans/scan-1'
        a = self.reviews.append('s', self.provider.fingerprint('s'), decision='CONFIRMED_RISK', reviewer='A', expected_heads=[self.event['event_id']])
        bstore = ReviewStore(other/'reviews.db', self.binding)
        bstore.append('s', self.provider.fingerprint('s'), decision='NEED_MORE_EVIDENCE', reviewer='B', expected_heads=[self.event['event_id']])
        delta = self.base/'人工.ecra-review-delta'; export_delta(self.scan, delta)
        self.assertEqual(import_delta(delta, other)['imported_events'], 1)
        self.assertEqual(import_delta(delta, other)['imported_events'], 0)
        self.assertTrue(bstore.current('s', self.provider.fingerprint('s'))['conflict'])

    def test_zip_slip_duplicate_symlink_and_bomb_rejected_without_publication(self):
        import stat
        for case in ('../escape', 'duplicate', 'link', 'bomb'):
            package = self.base/(case.replace('/', '_')+'.zip')
            with zipfile.ZipFile(package, 'w', compression=zipfile.ZIP_DEFLATED) as zipped:
                if case == 'link':
                    info = zipfile.ZipInfo('scan.db'); info.external_attr = (stat.S_IFLNK | 0o777)<<16
                    zipped.writestr(info, 'outside')
                elif case == 'duplicate':
                    zipped.writestr('scan.db', 'a'); zipped.writestr('SCAN.DB', 'b')
                elif case == 'bomb':
                    zipped.writestr('scan.db', '0'*200000)
                else:
                    zipped.writestr(case, 'evil')
            target = self.base/('bad-'+case.replace('/', '_'))
            with self.assertRaises(ValueError):
                import_report(package, target, max_bytes=100000)
            self.assertFalse((target/'scans').exists())
        self.assertFalse((self.base/'escape').exists())

    def test_tampered_hash_or_unknown_schema_cannot_change_valid_archive(self):
        target = self.base/'valid'; import_report(self.package, target)
        before = (target/'scans/scan-1/scan.db').read_bytes()
        bad = self.base/'tampered.zip'
        with zipfile.ZipFile(self.package) as zipped, zipfile.ZipFile(bad, 'w') as out:
            for name in zipped.namelist():
                data = zipped.read(name)
                if name == 'manifest.json':
                    manifest = json.loads(data); manifest['schema_version'] = 999
                    data = json.dumps(manifest).encode()
                out.writestr(name, data)
        with self.assertRaisesRegex(ValueError, '版本'):
            import_report(bad, target)
        self.assertEqual((target/'scans/scan-1/scan.db').read_bytes(), before)

    def test_unknown_sql_trigger_rejected_before_any_writable_open(self):
        with sqlite3.connect(self.scan/'scan.db') as conn:
            conn.execute('CREATE VIEW malicious AS SELECT load_extension(\'evil\')')
        bad = self.base/'sql.zip'
        with zipfile.ZipFile(self.package) as zipped, zipfile.ZipFile(bad, 'w') as out:
            manifest = json.loads(zipped.read('manifest.json'))
            data = (self.scan/'scan.db').read_bytes()
            manifest['files']['scan.db'] = dict(size=len(data), sha256=hashlib.sha256(data).hexdigest())
            out.writestr('manifest.json', json.dumps(manifest))
            out.writestr('scan.db', data)
            out.writestr('reviews.db', zipped.read('reviews.db'))
        with self.assertRaisesRegex(ValueError, '结构'):
            import_report(bad, self.base/'sql-target')

    def test_export_does_not_overwrite_existing_package(self):
        before = self.package.read_bytes()
        with self.assertRaises(FileExistsError):
            export_report(self.scan, self.package)
        self.assertEqual(self.package.read_bytes(), before)
