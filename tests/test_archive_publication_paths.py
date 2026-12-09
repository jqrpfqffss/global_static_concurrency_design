"""Also runnable with Portable Python and unittest, without a pytest installation."""
from contextlib import closing, contextmanager, ExitStack
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from ecra import archive_staging, review_archive, scan_store
from ecra.git_diff import _allocate_baseline
from ecra.path_io import filesystem_path, ordinary_path, sqlite_uri
from ecra.publication_probe import probe_publication
from ecra.report_package import sha256


def _child(out, mode, source):
    if mode == 'allocate':
        (out/source).write_text(_allocate_baseline(out, 'base-0123').name)
        return
    original_stage = archive_staging.new_stage
    token = archive_staging._token
    tokens = iter(['a' * 16])
    archive_staging._token = lambda: next(tokens, None) or token()
    original_open = Path.open

    def before_open(path, *args, **kwargs):
        if mode == 'registered' and path.parent.name == 't' and args == ('xb',):
            os._exit(42)
        return original_open(path, *args, **kwargs)

    @contextmanager
    def staged(folder, digest):
        with original_stage(folder, digest) as (path, stream):
            if mode == 'hold':
                (out/'ready').touch()
                deadline = time.monotonic() + 30
                while not (out/'release').exists():
                    if time.monotonic() > deadline:
                        raise TimeoutError('other archive process')
                    time.sleep(.02)
            if mode in {'empty', 'partial'}:
                if mode == 'partial':
                    stream.write(b'fi')
                    stream.flush()
                os._exit(42)
            yield path, stream

    publish = review_archive._publish_object

    def interrupted(src, dst, digest):
        if mode == 'flushed':
            os._exit(42)
        publish(src, dst, digest)
        if mode == 'moved':
            os._exit(42)

    with (patch.object(review_archive, 'new_stage', staged), patch.object(review_archive, '_publish_object', interrupted),
          patch.object(Path, 'open', before_open)):
        review_archive.archive_object(out, source.encode())


def child(out, mode, source):
    # Embedded Python ignores PYTHONPATH. Explicitly select the checkout
    # under test in both independent processes.
    script = ("import sys;sys.path.insert(0,sys.argv[1]);"
              "from tests.test_archive_publication_paths import _child,Path;"
              "_child(Path(sys.argv[2]),sys.argv[3],sys.argv[4])")
    return subprocess.Popen([sys.executable, '-c', script, str(Path(__file__).resolve().parents[1]),
                             str(out), mode, source])


