"""Bind Studio retries to the selection made by their original CMake configure."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from .cmake_target_semantics import compile_proof, compiler_buffers, path_key, selection_key, stable_inputs
from .common import digest, read_json, write_json
from .input_snapshot import ConsumedFileChanged, verify_consumed_files
from .path_io import resolved_path
from .report_package import IDENTITY, sha256
from .workspace import no_links


_task = ContextVar('cmake_target_task', default=None)
_side = ContextVar('cmake_target_side', default='current')
protected_baseline = ContextVar('cmake_target_protected_baseline', default=False)
_NAME = 'cmake-target-checkpoint.json'
_FAIL = 'CMake 检查点一致性校验失败'


@dataclass
class _Task:
    path: Path
    config_sha256: str
    records: dict
    origin: dict | None

    def write(self, records):
        if sha256(no_links(self.path.parent/'semantics.yaml')) != self.config_sha256:
            raise ValueError(f'{_FAIL}：任务配置在扫描期间变化，请核对 semantics.yaml')
        write_json(self.path, dict(version=2, records=records, digest=digest(records),
                                   config_sha256=self.config_sha256, origin=self.origin))
        self.records = records


@contextmanager
def baseline_selection(protected):
    side = _side.set('baseline')
    mode = protected_baseline.set(protected)
    try:
        yield
    finally:
        protected_baseline.reset(mode)
        _side.reset(side)


@contextmanager
def task_selection(folder):
    """A task may reconfigure, but only after checking the original proof."""
    folder = no_links(folder)
    path = no_links(folder/_NAME)
    config = sha256(no_links(folder/'semantics.yaml'))
    origin = None
    records = {}
    recipe = folder/'retry-source.json'
    if recipe.exists():
        reference = read_json(no_links(recipe))
        source_id = reference.get('source_task') if isinstance(reference, dict) else None
        if not isinstance(source_id, str) or not IDENTITY.fullmatch(source_id) or source_id == folder.name:
            raise ValueError('恢复 CMake 目标的任务来源无效')
        previous = no_links(folder.parent/source_id)
        if not no_links(previous/'semantics.yaml').is_file():
            raise ValueError('恢复 CMake 目标的来源任务缺少原配置')
        original = no_links(previous/_NAME)
        if original.exists():
            if sha256(no_links(previous/'semantics.yaml')) != config:
                raise ValueError(f'{_FAIL}：来源任务配置变化，请核对 semantics.yaml')
            saved, records = _load(original, config)
            origin = dict(task=source_id, digest=saved['digest'])
    state = _Task(path, config, records, origin)
    if path.exists():
        saved, local = _load(path, config)
        if saved['version'] == 2 and saved.get('origin') != origin:
            raise ValueError(f'{_FAIL}：检查点的来源任务或原始摘要发生变化')
        if saved['version'] == 1 and any(local.get(k, {}).get('signature') != r['signature']
                                         for k, r in records.items()):
            raise ValueError(f'{_FAIL}：旧检查点与来源任务选择不一致')
        state.records = local
    elif records:
        state.write(records)
    token = _task.set(state)
    try:
        yield
    finally:
        _task.reset(token)


def _load(path, config):
    try:
        saved = read_json(path)
        version, records = saved['version'], saved['records']
        if (type(version) is not int or version not in {1, 2} or not isinstance(records, dict)
                or not records or set(records) - {'baseline', 'current'} or saved['digest'] != digest(records)):
            raise ValueError('版本或完整性摘要无效')
        result = {}
        for side, record in records.items():
            kind = record.get('signature_version', 1 if version == 1 else None)
            if (type(kind) is not int or kind not in {1, 2} or version == 1 and kind != 1
                    or not isinstance(record['selection'], dict) or not isinstance(record['inputs'], dict)
                    or not all(isinstance(record[k], str) for k in ('signature', 'source', 'build'))):
                raise ValueError('目标记录无效')
            if kind == 2 and (not isinstance(record.get('semantics'), dict)
                    or not {'units', 'tools', 'targets', 'generator', 'cache', 'config_files'} <= record['semantics'].keys()
                    or not isinstance(record['selection'].get('candidates'), list)):
                raise ValueError('编译语义记录无效')
            if kind == 1 and ('semantics' in record or 'reconfiguring' in record):
                raise ValueError('旧检查点的签名版本不符')
            result[side] = dict(record, signature_version=kind)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ValueError(f'{_FAIL}：检查点损坏，请恢复原检查点或发起新扫描（{path}）') from exc
    if saved.get('config_sha256') != config:
        raise ValueError(f'{_FAIL}：任务配置变化，请核对 semantics.yaml')
    return saved, result


def check_previous_selection(root, build, eligible, *, owned, configured_target):
    state = _task.get()
    prior = state.records.get(_side.get()) if state is not None else None
    if prior is None:
        return
    if not prior.get('selection', {}).get('effective_target'):
        raise ValueError('旧检查点没有已验证的 CMake 逻辑目标；请发起新扫描')
    if not eligible or prior['selection'].get('configured_target') != configured_target:
        raise ValueError(f'{_FAIL}：目标选择变化，请核对 CMake 逻辑目标及构建模式')
    if resolved_path(prior['source']) != resolved_path(root) or resolved_path(prior['build']) != resolved_path(build):
        raise ValueError(f'{_FAIL}：工程/构建目录身份已改变，请核对原任务构建路径')
    raw = prior['inputs']
    pending = prior.get('reconfiguring') and prior['signature_version'] == 2
    if pending:
        if not owned:
            raise ValueError(f'{_FAIL}：中断的冷配置缺少原构建目录所有权')
        # These generated bytes were already verified before the recorded clean.
        # Only an owned cold configure may replace that discarded generation.
        raw = {p: r for p, r in raw.items() if not resolved_path(root/p).is_relative_to(build)}
    try:
        verify_consumed_files(raw)
    except ConsumedFileChanged as exc:
        proof = prior.get('semantics', {})
        key = path_key(resolved_path(exc.path))
        kind = ''
        if key in proof.get('tools', {}):
            kind = '工具链变化，'
        elif key in proof.get('config_files', {}):
            kind = '源码配置变化，'
        raise ValueError(f'{_FAIL}：{kind}原始输入证据变化（目标 {prior["selection"]["effective_target"]}）。'
                         f'{exc}。请恢复原输入或发起新扫描') from exc
    if prior['signature_version'] == 1:
        from .cmake_target_legacy import migrate
        prior = migrate(root, build, prior, state.path.parent, state.origin)
        state.records = state.records | {_side.get(): prior}
    elif _signature(root, build, prior) != prior['signature']:
        raise ValueError(f'{_FAIL}：目标签名损坏，请恢复原检查点')
    return prior


def begin_reconfigure(prior):
    state = _task.get()
    state.write(state.records | {_side.get(): dict(prior, reconfiguring=True)})


def _signature(root, build, record):
    return digest([selection_key(record['selection']), stable_inputs(root, build, record['inputs']),
                   record['semantics']])


def _difference(old, new, root, build):
    before, after = old['semantics'], new['semantics']
    if old['selection']['effective_target'] != new['selection']['effective_target']:
        return f'目标选择变化：{old["selection"]["effective_target"]} → {new["selection"]["effective_target"]}'
    if before['tools'] != after['tools']:
        return '工具链变化，请检查实际编译器、启动器路径及其内容'
    for left, right in zip(before['units'], after['units']):
        if left[:3] != right[:3]:
            return f'编译闭包或对象归属变化：{left[0]} / {right[0]}'
        if left[3] != right[3]:
            return f'工具链变化：{left[0]}（{left[3]} → {right[3]}）'
        if left[4] != right[4]:
            return f'编译参数变化：{left[0]}，参数摘要 {left[4][:12]} → {right[4][:12]}，请检查工具链及 CMake 配置'
    if len(before['units']) != len(after['units']) or before['targets'] != after['targets']:
        return f'目标依赖或编译闭包变化（编译记录 {len(before["units"])} → {len(after["units"])}）'
    if before['config_files'] != after['config_files']:
        return '源码配置或工具链文件变化，请检查实际载入的 CMake 配置文件'
    if before['cache'] != after['cache'] or before['generator'] != after['generator']:
        return 'CMake 有效配置或生成器变化，请检查配置参数'
    if selection_key(old['selection']) != selection_key(new['selection']):
        return '目标选择依据或构建变体变化，请核对构建计划及候选目标'
    previous = stable_inputs(root, build, old['inputs'])
    current = stable_inputs(root, build, new['inputs'])
    changed = next((p for p in sorted(previous.keys() | current.keys()) if previous.get(p) != current.get(p)), '')
    return f'源码配置或原始输入变化：{changed}'


def save_selection(graph, decision, rows, generator, public_cache, *, cold_configure):
    api = graph.api
    inputs = api.consumed
    state = _task.get()
    semantics = compile_proof(graph, decision, rows, generator, public_cache) if state is not None else None
    verify_consumed_files(inputs)
    if state is None:
        return
    side = _side.get()
    record = dict(source=str(api.root), build=str(api.build), signature_version=2,
                  selection=decision, cold_configure=cold_configure, semantics=semantics,
                  inputs={p: dict(status='OK', sha256=r['sha256']) for p, r in inputs.items()})
    record['signature'] = _signature(api.root, api.build, record)
    old = state.records.get(side)
    if old:
        if old['signature'] != record['signature']:
            reason = _difference(old, record, api.root, api.build)
            raise ValueError(f'{_FAIL}（目标 {decision["effective_target"]}）：{reason}')
        if 'compiler_inputs' in old:
            record['compiler_inputs'] = old['compiler_inputs']
            record['input_resolutions'] = old['input_resolutions']
    state.write(state.records | {side: record})


def bind_compiler_inputs(compilation, snapshot):
    """Compare the real source/header buffers, including sources generated by the build."""
    state = _task.get()
    if state is None or not (compilation.get('cmake_target_selection') or {}).get('effective_target'):
        return
    side = _side.get()
    record = state.records.get(side)
    if record is None:
        return
    if (resolved_path(compilation['compile_database']).parent != resolved_path(record['build'])
            or resolved_path(snapshot.root) != resolved_path(record['source'])):
        raise ValueError(f'{_FAIL}：编译输入快照的工程或构建目录身份已改变')
    buffers = compiler_buffers(snapshot, record['semantics'], compilation.get('cmake_cache', {}))
    current = buffers['compiler_inputs']
    previous = record.get('compiler_inputs')
    if previous is None:
        state.write(state.records | {side: dict(record, **buffers)})
    elif previous != current:
        changed = next(p for p in sorted(previous.keys() | current.keys()) if previous.get(p) != current.get(p))
        raise ValueError(f'{_FAIL}（目标 {record["selection"]["effective_target"]}）：实际编译输入变化：{changed}')
    elif record['input_resolutions'] != buffers['input_resolutions']:
        raise ValueError(f'{_FAIL}（目标 {record["selection"]["effective_target"]}）：翻译单元的头文件闭包或预处理结果变化')
