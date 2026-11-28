"""Release the private duplicate binaries after successful Portable publication."""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys


def release_duplicates(stage, source):
    parent = source.resolve()/'workspace/.ecra/pk'
    if not re.fullmatch(r'[a-f0-9]{12}', stage.name) or stage.parent != parent or stage.resolve(strict=True) != stage:
        raise ValueError(f'Invalid private packaging stage: {stage}')
    qa = stage/'qa'
    if qa.resolve(strict=True) != qa:
        raise ValueError(f'Invalid private packaging evidence directory: {qa}')
    receipt = json.loads((qa/'publication.json').read_text('utf-8-sig'))
    published = [Path(receipt[key]) for key in ('zip','bundle') if key in receipt]
    if not published or not all(p.exists() for p in published):
        raise ValueError(f'Cannot confirm published release recorded by {qa}')
    entries = [stage/'ECRA-Portable', stage/'ECRA-Portable.candidate.zip',
               qa/'test-tool', qa/'zip-check', qa/'pack-tmp']
    if any(artifact.is_relative_to(entry) for entry in entries for artifact in published):
        raise ValueError('Published artifact shares a private build entry; kept the evidence')
    def unlock(function, filename, exc_info):
        path = Path(filename)
        if not path.is_relative_to(stage) or path.resolve() != path or not isinstance(exc_info[1], PermissionError):
            raise exc_info[1]
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        function(filename)
    removed = []
    for entry in entries:
        if not entry.exists():
            continue
        if entry.resolve() != entry:
            raise ValueError(f'Private build entry was redirected: {entry}')
        if entry.is_dir():
            # Windows Python 3.10 unlinks each nested junction, without traversing its target.
            shutil.rmtree(entry, onerror=unlock)
        else:
            entry.unlink()
        removed.append(str(entry.relative_to(stage)))
    return removed


if __name__ == '__main__':
    result = release_duplicates(Path(sys.argv[1]), Path(__file__).resolve().parents[1])
    print(json.dumps({'removed_private_entries': result}))