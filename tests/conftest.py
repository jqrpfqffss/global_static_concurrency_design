"""Integration fixtures use the same workspace admission as app processes."""
import os
from pathlib import Path
import tempfile

import pytest


def pytest_configure(config):
    from ecra.workspace import managed_root
    parent = managed_root()/'data-roots'
    parent.mkdir(parents=True, exist_ok=True)
    config._ecra_fixture = tempfile.TemporaryDirectory(prefix='qa-', dir=parent, ignore_cleanup_errors=True)
    if config.option.basetemp is None:
        config.option.basetemp = str(Path(config._ecra_fixture.name)/'p')


def pytest_unconfigure(config):
    if getattr(config, '_ecra_fixture', None):
        config._ecra_fixture.cleanup()


@pytest.fixture(autouse=True)
def workspace_scratch(tmp_path_factory, monkeypatch):
    from ecra import runtime_storage
    from ecra.git_diff import local_git_environment
    # Fixtures invoke Git directly to create private commits. Do not propagate
    # an IDE's network-only credential helper group into those subprocesses.
    for key in os.environ.keys() - local_git_environment(os.environ).keys():
        monkeypatch.delenv(key, raising=False)
    scratch = tmp_path_factory.mktemp('t')
    monkeypatch.setattr(tempfile, 'tempdir', str(scratch))
    monkeypatch.setattr(runtime_storage, '_process_temp', None)
    for key in runtime_storage.TEMP_KEYS:
        monkeypatch.setenv(key, str(scratch))
    monkeypatch.setenv('ECRA_DATA_ROOT', str(scratch/'data'))
    # Test reviews never use a workstation account's model settings or tokens.
    monkeypatch.setenv('XDG_CONFIG_HOME', str(scratch/'opencode-config-input'))
    monkeypatch.setenv('XDG_DATA_HOME', str(scratch/'opencode-data-input'))
    monkeypatch.delenv('OPENCODE_DB', raising=False)
    monkeypatch.setenv('PYTHONDONTWRITEBYTECODE', '1')
    if os.name != 'nt':
        yield
        return
    from ecra.portable import default_alias_root
    from ecra import windows_build_alias
    area = default_alias_root().resolve()
    with windows_build_alias._lock:
        previous = set(windows_build_alias._leases)
    yield
    # Some tests create and remove their own ECRA_PATH_ALIAS_ROOT in one
    # interpreter. Drop only handles this test acquired for those removed roots.
    import ctypes
    from ctypes import wintypes
    close_handle = ctypes.WinDLL('kernel32', use_last_error=True).CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL
    with windows_build_alias._lock:
        for parent in windows_build_alias._leases.keys() - previous:
            if area not in parent.parents:
                continue
            try:
                parent.stat()
            except FileNotFoundError:
                _, handle = windows_build_alias._leases[parent]
                if not close_handle(handle):
                    raise ctypes.WinError(ctypes.get_last_error())
                del windows_build_alias._leases[parent]
