import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ecra.studio.tasks import read_task_json


class TaskLogPageTests(unittest.TestCase):
    def setUp(self):
        from ecra.common import write_json
        from ecra.studio.tasks import TaskManager
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.manager = TaskManager(Path(folder.name))
        task = self.manager.work / 'log1'
        task.mkdir()
        self.record = task / 'task.json'
        write_json(self.record, dict(id='log1', scan_id='scan1', mode='scan', state='COMPLETE', started='now'))
        self.log = task / 'console.log'

    def page(self, offset, limit=65536):
        return self.manager.detail('log1', offset=offset, limit=limit)['log']

    def test_fixed_byte_cursors_keep_every_character_in_both_directions(self):
        for cut in (1, 2, 3):
            with self.subTest(cut=cut):
                text = 'a' * (65536 - cut) + '😀温度 µV\r\n'
                raw = text.encode('utf-8')
                self.log.write_bytes(raw)
                first, last = self.page(0), self.page(65536)
                self.assertEqual((first['next_offset'], last['offset'], last['next_offset']), (65536, 65536, len(raw)))
                self.assertEqual(first['text'] + last['text'], text)
                self.assertEqual(self.page(0), first)
                self.assertEqual(self.log.read_bytes(), raw)

    def test_single_byte_pages_preserve_genuine_encoding_errors(self):
        raw = b'a\xff' + '中😀'.encode() + b'\xe2\x82'
        self.log.write_bytes(raw)
        self.assertEqual(''.join(self.page(i, 1)['text'] for i in range(len(raw))), raw.decode('utf-8', 'replace'))
        self.assertEqual(self.page(len(raw) + 7)['text'], '')

    def test_growing_log_completes_the_character_on_the_next_read(self):
        from ecra.common import write_json
        value = read_task_json(self.record)
        value['state'] = 'RUNNING'
        write_json(self.record, value)
        raw = '编'.encode()
        self.log.write_bytes(b'TU ' + raw[:2])
        first = self.page(0)
        self.assertEqual(first['text'], 'TU ')
        with self.log.open('ab') as stream:
            stream.write(raw[2:] + b'\n')
        self.assertEqual(first['text'] + self.page(first['next_offset'])['text'], 'TU 编\n')


class TaskMetadataReadTests(unittest.TestCase):
    def test_diff_publication_and_verification_remain_separate_from_task_completion(self):
        from ecra.common import write_json
        from ecra.studio.tasks import TaskManager
        with tempfile.TemporaryDirectory() as folder:
            data=Path(folder);manager=TaskManager(data);task=manager.work/'diff1';task.mkdir()
            record=task/'task.json'
            write_json(record,dict(id='diff1',scan_id='result1',mode='scan',state='COMPLETE',started='now'))
            scan=data/'scans/result1';scan.mkdir(parents=True)
            for state,verification in [('COMPLETE','PASSED'),('VALID_PARTIAL','INCOMPLETE'),('VALID_PARTIAL','PASSED'),('COMPLETE','NOT_RUN')]:
                publication=dict(state=state,verification_state=verification)
                write_json(scan/'manifest.json',dict(source_reverification=True,publication=publication))
                row=manager.record(record)
                self.assertTrue(row['published']);self.assertEqual(row['scan_id'],'result1')
                self.assertEqual(row['publication'],publication)
            write_json(scan/'manifest.json',dict(source_reverification=False,publication=publication))
            self.assertFalse(manager.record(record)['published'])
            write_json(scan/'manifest.json',[])
            row=manager.record(record);self.assertFalse(row['published'])
            self.assertEqual(row['publication']['state'],'FAILED')
            self.assertIn('保留',row['error'])

    def test_review_uses_its_own_real_counters_instead_of_old_scan_or_preflight_progress(self):
        from ecra.common import write_json
        from ecra.studio.tasks import TaskManager
        with tempfile.TemporaryDirectory() as folder:
            data=Path(folder);manager=TaskManager(data);task=manager.work/'review1';task.mkdir()
            (task/'console.log').write_text('actual review log','utf-8')
            old=data/'scans/static1/diagnostics';old.mkdir(parents=True)
            write_json(old/'scan_progress.json',dict(completed_units=388,total_units=388))
            write_json(old/'tu_cache.json',dict(hits=388))
            (task/'preflight').mkdir();write_json(task/'preflight/preflight.json',dict(passed=True))
            for mode in ('review','review-failed'):
                write_json(task/'task.json',dict(id='review1',scan_id='static1',mode=mode,state='COMPLETE',started='now'))
                detail=manager.detail('review1');self.assertEqual(detail['progress_kind'],'AI_REVIEW')
                self.assertNotIn('progress',detail);self.assertNotIn('tu_cache',detail);self.assertNotIn('preflight',detail)
                own=task/'review-diagnostics';own.mkdir(exist_ok=True)
                write_json(own/'scan_progress.json',dict(completed_units=2,total_units=6))
                self.assertEqual(manager.detail('review1')['progress'],dict(completed_units=2,total_units=6))
                (own/'scan_progress.json').unlink()

    def test_transient_permission_error_recovers_real_bytes_and_permanent_error_is_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'task.json';raw=b'{"state":"COMPLETE","published":true}';path.write_bytes(raw)
            from ecra.common import read_json
            with patch('ecra.studio.tasks.read_json',side_effect=[PermissionError('sharing'),PermissionError('sharing'),read_json(path)]) as read:
                self.assertEqual(read_task_json(path),dict(state='COMPLETE',published=True));self.assertEqual(read.call_count,3)
            with patch('ecra.studio.tasks.read_json',side_effect=PermissionError('permanent')) as read:
                with self.assertRaises(PermissionError):read_task_json(path)
                self.assertEqual(read.call_count,5)
            self.assertEqual(path.read_bytes(),raw)

    def test_corrupt_or_missing_metadata_is_never_retried_or_replaced_with_stale_data(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'task.json';path.write_bytes(b'{broken')
            with patch('ecra.studio.tasks.time.sleep') as sleep:
                with self.assertRaises(json.JSONDecodeError):read_task_json(path)
                sleep.assert_not_called()
                with self.assertRaises(FileNotFoundError):read_task_json(path.with_name('missing.json'))
                sleep.assert_not_called()
