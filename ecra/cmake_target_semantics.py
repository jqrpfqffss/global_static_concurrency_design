"""Cross-generation identity of one selected, single-configuration CMake target."""
from functools import lru_cache
import os
from pathlib import Path

from .cmake_auto_target import compile_entry, driver_index
from .common import digest, relative
from .compilation import cmake_toolchain_input, split_command
from .input_snapshot import record_consumed_file
from .path_io import resolved_path
from .portable import resolved_executable


def path_key(path):
    """Serialize a physical Path with the platform's path comparison semantics."""
    return os.path.normcase(str(path))


def stable_inputs(root, build, inputs):
    build = resolved_path(build)
    result = {}
    for name, row in inputs.items():
        path = resolved_path(root/name)
        if not path.is_relative_to(build):
            result[path_key(path)] = row['sha256']
    return result


def selection_key(decision):
    candidates = []
    for row in decision['candidates']:
        if 'compile_evidence' in row:
            row = dict(row, compile_evidence=sorted(row['compile_evidence'], key=lambda item: item['target']))
        candidates.append(row)
    result = dict(decision, candidates=sorted(candidates, key=lambda row: row['target']))
    if result.get('artifact'):
        result['artifact'] = path_key(resolved_path(result['artifact']))
    return result


_DIRECTORIES = ('-isystem', '-idirafter', '-iquote', '-isysroot', '-I', '-L', '-B')
_FILE_OPTIONS = ('-include', '-imacros')
_LINK_PATHS = ('-T', '--script', '-Map', '--version-script', '--library-path')


def _arguments(args, directory, physical):
    # Interpret only known path operands. Macro values, unknown switches, relative
    # include filenames (searched by the driver) and argument order are significant.
    result = []
    previous = None
    def operand(option, value):
        if value.startswith(('=', '$')):  # GCC sysroot placeholders
            return value
        if option in _FILE_OPTIONS and not Path(value).is_absolute():
            return os.path.normcase(value)
        return physical(directory/value)

    for arg in args:
        if arg.startswith('-Wl,'):
            value = '-Wl,' + ','.join(_arguments(arg[4:].split(','), directory, physical))
        elif previous in _LINK_PATHS and Path(arg).is_absolute():
            value = physical(Path(arg))
        elif previous in (*_DIRECTORIES, *_FILE_OPTIONS, '--sysroot', '-c', '-o', '-MF') and not arg.startswith('-'):
            value = operand(previous, arg)
        else:
            value = arg
            for prefix in (*_DIRECTORIES, *_FILE_OPTIONS, '--sysroot='):
                suffix = arg[len(prefix):]
                if arg.startswith(prefix) and suffix and not suffix.startswith('-'):
                    value = prefix + operand(prefix, suffix)
                    break
            else:
                for prefix in ('--script=', '-Map=', '--version-script=', '--library-path=', '-T'):
                    if arg.startswith(prefix) and Path(arg[len(prefix):]).is_absolute():
                        value = prefix + physical(Path(arg[len(prefix):]))
                        break
        result.append(value)
        previous = arg
    return result


def _link_command(desc, directory, physical):
    link = desc.get('link', desc.get('archive', {}))
    roles, args = [], []
    for fragment in link.get('commandFragments', []):
        for arg in split_command('ecra-dummy ' + fragment['fragment'])[1:]:
            role = fragment['role']
            roles.append(role)
            args.append(physical(Path(arg)) if role == 'libraries' and Path(arg).is_absolute() else arg)
    return [link.get('language'), list(zip(roles, _arguments(args, directory, physical)))]


