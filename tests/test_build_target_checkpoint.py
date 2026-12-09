"""Compare independently configured target closures and exercise persisted retries."""
import copy
import os
from pathlib import Path
import shutil

import pytest

from ecra.build_target_checkpoint import baseline_selection, task_selection
from ecra.cmake_target_semantics import path_key, stable_inputs
from ecra.common import digest, read_json, write_json
from ecra.compilation import configure_cmake
from ecra.path_io import resolved_path


@pytest.fixture
def project(tmp_path, monkeypatch):
    if not all(shutil.which(p) for p in ('cmake', 'ninja', 'arm-none-eabi-gcc')):
        pytest.skip('requires actual CMake, Ninja and ARM GCC')
    monkeypatch.delenv('ECRA_CHECKPOINT_CASE', raising=False)
    root = tmp_path/'src'
    root.mkdir()
    for name in ('main', 'shared', 'extra'):
        (root/(name+'.c')).write_text('int main(void){return 0;}\n' if name == 'main' else 'static int data;\n')
    for name in ('one', 'two'):
        (root/(name+'.h')).write_text('/* forced input */\n')
        (root/name).mkdir()
    (root/'toolchain.cmake').write_text('''set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)
if("$ENV{ECRA_CHECKPOINT_CASE}" STREQUAL "compiler")
  set(CMAKE_C_COMPILER gcc)
else()
  set(CMAKE_C_COMPILER arm-none-eabi-gcc)
endif()
''')
    (root/'options.cmake').write_text('set(TEST_VALUE 1)\n')
    (root/'CMakeLists.txt').write_text('''cmake_minimum_required(VERSION 3.20)
project(checkpoint C)
include(options.cmake)
set(mode "$ENV{ECRA_CHECKPOINT_CASE}")
add_library(first OBJECT shared.c)
add_library(second OBJECT shared.c)
target_compile_definitions(second PRIVATE SECOND_COPY)
add_executable(app_elf main.c)
target_link_libraries(app_elf PRIVATE first second)
target_link_options(app_elf PRIVATE -nostdlib -Wl,-e,main)
if(mode STREQUAL "macro")
  set(TEST_VALUE 2)
endif()
target_compile_definitions(app_elf PRIVATE TEST=${TEST_VALUE})
if(mode STREQUAL "include")
  target_include_directories(app_elf PRIVATE extra)
endif()
if(mode STREQUAL "order")
  target_include_directories(app_elf PRIVATE two one)
else()
  target_include_directories(app_elf PRIVATE one two)
endif()
if(mode STREQUAL "forced")
  target_compile_options(app_elf PRIVATE -include "${CMAKE_SOURCE_DIR}/two.h")
else()
  target_compile_options(app_elf PRIVATE -include "${CMAKE_SOURCE_DIR}/one.h")
endif()
if(mode STREQUAL "source")
  target_sources(app_elf PRIVATE extra.c)
endif()
if(mode STREQUAL "owner")
  target_sources(first PRIVATE extra.c)
else()
  target_sources(second PRIVATE extra.c)
endif()
if(mode STREQUAL "edge")
  add_dependencies(first second)
endif()
if(mode STREQUAL "cache")
  set(BOARD_REV B CACHE STRING "board revision")
else()
  set(BOARD_REV A CACHE STRING "board revision")
endif()
''')
    settings = dict(output=dict(location='custom', custom_dir=str(tmp_path/'data')),
                    cmake=dict(target='app_elf', generator='Ninja', toolchain_file='toolchain.cmake'))
    folder = tmp_path/'tasks/original'
    write_json(folder/'semantics.yaml', settings)
    return root, settings, folder


def configure(project):
    root, settings, _ = project
    database, _ = configure_cmake(root, settings, lambda _: None, False)
    return read_json(database)


def saved(folder):
    return read_json(folder/'cmake-target-checkpoint.json')


@pytest.mark.parametrize('mode,reason', [
    ('macro', '编译参数变化'), ('include', '编译参数变化'), ('order', '编译参数变化'),
    ('forced', '编译参数变化'), ('compiler', '工具链变化'), ('source', '闭包'), ('owner', '归属'),
    ('edge', '目标依赖'), ('cache', '有效配置'),
])
def test_actual_compile_changes_between_cold_configures(project, monkeypatch, mode, reason):
    if mode == 'compiler' and not shutil.which('gcc'):
        pytest.skip('requires an alternative working compiler')
    _, _, folder = project
    with task_selection(folder):
        rows = configure(project)
        assert sum(Path(r['file']).name == 'shared.c' for r in rows) == 2
        before = saved(folder)['records']['current']
        monkeypatch.setenv('ECRA_CHECKPOINT_CASE', mode)
        with pytest.raises(ValueError, match=reason):
            configure(project)
        assert saved(folder)['records']['current']['signature'] == before['signature']


