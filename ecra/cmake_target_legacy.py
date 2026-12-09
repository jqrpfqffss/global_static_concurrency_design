"""Recover a v1 target proof while its original, verified build tree still exists."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from .cmake_auto_target import ninja_graph_evidence
from .cmake_file_api import FileAPI, TargetGraph
from .cmake_target_semantics import compile_proof, compiler_buffers, path_key
from .common import digest, read_json
from .compilation import ninja_target_rows
from .input_snapshot import content_key, read_consumed_text, record_consumed_file, runtime_environment, verify_consumed_files
from .make_target import target_entries
from .path_io import resolved_path
from .portable import read_cache, resolved_executable
from .report_package import sha256
from .workspace import no_links


def _preflight_proof(folder, prior, index, semantics, cache):
    """Recover the historical tool and Clang buffer proofs from a matching preflight."""
    path = no_links(folder/'preflight/preflight.json')
    if not path.is_file():
        return {}, {}
    receipt = read_json(path)
    if (receipt.get('passed') is not True or resolved_path(receipt['analysis_root']) != resolved_path(prior['source'])
            or resolved_path(receipt['build_root']) != resolved_path(prior['build'])):
        return {}, {}  # The current-side preflight is not proof for the baseline.
    plan = no_links(path.parent/'plan.db')
    if (receipt.get('config_sha256') != sha256(no_links(folder/'semantics.yaml'))
            or receipt.get('target_selection') != prior['selection'] or receipt.get('plan_sha256') != sha256(plan)):
        raise ValueError('旧预检查的任务配置、目标或编译计划摘要不匹配')
    step, = (s for s in receipt['cmake_steps'] if s['stage'] == 'configure')
    # Tie the companion evidence to this generation, not just the same target.
    evidence = step['consumed_inputs']
    if any(evidence.get(p, {}).get('sha256') != r['sha256'] for p, r in prior['inputs'].items()
           if Path(p) != index):
        raise ValueError('旧预检查与原 CMake 构建证据不匹配')
    tools = {resolved_path(row['path']): row['sha256'] for row in receipt['tools'] if row.get('available')}
    with closing(sqlite3.connect(plan.as_uri()+'?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        units = [json.loads(body) for body, in db.execute('SELECT body FROM units ORDER BY ordinal')]
    changes = read_json(no_links(path.parent/'diagnostics/source_changes.json'))
    before, after = changes['inputs_before'], changes['inputs_after']
    if (changes['status'] != 'VERIFIED' or changes['changes'] or before.keys() != after.keys()
            or any(row['status'] != 'OK' or row.get('unstable') or after[p].get('unstable')
                   or content_key(row) != content_key(after[p]) for p, row in before.items())):
        raise ValueError('旧预检查缺少一致的编译输入快照')
    # Preflight releases input_closure.json after sealing its byte digest. Rebuild
    # that exact compact JSON from the original plan, resolution and environment.
    capsule = dict(schema=1, units=units, dependency_sets=changes['dependency_sets'],
                   preprocessor_signatures=changes['preprocessor_signatures'], environment=runtime_environment())
    if 'frozen_view' in changes:
        capsule['frozen_view'] = changes['frozen_view']
    encoded = json.dumps(capsule, ensure_ascii=False, separators=(',', ':')).encode()
    if hashlib.sha256(encoded).hexdigest() != receipt['closure_copy']['sha256']:
        raise ValueError('旧预检查的编译闭包或工具环境摘要不匹配')
    snapshot = SimpleNamespace(root=Path(prior['source']), units={u['tu_id']: u for u in units},
                               before=before, dependencies=capsule['dependency_sets'],
                               preprocessor=capsule['preprocessor_signatures'])
    buffers = compiler_buffers(snapshot, semantics, cache)
    verify_consumed_files({p: dict(status='OK', sha256=h) for p, h in buffers['compiler_inputs'].items()})
    return tools, buffers


def migrate(root, build, prior, folder, origin):
    from .build_target_checkpoint import _signature
    old = prior['inputs']
    decision = prior['selection']
    consumed = {}
    public_cache = {}
    try:
        cache = read_cache(build, consumed_inputs=consumed, public_entries=public_cache)
        generator = cache['CMAKE_GENERATOR']
        api = FileAPI(root, build, consumed, generator)
        api.inputs()
        legacy = {p: row['sha256'] for p, row in old.items()
                  if Path(p).parent != api.reply and p != str(build/'CMakeCache.txt')}
        if prior['signature'] != digest([decision, legacy]):
            raise ValueError('旧目标签名损坏')
        graph = TargetGraph(api, decision['build_type'])
        name = decision['effective_target']
        database = build/'compile_commands.json'
        if generator == 'Ninja':
            ninja_graph_evidence(api)
            ninja = resolved_executable(cache['CMAKE_MAKE_PROGRAM'], build)
            record_consumed_file(ninja, consumed)
            if any(old.get(p, {}).get('sha256') != r['sha256'] for p, r in consumed.items()):
                raise ValueError('缺少原 Ninja 程序、清单或 File API 证据')
            rows, _, _ = ninja_target_rows(str(ninja), root, cache['CMAKE_CACHEFILE_DIR'], name, 600)
        elif generator == 'MinGW Makefiles':
            full = json.loads(read_consumed_text(no_links(database), consumed))
            rows, _ = target_entries(root, build, database, generator, name, consumed, graph=graph, rows=full)
        else:
            raise ValueError(f'无法复验旧生成器 {generator}')
        proof = compile_proof(graph, decision, rows, generator, public_cache)
        verify_consumed_files(consumed)
        extra = {}
        source = no_links(folder.parent/origin['task']) if origin else folder
        historical_tools, buffers = _preflight_proof(source, prior, api.index, proof, cache)
        for p, row in consumed.items():
            if p in old and old[p]['sha256'] == row['sha256']:
                continue
            if p not in old and path_key(resolved_path(p)) in proof['tools']:
                if historical_tools.get(resolved_path(p)) == row['sha256']:
                    extra[p] = dict(status='OK', sha256=row['sha256'])
                    continue
            raise ValueError(f'缺少匹配的原始哈希：{p}')
        record = dict(prior, inputs=dict(old, **extra), semantics=proof, signature_version=2, **buffers)
        record['signature'] = _signature(root, build, record)
        return record
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, sqlite3.Error) as exc:
        raise ValueError(f'CMake 检查点一致性校验失败：旧检查点无法证明目标 {decision["effective_target"]} '
                         f'的编译语义（{exc}）。请恢复原构建目录和原任务预检查证据，或发起新扫描') from exc