class PublicationPaths(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, filesystem_path(self.root))

    def test_site_lengths_and_sqlite_rollback_journal(self):
        parent = self.root/'安装 中文'
        base_name = 'base-' + 'b'*20
        base = parent/('p' * (172 - len(str(parent)) - len(base_name) - 2))/base_name
        self.assertEqual(len(str(base)), 172)
        data = b'ECRA'
        hashed = hashlib.sha256(data).hexdigest()
        for suffix in ('', '-2', '-'+'f'*32):
            out = base.with_name(base.name + suffix)
            probe_publication(out)
            self.assertFalse(filesystem_path(out).exists())
            filesystem_path(out).mkdir()
            journals = []
            project = scan_store._project

            def capture_journal(*args, **kwargs):
                journals.extend(ordinary_path(p) for p in filesystem_path(out).glob('*-journal'))
                return project(*args, **kwargs)

            with patch.object(review_archive, '_move', wraps=review_archive._move) as move:
                record = review_archive.archive_object(out, data)
            src, target = map(ordinary_path, move.call_args.args)
            self.assertRegex(src.name, r'^[0-9a-f]{16}\.tmp$')
            self.assertEqual((len(str(src)), len(str(target))), (195+len(suffix), 246+len(suffix)))
            self.assertEqual((src.parent, target), (out/'t', out/'evidence'/hashed))
            self.assertFalse(filesystem_path(src).exists())
            self.assertEqual(record, dict(sha256=sha256(target), size=4))
            with patch.object(scan_store, '_project', capture_journal):
                scan_store.publish_scan(out/'scan.db', dict(variables=[]), dict(findings=[]), scan_id='s', project_id='p')
            self.assertEqual(scan_store.EvidenceProvider(out/'scan.db').validate(deep=True)['scan_id'], 's')
            self.assertTrue(journals)
            self.assertRegex(journals[0].name, r'^d[0-9a-f]{12}\.tmp-journal$')
            self.assertFalse(any(filesystem_path(out).glob('*.tmp*')))
            print(f'{src} [{len(str(src))}]\n{target} [{len(str(target))}]\n'
                  f'{journals[0]} [{len(str(journals[0]))}]')

    def test_preflight_retries_only_name_collisions_and_keeps_the_other_probe(self):
        out = self.root/'base-0123456789ab'
        prefix = '.p' + 'x' * (len(out.name) - 10)
        occupied = self.root/(prefix + 'aaaaaaaa')
        occupied.mkdir()
        marker = occupied/'marker'
        marker.write_bytes(b'active probe')
        with patch('ecra.publication_probe.secrets.token_hex', side_effect=['aaaaaaaa', 'bbbbbbbb']) as token:
            probe_publication(out)
        self.assertEqual(token.call_count, 2)
        self.assertEqual(marker.read_bytes(), b'active probe')
        self.assertEqual(set(self.root.iterdir()), {occupied})

        real_mkdir = Path.mkdir
        denied = self.root/(prefix + 'cccccccc')
        def mkdir(path, *args, **kwargs):
            if ordinary_path(path) == denied:
                raise PermissionError(13, 'permission denied', str(path))
            return real_mkdir(path, *args, **kwargs)
        with patch('ecra.publication_probe.secrets.token_hex', side_effect=['cccccccc']) as token, \
                patch.object(Path, 'mkdir', mkdir), self.assertRaises(PermissionError) as error:
            probe_publication(out)
        token.assert_called_once()
        self.assertEqual(error.exception.publication_io['target'], str(denied))
        self.assertEqual(set(self.root.iterdir()), {occupied})

    def test_two_writers_of_equal_and_different_bytes(self):
        for data in ('first', 'other'):
            out = self.root/data
            out.mkdir()
            with ExitStack() as children:
                first = children.enter_context(child(out, 'hold', 'first'))
                children.callback(first.kill)
                deadline = time.monotonic()+20
                while not (out/'ready').exists():
                    self.assertIsNone(first.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                second = children.enter_context(child(out, 'write', data))
                children.callback(second.kill)
                self.assertEqual(second.wait(20), 0)
                held = out/'t'/('a'*16 + '.tmp')
                review_archive.recover_object_copies(out)
                self.assertEqual(held.read_bytes(), b'')
                target = out/'evidence'/hashlib.sha256(data.encode()).hexdigest()
                published_id = target.stat().st_ino
                (out/'release').touch()
                self.assertEqual(first.wait(20), 0)
                self.assertEqual(target.stat().st_ino, published_id)
            objects = {p.name: p.read_bytes() for p in (out/'evidence').iterdir()}
            self.assertEqual(objects, {hashlib.sha256(s.encode()).hexdigest(): s.encode() for s in ('first', data)})
            self.assertFalse(list((out/'t').glob('*.tmp')))

    def test_file_created_between_registration_and_exclusive_open_is_preserved(self):
        outsider = self.root/'t'/('f'*16 + '.tmp')
        original = Path.open

        def race(path, mode='r', *args, **kwargs):
            if ordinary_path(path) == outsider and mode == 'xb':
                with original(path, mode) as stream:
                    stream.write(b'another file')
            return original(path, mode, *args, **kwargs)

        with patch.object(archive_staging, '_token', side_effect=['f'*16, '1'*16]), patch.object(Path, 'open', race):
            review_archive.archive_object(self.root, b'kept')
        self.assertEqual(outsider.read_bytes(), b'another file')

    def test_process_exit_before_and_after_object_publication(self):
        data = b'firmware'
        hashed = hashlib.sha256(data).hexdigest()
        for mode in ('registered', 'empty', 'partial', 'flushed', 'moved'):
            out = self.root/mode
            out.mkdir()
            with child(out, mode, data.decode()) as proc:
                self.assertEqual(proc.wait(20), 42)
            review_archive.recover_object_copies(out, hashed)
            target = out/'evidence'/hashed
            self.assertEqual(target.exists(), mode in {'flushed', 'moved'})
            self.assertFalse((out/'scan.db').exists())
            self.assertFalse((out/'manifest.json').exists())
            self.assertEqual(review_archive.archive_object(out, data)['sha256'], sha256(target))
            self.assertFalse(list((out/'t').glob('*.tmp')))
            with closing(sqlite3.connect(sqlite_uri(out/'t/i', 'ro'), uri=True)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM writes').fetchone()[0], 0)

    def test_concurrent_baseline_allocations_leave_history_alone(self):
        original = self.root/'base-0123'
        original.mkdir()
        (original/'history').write_bytes(b'history')
        with child(self.root, 'allocate', 'a') as a, child(self.root, 'allocate', 'b') as b:
            self.assertEqual((a.wait(20), b.wait(20)), (0, 0))
        attempts = {(self.root/name).read_text() for name in ('a', 'b')}
        self.assertEqual(attempts, {'base-0123-2', 'base-0123-3'})
        self.assertEqual((original/'history').read_bytes(), b'history')

    def test_unknown_owner_is_retained_until_its_identity_can_be_checked(self):
        out = self.root
        data = b'firmware'
        digest = hashlib.sha256(data).hexdigest()
        with child(out, 'flushed', data.decode()) as proc:
            self.assertEqual(proc.wait(20), 42)
        with patch('ecra.lock_owner.process_identity', return_value=None):
            review_archive.recover_object_copies(out, digest)
        self.assertFalse((out/'evidence'/digest).exists())
        self.assertEqual(next((out/'t').glob('*.tmp')).read_bytes(), data)
        review_archive.recover_object_copies(out, digest)
        self.assertEqual(sha256(out/'evidence'/digest), digest)