@pytest.mark.parametrize('name', ['CMakeLists.txt', 'options.cmake', 'toolchain.cmake', 'main.c'])
def test_source_input_change_blocks_before_owned_clean(project, name):
    root, _, folder = project
    with task_selection(folder):
        configure(project)
        data = saved(folder)
        target_input = root/name
        assert str(target_input) in data['records']['current']['inputs']
        with target_input.open('a') as stream:
            stream.write('\n')
        with pytest.raises(ValueError, match='原始输入证据变化.*'+name):
            configure(project)
        assert saved(folder) == data


def test_raw_evidence_is_verified_before_clean_even_on_reopen(project):
    _, _, folder = project
    with task_selection(folder):
        configure(project)
    prior = saved(folder)['records']['current']
    manifest = Path(prior['build'])/'build.ninja'
    assert str(manifest) in prior['inputs']
    with manifest.open('a') as stream:
        stream.write('\n# changed after sealing\n')
    with task_selection(folder), pytest.raises(ValueError, match='输入证据变化.*build.ninja'):
        configure(project)


def test_running_task_cannot_reseal_changed_config(project):
    _, _, folder = project
    with task_selection(folder):
        configure(project)
        before = saved(folder)
        (folder/'semantics.yaml').write_text('different config')
        with pytest.raises(ValueError, match='配置在扫描期间变化'):
            configure(project)
        assert saved(folder) == before
        assert (Path(before['records']['current']['build'])/'compile_commands.json').is_file()


def test_interrupted_second_cold_configure_can_retry_from_original_proof(project, monkeypatch):
    _, settings, original = project
    with task_selection(original):
        configure(project)
        before = saved(original)['records']['current']
        with monkeypatch.context() as patch:
            def interrupt(*args, **kwargs):
                raise KeyboardInterrupt
            patch.setattr('ecra.compilation.execute', interrupt)
            with pytest.raises(KeyboardInterrupt):
                configure(project)
    assert saved(original)['records']['current']['reconfiguring']
    assert not (Path(before['build'])/'CMakeCache.txt').exists()
    retry = original.with_name('retry')
    write_json(retry/'semantics.yaml', settings)
    write_json(retry/'retry-source.json', dict(source_task=original.name))
    with task_selection(retry):
        assert len(configure(project)) == 4
    after = saved(retry)['records']['current']
    assert before['signature'] == after['signature']
    assert 'reconfiguring' not in after
    with task_selection(retry):
        configure(project)


def test_baseline_and_current_are_independent(project, monkeypatch):
    _, _, folder = project
    with task_selection(folder):
        configure(project)
        before = saved(folder)['records']['current']
        # Use a distinct physical build directory as a real baseline would.
        _, settings, _ = project
        base = copy.deepcopy(settings)
        base['cmake']['build_dir'] = 'other'
        with baseline_selection(False):
            monkeypatch.setenv('ECRA_CHECKPOINT_CASE', 'macro')
            configure((project[0], base, folder))
        records = saved(folder)['records']
        assert before == records['current']
        assert before['signature'] != records['baseline']['signature']
        monkeypatch.delenv('ECRA_CHECKPOINT_CASE')
        configure(project)


@pytest.mark.parametrize('change', ['digest', 'signature', 'config', 'target', 'source_task'])
def test_checkpoint_identity_and_corruption(project, change):
    _, settings, folder = project
    with task_selection(folder):
        configure(project)
    data = saved(folder)
    if change == 'config':
        (folder/'semantics.yaml').write_text('changed')
    elif change == 'target':
        settings['cmake']['target'] = 'first'
    elif change == 'source_task':
        write_json(folder/'retry-source.json', dict(source_task='../elsewhere'))
    else:
        if change == 'digest':
            data['digest'] = 'damaged'
        else:
            data['records']['current']['signature'] = 'damaged'
            data['digest'] = digest(data['records'])
        write_json(folder/'cmake-target-checkpoint.json', data)
    with pytest.raises(ValueError, match='损坏|配置变化|目标选择变化|目录身份已改变|任务来源无效'):
        with task_selection(folder):
            configure(project)


