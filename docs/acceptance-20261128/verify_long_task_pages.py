"""Build a real STM32 project, start Studio's precheck, and verify its native log by byte offset."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
import uuid

from playwright.sync_api import expect, sync_playwright


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def firmware(root, compiler, units):
    root.mkdir(parents=True, exist_ok=False)
    objects = root / 'obj'
    objects.mkdir()
    records = []
    options = ['-mcpu=cortex-m4', '-mthumb', '-ffreestanding', '-DSTM32F407xx=1']
    for number in range(units):
        name = 'main' if number == 0 else f'unit_{number:04d}_' + '并发日志字符边界' * 10
        source = root / (name + '.c')
        body = ('int main(void){ return 0; }\n' if number == 0 else
                f'int unit_{number:04d}(void){{ return {number}; }}\n')
        source.write_bytes(body.encode('ascii'))
        obj = objects / f'u{number:04d}.o'
        args = [str(compiler), *options, '-c', str(source), '-o', str(obj)]
        records.append(dict(directory=str(root), file=str(source), output=str(obj), arguments=args))

    def compile_unit(row):
        subprocess.run(row['arguments'], cwd=root, check=True, capture_output=True)
        assert Path(row['output']).read_bytes()[:20][18:20] == b'\x28\x00'
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(compile_unit, records))
    response = root / 'objects.rsp'
    response.write_text('\n'.join('obj/' + Path(r['output']).name for r in records) + '\n', 'ascii')
    elf = root / 'probe.elf'
    link = [str(compiler), *options[:2], '-nostdlib', '-Wl,-e,main', '@objects.rsp', '-o', str(elf)]
    subprocess.run(link, cwd=root, check=True, capture_output=True)
    assert elf.read_bytes()[18:20] == b'\x28\x00'
    commands = root / 'compile_commands.json'
    commands.write_text(json.dumps(records, ensure_ascii=False, indent=1), 'utf8')
    return dict(tus=len(records), compiler=str(compiler), compiler_sha256=digest(compiler), elf_sha256=digest(elf),
                compile_db_sha256=digest(commands), link=link)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scripts', 'project', 'evidence', 'compiler'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--expect-legacy-loss', action='store_true')
    parser.add_argument('--units', type=int, default=830)
    args = parser.parse_args()
    sys.path.insert(0, str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import studio, check_and_save_profile

    engine = args.engine.resolve(strict=True)
    project = args.project.resolve()
    if project.is_dir():
        project = Path(tempfile.mkdtemp(prefix='ECRA-project-', dir=project)) / 'firmware'
    folder = args.evidence.resolve()
    try:
        folder.mkdir(parents=True)
    except FileExistsError:
        folder = Path(tempfile.mkdtemp(prefix='ECRA-accept-', dir=folder))
    data = engine / 'workspace/data-roots' / ('long-native-task-' + uuid.uuid4().hex[:8])
    doc = dict(engine=str(engine), project=str(project), data=str(data), passed=False, checked_controls=[])

    def publish():
        tmp = folder / 'receipt.new'
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), 'utf8')
        tmp.replace(folder / 'receipt.json')

    try:
        doc['fixture'] = firmware(project, args.compiler.resolve(strict=True), args.units)
        publish()
        cfg = dict(version=1, project=dict(root=str(project), chip='STM32F407', core='Cortex-M4', native_word_bits=32),
                   analysis=dict(compile_database='compile_commands.json'), contexts=[dict(id='main', kind='MAIN', functions=['main'])],
                   review=dict(enabled=False))
        with studio(engine, data, folder) as (url, api), sync_playwright() as pw:
            browser = pw.chromium.launch(channel='chrome')
            page = browser.new_page(viewport=dict(width=1320, height=850))
            btn = lambda name: page.get_by_role('button', name=name, exact=True)
            page.goto(url)
            btn('新建工程').click()
            page.get_by_label('工程名称', exact=True).fill('STM32F407 长日志核对')
            page.get_by_label('固件目录（绝对路径）').fill(str(project))
            for _ in range(3):
                btn('下一步').click()
            page.locator('summary').filter(has_text='高级完整 YAML').click()
            page.get_by_label('高级完整 YAML', exact=True).fill(json.dumps(cfg, ensure_ascii=False))
            doc['profile'] = check_and_save_profile(page)
            panel = page.get_by_role('region', name='真实构建预检查', exact=True)
            with page.expect_response(lambda r: r.request.method == 'POST' and urlsplit(r.url).path == '/api/tasks') as launched:
                panel.get_by_role('button', name='检查真实构建', exact=True).click()
            assert launched.value.ok, launched.value.text()
            ident = launched.value.json()['id']
            doc['task_id'] = ident
            started = last_progress = time.monotonic()
            previous = None
            live = data / 'work/tasks' / ident / 'console.log'
            while True:
                state = api('/tasks/' + ident)
                current = (state['state'], live.stat().st_size if live.exists() else 0)
                if current != previous:
                    last_progress = time.monotonic()
                    previous = current
                    doc.update(state=state['state'], bytes_so_far=current[1])
                    publish()
                if state['state'] in ('COMPLETE', 'FAILED', 'INTERRUPTED'):
                    break
                if time.monotonic() - last_progress > 270:
                    raise TimeoutError(str(current))
                page.wait_for_timeout(800)
            assert state['state'] == 'COMPLETE', state.get('error')
            doc['elapsed'] = round(time.monotonic()-started, 2)
            raw = live.read_bytes()
            text = raw.decode('utf8')
            size = len(raw)
            cuts = [i for i in range(65536, size, 65536) if raw[i] & 0xc0 == 0x80]
            doc.update(log=str(live), size=size, original_sha256=digest(live), split_inside_utf8=cuts,
                       source_replacement_chars=text.count('\ufffd'), initial_header=text.splitlines()[0])
            publish()
            assert cuts and size>65536, (size,cuts)
            page.get_by_role('link', name='扫描任务', exact=True).click()
            log = page.locator('pre.task-log')
            footer = page.locator('.task-log-footer p')
            pages = []
            for off in range(0, size, 65536):
                end = min(off+65536, size)
                expect(footer).to_contain_text(f'{off}–{end} / {size}', timeout=60000)
                pages.append(log.text_content())
                if off in (0,65536):
                    page.screenshot(path=folder / f'{off:06d}-log.png')
                if end < size:
                    btn('下一段').click()
            for off in reversed(range(0, size-65536, 65536)):
                btn('上一段').click()
                expect(footer).to_contain_text(f'{off}–{min(off+65536,size)} / {size}', timeout=60000)
                assert log.text_content()==pages[off//65536]
            joined=''.join(pages)
            doc.update(pages=len(pages), displayed_replacement_chars=joined.count('\ufffd'),
                       displayed_sha256=hashlib.sha256(joined.encode()).hexdigest(), exact_text=joined==text)
            page.reload()
            expect(footer).to_contain_text(f'0–65536 / {size}',timeout=60000)
            assert log.text_content()==pages[0] and digest(live)==doc['original_sha256']
            browser.close()
            doc['reproduced']=not doc['exact_text'] and doc['displayed_replacement_chars']>doc['source_replacement_chars']
            doc['passed']=doc['exact_text'] and doc['initial_header'].startswith('工具目录：')
            if doc['passed']:doc['checked_controls']=['F04-TaskCenter-019','F04-TaskCenter-020']
            publish()
            assert doc['reproduced'] if args.expect_legacy_loss else doc['passed'], doc
    except Exception:
        import traceback
        doc['error']=traceback.format_exc()
        publish()
        raise


if __name__ == '__main__':
    main()