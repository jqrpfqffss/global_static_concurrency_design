"""Use extended Win32 paths for I/O while keeping ordinary path identities."""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import stat


_EXTENDED = '\\\\?\\'
_EXTENDED_UNC = _EXTENDED + 'UNC\\'


def filesystem_path(path):
    path = Path(path)
    if os.name != 'nt':
        return path
    value = os.path.normpath(str(path.absolute()))
    if value.startswith((_EXTENDED, '\\\\.\\')):
        return Path(value)
    if value.startswith('\\\\'):
        return Path(_EXTENDED_UNC + value[2:])
    return Path(_EXTENDED + value)


def ordinary_path(path):
    value = str(path)
    if value.startswith(_EXTENDED_UNC):
        return Path('\\\\' + value[len(_EXTENDED_UNC):])
    if value.startswith(_EXTENDED) and Path(value[len(_EXTENDED):]).is_absolute():
        return Path(value[len(_EXTENDED):])
    return Path(path)


def resolved_path(path):
    return ordinary_path(filesystem_path(path).resolve())


def sqlite_uri(path, mode):
    # SQLite derives journal/WAL names inside its VFS. A Win32 device path
    # encoded as a file URI would instead give SQLite an invalid authority.
    uri = resolved_path(path).as_uri() + '?mode=' + mode
    return uri + '&vfs=win32-longpath' if os.name == 'nt' else uri


@contextmanager
def publication_io(operation, source, target=None):
    """Keep the exception type and original traceback, including on Python 3.10."""
    try:
        yield
    except (OSError, sqlite3.Error, ValueError) as exc:
        if not hasattr(exc, 'publication_io'):
            exc.publication_io = dict(operation=operation, errno=getattr(exc, 'errno', None),
                                      winerror=getattr(exc, 'winerror', None))
        detail = exc.publication_io
        for key, path in (('source', source), ('target', target)):
            if path is not None and key not in detail:
                value = str(ordinary_path(path).absolute())
                detail[key] = value
                detail[key + '_length'] = len(value)
        raise


def failure_message(exc):
    message = f'{type(exc).__name__}: {exc}'
    detail = getattr(exc, 'publication_io', None)
    if detail:
        message += ' (' + ', '.join(f'{key}={value}' for key, value in detail.items()) + ')'
    return message


def is_link(info):
    return (stat.S_ISLNK(info.st_mode) or
            bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def lstat_if_present(path):
    try:
        return filesystem_path(path).lstat()
    except FileNotFoundError:
        # This is an existence query on the extended spelling. Callers that
        # require an existing object must still reject this result.
        return None


def sync_directory(path):
    if os.name != 'nt':
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
