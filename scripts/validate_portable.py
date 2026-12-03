"""Real Windows acceptance of an assembled OR extracted ECRA bundle.

Runs with the bundled interpreter, stdlib only until dependency probes. Logs
every command, return code and output. A failed check never publishes the ZIP.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.parse import unquote, urlsplit


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def file_hashes(bundle):
    files = (p for top in bundle.iterdir() if top.name != 'workspace'
             for p in (top.rglob('*') if top.is_dir() else (top,)))
    return {p.relative_to(bundle).as_posix(): sha256(p) for p in sorted(files)
            if p.is_file() and p.name != 'FILES.sha256.json' and '__pycache__' not in p.parts}


def verify_user_guide_links(bundle):
    docs = bundle / 'docs'
    guides = [bundle / 'STUDIO-GUIDE.md', docs / 'one-command-tutorial.md',
              docs / 'rearchitecture/portable-and-user-guide.md', *docs.glob('studio-*.md'),
              docs / 'fixes/stm32f4-cmake-build-target-fix.md', docs / 'fixes/cmake-auto-firmware-target.md']
    for guide in guides:
        for raw in re.findall(r'\[[^\]\n]+\]\(([^)\n]+)\)', guide.read_text(encoding='utf-8-sig')):
            link = urlsplit(raw.strip('<>'))
            if link.scheme or link.netloc or not link.path:
                continue
            target = (guide.parent / unquote(link.path)).resolve()
            if not target.is_relative_to(bundle) or not target.exists():
                raise ValueError(f'Missing release document or illustration in {guide.name}: {raw}')


def verify_wheel_entrypoint(command, interpreter, distribution):
    import zipfile

    files = [f for f in distribution.files or () if f.locate() == command]
    if len(files) != 1 or files[0].hash is None:
        raise ValueError(f'Installed wheel RECORD does not identify {command}')
    recorded = files[0]
    data = command.read_bytes()
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode('ascii').rstrip('=')
    if (recorded.hash.mode, recorded.hash.value, recorded.size) != ('sha256', digest, len(data)):
        raise ValueError(f'Installed wheel RECORD differs from {command}')
    # distlib stores the interpreter line between the native stub and its ZIP.
    with zipfile.ZipFile(command) as scripts:
        start = scripts.getinfo('__main__.py').header_offset
    line = data[:start].rsplit(b'#!', 1)[-1].rstrip(b'\r\n').decode('utf-8')
    prefix = '<launcher_dir>\\'
    if not line.startswith(prefix) or (command.parent / line[len(prefix):]).resolve() != interpreter:
        raise ValueError(f'Windows launcher {command} must resolve its bundled interpreter after a move: {line}')


def pe_imports(path):
    """Read normal and delay PE import descriptors without a developer tool."""
    data = Path(path).read_bytes()
    if data[:2] != b'MZ':
        raise ValueError(f'Expected Windows PE: {path}')
    offset = struct.unpack_from('<I', data, 0x3c)[0]
    if data[offset:offset+4] != b'PE\0\0':
        raise ValueError(f'Invalid PE header: {path}')
    machine, count = struct.unpack_from('<HH', data, offset+4)
    optional_size = struct.unpack_from('<H', data, offset+20)[0]
    optional = offset+24
    magic = struct.unpack_from('<H', data, optional)[0]
    directory = optional + (112 if magic == 0x20b else 96)
    image_base = struct.unpack_from('<Q' if magic == 0x20b else '<I', data, optional+(24 if magic == 0x20b else 28))[0]
    sections = []
    for i in range(count):
        at = optional + optional_size + i*40
        size, address, raw_size, raw = struct.unpack_from('<IIII', data, at+8)
        sections.append((address, max(size, raw_size), raw))

    def physical(rva):
        for address, size, raw in sections:
            if address <= rva < address+size:
                return raw+rva-address
        if rva < len(data):
            return rva
        raise ValueError(f'Invalid PE RVA {rva}: {path}')

    def name(rva):
        at = physical(rva)
        return data[at:data.index(b'\0', at)].decode('ascii').lower()

    imports = set()
    for index, stride, name_offset in ((1, 20, 12), (13, 32, 4)):
        rva, size = struct.unpack_from('<II', data, directory+index*8)
        if not rva:
            continue
        at = physical(rva)
        for cursor in range(at, at+size, stride):
            descriptor = data[cursor:cursor+stride]
            if not any(descriptor):
                break
            dll = struct.unpack_from('<I', descriptor, name_offset)[0]
            if index == 13 and not struct.unpack_from('<I', descriptor)[0] & 1:
                dll -= image_base
            imports.add(name(dll))
    return machine, sorted(imports)


def verify_pe_dependencies(bundle):
    system = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    # BCryptPrimitives/ProcessPrng is an OS component since Windows 8, within
    # the supported Windows 10+ floor (Microsoft Win32 ProcessPrng contract).
    windows_dlls = set(('kernel32 kernelbase ntdll user32 advapi32 shell32 ole32 oleaut32 ws2_32 crypt32 bcrypt bcryptprimitives '
        'winhttp wininet secur32 version shlwapi gdi32 comdlg32 comctl32 rpcrt4 usp10 psapi dbghelp imagehlp '
        'netapi32 userenv normaliz dwmapi uxtheme oleacc setupapi winmm iphlpapi wldap32 mswsock propsys mpr '
        'winspool urlmon dxgi d3d11 d3d12 dwrite icuuc dbgeng dbgcore cabinet cryptbase powrprof msvcrt ucrtbase wintrust authz '
        'advpack ncrypt hid dnsapi pdh wtsapi32 cfgmgr32 imm32 netutils msi').split())
    shared = [bundle/'runtime', bundle/'tools/cmake/bin', bundle/'tools/ninja',
              bundle/'tools/mingw/bin', bundle/'tools/mingw/opt/bin', bundle/'tools/arm-gcc/bin',
              bundle/'tools/git/usr/bin', bundle/'tools/git/ucrt64/bin', bundle/'tools/git/mingw64/bin']
    evidence = {}
    for path in sorted(bundle.rglob('*')):
        if path.suffix.lower() not in {'.exe', '.dll', '.pyd'}:
            continue
        machine, imports = pe_imports(path)
        resolved = {}
        for dll in imports:
            if dll.startswith(('api-ms-', 'ext-ms-')):
                resolved[dll] = 'Windows API set'
                continue
            # VC++ redistributables are NOT part of Windows. They must be in
            # the package even if the development PC has them in System32.
            system_allowed = dll.removesuffix('.dll') in windows_dlls
            locations = [path.parent, *shared]
            found = next((p/dll for p in locations if (p/dll).is_file()), None)
            if found is None and system_allowed:
                folder = 'SysWOW64' if machine == 0x14c else 'System32'
                if (system/folder/dll).is_file():
                    found = system/folder/dll
            if found is None:
                raise ValueError(f'Missing runtime DLL {dll}, imported by {path}; include its matching redistributable runtime')
            if found.is_relative_to(bundle):
                dep_machine, _ = pe_imports(found)
                if dep_machine != machine:
                    raise ValueError(f'PE architecture mismatch: {path} -> {found}')
            resolved[dll] = str(found)
        evidence[path.relative_to(bundle).as_posix()] = dict(machine=hex(machine), imports=resolved)
    return evidence


class Acceptance:
    def __init__(self, bundle, work):
        self.bundle, self.work = bundle, work
        work.mkdir(parents=True, exist_ok=False)
        self.records = []
        self.report = dict(bundle=str(bundle), commands=self.records, result='RUNNING', opencode='NOT_TESTED',
            opencode_acceptance=dict(real_cli='NOT_TESTED', real_model='NOT_TESTED',
                required_project='NOT_TESTED', external_shared_database='NOT_TESTED',
                note='Package self-checks do not certify OpenCode. Run validate_opencode_project.py against this package with explicit CLI/model/checkpoint.'))
        self.env = os.environ.copy()
        windows = Path(self.env.get('SystemRoot', r'C:\Windows'))
        from ecra.portable import cmake_distribution
        cmake_root = cmake_distribution(bundle)
        self.env['PATH'] = os.pathsep.join(map(str, [bundle/'runtime', cmake_root/'bin',
            bundle/'tools/ninja', bundle/'tools/mingw/bin', bundle/'tools/mingw/opt/bin', bundle/'tools/arm-gcc/bin',
            windows/'System32', windows, windows/'System32/Wbem', windows/'System32/WindowsPowerShell/v1.0']))
        self.env['PYTHONDONTWRITEBYTECODE'] = '1'
        self.env['PYTHONIOENCODING'] = 'utf-8'
        for key in ('ECRA_PORTABLE_ROOT', 'ECRA_CONFIG_HOME', 'ECRA_DATA_ROOT', 'ECRA_PATH_ALIAS_ROOT'):
            self.env.pop(key, None)
            os.environ.pop(key, None)
        from ecra.runtime_storage import initialize
        scratch = initialize()
        self.env.update({key:str(scratch) for key in ('TEMP', 'TMP', 'TMPDIR', 'SQLITE_TMPDIR')})
        from ecra.portable import build_path
        tool_root = Path(build_path(bundle/'tools'))
        self.env['PATH'] = os.pathsep.join(build_path(Path(p)) for p in self.env['PATH'].split(os.pathsep))
        # Remove compiler/include injection from the developer environment.
        for key in ('PYTHONPATH','PYTHONHOME','CC','CXX','ASM','CFLAGS','CXXFLAGS','LDFLAGS','CPATH',
                    'C_INCLUDE_PATH','CPLUS_INCLUDE_PATH','LIBRARY_PATH','GCC_EXEC_PREFIX','COMPILER_PATH',
                    'CMAKE_GENERATOR','CMAKE_MAKE_PROGRAM','CMAKE_TOOLCHAIN_FILE','INCLUDE','LIB'):
            self.env.pop(key, None)
        self.cmake = tool_root/cmake_root.name/'bin/cmake.exe'
        self.make = tool_root/'mingw/bin/mingw32-make.exe'
        self.python = bundle/'runtime/python.exe'
        self.gcc = tool_root/'mingw/bin/gcc.exe'
        self.gpp = tool_root/'mingw/bin/g++.exe'
        self.arm = tool_root/'arm-gcc/bin/arm-none-eabi-gcc.exe'
        self.report['tool_root'] = str(bundle)

    def save(self):
        (self.work/'acceptance.json').write_text(json.dumps(self.report, ensure_ascii=False, indent=2), encoding='utf-8')

    def command(self, label, args, allowed=(0,), cwd=None, *, progress_files=(), idle_seconds=600, total_seconds=600):
        from ecra.opencode_command import WindowsCommand
        from ecra.review_process import owned_child_process
        args = list(map(str, args))
        # cmd.exe parses /c itself, rather than the Microsoft C argv rules.
        # Passing the last argument through list2cmdline would insert literal
        # backslash-quotes and fail on both ASCII and Unicode space paths.
        invocation = args
        record = dict(label=label, command=args, cwd=str(cwd or self.work), exit_code=None)
        if len(args) >= 3 and Path(args[0]).name.lower() == 'cmd.exe' and args[-2].lower() == '/c':
            invocation = WindowsCommand(args)
            invocation.windows_command_line = subprocess.list2cmdline(args[:-1]) + ' ' + args[-1]
            record['windows_command_line'] = invocation.windows_command_line
        log = self.work/(f'{len(self.records):02d}-' + re.sub(r'[^a-zA-Z0-9_-]', '_', label) + '.log')
        errors = log.with_suffix('.stderr.log')
        record.update(log=str(log), stderr_log=str(errors))
        self.records.append(record)
        self.save()
        started = last_progress = time.monotonic()
        previous = None
        watched = (log, errors, *progress_files)
        interval = min(2, idle_seconds / 4)
        try:
            with log.open('wb') as out, errors.open('wb') as err, owned_child_process(
                    invocation, cwd=cwd or self.work, env=self.env, stdout=out, stderr=err) as proc:
                while proc.poll() is None:
                    now = time.monotonic()
                    observed = {}
                    for path in watched:
                        try:
                            observed[path.name] = path.stat().st_size
                        except FileNotFoundError:
                            continue  # A later stage may not have created its checkpoint yet.
                    if observed != previous:
                        last_progress, previous = now, observed
                        record['progress_bytes'] = observed
                        record['last_progress_seconds'] = round(now-started, 2)
                        self.save()
                    remaining = min(started + total_seconds, last_progress + idle_seconds) - now
                    if remaining <= 0:
                        if proc.poll() is not None:
                            break
                        record['timed_out'] = True
                        record['timeout_reason'] = 'total' if now >= started + total_seconds else 'idle'
                        reason = '超过总时限' if record['timeout_reason'] == 'total' else '持续无进展'
                        raise TimeoutError(f'{label} {reason}，已用 {now-started:.1f} 秒，最后进展 {now-last_progress:.1f} 秒前。查看 {log} 和 {errors}。')
                    try:
                        proc.wait(timeout=min(remaining, interval))
                    except subprocess.TimeoutExpired:
                        continue
                record['exit_code'] = proc.returncode
        finally:
            record['seconds'] = round(time.monotonic()-started, 2)
            self.save()
        stdout = log.read_text(encoding='utf-8', errors='replace')
        stderr = errors.read_text(encoding='utf-8', errors='replace')
        with log.open('ab') as combined:
            combined.write(b'\nSTDERR:\n')
            combined.write(errors.read_bytes())
        print(f'{label}: exit {proc.returncode}', flush=True)
        if proc.returncode not in allowed:
            raise ValueError(f'{label} failed: exit {proc.returncode}; {log}\n{stdout[-4000:]}\n{stderr[-4000:]}')
        return stdout + stderr

    def versions(self):
        lock = json.loads((self.bundle/'portable-lock.json').read_text(encoding='utf-8-sig'))
        actual = self.command('Python', [self.python, '--version']).strip()
        if actual != 'Python ' + lock['versions']['python']:
            raise ValueError(f'Wrong Python version: {actual}')
        if Path(sys.executable).resolve() != self.python.resolve():
            raise ValueError(f'Validator must run with bundled Python: {sys.executable}')
        if not lock.get('git_runtime_version') or not lock['version_patterns'].get('git'):
            raise ValueError('Full Portable lock must identify the included Git runtime and version pattern')
        from ecra.portable import required_tool_versions
        for name, pattern in required_tool_versions(self.bundle, lock).items():
            exe = str(self.bundle/'tools/git/cmd/git.exe') if name == 'git' else shutil.which(name, path=self.env['PATH'])
            if not exe or not Path(exe).resolve().is_relative_to(self.bundle):
                raise ValueError(f'PATH selected external/missing tool: {name}: {exe}')
            text = self.command(name, [exe, '--version']).strip().replace('\r\n','\n')
            if name == 'git' and text != lock['git_runtime_version']:
                raise ValueError(f'Git runtime differs from portable-lock.json: {text}')
            if not re.search(pattern, text):
                raise ValueError(f'Version/distribution mismatch: {name}: {text}')
        probe = """import sys, struct, json, sqlite3, ssl, multiprocessing, yaml, xlsxwriter
