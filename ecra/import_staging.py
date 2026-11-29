"""Dispose of private report-import stages, including files held open on Windows."""
from contextlib import contextmanager
import json
import logging
from pathlib import Path
import re
import shutil
import stat
import tempfile

from .common import write_json
from .workspace import no_links

_FORMAT = 'ECRA_REPORT_IMPORT_CLEANUP_V1'


def _identity(path):
    info = path.lstat()
    if not info.st_ino:
        return None
    if stat.S_ISDIR(info.st_mode):
        return ['dir', info.st_dev, info.st_ino]
    if stat.S_ISREG(info.st_mode):
        return ['file', info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]
    return None


def _retry_cleanup(work, journal, warnings):
    if not journal.is_dir():
        return
    for record in journal.glob('import-*.json'):
        try:
            if not re.fullmatch(r'import-[a-z0-9_]+', record.stem):
                raise ValueError('暂存标识无效')
            saved = json.loads(no_links(record).read_text('utf-8'))
            if not isinstance(saved, dict) or saved.get('format') != _FORMAT:
                continue
            if (saved.get('stage') != record.stem or not isinstance(saved.get('remaining'), list)
                    or not isinstance(saved.get('root'), list) or len(saved['root']) != 3
                    or saved['root'][0] != 'dir' or not saved['root'][2]):
                raise ValueError('暂存清理记录身份或成员清单无效')
            stage = no_links(work / record.stem)
            if stage.exists():
                if not saved['root'] or _identity(stage) != saved['root']:
                    raise ValueError(f'暂存目录身份已变化 {stage}')
                for name, original in saved['remaining']:
                    rel = Path(name)
                    if rel.anchor or '..' in rel.parts or ':' in name:
                        raise ValueError('暂存成员路径无效')
                    path = no_links(stage / rel)
                    if not path.is_relative_to(stage):
                        raise ValueError('暂存成员路径超出本次导入目录')
                    if not path.exists():
                        continue
                    if not original or _identity(path) != original:
                        raise ValueError(f'暂存成员已变化 {path}')
                    if original[0] == 'dir':
                        path.rmdir()
                    else:
                        path.unlink()
            record.unlink()
        except (OSError, ValueError, TypeError, KeyError) as error:
            warnings.append(f'待清理记录 {record}（{error}）')


@contextmanager
def import_stage(work, outcome):
    # The caller holds the data root's exclusive report-import lock. A retry
    # only touches the recorded, unchanged leftovers of an earlier import.
    journal = no_links(work / 'report-import-cleanup')
    warnings = []
    _retry_cleanup(work, journal, warnings)
    stage = Path(tempfile.mkdtemp(prefix='import-', dir=work))
    identity = _identity(stage)
    primary = None
    try:
        yield stage
    except BaseException as error:
        primary = error
        raise
    finally:
        if stage.exists() and (not identity or _identity(stage) != identity):
            warnings.append(f'暂存目录身份无法确认，已保留 {stage}')
        elif stage.exists():
            leftover = {}
            errors = []

            def record_failure(operation, name, info):
                error = info[1]
                if isinstance(error, FileNotFoundError):
                    return
                path = Path(name)
                errors.append(str(error))
                try:
                    leftover[path.relative_to(stage).as_posix()] = _identity(path)
                except OSError as observation_error:
                    leftover[path.relative_to(stage).as_posix()] = None
                    errors.append(str(observation_error))

            # Do not chmod files or recursively retry a directory that Windows
            # still has open. Later cleanup uses individual unlink/rmdir only.
            shutil.rmtree(stage, onerror=record_failure)
            if errors:
                record = journal / (stage.name + '.json')
                entries = sorted(leftover.items(), key=lambda item: len(Path(item[0]).parts), reverse=True)
                try:
                    write_json(record, {'format': _FORMAT, 'stage': stage.name,
                                        'root': identity, 'remaining': entries})
                except OSError as error:
                    warnings.append(f'暂存清理记录未能写入 {record}（{error}）')
                warnings.append(f'未能清理本次暂存目录 {stage}（{errors[0]}）。'
                                '释放占用后重新导入，工具会重试已记录的成员。')
        if warnings:
            message = '。'.join(warning.rstrip('。') for warning in warnings)
            logging.getLogger(__name__).warning('%s', message)
            if isinstance(primary, PermissionError):
                cause = (primary.strerror or str(primary)).rstrip('。')
                raise PermissionError(primary.errno, f'{cause}。{message}', primary.filename,
                                      getattr(primary, 'winerror', None)) from primary
            outcome['cleanup_warnings'] = warnings
