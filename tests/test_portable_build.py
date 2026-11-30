"""Portable failures must be observable before a stale database can be scanned."""
import importlib.util
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ecra.compilation import cmake_build_directory, configure_cmake
from ecra.portable import audit_executable, check_cache, default_alias_root, read_cache, tool_environment, tool_path, build_path
from ecra.workspace import WorkspaceResolver


@unittest.skipUnless(os.name == 'nt', 'Exercises the Windows batch entry point')
class WindowsLauncherTests(unittest.TestCase):
    def test_development_python_is_only_used_for_a_source_tree(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tool = root / '中文 Portable'
            tool.mkdir()
            launcher = tool / 'ECRA.cmd'
            shutil.copyfile(Path(__file__).resolve().parents[1] / launcher.name, launcher)
            # The marker proves whether the development launcher was invoked.
            invoked = root / 'development-python.log'
            (tool / 'py.cmd').write_text(
                '@echo off\n> "%ECRA_TEST_INVOCATION%" echo called\nexit /b 53\n',
                encoding='ascii',
            )
            env = dict(os.environ, ECRA_TEST_INVOCATION=str(invoked))
            cmd = Path(os.environ['SystemRoot']) / 'System32' / 'cmd.exe'

            def start(argument):
                line = f'{subprocess.list2cmdline([str(cmd)])} /d /s /c ""{launcher}" {argument}"'
                return subprocess.run(line, cwd=root, env=env, capture_output=True, timeout=20)

            source = start('--help')
            self.assertEqual(source.returncode, 53)
            self.assertTrue(invoked.is_file())
            invoked.unlink()
            for marker in ('portable-lock.json', 'FILES.sha256.json'):
                identity = tool / marker
                identity.write_text('{}', encoding='ascii')
                for argument in ('--help', '--no-browser'):
                    with self.subTest(marker=marker, argument=argument):
                        result = start(argument)
                        self.assertEqual(result.returncode, 3)
                        self.assertIn(b'runtime\\python.exe', result.stderr.lower())
                        self.assertFalse(invoked.exists())
                identity.unlink()


class WheelEntrypointTests(unittest.TestCase):
    def test_recorded_entry_must_follow_its_interpreter_after_moving(self):
        import base64
        import hashlib
        from importlib.metadata import Distribution
        import zipfile
        from scripts.validate_portable import verify_wheel_entrypoint

        with tempfile.TemporaryDirectory() as temporary:
            runtime = Path(temporary).resolve() / 'runtime'
            interpreter = runtime / 'python.exe'
            site = runtime / 'Lib/site-packages'
            command = site / 'bin/command.exe'
            info = site / 'command-1.dist-info'
            command.parent.mkdir(parents=True)
            info.mkdir()
            interpreter.touch()
            distribution = Distribution.at(info)

            def write_recorded_launcher(line):
                command.write_bytes(b'MZ' + b'#!' + line.encode('utf-8') + b'\n')
                with zipfile.ZipFile(command, 'a') as entry:
                    entry.writestr('__main__.py', 'pass')
                raw = command.read_bytes()
                digest = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).decode().rstrip('=')
                (info / 'RECORD').write_text(f'bin/command.exe,sha256={digest},{len(raw)}\n', encoding='utf-8')

            write_recorded_launcher(str(interpreter))
            with self.assertRaisesRegex(ValueError, 'after a move'):
                verify_wheel_entrypoint(command, interpreter, distribution)
            relative = os.path.relpath(interpreter, command.parent)
            write_recorded_launcher('<launcher_dir>\\' + relative)
            verify_wheel_entrypoint(command, interpreter, distribution)
            command.write_bytes(command.read_bytes() + b'changed')
            with self.assertRaisesRegex(ValueError, 'RECORD differs'):
                verify_wheel_entrypoint(command, interpreter, distribution)