from importlib.metadata import version
from clang import cindex
cindex.Index.create()
assert struct.calcsize('P') == 8
print(json.dumps({'python':sys.version.split()[0], 'PyYAML':version('PyYAML'), 'libclang':version('libclang'), 'libclang_loaded':True, 'XlsxWriter':version('XlsxWriter')}))
"""
        text = self.command('Python dependencies and AST', [self.python, '-B','-c',probe])
        result = json.loads(text)
        if any(result[k] != v for k, v in lock['dependencies'].items()):
            raise ValueError(f'Dependency version mismatch: {result}')
        self.report['versions'] = result
        self.wheel_commands()

    def wheel_commands(self):
        from importlib.metadata import distribution
        from importlib.util import find_spec

        commands = self.python.parent / 'Lib/site-packages/bin'
        fastapi_cli = find_spec('fastapi_cli') is not None
        probes = (
            ('idna', ['b\u00fccher.example'], 0, 'xn--bcher-kva.example'),
            ('uvicorn', ['--version'], 0, 'uvicorn ' + distribution('uvicorn').version),
            ('fastapi', ['--help'], 0 if fastapi_cli else 1, 'Usage' if fastapi_cli else 'fastapi[standard]'),
        )
        for name, arguments, code, expected in probes:
            command = commands / (name + '.exe')
            verify_wheel_entrypoint(command, self.python, distribution(name))
            output = self.command('Windows wheel command ' + name, [command, *arguments], allowed=(code,))
            if expected not in output:
                raise ValueError(f'{command} did not produce the expected {name} response: {output}')

    def inspect_build(self, build, compiler, make):
        from ecra.portable import read_cache
        cache = read_cache(build)
        for key, expected in (('CMAKE_C_COMPILER', compiler), ('CMAKE_MAKE_PROGRAM', make)):
            actual = Path(cache.get(key, '')).resolve()
            if actual != expected.resolve():
                raise ValueError(f'{key}: expected {expected}, actual {actual}')
        if cache.get('CMAKE_CXX_COMPILER'):
            expected = self.gpp if compiler == self.gcc else self.bundle/'tools/arm-gcc/bin/arm-none-eabi-g++.exe'
            if Path(cache['CMAKE_CXX_COMPILER']).resolve() != expected.resolve():
                raise ValueError(f'C++ compiler mixed with wrong toolchain: {cache}')
        database = json.loads((build/'compile_commands.json').read_text(encoding='utf-8'))
        if not database:
            raise ValueError(f'Empty compile database: {build}')
        from ecra.compilation import split_command
        for entry in database:
            command = entry.get('arguments') or split_command(entry['command'])
            path = Path(command[0]).resolve()
            if not path.is_relative_to(compiler.parent.resolve()):
                raise ValueError(f'External/wrong compiler in database: {command}')

    def ecra(self, command, config, *extra):
        line = subprocess.list2cmdline([str(self.bundle/'ecra.cmd'),command,'--config',str(config),*extra])
        return [os.environ.get('COMSPEC', r'C:\Windows\System32\cmd.exe'),'/d','/s','/c','"'+line+'"']

    def builds(self):
        from ecra.portable import build_path
        native = self.work/'native C C++ 中文'
        native.mkdir()
        (native/'CMakeLists.txt').write_text('''cmake_minimum_required(VERSION 3.20)
project(ecra_native C CXX)
add_executable(native main.c helper.cpp)
''', encoding='utf-8')
        (native/'main.c').write_text('int helper(void); int main(void){return helper()==42?0:1;}\n', encoding='utf-8')
        (native/'helper.cpp').write_text('''#include <thread>
#include <vector>
#include <numeric>
extern "C" int helper(void){
    std::vector<int> values{20,22}; int result=0;
    std::thread worker([&]{result=std::accumulate(values.begin(),values.end(),0);});
    worker.join(); return result;
}
''', encoding='utf-8')
        for generator, directory, make in (('MinGW Makefiles','mingw',self.make),
                ('Ninja','ninja',Path(build_path(self.bundle/'tools/ninja/ninja.exe')))):
            build = native/directory
            self.command(generator+' configure', [self.cmake,'-S',build_path(native),'-B',build_path(build),'-G',generator,
                '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON','-DCMAKE_MAKE_PROGRAM:FILEPATH='+str(make),
                '-DCMAKE_C_COMPILER:FILEPATH='+str(self.gcc),'-DCMAKE_CXX_COMPILER:FILEPATH='+str(self.gpp)])
            self.inspect_build(build,self.gcc,make)
            self.command(generator+' build', [self.cmake,'--build',build_path(build),'--verbose'])
            self.command(generator+' execute', [build/'native.exe'])
        # Full scans need no Git executable. Give this generated fixture its
        # own repository-boundary marker so workspace-local acceptance does
        # not inherit the developer checkout's ancestor .git.
        firmware = Path(tempfile.mkdtemp(prefix='ECRA STM32 中文 ', dir=self.work)).resolve()
        (firmware/'.git').mkdir()
        self.report['firmware_fixture'] = str(firmware)
        (firmware/'CMakeLists.txt').write_text('''cmake_minimum_required(VERSION 3.20)
project(ecra_stm32 C CXX ASM)
add_executable(firmware main.c helper.cpp startup.S)
target_compile_options(firmware PRIVATE -mcpu=cortex-m3 -mthumb -ffreestanding -ffunction-sections -fdata-sections)
target_compile_definitions(firmware PRIVATE STM32F103xB USE_HAL_DRIVER)
target_link_options(firmware PRIVATE -mcpu=cortex-m3 -mthumb -nostdlib -Wl,--gc-sections -T${CMAKE_SOURCE_DIR}/stm32.ld)
set_target_properties(firmware PROPERTIES SUFFIX ".elf")
''', encoding='utf-8')
        (firmware/'toolchain.cmake').write_text('''set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_SYSTEM_PROCESSOR arm)
set(CMAKE_C_COMPILER arm-none-eabi-gcc)
set(CMAKE_CXX_COMPILER arm-none-eabi-g++)
set(CMAKE_ASM_COMPILER arm-none-eabi-gcc)
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)
''', encoding='utf-8')
        (firmware/'main.c').write_text('''#include <stdint.h>
volatile uint32_t shared_count;
int main(void){for(;;){shared_count++;}}
void TIM2_IRQHandler(void){shared_count++;}
''', encoding='utf-8')
        (firmware/'helper.cpp').write_text('extern "C" unsigned helper(unsigned n){return n+1;}\n', encoding='utf-8')
        (firmware/'startup.S').write_text('''.syntax unified
.cpu cortex-m3
.thumb
.section .isr_vector,"a",%progbits
.word 0x20005000
.word Reset_Handler
.section .text.Reset_Handler,"ax",%progbits
.thumb_func
.global Reset_Handler
Reset_Handler:
 bl main
 b .
''', encoding='utf-8')
        (firmware/'stm32.ld').write_text('''ENTRY(Reset_Handler)
MEMORY { FLASH(rx) : ORIGIN = 0x08000000, LENGTH = 64K
RAM(rwx) : ORIGIN = 0x20000000, LENGTH = 20K }
SECTIONS { .isr_vector : { KEEP(*(.isr_vector)) } > FLASH
.text : { *(.text*) *(.rodata*) } > FLASH
.data : { *(.data*) } > RAM AT> FLASH
.bss : { *(.bss*) *(COMMON) } > RAM }
''', encoding='utf-8')
        config = self.work/'fixture-semantics.json'
        data = dict(version=1,project=dict(root=str(firmware),chip='STM32F103',core='Cortex-M3'),
            analysis=dict(cmake=dict(build_dir='build/ecra',generator='MinGW Makefiles',build=True,clean_before_configure=True,
                toolchain_file='toolchain.cmake'),include_dirs=['.'],exclude_dirs=['build','.ecra'],
                output=dict(location='custom', custom_dir=str(self.bundle/'workspace/data-roots/arm')),
                auto_system_includes=True,expected_defines=['STM32F103xB','USE_HAL_DRIVER']),
            contexts=[dict(id='main',kind='MAIN',functions=['main'])], review=dict(enabled=False,command=['opencode']))
        config.write_text(json.dumps(data), encoding='utf-8')
        # Reproduce upgrades from unmarked/manual build trees. These stale paths
        # must survive both doctor and run while the real build uses a sibling.
        legacy = firmware/'build/ecra'
        legacy.mkdir(parents=True)
        (legacy/'keep.txt').write_text('existing user build', encoding='utf-8')
        (legacy/'CMakeCache.txt').write_text('CMAKE_GENERATOR:INTERNAL=Ninja\n', encoding='utf-8')
        (legacy/'compile_commands.json').write_text('["stale database"]', encoding='utf-8')
        legacy_files = {p.name: p.read_bytes() for p in legacy.iterdir()}
        # Resolve with the bundle's own engine, never the development checkout.
        resolver_code = ('import json,sys;from pathlib import Path;from ecra.config import load_config;'
            'from ecra.workspace import context;from ecra.compilation import cmake_build_directory;'
            'r=Path(sys.argv[1]);c=load_config(r,sys.argv[2])[0];'
            'print(json.dumps(dict(out=context(r,c["analysis"]).results_root,build=str(cmake_build_directory(r,c["analysis"])))) )')
        paths = json.loads(self.command('resolve bundle workspace', [str(self.python), '-c', resolver_code, str(firmware), str(config)], cwd=self.bundle))
        out, build = Path(paths['out']), Path(paths['build'])
        # Test the actual CMD launcher as well, including Chinese/space paths.
        help_text = self.command('ecra.cmd help', [os.environ.get('COMSPEC', r'C:\Windows\System32\cmd.exe'),
            '/d','/s','/c','""'+str(self.bundle/'ecra.cmd')+'" --help"'])
        for command in ('run','doctor','review','review-failed','report','status','init'):
            if command not in help_text:
                raise ValueError(f'CLI missing: {command}')
        self.command('ecra.cmd doctor configure only', self.ecra('doctor',config))
        self.inspect_build(build,self.arm,self.make)
        doctor = json.loads((out/'doctor.json').read_text(encoding='utf-8'))
        if Path(doctor['compile_database']).resolve() != (build/'compile_commands.json').resolve():
            raise ValueError('Doctor did not use the isolated build database')
        stale = build/'stale-ecra-output.txt'
        stale.write_text('remove only ECRA output', encoding='utf-8')
        self.command('ecra.cmd run no review real ARM build and scan', self.ecra('run',config,'--no-review'),
                     allowed=(2,), total_seconds=2400)
        canonical_code=('import json,sys;from pathlib import Path;from ecra.config import load_config;'
            'from ecra.workflow import output_path;from ecra.scan_store import EvidenceProvider;'
            'r=Path(sys.argv[1]);c=load_config(r,sys.argv[2])[0];o=output_path(r,c);p=EvidenceProvider(o/"scan.db");'
            'p.validate(deep=True);s=p.symbols(search="shared_count")["items"];'
            'print(json.dumps(dict(out=str(o),shared=p.load("facts",["variables",s[0]["ordinal"]]) if len(s)==1 else None)))')
        native = json.loads(self.command('resolve and validate native SQLite authority',
            [str(self.python),'-c',canonical_code,str(firmware),str(config)],cwd=self.bundle))
        out=Path(native['out'])
        self.inspect_build(build,self.arm,self.make)
        if stale.exists() or {p.name: p.read_bytes() for p in legacy.iterdir()} != legacy_files:
            raise ValueError('Isolated build cleanup did not preserve the existing user build')
        image = build/'firmware.elf'
        header = image.read_bytes()[:20]
        if header[:4] != b'\x7fELF' or struct.unpack_from('<H',header,18)[0] != 40:
            raise ValueError(f'Not an ARM ELF firmware: {image}')
        shared = native['shared']
        if not shared or len(shared.get('writers',[])) < 2:
            raise ValueError('AST/global-variable/concurrent writer extraction regression')
        static_facts_sha256 = sha256(out/'scan.db')
        # This acceptance PATH intentionally excludes a workstation OpenCode.
        # Shared initialization failure is a task error, not fabricated model
        # failures for every variable. Pending work must remain resumable.
        self.command('ecra.cmd review missing OpenCode task failure', self.ecra('review',config),allowed=(3,))
        self.command('ecra.cmd review-failed no dispatched failures', self.ecra('review-failed',config),allowed=(2,))
        self.command('ecra.cmd review-resume missing OpenCode task failure', self.ecra('review-resume',config),allowed=(3,))
        pending_code=('import json,sys;from pathlib import Path;from ecra.workflow import read_queue;'
            'o=Path(sys.argv[1]);rows=read_queue(o);'
            'assert rows and all(r["state"]=="PENDING" and not r.get("attempts") for r in rows),rows;'
            'error=json.loads((o/"review/initialization-error.json").read_text("utf-8"));'
            'assert error["model_calls"]==0,error;print(json.dumps(dict(pending=len(rows),model_calls=0)))')
        self.report['initialization_failure']=json.loads(self.command('verify pending queue after task failure',
            [self.python,'-B','-c',pending_code,str(out)],cwd=self.bundle))
        self.command('ecra.cmd report', self.ecra('report',config),allowed=(2,))
        if sha256(out/'scan.db') != static_facts_sha256:
            raise ValueError('Saved review/report commands changed the complete static facts')
        self.report['saved_commands_static_facts_unchanged'] = True
        status = json.loads(self.command('ecra.cmd status', self.ecra('status',config,'--json')))
        if not status.get('resumable'):
            raise ValueError(f'Scan not resumable: {status}')
        for filename in ('scan.db','reviews.db','manifest.json'):
            if not (out/filename).is_file():
                raise ValueError(f'ECRA output missing: {filename}')
        if any((out/name).exists() for name in ('facts.json','facts.db','index.html','reports','inventory')):
            raise ValueError('Formal packaged scan generated a forbidden legacy report copy')
        if not image.is_file():
            raise ValueError('Firmware not linked')
        # build:false must configure/export without starting a build.
        data['analysis']['cmake'].update(build_dir='build/configure-only',build=False)
        config2 = self.work/'configure-only.json'
        config2.write_text(json.dumps(data), encoding='utf-8')
        self.command('ecra.cmd build false', self.ecra('run',config2,'--no-review'),allowed=(2,))
        paths2 = json.loads(self.command('resolve configure-only build', [str(self.python), '-c', resolver_code, str(firmware), str(config2)], cwd=self.bundle))
        if (Path(paths2['build'])/'firmware.elf').exists():
            raise ValueError('build:false unexpectedly built firmware')
        # Keep the interpreter and a relocated source tree on distinct paths.
        relocated = self.work/'relocated-source'
        shutil.copytree(self.bundle/'ecra', relocated/'ecra')
        data['analysis'].pop('output')
        default_config = self.work/'default-output.json'
        default_config.write_text(json.dumps(data), encoding='utf-8')
        launch = 'import sys;sys.path.insert(0,sys.argv.pop(1));from ecra.cli import main;raise SystemExit(main())'
        self.command('relocated default workspace real scan', [self.python, '-c', launch, relocated,
                     '--config', default_config, '--no-review'], allowed=(2,))
        defaults = list((relocated/'workspace/scans').glob('*/scan.db'))
        if (len(defaults) != 1 or (firmware/'.ecra').exists()
                or not out.is_relative_to(self.bundle/'workspace') or (self.work/'workspace').exists()
                or (self.bundle/'runtime/workspace').exists()):
            raise ValueError('Default workspace did not follow the actual tool root')
        self.report['default_workspace'] = str(defaults[0].parent)
        self.report['runtime_workspace'] = str(self.bundle/'workspace')
        self.report['opencode'] = 'NOT_TESTED: external installation/provider required; missing-command task failure and resumable queue passed'

    def run(self):
        try:
            from ecra.portable import check_git_components
            check_git_components(self.bundle)
            for name in ('validate_portable_diff_target.py','ecra.cmd','run_ecra.py','README.txt','VERSION.txt','portable-lock.json',
                         'ecra/studio/web/index.html','ecra/studio/server.py','requirements-studio.txt','STUDIO-PREVIEW.txt',
                         'ecra/studio/sample_assets/sample.json','ecra/studio/sample_assets/stm32-demo.ecra-report',
                         'STUDIO-GUIDE.md','docs/rearchitecture/portable-and-user-guide.md',
                         'config/semantics.yaml','config/review_context.md','config/concurrency_cases.md',
                         'runtime/python.exe','runtime/python310.zip','runtime/python310._pth',
                         'runtime/msvcp140.dll','tools/cmake/bin/cmake.exe','tools/cmake-unicode/bin/cmake.exe','tools/ninja/ninja.exe',
                         'tools/mingw/bin/gcc.exe','tools/mingw/bin/g++.exe','tools/mingw/bin/mingw32-make.exe',
                         'tools/arm-gcc/bin/arm-none-eabi-gcc.exe'):
                if not (self.bundle/name).is_file():
                    raise ValueError(f'Required deliverable missing: {name}')
            verify_user_guide_links(self.bundle)
            ninja_files = {p.relative_to(self.bundle/'tools/ninja').as_posix() for p in (self.bundle/'tools/ninja').rglob('*') if p.is_file()}
            if ninja_files != {'ninja.exe', 'COPYING.txt'}:
                raise ValueError(f'Unexpected contents of the locked Windows Ninja distribution: {sorted(ninja_files)}')
            forbidden = {'opencode.exe','opencode.cmd','opencode.ps1','node.exe','npm.cmd'}
            for file in self.bundle.rglob('*'):
                if file.is_file() and file.name.lower() in forbidden:
                    raise ValueError(f'OpenCode/Node/npm must not be distributed: {file}')
            adapter = json.loads((self.bundle/'tools/mingw/make-utf8.json').read_text(encoding='utf-8'))
            if not adapter['non_resource_sections_unchanged'] or sha256(self.bundle/'tools/mingw/bin/mingw32-make.exe') != adapter['artifact_sha256']:
                raise ValueError('Make UTF-8 adaptation integrity failed')
            import importlib.util
            spec = importlib.util.spec_from_file_location('make_manifest_recipe',self.bundle/'tools/mingw/portable-make-utf8.py')
            recipe = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(recipe)
            if recipe.sections((self.bundle/'tools/mingw/bin/mingw32-make.exe').read_bytes()) != adapter['source_sections']:
                raise ValueError('GNU Make non-resource code sections differ from verified source')
            expected = json.loads((self.bundle/'FILES.sha256.json').read_text(encoding='utf-8'))
            actual = file_hashes(self.bundle)
            if actual != expected:
                changed = [k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k)]
                raise ValueError(f'Bundle file integrity mismatch: {changed[:20]}')
            self.versions()
            sample_code='import json;from ecra.studio.sample import sample_info;value=sample_info();assert value["available"],value;print(json.dumps(value))'
            self.report['builtin_sample']=json.loads(self.command('builtin teaching asset integrity',[self.python,'-B','-c',sample_code],cwd=self.bundle))
            deps = verify_pe_dependencies(self.bundle)
            (self.work/'pe-dependencies.json').write_text(json.dumps(deps,indent=2),encoding='utf-8')
            self.builds()
            diff_fixture = self.work/'Git 差异 fixture'
            diff_logs = diff_fixture.with_name(diff_fixture.name+'-logs')
            checkpoints = [diff_fixture.with_name(diff_fixture.name+'-acceptance.json')]
            checkpoints.extend(diff_logs/(name+'.log') for name in ('full', 'diff-first', 'diff-cached'))
            self.command('real full and repeated Git diff', [self.python, '-B',
                self.bundle/'validate_portable_diff_target.py', '--bundle', self.bundle,
                '--work', diff_fixture], progress_files=checkpoints, total_seconds=2400)
            if file_hashes(self.bundle) != expected:
                raise ValueError('Portable runtime modified an installed file outside workspace')
            self.report['result'] = 'PASS'
        except Exception as exc:
            self.report.update(result='FAIL',error=str(exc),traceback=traceback.format_exc())
            raise
        finally:
            self.save()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bundle',type=Path,required=True)
    parser.add_argument('--work',type=Path)
    parser.add_argument('--write-hashes',action='store_true')
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    if args.write_hashes:
        if (bundle/'workspace').exists():
            parser.error('The distribution must be clean before inventory')
        (bundle/'FILES.sha256.json').write_text(json.dumps(file_hashes(bundle),indent=2),encoding='utf-8')
        return
    if os.name != 'nt' or not args.work:
        parser.error('Windows and a new --work directory are required')
    if (bundle/'workspace').exists():
        parser.error('Use a fresh disposable bundle for runtime acceptance')
    # This file is also copied to the root of the deliverable.
    sys.path.insert(0,str(bundle))
    Acceptance(bundle,args.work.resolve()).run()


if __name__ == '__main__':
    main()
