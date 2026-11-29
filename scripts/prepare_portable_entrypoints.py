"""Generate wheel entry points relative to the embedded Windows interpreter."""
import base64
import csv
import hashlib
from importlib.metadata import Distribution
import os
from pathlib import Path, PurePosixPath
import sys


def record_digest(path):
    digest = hashlib.sha256(path.read_bytes()).digest()
    return 'sha256=' + base64.urlsafe_b64encode(digest).decode('ascii').rstrip('=')


def prepare(runtime):
    from pip._vendor.distlib.scripts import ScriptMaker

    site = runtime / 'Lib/site-packages'
    commands = site / 'bin'
    maker = ScriptMaker(None, str(commands))
    maker.variants = {''}
    maker.clobber = True
    entries = []
    for record in sorted(site.glob('*.dist-info/RECORD')):
        distribution = Distribution.at(record.parent)
        declared = {ep.name + '.exe': ep for ep in distribution.entry_points
                    if ep.group in ('console_scripts', 'gui_scripts')}
        if not declared:
            continue
        with record.open(encoding='utf-8', newline='') as stream:
            rows = list(csv.reader(stream))
        modified = False
        for row in rows:
            installed = PurePosixPath(row[0])
            entry = declared.get(installed.name)
            if entry is None or installed.parent.name != 'bin':
                continue
            command = commands / installed.name
            if row[1:] != [record_digest(command), str(command.stat().st_size)]:
                raise ValueError(f'Installed wheel entry differs from {record}: {command}')

            gui = entry.group == 'gui_scripts'
            interpreter = runtime / ('pythonw.exe' if gui else 'python.exe')
            if not interpreter.is_file():
                raise FileNotFoundError(interpreter)
            maker.executable = '<launcher_dir>\\' + os.path.relpath(interpreter, commands)
            generated = maker.make(f'{entry.name} = {entry.value}', options={'gui': gui})
            if [Path(name) for name in generated] != [command]:
                raise ValueError(f'Unexpected launcher generated for {entry.name}: {generated}')
            # pip --target moves the bin directory alongside the installed packages.
            # RECORD paths are relative to the directory containing the dist-info.
            row[:] = [command.relative_to(site).as_posix(), record_digest(command), str(command.stat().st_size)]
            entries.append(row[0])
            modified = True
        if modified:
            with record.open('w', encoding='utf-8', newline='') as stream:
                csv.writer(stream).writerows(rows)
    return entries


if __name__ == '__main__':
    for entry in prepare(Path(sys.executable).parent):
        print(entry)
