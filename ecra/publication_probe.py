"""Exercise the publisher on its actual volume before extracting firmware."""
from contextlib import closing
import hashlib
import os
import secrets
import shutil
import sqlite3

from .path_io import filesystem_path, publication_io, sqlite_uri
from .review_archive import archive_object
from .scan_store import private_database
from .workspace import no_links


def probe_publication(output):
    output = no_links(output)
    # Match the output depth without reserving the actual candidate. On
    # Windows mkdtemp may retry PermissionError on an ACL-denied directory.
    prefix = '.p' + 'x' * max(0, len(output.name) - 10)
    with publication_io('创建发布探测父目录', output.parent):
        filesystem_path(output.parent).mkdir(parents=True, exist_ok=True)
    while True:
        work = output.parent/(prefix + secrets.token_hex(4))
        with publication_io('创建私有发布探测目录', output.parent, work):
            try:
                filesystem_path(work).mkdir(mode=0o700)
            except FileExistsError:
                continue
        break
    try:
        data = b'ECRA publication probe\n'
        digest = hashlib.sha256(data).hexdigest()
        archive_object(work, data, digest)
        target = work/'evidence'/digest
        with publication_io('删除探测对象', target):
            filesystem_path(target).unlink()
        with private_database(work) as temp:
            target = work/'scan.db'
            with publication_io('探测 SQLite 事务与日志', temp, target):
                with closing(sqlite3.connect(sqlite_uri(temp, 'rw'), uri=True)) as db, db:
                    db.execute('PRAGMA synchronous=FULL')
                    db.execute('CREATE TABLE probe (value)')
                    db.execute('INSERT INTO probe VALUES (?)', (digest,))
            with publication_io('探测数据库独占发布', temp, target):
                os.link(filesystem_path(temp), filesystem_path(target))
            with publication_io('读回探测数据库', target), closing(
                    sqlite3.connect(sqlite_uri(target, 'ro'), uri=True)) as db:
                if db.execute('SELECT value FROM probe').fetchone() != (digest,):
                    raise ValueError('数据库发布探测读回不一致')
    finally:
        with publication_io('清理私有发布探测目录', work):
            shutil.rmtree(filesystem_path(work))