@pytest.mark.parametrize('external', [False, True])
def test_stable_paths_follow_physical_build_only(tmp_path, external):
    root = tmp_path/'project'
    root.mkdir()
    build = (tmp_path if external else root)/'build'
    (build/'sub').mkdir(parents=True)
    (build.parent/'build2').mkdir()
    other = build.parent/'build2/Makefile2'
    other.touch()
    config = root/'compile_commands.json'
    config.touch()
    inputs = {str(build/'sub/generated'): {'sha256': 'generated'}, 'compile_commands.json': {'sha256': 'source'},
              str(other): {'sha256': 'other'}}
    assert stable_inputs(root, build, inputs) == {
        path_key(resolved_path(config)): 'source', path_key(resolved_path(other)): 'other'}


@pytest.mark.skipif(os.name != 'nt', reason='requires a real Windows junction')
def test_windows_junction_separators_drive_and_case(tmp_path):
    from ecra.portable import _junction
    root, build, alias = tmp_path/'project', tmp_path/'build', tmp_path/'alias'
    root.mkdir()
    build.mkdir()
    (build/'sub').mkdir()
    (build/'sub/flags.make').touch()
    sdk = root/'sdk'
    sdk.mkdir()
    (sdk/'borrowed.cmake').touch()
    borrowed = build/'input-alias'
    _junction(alias, build)
    try:
        _junction(borrowed, sdk)
        try:
            row = {'sha256': 'internal'}
            inputs = {str(build/'sub/flags.make'): row, (alias/'SUB/FLAGS.MAKE').as_posix().upper(): row,
                      str(borrowed/'borrowed.cmake'): {'sha256': 'sdk'}, str(root/'build2/flags.make'): {'sha256': 'real'}}
            assert stable_inputs(root, alias, inputs) == {
                path_key(resolved_path(root/'build2/flags.make')): 'real', path_key(resolved_path(sdk/'borrowed.cmake')): 'sdk'}
        finally:
            borrowed.rmdir()
    finally:
        alias.rmdir()
    source = Path('D:/project')
    inputs = {r'D:\project\build\sub\file': row, 'd:/PROJECT/BUILD/file': row,
              'D:/project/build2/file': {'sha256': 'real'}}
    assert stable_inputs(source, source/'build', inputs) == {path_key(resolved_path(source/'build2/file')): 'real'}


def write_v1(folder, *, drop_driver=False):
    """Use the shipped v1 wire format and its original byte-based signature."""
    current = saved(folder)
    record = current['records']['current']
    old = {k: record[k] for k in ('source', 'build', 'selection', 'cold_configure', 'inputs')}
    if drop_driver:
        old['inputs'] = {p: r for p, r in old['inputs'].items()
                         if path_key(Path(p)) not in record['semantics']['tools']}
    build = Path(old['build'])
    stable = {p: r['sha256'] for p, r in old['inputs'].items()
              if Path(p).parent != build/'.cmake/api/v1/reply' and p != str(build/'CMakeCache.txt')}
    old['signature'] = digest([old['selection'], stable])
    records = {'current': old}
    write_json(folder/'cmake-target-checkpoint.json',
               dict(version=1, records=records, digest=digest(records), config_sha256=current['config_sha256']))


@pytest.mark.parametrize('generator', ['MinGW Makefiles', 'Ninja'])
def test_legacy_proof_reconstructed_from_verified_original_graph(project, generator, monkeypatch):
    if generator == 'MinGW Makefiles' and (os.name != 'nt' or not shutil.which('mingw32-make')):
        pytest.skip('requires Windows MinGW Makefiles')
    root, settings, folder = project
    settings['cmake']['generator'] = generator
    del settings['cmake']['target']
    write_json(folder/'semantics.yaml', settings)
    with task_selection(folder):
        configure_cmake(root, settings, lambda _: None, True)
    expected = saved(folder)['records']['current']['signature']
    write_v1(folder)
    retry = folder.with_name('retry')
    write_json(retry/'semantics.yaml', settings)
    write_json(retry/'retry-source.json', dict(source_task=folder.name))
    with task_selection(retry):
        monkeypatch.setenv('ECRA_CHECKPOINT_CASE', 'macro')
        with pytest.raises(ValueError, match='编译参数变化'):
            configure_cmake(root, settings, lambda _: None, True)
        monkeypatch.delenv('ECRA_CHECKPOINT_CASE')
        configure_cmake(root, settings, lambda _: None, True)
    upgraded = saved(retry)
    assert upgraded['version'] == 2 and upgraded['records']['current']['signature'] == expected
    assert saved(folder)['version'] == 1


