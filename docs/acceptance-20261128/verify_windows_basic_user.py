"""Run the actual Studio workflow as a Windows Basic User on the same machine."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def write_json(path, value):
    temporary = path.with_suffix('.new')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), 'utf8')
    os.replace(temporary, path)


def lower_child_integrity():
    from ctypes import wintypes

    class MandatoryLabel(ctypes.Structure):
        _fields_ = [('sid', wintypes.LPVOID), ('attributes', wintypes.DWORD)]

    security = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    security.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    security.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPVOID)]
    security.GetLengthSid.argtypes = [wintypes.LPVOID]
    security.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    token = wintypes.HANDLE()
    sid = wintypes.LPVOID()
    if not security.OpenProcessToken(kernel.GetCurrentProcess(), 0x80 | 0x08, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not security.ConvertStringSidToSidW('S-1-16-8192', ctypes.byref(sid)):
            raise ctypes.WinError(ctypes.get_last_error())
        # TokenIntegrityLevel, SE_GROUP_INTEGRITY. Only the current SAFER child is changed.
        label = MandatoryLabel(sid, 0x20)
        if not security.SetTokenInformation(token, 25, ctypes.byref(label),
                                            ctypes.sizeof(label) + security.GetLengthSid(sid)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        if sid:
            kernel.LocalFree(sid)
        kernel.CloseHandle(token)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scripts', 'config', 'evidence'):
        parser.add_argument('--'+name, required=True, type=Path)
    parser.add_argument('--child', action='store_true')
    parser.add_argument('--medium-integrity', action='store_true',
                        help='Lower the restricted test process to Windows medium integrity before starting Studio')
    args = parser.parse_args()
    folder = args.evidence.resolve()
    engine = args.engine.resolve(strict=True)
    scripts = args.scripts.resolve(strict=True)
    config = args.config.resolve(strict=True)
    system = Path(os.environ['SystemRoot'])/'System32'
    if args.child:
        administrator = bool(ctypes.windll.shell32.IsUserAnAdmin())
        if args.medium_integrity:
            if administrator:
                raise RuntimeError('Expected the restricted Windows child before lowering integrity')
            lower_child_integrity()
        groups = subprocess.check_output([system/'whoami.exe', '/groups', '/fo', 'csv', '/nh'])
        levels = [s.decode('ascii') for s in re.findall(rb'S-1-16-\d+', groups)]
        result = dict(engine=str(engine), effective_administrator=administrator,
                      integrity_level=levels, same_account=True, independent_machine=False,
                      entry=str(engine/'ECRA.cmd'), started=time.time(), passed=False)
        user = subprocess.check_output([system/'whoami.exe', '/user', '/fo', 'csv', '/nh'])
        result['user_sid'] = re.search(rb'S-1-5-[0-9-]+', user).group().decode('ascii')
        write_json(folder/'identity.json', result)
        if administrator or not levels or (args.medium_integrity and levels != ['S-1-16-8192']):
            raise RuntimeError('Basic User token could not be verified')
        argv = list(map(str, [sys.executable, '-B', '-X', 'utf8',
                    scripts/'validate_release_workflow.py', '--engine', engine, '--config', config,
                    '--evidence', folder/'workflow', '--timeout', '900']))
        result['command'] = argv
        with (folder/'workflow.log').open('xb') as stream:
            code = subprocess.run(argv, cwd=folder, stdout=stream, stderr=subprocess.STDOUT).returncode
        proof = folder/'workflow/receipt.json'
        if proof.exists():
            receipt = json.loads(proof.read_text('utf8'))
            result.update(steps=receipt['steps'], workflow=str(proof), scan=receipt.get('scan_id'),
                          archive=receipt.get('export'), error=receipt.get('error'))
            if receipt.get('export'):
                result['archive_sha256'] = hashlib.sha256(Path(receipt['export']).read_bytes()).hexdigest()
            result['passed'] = bool(code == 0 and receipt.get('passed') and result.get('scan') and result.get('archive_sha256'))
        result.update(exit=code, elapsed=round(time.time()-result['started'], 2))
        write_json(folder/'receipt.json', result)
        return int(not result['passed'])
    folder.mkdir(parents=True, exist_ok=False)
    args_child = list(map(str, [sys.executable, '-B', '-X', 'utf8', Path(__file__).resolve(),
                     '--child', '--engine', engine, '--scripts', scripts, '--config', config, '--evidence', folder]))
    if args.medium_integrity:
        args_child.append('--medium-integrity')
    # SAFER restricts this child. No password, account, ACL or machine policy is changed.
    command = [str(system/'runas.exe'), '/trustlevel:0x20000', subprocess.list2cmdline(args_child)]
    with (folder/'launch.log').open('xb') as stream:
        code = subprocess.run(command, cwd=folder, stdout=stream, stderr=subprocess.STDOUT,
                              creationflags=subprocess.CREATE_NO_WINDOW).returncode
    if code:
        raise RuntimeError(f'Windows Basic User launch exited {code}. See {folder/"launch.log"}')
    started = time.monotonic()
    while not (folder/'receipt.json').is_file():
        if time.monotonic()-started > 60 and not (folder/'identity.json').exists():
            raise RuntimeError('The restricted child could not open its evidence directory or start Python')
        if time.monotonic()-started > 2400:
            raise RuntimeError('The restricted workflow did not finish within 40 minutes; its evidence is retained')
        time.sleep(1)
    return int(not json.loads((folder/'receipt.json').read_text('utf8'))['passed'])


if __name__ == '__main__':
    raise SystemExit(main())