def compile_proof(graph, decision, rows, generator, public_cache):
    api = graph.api
    closure = graph.closure(graph.named(decision['effective_target']))

    @lru_cache(maxsize=None)
    def physical(path):
        return path_key(resolved_path(path))

    def target_key(desc):
        return [desc['name'], physical(api.build/desc['paths']['build'])]

    targets = []
    for desc in closure.values():
        deps = sorted(target_key(closure[edge['id']]) for edge in desc.get('dependencies', []))
        sources = sorted((path_key(path), count) for path, count in graph.compiled_sources(desc).items())
        objects = sorted(physical(api.root/row['path']) for row in desc.get('sources', [])
                         if 'compileGroupIndex' not in row and Path(row['path']).suffix.lower() in {'.o', '.obj'})
        link = _link_command(desc, api.build_path(desc['paths']['build']), physical)
        targets.append([target_key(desc), digest([desc['type'], deps, sources, objects,
                        sorted(path_key(p) for p in api.artifacts(desc)), link])])

    tools = {}

    @lru_cache(maxsize=None)
    def executable(value, directory):
        exe = resolved_path(resolved_executable(value, directory))
        if str(exe) not in api.consumed:
            record_consumed_file(exe, api.consumed)
        key = path_key(exe)
        tools[key] = api.consumed[str(exe)]['sha256']
        return key

    units = []
    for row in rows:
        source, directory, obj, args = compile_entry(row, api, generator)
        if obj is None or not args or len(args) <= driver_index(args):
            raise ValueError(f'CMake 编译记录缺少对象或编译器：{source}')
        driver = driver_index(args)
        tools_used = [executable(arg, directory) for arg in args[:driver+1]]
        argv = tools_used + _arguments(args[driver+1:], directory, physical)
        units.append([path_key(source), path_key(obj), path_key(directory), tools_used[-1], digest(argv)])
    cache = {}
    for name, (kind, value) in public_cache.items():
        if kind in {'FILEPATH', 'PATH'}:
            value = ';'.join(physical(Path(p)) if Path(p).is_absolute() else p for p in value.split(';'))
        cache[name] = (kind, value)
    # A toolchain explicitly used from inside the build is still a configure input.
    # File API also identifies non-generated configure inputs independently of names.
    configure_inputs = {p for p in api.configure_inputs if p.is_relative_to(api.build)}
    if 'CMAKE_TOOLCHAIN_FILE' in public_cache:
        value = public_cache['CMAKE_TOOLCHAIN_FILE'][1]
        if value:
            configure_inputs.add(cmake_toolchain_input(api.root, api.build, value))
    for path in configure_inputs:
        if str(path) not in api.consumed:
            record_consumed_file(path, api.consumed)
    config_files = {path_key(p): api.consumed[str(p)]['sha256'] for p in configure_inputs}
    return dict(generator=generator, cache=digest(cache), config_files=config_files, targets=sorted(targets), tools=tools,
                units=sorted(units))


def compiler_buffers(snapshot, semantics, cache):
    """Bind each TU's verified bytes and include resolution to its compile variant."""
    @lru_cache(maxsize=None)
    def physical(path):
        return path_key(resolved_path(path))

    rows, files = [], {}
    for key, dependencies in snapshot.dependencies.items():
        unit = snapshot.units[key]
        cwd = Path(unit['directory'])
        flags = _arguments(unit['arguments'], cwd, physical)
        paths = []
        for name in dependencies:
            path = physical(snapshot.root/name)
            paths.append(path)
            files[path] = snapshot.before[name]['sha256']
        rows.append(digest([physical(Path(unit['source'])), physical(cwd), flags, sorted(paths), snapshot.preprocessor[key]]))
    # Assembly has no Clang TU. Its source and the actual cached tools are explicit
    # snapshot inputs. Reuse their verified bytes in both live and v1 proofs.
    selected = {row[0] for row in semantics['units']}
    selected.update(cache[name] for name in ('CMAKE_COMMAND', 'CMAKE_MAKE_PROGRAM', 'CMAKE_C_COMPILER',
                    'CMAKE_CXX_COMPILER', 'CMAKE_ASM_COMPILER', 'CMAKE_AR', 'CMAKE_RANLIB', 'CMAKE_LINKER')
                    if cache.get(name))
    for path in selected:
        if physical(Path(path)) not in files:
            name = relative(path, snapshot.root)
            if name in snapshot.before:
                files[physical(Path(path))] = snapshot.before[name]['sha256']
    return dict(compiler_inputs=files, input_resolutions=digest(sorted(rows)))