def test_legacy_missing_driver_digest_fails_before_clean(project):
    _, _, folder = project
    with task_selection(folder):
        configure(project)
    write_v1(folder, drop_driver=True)
    before = saved(folder)
    with task_selection(folder), pytest.raises(ValueError, match='旧检查点无法证明.*缺少匹配的原始哈希'):
        configure(project)
    assert saved(folder) == before
    assert (Path(before['records']['current']['build'])/'CMakeCache.txt').is_file()


def test_explicit_legacy_driver_from_matching_preflight(project):
    from ecra.studio.preflight import run_preflight
    root, settings, _ = project
    if os.name == 'nt' and shutil.which('mingw32-make'):
        settings['cmake']['generator'] = 'MinGW Makefiles'
    else:
        # Explicit v1 Ninja recorded only the named target's File API description.
        (root/'CMakeLists.txt').write_text('cmake_minimum_required(VERSION 3.20)\nproject(simple C)\n'
                                          'add_executable(app_elf main.c)\n'
                                          'target_link_options(app_elf PRIVATE -nostdlib -Wl,-e,main)\n')
    folder = Path(settings['output']['custom_dir'])/'work/tasks/v1'
    write_json(folder/'semantics.yaml', dict(version=1, project=dict(root=str(root)), analysis=settings))
    with task_selection(folder):
        check = run_preflight(folder/'semantics.yaml', Path(settings['output']['custom_dir']),
                              folder/'preflight', lambda _: None)
        assert check['passed']
    write_v1(folder, drop_driver=True)
    # Restore the exact settings (including defaults) used by preflight.
    from ecra.config import load_config
    cfg, _ = load_config(root, folder/'semantics.yaml')
    with task_selection(folder):
        configure_cmake(root, cfg['analysis'], lambda _: None, True)
    assert saved(folder)['version'] == 2


def test_250_actual_translation_units_survive_repeated_configure(project):
    root, settings, folder = project
    from ecra.compilation import prepare
    names = [f'unit_{i:03d}.c' for i in range(250)]
    for i, name in enumerate(names):
        (root/name).write_text(f'int value_{i};\n')
    (root/'CMakeLists.txt').write_text('cmake_minimum_required(VERSION 3.20)\nproject(many C)\n'
                                      'add_library(app_elf STATIC '+' '.join(names)+')\n')
    settings['auto_system_includes'] = False
    with task_selection(folder):
        for _ in range(2):
            units, info = prepare(root, dict(analysis=settings), build_firmware=False)
            assert len(read_json(info['compile_database'])) == len(units) == 250
            assert {u['source_file'] for u in units} == set(names)


def test_generated_response_retains_order_multiplicity_and_driver_identity(project):
    from ecra.cmake_file_api import FileAPI, TargetGraph
    from ecra.cmake_target_semantics import compile_proof
    from ecra.input_snapshot import verify_consumed_files
    root, _, folder = project
    with task_selection(folder):
        rows = configure(project)
    original = saved(folder)['records']['current']
    build = Path(original['build'])
    rsp = build/'flags.rsp'
    source = next(r for r in rows if Path(r['file']).name == 'main.c')
    args = [shutil.which('arm-none-eabi-gcc'), '@flags.rsp', '-o', source['output'], '-c', source['file']]
    row = dict(source, arguments=args)

    def read_proof(records):
        api = FileAPI(root, build, {}, 'Ninja')
        api.inputs()
        graph = TargetGraph(api, 'Debug')
        proof = compile_proof(graph, original['selection'], records, 'Ninja', {})
        verify_consumed_files(api.consumed)
        return proof, api.consumed

    rsp.write_text('-DTEST=1 -UTEST -DTEST=2')
    first, evidence = read_proof([row, row])
    assert len(first['units']) == 2 and str(rsp) in evidence
    rsp.write_text('-DTEST=1   -UTEST\n-DTEST=2\n')
    with pytest.raises(ValueError, match='输入证据变化'):
        verify_consumed_files(evidence)
    assert read_proof([row, row])[0] == first
    assert read_proof([row])[0] != first
    rsp.write_text('-DTEST=2 -UTEST -DTEST=1')
    assert read_proof([row, row])[0] != first
    # A replaced driver at the same path has identical argv but a new identity.
    driver = root.parent/'fixture-driver.exe'
    row['arguments'][0] = str(driver)
    driver.write_bytes(b'first binary')
    before, _ = read_proof([row])
    driver.write_bytes(b'second binary')
    after, _ = read_proof([row])
    assert before['units'] == after['units'] and before['tools'] != after['tools']
