"""Compile a small STM32F4 project with more than one real page of functions, edges, access sites and text."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'project', 'evidence'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    engine, project, out = (p.resolve() for p in (args.engine, args.project, args.evidence))
    project.mkdir(parents=True, exist_ok=False)
    out.mkdir(parents=True, exist_ok=False)
    leaves = [f'leaf_{i:02d}' for i in range(56)]
    slots = [f'slot_{i:02d}' for i in range(len(leaves))]
    branches = [f'void {name}(void) {{ ++shared_drive; ++{slot}; common_touch(); }}'
                for name, slot in zip(leaves, slots)]
    code = '\n'.join([
        '/* Archived source pagination fixture. Keep the original byte order.',
        *[f'source-segment-{i:04d} ' + '0123456789abcdef' * 7 for i in range(120)], '*/',
        'volatile unsigned shared_drive;', *[f'volatile unsigned {v};' for v in slots],
        'void common_touch(void) { ++shared_drive; }', *branches,
        'void TIM2_IRQHandler(void) { ++shared_drive; common_touch(); }',
        'int main(void) {', '  for (;;) {', *[f'    {name}();' for name in leaves],
        '  }', '}', '',
    ])
    (project / 'main.c').write_text(code, encoding='utf-8')
    (project / 'CMakeLists.txt').write_text(
        'cmake_minimum_required(VERSION 3.18)\nproject(reader_f4 C)\n'
        'add_executable(reader_f4.elf main.c)\n'
        'target_compile_options(reader_f4.elf PRIVATE -mcpu=cortex-m4 -mthumb -ffreestanding)\n'
        'target_link_options(reader_f4.elf PRIVATE -mcpu=cortex-m4 -mthumb -nostdlib -Wl,--entry=main)\n', 'utf-8')
    config = out / 'fixture.json'
    config.write_text(json.dumps(dict(version=1, project=dict(root=str(project), chip='STM32F407', core='Cortex-M4', native_word_bits=32),
        analysis=dict(compile_database='auto', cmake=dict(build=True, generator='Ninja', args=[
            '-DCMAKE_SYSTEM_NAME=Generic', '-DCMAKE_TRY_COMPILE_TARGET_TYPE=STATIC_LIBRARY', '-DCMAKE_C_COMPILER=arm-none-eabi-gcc'])),
        contexts=[dict(id='main', kind='MAIN', functions=['main']), dict(id='irq', kind='ISR', functions=['TIM2_IRQHandler'])],
        review=dict(enabled=False)), ensure_ascii=False, indent=2), 'utf-8')
    expected = dict(symbols=sorted(slots + ['shared_drive']), source_files=['main.c'], shared_readers=sorted(leaves + ['common_touch','TIM2_IRQHandler']),
                    common_callers=sorted(leaves + ['TIM2_IRQHandler']), shared_sites=58,
                    shared_classification='SUSPECT', rationale='IRQ and foreground modify the same unsigned volatile counter without mutual exclusion. Slots are only modified in the foreground.')
    (out / 'expected-before-run.json').write_text(json.dumps(expected, indent=2), 'utf-8')
    data = engine / 'workspace/data-roots' / ('paged-evidence-' + uuid.uuid4().hex[:8])
    cli = [str(engine / 'ECRA.cmd'), 'run', '--config', str(config), '--project', str(project),
           '--data-root', str(data), '--no-review']
    env = dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
    if (engine / 'runtime/python.exe').is_file():
        win = Path(os.environ['SystemRoot'])
        env['PATH'] = os.pathsep.join(map(str, (win / 'System32', win)))
    command = subprocess.list2cmdline([os.environ['COMSPEC'], '/d', '/s', '/v:off', '/c']) + ' "' + subprocess.list2cmdline(cli) + '"'
    start = time.monotonic()
    with (out / 'build-and-scan.log').open('xb') as stream:
        rc = subprocess.run(command, env=env, cwd=out, stdout=stream, stderr=subprocess.STDOUT).returncode
    if rc not in (0, 2):
        raise RuntimeError(f'STM32F4 native scan failed with {rc}, see build-and-scan.log')
    sys.path.insert(0, str(engine))
    from ecra.scan_store import EvidenceProvider
    db, = (data / 'scans').glob('*/scan.db')
    provider = EvidenceProvider(db)
    facts = provider.load('facts')
    actual = {x['name']: x for x in facts['variables']}
    assert sorted(actual) == expected['symbols']
    assert [x['source_file'] for x in facts['translation_units']] == ['main.c']
    assert actual['shared_drive']['static_classification'] == 'SUSPECT'
    fid = actual['shared_drive']['symbol_id']
    functions = {x['function_id']: x['name'] for x in facts['functions']}
    accesses = [x for x in facts['accesses'] if x['symbol_id'] == fid]
    assert sorted({functions[x['function_id']] for x in accesses}) == expected['shared_readers']
    r = dict(passed=True, archive=str(db.parent), data=str(data), cli=cli, exit=rc,
             source_sha256=hashlib.sha256((project/'main.c').read_bytes()).hexdigest(),
             static_sha256=hashlib.sha256(db.read_bytes()).hexdigest(), elapsed=round(time.monotonic()-start,2),
             variables=len(actual), shared_accesses=len(accesses), shared_functions=len(expected['shared_readers']))
    (out / 'receipt.json').write_text(json.dumps(r, ensure_ascii=False, indent=2), 'utf-8')


if __name__ == '__main__':
    main()
