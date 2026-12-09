"""Transient ownership of archive buffers, independent of the scan authority."""
from contextlib import closing, contextmanager
from functools import lru_cache
import os
import re
import sqlite3
import uuid

from .lock_owner import abandoned, process_identity
from .path_io import filesystem_path, lstat_if_present, publication_io, sqlite_uri, sync_directory
from .workspace import no_links


OBJECT_STAGE = 't'
RECEIPT_STAGE = 'r'


@lru_cache(maxsize=4)
def writer_birth(pid):
    return process_identity(pid) or 0


def _token():
    return uuid.uuid4().hex[:16]


@contextmanager
def _registry(folder, *, create):
    index = no_links(folder/'i')
    if not create and lstat_if_present(index) is None:
        yield None
        return
    # SQLite opens these siblings itself, including for crash rollback.
    for suffix in ('-journal', '-wal', '-shm'):
        no_links(index.with_name(index.name + suffix))
    with publication_io('暂存登记', index), closing(sqlite3.connect(
            sqlite_uri(index, 'rwc' if create else 'rw'), uri=True, timeout=30)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA synchronous=FULL')
        # An interrupted first open can leave an empty database. No payload
        # could have been allocated until its registration transaction committed.
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS writes (token TEXT PRIMARY KEY, digest TEXT NOT NULL, '
                       'pid INTEGER NOT NULL, birth INTEGER NOT NULL, closed INTEGER NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS by_digest ON writes(digest)')
        yield db


def _release(db, token, path):
    # Until this transaction commits the name cannot be reissued. A crash
    # after rename leaves just a row, which an abandoned-owner pass retires.
    with db:
        if lstat_if_present(path) is None:
            db.execute('DELETE FROM writes WHERE token=?', (token,))
        else:
            db.execute('UPDATE writes SET closed=1 WHERE token=?', (token,))


@contextmanager
def new_stage(folder, digest):
    with publication_io('创建暂存目录', folder):
        directory = filesystem_path(no_links(folder))
        if not directory.is_dir():
            directory.mkdir(exist_ok=True)
            sync_directory(folder.parent)
    pid = os.getpid()
    with _registry(folder, create=True) as db:
        while True:
            token = _token()
            path = folder/(token + '.tmp')
            with db:
                db.execute('BEGIN IMMEDIATE')
                if lstat_if_present(path) is not None:
                    continue
                added = db.execute('INSERT OR IGNORE INTO writes VALUES (?,?,?,?,0)',
                                   (token, digest, pid, writer_birth(pid)))
                if not added.rowcount:
                    continue
            # The full expected digest and process identity are durable before
            # creation, including for an empty object and before scan.db exists.
            try:
                with publication_io('独占创建', path):
                    stream = filesystem_path(path).open('xb')
            except FileExistsError:
                with db:
                    db.execute('DELETE FROM writes WHERE token=?', (token,))
                continue  # Never unlink a file whose exclusive open failed.
            except BaseException:
                with db:
                    db.execute('DELETE FROM writes WHERE token=?', (token,))
                raise
            break
        try:
            with stream:
                yield path, stream
        finally:
            _release(db, token, path)


def abandoned_stages(folder, expected=None):
    """Lease each abandoned row before touching its file. Hash outside SQL locks."""
    with _registry(folder, create=False) as db:
        if db is None:
            return
        tokens = db.execute('SELECT token FROM writes' if expected is None else
                            'SELECT token FROM writes WHERE digest=?', () if expected is None else (expected,)).fetchall()
        pid = os.getpid()
        for (token,) in tokens:
            with db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT digest,pid,birth,closed FROM writes WHERE token=?', (token,)).fetchone()
                if row is None:
                    continue
                digest, owner, birth, closed = row
                if (not re.fullmatch('[0-9a-f]{16}', token) or not re.fullmatch('[0-9a-f]{64}', digest)
                        or closed not in (0, 1)):
                    raise ValueError('暂存登记身份损坏')
                if (expected is not None and expected != digest) or (
                        not closed and not abandoned(dict(pid=owner, creation_filetime=birth or None))):
                    continue
                db.execute('UPDATE writes SET pid=?,birth=?,closed=0 WHERE token=?', (pid, writer_birth(pid), token))
            path = no_links(folder/(token + '.tmp'))
            try:
                if lstat_if_present(path) is not None:
                    yield path, digest
            finally:
                _release(db, token, path)