class AcceptanceProcessTests(unittest.TestCase):
    def setUp(self):
        from scripts.validate_portable import Acceptance
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.check = Acceptance.__new__(Acceptance)
        self.check.work = self.work
        self.check.env = dict(os.environ)
        self.check.records = []
        self.check.report = dict(commands=self.check.records)

    def test_long_composite_can_advance_across_multiple_stages(self):
        progress = self.work/'分批进度.log'
        script = ('from pathlib import Path\nimport sys,time\n'
                  'with Path(sys.argv[1]).open("wb") as stream:\n'
                  '    for step in range(7):\n'
                  '        stream.write(bytes([step])); stream.flush(); time.sleep(.4)\n'
                  'print("all seven steps")')
        output = self.check.command('composite', [sys.executable, '-c', script, progress],
                                    progress_files=[progress], idle_seconds=2, total_seconds=15)
        self.assertIn('all seven steps', output)
        self.assertEqual(progress.read_bytes(), bytes(range(7)))
        self.assertEqual(self.check.records[0]['exit_code'], 0)
        self.assertGreater(self.check.records[0]['seconds'], 2)

    def test_cli_output_without_checkpoint_files_advances_idle_deadline(self):
        script = ('import sys,time\n'
                  'for stage in range(9):\n'
                  '    print(stage, file=sys.stderr if stage % 2 else sys.stdout, flush=True)\n'
                  '    time.sleep(.4)\n'
                  'sys.exit(2)')
        self.check.command('CLI scan', [sys.executable, '-u', '-c', script], allowed=(2,),
                           idle_seconds=2.5, total_seconds=20)
        record = self.check.records[0]
        self.assertEqual(record['exit_code'], 2)
        self.assertGreater(record['last_progress_seconds'], 2.5)
        self.assertGreater(record['progress_bytes'][Path(record['stderr_log']).name], 0)
        self.assertGreater(record['progress_bytes'][Path(record['log']).name], 0)

    def test_continuous_output_cannot_extend_total_deadline(self):
        script = 'import time\nwhile True:\n print("working", flush=True); time.sleep(.25)'
        with self.assertRaisesRegex(TimeoutError, '超过总时限'):
            self.check.command('nonterminating', [sys.executable, '-u', '-c', script],
                               idle_seconds=5, total_seconds=2)
        self.assertEqual(self.check.records[0]['timeout_reason'], 'total')
        self.assertIsNone(self.check.records[0]['exit_code'])

    def test_stall_stops_only_the_owned_grandchild_and_keeps_diagnostics(self):
        marker, unrelated = self.work/'orphan', self.work/'unrelated'
        script = ('from pathlib import Path\nimport sys,time\n'
                  'time.sleep(4)\nPath(sys.argv[1]).write_text("completed")')
        parent = ('import subprocess,sys,time\n'
                  'subprocess.Popen([sys.executable, "-c", sys.argv[1], sys.argv[2]])\n'
                  'print("child started", flush=True)\n'
                  'print("diagnostic retained", file=sys.stderr, flush=True)\n'
                  'time.sleep(30)')
        with subprocess.Popen([sys.executable, '-c', script, unrelated]) as independent:
            with self.assertRaisesRegex(TimeoutError, '最后进展'):
                self.check.command('stalled', [sys.executable, '-c', parent, script, marker],
                                   progress_files=[marker], idle_seconds=2, total_seconds=15)
            independent.wait(timeout=15)
        self.assertTrue(self.check.records[0]['timed_out'])
        self.assertEqual(self.check.records[0]['timeout_reason'], 'idle')
        self.assertIn('child started', Path(self.check.records[0]['log']).read_text())
        self.assertIn('diagnostic retained', Path(self.check.records[0]['stderr_log']).read_text())
        self.assertEqual(unrelated.read_text(), 'completed')
        self.assertFalse(marker.exists())


class PortableCMakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ecra portable tests ')
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name).resolve()
        self.root = home/'source'
        self.root.mkdir()
        # These ownership/cache tests stub only the default native build;
        # native arguments bypass File API discovery.
        self.settings = dict(output=dict(location='custom', custom_dir=str(home/'data')),
                             cmake=dict(location='workspace',build_dir='build/ecra',generator='MinGW Makefiles',
                                        build=True,build_args=['--','all']))
        workspace = WorkspaceResolver.resolve(self.root, self.settings).initialize()
        self.build = Path(workspace.build_root)/'ecra'
        self.build.mkdir(parents=True)
        stable_build = patch('ecra.compilation.workspace_build_path', return_value=self.build)
        stable_build.start()
        self.addCleanup(stable_build.stop)

    def test_git_missing_in_declared_package_cannot_fall_back_to_path(self):
        (self.root/'portable-lock.json').write_text(json.dumps({'git_runtime_version': 'git version 2.56.1.windows.1'}))
        with patch('ecra.portable.bundle_root', return_value=self.root):
            with self.assertRaisesRegex(ValueError, '清单已声明 Git'):
                tool_path('git')
            nested = self.root/'tools/git/MinGit/cmd/git.exe'
            nested.parent.mkdir(parents=True)
            nested.touch()
            with self.assertRaisesRegex(ValueError, '解压层级错误'):
                tool_path('git')

    def test_regenerating_inventory_without_git_cannot_certify_a_full_bundle(self):
        from scripts.validate_portable import Acceptance, file_hashes
        receipt = self.root/'FILES.sha256.json'
        receipt.write_text(json.dumps(file_hashes(self.root)), 'utf-8')
        # Run the production structural gate with a matching but incomplete inventory.
        validator = Acceptance.__new__(Acceptance)
        validator.bundle, validator.work, validator.report = self.root, self.root.parent, {}
        with self.assertRaisesRegex(ValueError, 'Git 运行组件缺失'):
            validator.run()
        self.assertEqual(validator.report['result'], 'FAIL')

    def own_build(self):
        (self.build/'.ecra-build-owner').write_text(str(self.root), encoding='utf-8')

    def cache(self, **kwargs):
        (self.build/'CMakeCache.txt').write_text('\n'.join(k+':STRING='+str(v) for k,v in kwargs.items()),encoding='utf-8')

    def test_generator_mismatch_does_not_invoke_cmake_or_delete(self):
        self.own_build()
        self.cache(CMAKE_GENERATOR='Ninja')
        with patch('ecra.compilation.execute') as execute:
            with self.assertRaisesRegex(ValueError,'Generator 冲突'):
                configure_cmake(self.root,self.settings,lambda _:None,True)
            execute.assert_not_called()
        self.assertTrue((self.build/'CMakeCache.txt').is_file())

    @unittest.skipUnless(os.name == 'nt', 'Windows ASCII path aliases')
    def test_ascii_bundle_with_chinese_workspace_descendants_has_ascii_build_path(self):
        import ecra.portable as portable
        project = self.root/'workspace/projects/中文工程'
        project.mkdir(parents=True)
        deeper = project/'第二层'
        deeper.mkdir()
        with patch.dict(portable._BUILD_ALIASES, {}, clear=True), \
             patch('ecra.portable.bundle_root', return_value=self.root), \
             patch('ecra.portable._short_path', side_effect=lambda p: str(p)):
            first = Path(build_path(project))
            second = Path(build_path(deeper/'builds'/'0123456789abcdef'))
            self.assertTrue(str(first).isascii())
            self.assertTrue(str(second).isascii())
            self.assertEqual(first.resolve(), project.resolve())
            self.assertEqual(second.resolve(), (deeper/'builds'/'0123456789abcdef').resolve())

    @unittest.skipUnless(os.name == 'nt', 'Windows build junction required')
    def test_deep_ascii_build_uses_virtual_junction_even_with_native_short_name(self):
        import ecra.portable as portable
        target = self.root/('a'*70)/('b'*70)
        target.mkdir(parents=True)
        (target/'keep.txt').write_text('owned fixture')
        with patch.dict(portable._BUILD_ALIASES, {}, clear=True):
            alias = Path(build_path(target, prefer_junction=True))
            self.assertLess(len(str(alias)), 180)
            self.assertEqual(alias.resolve(), target.resolve())
            self.assertTrue(alias.lstat().st_file_attributes & __import__('stat').FILE_ATTRIBUTE_REPARSE_POINT)
            self.addCleanup(alias.rmdir)
            self.assertEqual((target/'keep.txt').read_text(), 'owned fixture')

    @unittest.skipUnless(os.name == 'nt', 'actual Windows deep TEMP junction')
    def test_deep_supervised_temp_keeps_bounded_tool_alias(self):
        import ecra.portable as portable
        target=self.root/'actual-build';target.mkdir();payload=target/'original.txt';payload.write_bytes(b'unchanged')
        before=(payload.read_bytes(),payload.stat().st_mtime_ns)
        deep=self.root/('deep-task-'*12)/('owned-'*12);deep.mkdir(parents=True)
        with patch.dict(portable._BUILD_ALIASES,{},clear=True),patch('ecra.portable._short_path',side_effect=str),patch.dict(os.environ,{'ECRA_PATH_ALIAS_ROOT':'','TEMP':str(deep)}):
            alias=Path(build_path(target,prefer_junction=True));self.addCleanup(alias.rmdir)
            self.assertLessEqual(len(str(alias)),120)
            self.assertFalse(str(alias).startswith(str(deep)))
            self.assertEqual(alias.parent, portable.default_alias_root())
            self.assertEqual(alias.resolve(),target);self.assertTrue(os.path.samefile(alias/'original.txt',payload))
            self.assertEqual(before,(payload.read_bytes(),payload.stat().st_mtime_ns))

    @unittest.skipUnless(os.name == 'nt', 'actual Windows alias boundaries')
    def test_explicit_alias_root_cannot_enter_firmware_or_use_relative_or_program_tree(self):
        import ecra.portable as portable
        target=self.root/'firmware';target.mkdir();(target/'CMakeLists.txt').write_text('project(keep)')
        values=[str(target/'aliases'),'relative-alias',str(Path(portable.__file__).parent/'aliases')]
        for value in values:
            with self.subTest(value=value),patch.dict(portable._BUILD_ALIASES,{},clear=True),patch.dict(os.environ,{'ECRA_PATH_ALIAS_ROOT':value}),patch('ecra.portable._short_path',side_effect=str):
                with self.assertRaises(ValueError):build_path(target,prefer_junction=True)
        self.assertEqual([p.name for p in target.iterdir()],['CMakeLists.txt'])

    def test_make_cache_from_another_machine_rejected(self):
        self.cache(CMAKE_GENERATOR='MinGW Makefiles',CMAKE_MAKE_PROGRAM='X:/old/mingw32-make.exe')
        with self.assertRaisesRegex(ValueError,'旧电脑路径'):
            check_cache(self.build,self.root,'MinGW Makefiles',self.root/'tools/mingw32-make.exe')

    def test_non_cached_toolchain_compiler_metadata_is_checked_before_build(self):
        self.cache(CMAKE_CACHE_MAJOR_VERSION='3',CMAKE_CACHE_MINOR_VERSION='29',CMAKE_CACHE_PATCH_VERSION='6')
        meta = self.build/'CMakeFiles/3.29.6'
        meta.mkdir(parents=True)
        (meta/'CMakeCCompiler.cmake').write_text('set(CMAKE_C_COMPILER "X:/old/arm-none-eabi-gcc.exe")\n')
        with patch('ecra.portable.bundle_root',return_value=self.root/'bundle'):
            with self.assertRaisesRegex(ValueError,'Portable 外部工具路径'):
                check_cache(self.build,self.root,'MinGW Makefiles')

    def configure_stub(self, command, **kwargs):
        if '-B' in command:
            build = Path(command[command.index('-B') + 1])
            (build/'compile_commands.json').write_text('[]')
        return subprocess.CompletedProcess(command, 0, 'ok', '')

    def test_formal_build_is_preserved_and_isolated_directory_reused(self):
        sentinel = self.build/'formal-IDE-build.txt'
        sentinel.write_text('user data')
        self.cache(CMAKE_GENERATOR='Ninja', CMAKE_C_COMPILER='X:/old/gcc.exe')
        original = {p.name: p.read_bytes() for p in self.build.iterdir()}
        self.settings['cmake']['clean_before_configure'] = True
        settings_before = copy.deepcopy(self.settings)
        isolated = self.build.with_name('ecra-ecra')
        messages = []
        with patch('ecra.compilation.execute', side_effect=self.configure_stub) as execute:
            for _ in range(2):
                stale = isolated/'stale-cache.txt'
                if isolated.exists():
                    stale.write_text('old ECRA output')
                database, steps = configure_cmake(self.root, self.settings, messages.append, True)
                self.assertEqual(database, isolated/'compile_commands.json')
                self.assertEqual([s['stage'] for s in steps], ['clean', 'configure', 'build'])
                self.assertFalse(stale.exists())
                self.assertEqual(cmake_build_directory(self.root, self.settings), isolated)
            self.assertEqual(execute.call_count, 4)
        self.assertEqual({p.name: p.read_bytes() for p in self.build.iterdir()}, original)
        self.assertEqual((isolated/'.ecra-build-owner').read_text(), str(self.root))
        self.assertEqual(self.settings, settings_before)
        self.assertTrue(any('自动使用独立构建目录' in msg for msg in messages))

    def test_wrong_owner_is_preserved_and_not_adopted_for_deletion(self):
        (self.build/'.ecra-build-owner').write_text('another project')
        self.settings['cmake']['clean_before_configure'] = True
        with patch('ecra.compilation.execute', side_effect=self.configure_stub):
            database, _ = configure_cmake(self.root, self.settings, lambda _: None, True)
        self.assertEqual((self.build/'.ecra-build-owner').read_text(), 'another project')
        self.assertEqual(database.parent, self.build.with_name('ecra-ecra'))

    def test_occupied_fallback_is_preserved_and_second_sibling_selected(self):
        (self.build/'keep.txt').write_text('original')
        collision = self.build.with_name('ecra-ecra')
        collision.mkdir()
        (collision/'keep.txt').write_text('collision')
        self.settings['cmake']['clean_before_configure'] = True
        with patch('ecra.compilation.execute', side_effect=self.configure_stub):
            database, _ = configure_cmake(self.root, self.settings, lambda _: None, True)
        self.assertEqual(database.parent, self.build.with_name('ecra-ecra-2'))
        self.assertEqual((self.build/'keep.txt').read_text(), 'original')
        self.assertEqual((collision/'keep.txt').read_text(), 'collision')

    def test_doctor_uses_same_isolated_directory_without_cleaning_or_building(self):
        (self.build/'keep.txt').write_text('original')
        self.settings['cmake']['clean_before_configure'] = True
        with patch('ecra.compilation.execute', side_effect=self.configure_stub):
            database, steps = configure_cmake(self.root, self.settings, lambda _: None, False)
        self.assertEqual([s['stage'] for s in steps], ['configure'])
        self.assertEqual(database.parent, cmake_build_directory(self.root, self.settings))
        (database.parent/'keep-doctor.txt').write_text('incremental')
        with patch('ecra.compilation.execute', side_effect=self.configure_stub):
            configure_cmake(self.root, self.settings, lambda _: None, False)
        self.assertTrue((database.parent/'keep-doctor.txt').is_file())
        self.assertEqual((self.build/'keep.txt').read_text(), 'original')

    def test_explicit_database_in_configured_tree_follows_isolated_build(self):
        (self.build/'compile_commands.json').write_text('["stale"]')
        self.settings['cmake']['clean_before_configure'] = True
        self.settings['compile_database'] = 'build/ecra/compile_commands.json'
        with patch('ecra.compilation.execute', side_effect=self.configure_stub):
            database, _ = configure_cmake(self.root, self.settings, lambda _: None, True)
        self.assertEqual(database.parent, self.build.with_name('ecra-ecra'))
        self.assertEqual(database.read_text(), '[]')
        self.assertEqual((self.build/'compile_commands.json').read_text(), '["stale"]')

    def test_isolated_configuration_failure_does_not_use_original_database(self):
        (self.build/'compile_commands.json').write_text('["stale"]')
        self.settings['cmake']['clean_before_configure'] = True
        with patch('ecra.compilation.execute', return_value=subprocess.CompletedProcess([], 1, '', 'failure')) as execute:
            with self.assertRaisesRegex(ValueError, '停止扫描'):
                configure_cmake(self.root, self.settings, lambda _: None, True)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual((self.build/'compile_commands.json').read_text(), '["stale"]')

    def test_isolation_still_rejects_mismatched_database_before_cmake(self):
        (self.build/'keep.txt').write_text('original')
        self.settings['cmake']['clean_before_configure'] = True
        self.settings['compile_database'] = 'other/compile_commands.json'
        with patch('ecra.compilation.execute') as execute:
            with self.assertRaisesRegex(ValueError, '不匹配'):
                configure_cmake(self.root, self.settings, lambda _: None, True)
            execute.assert_not_called()
        self.assertFalse(self.build.with_name('ecra-ecra').exists())
        self.assertEqual((self.build/'keep.txt').read_text(), 'original')

    @unittest.skipUnless(os.name == 'nt', 'Windows junction required')
    def test_owned_build_containing_junction_cannot_be_cleaned(self):
        source = self.root/'source'
        source.mkdir()
        sentinel = source/'keep.c'
        sentinel.write_text('user source')
        link = self.build/'linked-source'
        subprocess.run([os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/c', 'mklink', '/J',
                        str(link), str(source)], check=True, capture_output=True)
        self.addCleanup(link.rmdir)
        (self.build/'.ecra-build-owner').write_text(str(self.root))
        self.settings['cmake']['clean_before_configure'] = True
        with patch('ecra.compilation.execute') as execute:
            with self.assertRaisesRegex(ValueError, '含链接'):
                configure_cmake(self.root, self.settings, lambda _: None, True)
            execute.assert_not_called()
        self.assertEqual(sentinel.read_text(), 'user source')

    def test_constructor_evidence_uses_isolated_build_instead_of_old_map(self):
        from ecra.initialization import _startup_constructor_proof
        self.settings['cmake']['clean_before_configure'] = True
        (self.build/'firmware.map').write_text('.init_array old unrelated build')
        isolated = self.build.with_name('ecra-ecra')
        isolated.mkdir()
        (isolated/'.ecra-build-owner').write_text(str(self.root))
        (isolated/'firmware.map').write_text('.preinit_array 0x08000000 0x0\n.init_array 0x08000000 0x0\n')
        (self.root/'startup.s').write_text('Reset_Handler:\n bl __libc_init_array\n bl main\n')
        facts = dict(vector_entries=[dict(function_id='reset', slot=1, file='startup.s')],
                     functions=[dict(name='main')])
        cfg = dict(project=dict(root=str(self.root)), analysis=self.settings)
        proof = _startup_constructor_proof(facts, cfg, 'reset', 'main')
        self.assertIsNotNone(proof)
        self.assertEqual(proof['constructor_map'], str(isolated/'firmware.map'))

    def test_explicit_external_compiler_is_diagnosed_and_never_replaced(self):
        outside = self.root/'external/gcc.exe'
        outside.parent.mkdir()
        outside.touch()
        with patch('ecra.portable.bundle_root',return_value=self.root/'bundle'):
            with self.assertRaisesRegex(ValueError,'Portable 外部工具路径'):
                audit_executable(str(outside),self.root)
            result = audit_executable(str(outside),self.root,allow_external=True)
            self.assertTrue(result['external'])
            self.assertEqual(result['path'],str(outside))

    def test_isolated_build_path_retains_windows_and_excludes_host(self):
        mingw = self.root/'tools/mingw/bin'
        mingw.mkdir(parents=True, exist_ok=True)
        with patch('ecra.portable.bundle_root',return_value=self.root), patch.dict(os.environ,PATH='X:/foreign/gcc'):
            env = tool_environment()
            self.assertNotIn('foreign',env['PATH'])
            self.assertIn('System32',env['PATH'])
            self.assertTrue(any(p.is_dir() and p.samefile(mingw) for p in map(Path, env['PATH'].split(os.pathsep))))
            self.assertEqual(os.environ['PATH'],'X:/foreign/gcc') # OpenCode keeps it

    def test_unix_make_lookup_uses_isolated_search_path(self):
        mingw = self.root/'tools/mingw/bin'
        mingw.mkdir(parents=True, exist_ok=True)
        with patch('ecra.portable.bundle_root',return_value=self.root), \
             patch('ecra.portable.shutil.which',return_value=None) as which:
            self.assertEqual(tool_path('make'),'make')
            search = (Path(value) for value in which.call_args.kwargs['path'].split(os.pathsep))
            self.assertTrue(any(p.is_dir() and p.samefile(mingw) for p in search))

    @unittest.skipUnless(os.name == 'nt','Windows filesystem alias required')
    def test_unicode_make_alias_reaches_the_same_files(self):
        import stat
        source = self.root/'firmware 中文'
        source.mkdir()
        (source/'payload.txt').write_text('same file')
        with patch('ecra.portable._short_path',side_effect=str):
            alias = Path(build_path(source))
        self.assertTrue(str(alias).isascii())
        self.assertEqual(alias.resolve(),source.resolve())
        self.assertTrue(os.path.samefile(alias/'payload.txt',source/'payload.txt'))
        self.assertEqual((alias/'payload.txt').read_text(),'same file')
        if getattr(alias.lstat(),'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            self.addCleanup(alias.rmdir) # unlink only this junction; never its target

    @unittest.skipUnless(os.name == 'nt','Windows filesystem alias required')
    def test_unicode_alias_conflict_preserves_existing_data(self):
        import hashlib
        source = self.root/'conflicting 中文'
        source.mkdir()
        parent = default_alias_root()
        parent.mkdir(exist_ok=True)
        alias = parent/hashlib.sha256(str(source.resolve()).casefold().encode('utf-8')).hexdigest()[:32]
        alias.mkdir()
        marker = alias/'keep.txt'
        marker.write_text('user data')
        self.addCleanup(alias.rmdir)
        self.addCleanup(marker.unlink)
        with patch('ecra.portable._short_path',side_effect=str):
            with self.assertRaisesRegex(ValueError,'别名冲突'):
                build_path(source)
        self.assertEqual(marker.read_text(),'user data')

    def test_build_false_exports_without_build(self):
        self.own_build()
        self.settings['cmake']['build'] = False
        def invoke(command, **kwargs):
            (self.build/'compile_commands.json').write_text('[]')
            return subprocess.CompletedProcess(command,0,'configured','')
        with patch('ecra.compilation.execute',side_effect=invoke) as execute:
            _, records = configure_cmake(self.root,self.settings,lambda _:None,True)
        self.assertEqual(execute.call_count,1)
        self.assertEqual([r['stage'] for r in records],['configure'])
        self.assertEqual(records[0]['command'][records[0]['command'].index('-G')+1],'MinGW Makefiles')

    def test_portable_make_is_forced_and_postconfigure_external_compiler_rejected(self):
        self.own_build()
        make = self.root/'tools/mingw/bin/mingw32-make.exe'
        cmake = self.root/'tools/cmake/bin/cmake.exe'
        (self.root/'portable-lock.json').write_text(json.dumps(dict(version_patterns={})))
        def invoke(command, **kwargs):
            self.assertIn('-DCMAKE_MAKE_PROGRAM:FILEPATH='+str(make),command)
            self.cache(CMAKE_GENERATOR='MinGW Makefiles',CMAKE_MAKE_PROGRAM=make,
                       CMAKE_C_COMPILER='X:/old/arm-none-eabi-gcc.exe')
            (self.build/'compile_commands.json').write_text('[]')
            return subprocess.CompletedProcess(command,0,'configured','')
        with patch('ecra.compilation.bundle_root',return_value=self.root), \
             patch('ecra.portable.bundle_root',return_value=self.root), \
             patch('ecra.compilation.tool_path',side_effect=lambda name: str(cmake if name=='cmake' else make)), \
             patch('ecra.compilation.probe_tool',return_value=dict(running=True,matching=True)), \
             patch('ecra.compilation.execute',side_effect=invoke) as execute:
            with self.assertRaisesRegex(ValueError,'Portable 外部工具路径'):
                configure_cmake(self.root,self.settings,lambda _:None,True)
            self.assertEqual(execute.call_count,1)

    @unittest.skipUnless(os.name == 'nt','Windows PE fixture required')
    def test_pe_dependency_check_detects_missing_python_dll(self):
        spec = importlib.util.spec_from_file_location('portable_validator',Path(__file__).parents[1]/'scripts/validate_portable.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        # A Windows venv executable is a redirector; use the actual interpreter
        # whose missing Python DLL this fixture is intended to detect.
        shutil.copy2(getattr(sys,'_base_executable',sys.executable),self.root/'python.exe')
        machine, imports = module.pe_imports(self.root/'python.exe')
        self.assertIn(machine,(0x8664,0x14c))
        self.assertTrue(any(name.startswith('python') for name in imports))
        with self.assertRaisesRegex(ValueError,'Missing runtime DLL python'):
            module.verify_pe_dependencies(self.root)

    @unittest.skipUnless(os.name == 'nt','Windows PE manifest update required')
    def test_utf8_manifest_preserves_non_resource_code_and_attests_source(self):
        import hashlib
        import contextlib
        import io
        spec = importlib.util.spec_from_file_location('make_utf8_recipe',Path(__file__).parents[1]/'scripts/enable_make_utf8.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        target = self.root/'manifest-fixture.exe'
        shutil.copy2(sys.executable,target)
        original = target.read_bytes()
        report = self.root/'adaptation.json'
        with self.assertRaisesRegex(ValueError,'Unexpected upstream Make SHA256'):
            module.enable(target,report,'0'*64)
        self.assertEqual(target.read_bytes(),original)
        with contextlib.redirect_stdout(io.StringIO()):
            module.enable(target,report,hashlib.sha256(original).hexdigest())
        metadata = json.loads(report.read_text())
        self.assertTrue(metadata['non_resource_sections_unchanged'])
        self.assertEqual(module.sections(target.read_bytes()),module.sections(original))
        self.assertNotEqual(metadata['artifact_sha256'],metadata['source_sha256'])


@unittest.skipUnless(shutil.which('powershell') or shutil.which('pwsh'),'PowerShell required')
class PortableCacheScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ecra cache tests ')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.shell = shutil.which('powershell') or shutil.which('pwsh')
        self.repo = Path(__file__).resolve().parents[1]
        # Python inherits PowerShell Core's module search path from this test
        # host; Windows PS 5.1 needs to initialise its own standard module path.
        self.env = {k:v for k,v in os.environ.items() if k.upper() != 'PSMODULEPATH'}

    @staticmethod
    def quoted(path):
        return "'" + str(path).replace("'", "''") + "'"

    def invoke(self, code):
        import base64
        script = "$ErrorActionPreference='Stop'\n. " + self.quoted(self.repo/'scripts/portable_common.ps1') + '\n' + code
        encoded = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
        result = subprocess.run([self.shell,'-NoProfile','-NonInteractive','-EncodedCommand',encoded],
                                capture_output=True,timeout=30,env=self.env)
        self.assertEqual(result.returncode,0,result.stdout.decode(errors='replace')+result.stderr.decode(errors='replace'))

    def test_ninja_copy_uses_the_dispatch_executable_without_sibling_user_files(self):
        source = self.root / '安装 目录'
        source.mkdir()
        (source / 'ninja.exe').write_bytes(b'ninja payload')
        metadata = source / 'user-package-manager.db'
        metadata.write_bytes(b'private installation metadata')
        destination = self.root / '发布 目录'
        self.invoke('Copy-NinjaExecutable ' + self.quoted(source) + ' ' + self.quoted(destination))
        self.assertEqual([p.name for p in destination.iterdir()], ['ninja.exe'])
        self.assertEqual((destination / 'ninja.exe').read_bytes(), b'ninja payload')
        self.assertEqual(metadata.read_bytes(), b'private installation metadata')

    def test_cached_file_mutation_is_rejected(self):
        asset = self.root/'asset'
        asset.mkdir()
        (asset/'tool.txt').write_text('original')
        self.invoke('$asset=' + self.quoted(asset) + r'''
$receipt=@{files=(Get-TreeHashes $asset)}
$receipt | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $asset '.portable-receipt.json') -Encoding UTF8
Assert-TreeReceipt $asset
Set-Content -LiteralPath (Join-Path $asset 'tool.txt') -Value 'changed'
$rejected=$false
try { Assert-TreeReceipt $asset } catch { $rejected=$_.Exception.Message -like 'Cache file changed*' }
if (-not $rejected) { throw 'A changed cached file was accepted' }
''')

    def test_cleanup_cannot_escape_named_parent(self):
        parent = self.root/'output'
        parent.mkdir()
        outside = self.root/'user-data.txt'
        outside.write_text('preserve')
        self.invoke('$parent='+self.quoted(parent)+'\n$outside='+self.quoted(outside)+r'''
$rejected=$false
try { Remove-OutputChild $parent $outside } catch { $rejected=$_.Exception.Message -like 'Refusing path outside*' }
if (-not $rejected) { throw 'Unsafe cleanup was accepted' }
''')
        self.assertEqual(outside.read_text(),'preserve')

    def test_private_pack_cleanup_preserves_evidence_and_junction_target(self):
        from scripts.cleanup_portable_stage import release_duplicates
        stage = self.root/'workspace/.ecra/pk/123456789abc'
        qa = stage/'qa'
        tool = qa/'test-tool'
        tool.mkdir(parents=True)
        release = self.root/'chosen/output.zip'
        release.parent.mkdir()
        release.write_bytes(b'verified archive')
        keep = self.root/'original firmware'
        keep.mkdir()
        (keep/'user.c').write_bytes(b'int keep;')
        subprocess.run(['cmd','/d','/c','mklink','/J',str(tool/'alias'),str(keep)], check=True, capture_output=True)
        (qa/'publication.json').write_text(json.dumps(dict(zip=str(release))))
        self.assertIn(str(tool.relative_to(stage)),release_duplicates(stage,self.root))
        self.assertFalse(tool.exists())
        self.assertEqual((keep/'user.c').read_bytes(),b'int keep;')
        self.assertEqual(release.read_bytes(),b'verified archive')
        self.assertTrue((qa/'publication.json').is_file())

    def test_existing_bundle_configuration_is_not_overwritten(self):
        from scripts.publish_portable import publish, sha256
        config = self.root/'ECRA-Portable/config/semantics.yaml'
        config.parent.mkdir(parents=True)
        config.write_text('project: {root: USER_CUSTOM_PATH}\n')
        original = config.read_bytes()
        bundle = self.root/'staged'
        bundle.mkdir()
        (bundle/'entry.txt').write_bytes(b'verified release')
        manifest = bundle/'FILES.sha256.json'
        manifest.write_text(json.dumps({'entry.txt': sha256(bundle/'entry.txt')}))
        archive = self.root/'candidate.zip'
        import zipfile
        with zipfile.ZipFile(archive, 'w') as packet:
            packet.write(bundle/'entry.txt', 'ECRA-Portable/entry.txt')
        old_zip = self.root/'ECRA-Portable.zip'
        old_zip.write_bytes(archive.read_bytes())
        old_hash = sha256(old_zip)
        result = publish(bundle, self.root, archive)
        self.assertNotEqual(Path(result['zip']), old_zip)
        self.assertEqual(sha256(Path(result['zip'])), old_hash)
        before = set(self.root.iterdir())
        (bundle/'entry.txt').write_bytes(b'interrupted build')
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            publish(bundle, self.root, archive)
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertEqual(config.read_bytes(),original)
        self.assertEqual(sha256(old_zip), old_hash)

    def test_mixed_concurrent_publications_keep_each_directory_paired_with_its_zip(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Event, local
        import zipfile
        from scripts.publish_portable import publish, sha256

        output = self.root / 'shared'
        payloads = {}
        for label in ('only-zip', 'both'):
            bundle = self.root / label
            bundle.mkdir()
            identity = bundle / 'version.txt'
            identity.write_text(label)
            (bundle / 'FILES.sha256.json').write_text(json.dumps({'version.txt': sha256(identity)}))
            archive = self.root / (label + '.zip')
            with zipfile.ZipFile(archive, 'x') as candidate:
                candidate.write(identity, 'ECRA-Portable/version.txt')
            payloads[label] = bundle, archive

        both_checked = Barrier(2)
        receipt_published = Event()
        thread = local()
        lexists, rename = os.path.lexists, Path.rename

        def check_at_same_time(path):
            exists = lexists(path)
            if Path(path).name == 'ECRA-Portable.zip.receipt.json' and not thread.checked:
                thread.checked = True
                both_checked.wait(timeout=5)
            return exists

        def allow_zip_only_to_finish_first(path, target):
            if path.name == 'bundle' and target == output / 'ECRA-Portable':
                receipt_published.wait(timeout=1)
            result = rename(path, target)
            if thread.label == 'only-zip' and path.name == 'receipt.json':
                receipt_published.set()
            return result

        def issue(label):
            thread.checked, thread.label = False, label
            bundle, archive = payloads[label]
            return publish(bundle, output, archive, zip_only=label == 'only-zip')

        with patch('os.path.lexists', check_at_same_time), patch.object(Path, 'rename', allow_zip_only_to_finish_first):
            with ThreadPoolExecutor(2) as workers:
                released = dict(zip(payloads, workers.map(issue, payloads)))
        self.assertNotEqual(released['only-zip']['zip'], released['both']['zip'])
        directory = Path(released['both']['bundle'])
        self.assertEqual(directory.with_suffix('.zip'), Path(released['both']['zip']))
        self.assertEqual((directory / 'version.txt').read_text(), 'both')
        for label, result in released.items():
            with zipfile.ZipFile(result['zip']) as actual:
                self.assertEqual(actual.read('ECRA-Portable/version.txt').decode(), label)
            self.assertEqual(json.loads(Path(result['zip'] + '.receipt.json').read_text())['sha256'], sha256(Path(result['zip'])))
        self.assertFalse(list(output.glob('.*')))

    def test_failed_final_rename_leaves_no_receipt_for_a_missing_zip(self):
        from scripts.publish_portable import publish
        archive = self.root / 'candidate.zip'
        archive.write_bytes(b'private candidate')
        output = self.root / 'delivery'
        output.mkdir()
        previous = output / 'ECRA-Portable.zip'
        previous.write_bytes(b'existing release')
        rename = Path.rename

        def fail_after_receipt(path, target):
            if path.name == 'release.zip':
                raise PermissionError('injected final rename failure')
            return rename(path, target)

        with patch.object(Path, 'rename', fail_after_receipt), self.assertRaises(PermissionError):
            publish(self.root, output, archive, zip_only=True)
        self.assertEqual(list(output.iterdir()), [previous])
        self.assertEqual(previous.read_bytes(), b'existing release')


if __name__ == '__main__':
    unittest.main()
