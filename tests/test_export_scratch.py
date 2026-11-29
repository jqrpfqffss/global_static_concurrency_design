import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from ecra.human_reviews import ReviewStore
from ecra.operation_progress import OperationCancelled
from ecra.report_package import validate_objects
from ecra.scan_store import EvidenceProvider, publish_scan
from ecra.studio.export_jobs import ExportJobs
from ecra.studio.export_scratch import ExportScratch
from ecra.studio.job_progress import archive_progress


class ExportScratchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='ECRA 导出恢复 ')
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.exports = self.data / 'exports'
        self.exports.mkdir()

    def test_killed_real_export_reopens_without_touching_unknown_files_or_another_job(self):
        scan = self.data / 'scans' / 'fixture'
        scan.mkdir(parents=True)
        publish_scan(scan/'scan.db', dict(variables=[dict(symbol_id='v', name='counter', static_classification='UNKNOWN')]),
                     dict(findings=[]), scan_id=scan.name, project_id='project')
        proof = EvidenceProvider(scan/'scan.db')
        reviews = ReviewStore(scan/'reviews.db', proof.metadata())
        event = reviews.append('v', proof.fingerprint('v'), decision='NEED_MORE_EVIDENCE', reviewer='tester')
        static = hashlib.sha256((scan/'scan.db').read_bytes()).hexdigest()
        ident_file = self.data/'started.txt'
        child = """
import os, sys, threading
from pathlib import Path
from unittest.mock import patch
from ecra.report_package import export_report
from ecra.studio.export_jobs import ExportJobs
data = Path(sys.argv[1])
started = threading.Event()
def interrupt(*args, progress, **kwargs):
    def checkpoint(change):
        progress(change)
        if change.get('stage') == 'EVIDENCE':
            assert started.wait(20)
            os._exit(73)
    return export_report(*args, progress=checkpoint, **kwargs)
with patch('ecra.studio.export_jobs.export_report', interrupt):
    jobs = ExportJobs(data)
    item = jobs.start(data/'scans/fixture')
    (data/'started.txt').write_text(item['id'])
    started.set()
    for thread in list(jobs.threads):
        thread.join(90)
    raise RuntimeError(jobs.get(item['id']))
"""
        stopped = subprocess.run([sys.executable, '-B', '-c', child, str(self.data)],
                                 cwd=Path(__file__).resolve().parents[1],
                                 capture_output=True, timeout=120)
        self.assertEqual(stopped.returncode, 73, stopped.stderr)
        ident = ident_file.read_text()
        private = self.exports / ('.ecra-export-' + ident)
        self.assertTrue((private/'reviews.db').is_file() and (private/'check.db').is_file())
        foreign_hash = private/('a'*64)
        foreign_hash.write_bytes(b'unknown')
        late_sidecar = private/'check.db-journal'
        self.assertFalse(late_sidecar.exists())
        late_sidecar.write_bytes(b'created after exporter stopped')
        other = ExportScratch(self.exports, uuid.uuid4().hex, uuid.uuid4().hex)
        self.assertTrue(other.create())
        other.reserve('result.pending').write_bytes(b'another writer')
        recovered = ExportJobs(self.data).get(ident)
        self.assertEqual(recovered['state'], 'INTERRUPTED')
        self.assertIn('cleanup_warning', recovered)
        self.assertFalse((private/'reviews.db').exists() or (private/'check.db').exists())
        self.assertEqual(foreign_hash.read_bytes(), b'unknown')
        self.assertEqual(late_sidecar.read_bytes(), b'created after exporter stopped')
        self.assertEqual((other.folder/'result.pending').read_bytes(), b'another writer')
        foreign_hash.rename(self.data/'user-note')
        late_sidecar.rename(self.data/'user-journal')
        recovered = ExportJobs(self.data).get(ident)
        self.assertNotIn('cleanup_warning', recovered)
        self.assertFalse(private.exists())
        self.assertEqual(ReviewStore(scan/'reviews.db', proof.metadata()).history(), [event])
        self.assertEqual(hashlib.sha256((scan/'scan.db').read_bytes()).hexdigest(), static)
        other.clean()

    def test_replaced_file_and_replaced_directory_are_preserved(self):
        scratch = ExportScratch(self.exports, uuid.uuid4().hex, uuid.uuid4().hex)
        self.assertTrue(scratch.create())
        member = scratch.reserve('check.db')
        member.rename(self.data/'old-file')
        member.write_bytes(b'user file in its place')
        with self.assertRaisesRegex(ValueError, '未登记或已替换'):
            scratch.clean()
        self.assertEqual(member.read_bytes(), b'user file in its place')
        original = self.data/'closed-directory'
        scratch.folder.rename(original)
        scratch.folder.mkdir()
        (scratch.folder/'.ecra-owner.jsonl').write_bytes((original/'.ecra-owner.jsonl').read_bytes())
        with self.assertRaisesRegex(ValueError, '身份已变化'):
            scratch.clean()
        self.assertTrue((original/'check.db').is_file())

    def test_evidence_progress_only_counts_successfully_validated_objects(self):
        evidence = self.data/'evidence'
        evidence.mkdir()
        files = {}
        for text in ('first', 'second'):
            content = text.encode()
            digest = hashlib.sha256(content).hexdigest()
            (evidence/digest).write_bytes(content)
            files[text] = dict(sha256=digest, size=len(content))
        raw = json.dumps(dict(version=1, files=files)).encode()
        index = hashlib.sha256(raw).hexdigest()
        (evidence/index).write_bytes(raw)
        publish_scan(self.data/'scan.db', dict(variables=[]), dict(findings=[]), scan_id='v', project_id='p')
        events = []
        validate_objects(self.data, dict(audit_index=index), progress=events.append)
        self.assertEqual([p['completed'] for p in events if 'completed' in p][:3], [0, 1, 2])
        self.assertEqual(next(p['total'] for p in events if 'total' in p), 2)
        (evidence/files['second']['sha256']).write_bytes(b'wrong!')
        events.clear()
        with self.assertRaisesRegex(ValueError, '损坏'):
            validate_objects(self.data, dict(audit_index=index), progress=events.append)
        self.assertEqual([p['completed'] for p in events if 'completed' in p], [0, 1])

    def test_idle_heartbeats_poll_cancellation_without_rewriting_slow_storage(self):
        jobs = ExportJobs(self.data)
        item = dict(id=uuid.uuid4().hex, state='RUNNING', started='test', stage='EVIDENCE',
                    completed=0, total=5, message='checking')
        with jobs.connect() as conn:
            jobs.save(conn, item)
        clock = [100.]
        writes = []
        original = jobs.save
        def slow_commit(conn, record):
            original(conn, record)
            writes.append((record['stage'], record['completed']))
            clock[0] += .7
        update = archive_progress(jobs, item, clock[0], 'closing', 'cancelled')
        with patch('ecra.studio.job_progress.time.monotonic', side_effect=lambda: clock[0]), patch.object(jobs, 'save', slow_commit):
            update(dict(completed=1))
            for _ in range(12):
                clock[0] += .1
                update({})
            self.assertEqual(writes, [('EVIDENCE', 1)])
            update(dict(completed=2))
            clock[0] += .6
            update({})
            self.assertEqual(writes[-1], ('EVIDENCE', 2))
            with jobs.connect() as conn:
                conn.execute("UPDATE jobs SET state='CANCELLING' WHERE id=?", (item['id'],))
            clock[0] += .6
            with self.assertRaisesRegex(OperationCancelled, 'cancelled'):
                update({})
