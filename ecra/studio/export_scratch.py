"""Identify the exact scratch files created by a Studio export across process restarts."""
import json
import os
from pathlib import Path
import re

from ..workspace import no_links


_FIXED = {'scan.db', 'reviews.db', 'check.db', 'result.pending', 'delta.pending'}
_JOURNAL = '.ecra-owner.jsonl'
_DATABASES = ('scan.db', 'reviews.db', 'check.db')
_SUFFIXES = ('-journal', '-wal', '-shm')
_SQLITE_SIDECARS = {db+suffix for db in _DATABASES for suffix in _SUFFIXES}


def _valid_member(name):
    return isinstance(name, str) and (name in _FIXED or re.fullmatch('[0-9a-f]{64}', name))


def _identity(path):
    info = path.stat()
    return [info.st_dev, info.st_ino] if info.st_ino else None


class ExportScratch:
    def __init__(self, exports, ident, owner):
        if not all(isinstance(x, str) and re.fullmatch('[0-9a-f]{32}', x) for x in (ident, owner)):
            raise ValueError('导出任务暂存身份无效')
        self.folder = no_links(Path(exports) / ('.ecra-export-' + ident))
        self.owner = owner
        self.members = {}

    def _append(self, line, mode):
        with no_links(self.folder / _JOURNAL).open(mode, encoding='ascii', newline='\n') as stream:
            stream.write(json.dumps(line, separators=(',', ':')) + '\n')
            stream.flush()
            os.fsync(stream.fileno())

    def create(self):
        self.folder.mkdir(exist_ok=False)
        identity = _identity(self.folder)
        if identity is None:
            self.folder.rmdir()
            return False
        self._append([self.owner, identity], 'x')
        return True

    def reserve(self, name):
        if not _valid_member(name):
            raise ValueError('导出暂存成员名称无效')
        path = no_links(self.folder / name)
        if name in self.members:
            if self.members[name] != _identity(path):
                raise ValueError(f'导出暂存文件已被替换：{path}')
            return path
        # The writer cannot put data in a file until its identity is durable.
        path.touch(exist_ok=False)
        identity = _identity(path)
        self._append([name, identity], 'a')
        self.members[name] = identity
        return path

    def observe_databases(self):
        # SQLite opens these itself. Record the live file identity at actual
        # database-copy/stage boundaries. A later same-name file is not ours.
        for database in _DATABASES:
            if database not in self.members:
                continue
            try:
                if _identity(no_links(self.folder / database)) != self.members[database]:
                    continue
            except FileNotFoundError:
                continue
            for suffix in _SUFFIXES:
                name = database + suffix
                path = no_links(self.folder / name)
                try:
                    identity = _identity(path)
                except FileNotFoundError:
                    continue
                if identity and identity != self.members.get(name) and path.is_file():
                    self._append([name, identity], 'a')
                    self.members[name] = identity

    def clean(self):
        folder = no_links(self.folder)
        if not folder.exists():
            return
        journal = no_links(folder / _JOURNAL)
        with journal.open(encoding='ascii') as stream:
            folder_identity = _identity(folder)
            if folder_identity is None or json.loads(next(stream, 'null')) != [self.owner, folder_identity]:
                raise ValueError(f'暂存目录的任务或文件身份已变化：{folder}')
            entries = dict(json.loads(line) for line in stream)
        if any(not _valid_member(name) and name not in _SQLITE_SIDECARS for name in entries):
            raise ValueError(f'暂存文件登记损坏：{journal}')
        for name, identity in entries.items():
            path = no_links(folder / name)
            if not path.exists():
                continue
            if identity is None or not path.is_file() or _identity(path) != identity:
                continue
            path.unlink()
        if any(p.name != _JOURNAL for p in folder.iterdir()):
            raise ValueError(f'暂存中有未登记或已替换的文件，请核对后移出：{folder}')
        journal.unlink()
        folder.rmdir()
