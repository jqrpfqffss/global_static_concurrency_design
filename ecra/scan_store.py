"""Lossless, ordered SQLite evidence graph and indexed business projections.

This module does not classify evidence. Publication accepts complete facts and
reports; no field, list order, duplicate or JSON scalar type is discarded.
"""
from collections import OrderedDict
from contextlib import closing, contextmanager
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import sqlite3
import struct
import sys
import uuid

from .path_io import filesystem_path, lstat_if_present, publication_io, sqlite_uri

SCHEMA_VERSION = 3
SUPPORTED_VERSIONS = {1, 2, 3}
CONTAINER_KINDS = ('STRUCT_CONTAINER', 'STRUCT_MEMBER_CONTAINER', 'ARRAY_CONTAINER')
_SEQUENCE_CACHE_BYTES = 8 * 1024**2
_SEQUENCE_CACHE_MIN = 1024


def derived_container_sql(alias='s'):
    """Read-only legacy display proof; immutable materialization stays exact.

    A historical UNKNOWN default is not an explicit unknown verdict. Only a
    missing authoritative key and an already recorded container identity allow
    the derived display. Never normalize an explicit risk or a corrupt index.
    """
    if alias not in {'s', 'symbols'}:
        raise ValueError('Unsupported internal symbol alias')
    kinds=','.join("'"+kind+"'" for kind in CONTAINER_KINDS)
    return (f"({alias}.static_classification='UNKNOWN' AND {alias}.resource_kind IN ({kinds}) "
            f"AND NOT EXISTS(SELECT 1 FROM edges classification_fact WHERE classification_fact.parent={alias}.node "
            "AND classification_fact.key='static_classification') "
            "AND EXISTS(SELECT 1 FROM edges kind_fact JOIN nodes kind_value ON kind_value.id=kind_fact.child "
            f"WHERE kind_fact.parent={alias}.node AND kind_fact.key='resource_kind' AND kind_value.kind='str' "
            f"AND CAST(kind_value.value AS TEXT)={alias}.resource_kind))")


def symbol_columns_sql(alias='s', *, provenance=False):
    derived=derived_container_sql(alias)
    columns=[f'{alias}.{name}' for name in ('symbol_id','ordinal','node','name')]
    columns.append(f"CASE WHEN {derived} THEN 'CONTAINER' ELSE {alias}.static_classification END AS static_classification")
    columns.extend(f'{alias}.{name}' for name in ('resource_kind','definition_file','definition_line','analysis_coverage'))
    if provenance:
        columns.extend((f'{alias}.static_classification AS raw_static_classification',
                        f'{derived} AS static_classification_derived'))
    return ','.join(columns)

LEGACY_SCHEMA = """
CREATE TABLE nodes (
 id INTEGER PRIMARY KEY, hash TEXT UNIQUE, kind TEXT NOT NULL,
 value BLOB, length INTEGER NOT NULL CHECK(length>=0));
CREATE TABLE edges (
 parent INTEGER NOT NULL REFERENCES nodes(id), ordinal INTEGER NOT NULL,
 key TEXT, child INTEGER NOT NULL REFERENCES nodes(id),
 PRIMARY KEY(parent,ordinal));
CREATE INDEX edge_child ON edges(child);
CREATE TABLE roots (name TEXT PRIMARY KEY, node INTEGER NOT NULL REFERENCES nodes(id));
CREATE TABLE records (
 dataset TEXT NOT NULL, relation TEXT NOT NULL, ordinal INTEGER NOT NULL,
 node INTEGER NOT NULL REFERENCES nodes(id), symbol_id TEXT, function_id TEXT,
 source_id TEXT, target_id TEXT, PRIMARY KEY(dataset,relation,ordinal));
CREATE INDEX record_symbol ON records(dataset,relation,symbol_id,ordinal);
CREATE INDEX record_function ON records(dataset,relation,function_id,ordinal);
CREATE INDEX record_source ON records(dataset,relation,source_id,ordinal);
CREATE INDEX record_target ON records(dataset,relation,target_id,ordinal);
CREATE TABLE symbols (
 symbol_id TEXT PRIMARY KEY, ordinal INTEGER NOT NULL UNIQUE,
 node INTEGER NOT NULL REFERENCES nodes(id), name TEXT NOT NULL,
 static_classification TEXT NOT NULL, resource_kind TEXT NOT NULL,
 definition_file TEXT, definition_line INTEGER, analysis_coverage TEXT);
CREATE INDEX symbol_class ON symbols(static_classification,ordinal);
CREATE INDEX symbol_name ON symbols(name,ordinal);
CREATE TABLE projects (project_id TEXT PRIMARY KEY, node INTEGER REFERENCES nodes(id));
CREATE TABLE profiles (profile_id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(project_id));
CREATE TABLE scans (
 scan_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(project_id),
 profile_id TEXT REFERENCES profiles(profile_id), state TEXT NOT NULL,
 facts_hash TEXT NOT NULL, report_hash TEXT NOT NULL);
CREATE VIEW functions AS SELECT * FROM records WHERE dataset='facts' AND relation='functions';
CREATE VIEW accesses AS SELECT * FROM records WHERE dataset='facts' AND relation='accesses';
CREATE VIEW call_edges AS SELECT * FROM records WHERE dataset='facts' AND relation='calls';
CREATE VIEW protection_events AS SELECT * FROM records WHERE dataset='facts' AND relation='protection_events';
CREATE VIEW findings AS SELECT * FROM records WHERE dataset='report' AND relation='findings';
CREATE VIEW irq_priorities AS SELECT * FROM records WHERE dataset='facts' AND relation='irq_priority_events';
CREATE VIEW coverage_gaps AS SELECT * FROM records WHERE dataset='facts' AND relation='unknowns';
CREATE VIEW translation_units AS SELECT * FROM records WHERE dataset='facts' AND relation='translation_units';
"""

# Cluster only the two composite primary keys. Logical rows/IDs, values and
# query ordering are unchanged; NULL rows remain in records, outside the four
# selective indexes. Never apply this DDL to an existing user database.
SCHEMA = LEGACY_SCHEMA.replace(
    'PRIMARY KEY(parent,ordinal));', 'PRIMARY KEY(parent,ordinal)) WITHOUT ROWID;'
).replace(
    'PRIMARY KEY(dataset,relation,ordinal));',
    'PRIMARY KEY(dataset,relation,ordinal)) WITHOUT ROWID;'
)
for _index, _column in (('symbol', 'symbol_id'), ('function', 'function_id'),
                        ('source', 'source_id'), ('target', 'target_id')):
    SCHEMA = SCHEMA.replace(
        f'CREATE INDEX record_{_index} ON records(dataset,relation,{_column},ordinal);',
        f'CREATE INDEX record_{_index} ON records(dataset,relation,{_column},ordinal) '
        f'WHERE {_column} IS NOT NULL;'
    )


def schema_for_version(version):
    """Exact, closed format registry; bool is not an integer protocol version."""
    if type(version) is not int or version not in SUPPORTED_VERSIONS:
        raise ValueError('不支持的 scan.db schema；请使用匹配版本的 ECRA Studio')
    return LEGACY_SCHEMA if version in {1, 2} else SCHEMA


def connect_readonly(path):
    """Never execute schema-owned code or attach databases from an import."""
    conn = sqlite3.connect(sqlite_uri(path, 'ro'), uri=True)
    try:
        conn.execute('PRAGMA query_only=ON')
        conn.execute('PRAGMA trusted_schema=OFF')
        conn.execute('PRAGMA foreign_keys=ON')
        if conn.execute('PRAGMA user_version').fetchone()[0] not in SUPPORTED_VERSIONS:
            raise ValueError('不支持的 scan.db schema；请使用匹配版本的 ECRA Studio')
        conn.row_factory = sqlite3.Row
    except BaseException:
        conn.close()
        raise
    return conn


def _scalar(value):
    if value is None:
        return 'null', b''
    if type(value) is bool:
        return 'bool', b'1' if value else b'0'
    if type(value) is int:
        return 'int', str(value).encode('ascii')
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError('证据包含非有限浮点数')
        return 'float', value.hex().encode('ascii')
    if isinstance(value, str):
        return 'str', value.encode('utf-8', errors='surrogatepass')
    raise TypeError(f'证据类型不可无损编码: {type(value).__name__}')


def _decode(kind, value):
    if kind == 'null':
        return None
    if kind == 'bool':
        return value == b'1'
    if kind == 'int':
        return int(value)
    if kind == 'float':
        return float.fromhex(value.decode('ascii'))
    if kind == 'str':
        return value.decode('utf-8', errors='surrogatepass')
    raise ValueError('未知证据标量类型: ' + kind)


def _wire_value(kind, payload):
    value = _decode(kind, payload)
    result = dict(value=value)
    # JSON numbers are arbitrary precision in Python but binary64 in browsers.
    # Preserve a decimal spelling for display and a float's exact binary value;
    # never let a GUI round a large integer or erase the sign of zero.
    if kind == 'int':
        result['exact_value'] = str(value)
    elif kind == 'float':
        result.update(exact_value=repr(value), binary_value=value.hex())
    elif kind == 'str' and any(0xd800 <= ord(char) <= 0xdfff for char in value):
        result['display_json'] = json.dumps(value,ensure_ascii=True)
    return result


def _hash_start(kind, count):
    result = hashlib.sha256()
    result.update(b'ECRA_ORDERED_TYPED_V1\0' + kind.encode('ascii') + b'\0')
    result.update(struct.pack('>Q', count))
    return result


def _hash_edge(hasher, key, child_hash):
    raw = key.encode('utf-8', errors='surrogatepass') if key is not None else b''
    hasher.update(struct.pack('>Q', len(raw)))
    hasher.update(raw)
    hasher.update(bytes.fromhex(child_hash))


class GraphWriter:
    def __init__(self, connection, cache_size=8192):
        self.conn = connection
        # Bounded acceleration index, never an evidence limit.
        self.cache = OrderedDict()
        self.cache_size = cache_size
        self.scalars = OrderedDict()
        self._sequences = OrderedDict()
        self._sequence_bytes = 0
        self._roots = None

    def put_roots(self, values):
        """Serialize immutable roots with a file-backed identity memo.

        Exact built-in containers strongly retain their children. Keeping all
        roots alive therefore proves object IDs cannot be reused along those
        paths. Unknown container subclasses keep the bounded strong-reference
        cache only; computed/temporary children never enter this identity map.
        Entries are cleared before roots can be released or a new call begins.
        """
        if self._roots is not None:raise ValueError('不能嵌套发布事实根')
        self._roots=tuple(values)
        ready=False
        try:
            self.conn.execute('CREATE TEMP TABLE IF NOT EXISTS ecra_identity(object INTEGER PRIMARY KEY,node INTEGER,hash TEXT)')
            self.conn.execute('DELETE FROM ecra_identity');ready=True
            return {name:self.put(value,_stable=True) for name,value in self._roots}
        finally:
            self._roots=None
            self.cache.clear()
            self._sequences.clear()
            self._sequence_bytes = 0
            if ready:self.conn.execute('DELETE FROM ecra_identity')

    def put(self, value, *, _stable=False):
        # The engine uses tuples for immutable JSON arrays too. Match the
        # original JSON encoder's tuple -> array contract without dropping data.
        container = isinstance(value, (dict, list, tuple))
        if container:
            stable=self._roots is not None and _stable and type(value) in {dict,list,tuple}
            if stable:
                previous=self.conn.execute('SELECT node,hash FROM ecra_identity WHERE object=?',(id(value),)).fetchone()
                if previous is not None:return tuple(previous)
            previous = self.cache.get(id(value))
            if previous is not None and previous[0] is value:
                self.cache.move_to_end(id(value))
                return previous[1:]
            sequence_key = None
            # Distinct coherence records can contain equal access-ID lists
            # with hundreds of thousands of entries. Reuse only exact string
            # sequences, including order and duplicates; Python tuple-key
            # equality checks the complete content even on a hash collision.
            # Immutable roots already retain the strings. This bounded memo
            # owns only tuple references/index overhead and lives for one
            # publication, never across mutable or generated containers.
            if (stable and type(value) in {list, tuple}
                    and _SEQUENCE_CACHE_MIN <= len(value)
                    and len(value) * struct.calcsize('P') + 512 <= _SEQUENCE_CACHE_BYTES
                    and all(type(item) is str for item in value)):
                sequence_key = tuple(value)
                previous = self._sequences.get(sequence_key)
                if previous is not None:
                    self._sequences.move_to_end(sequence_key)
                    self.conn.execute('INSERT INTO ecra_identity VALUES (?,?,?)',
                                      (id(value), *previous))
                    return previous
            kind = 'object' if isinstance(value, dict) else 'list'
            count = len(value)
            hasher = _hash_start(kind, count)
            node = self.conn.execute('INSERT INTO nodes(kind,length) VALUES (?,?)', (kind, count)).lastrowid
            items = value.items() if kind == 'object' else ((None, item) for item in value)
            for ordinal, (key, item) in enumerate(items):
                if kind == 'object' and not isinstance(key, str):
                    raise TypeError('证据映射键必须是字符串')
                child, child_hash = self.put(item,_stable=stable)
                self.conn.execute('INSERT INTO edges VALUES (?,?,?,?)', (node, ordinal, key, child))
                _hash_edge(hasher, key, child_hash)
            hashed = hasher.hexdigest()
            old = self.conn.execute('SELECT id,kind,length FROM nodes WHERE hash=?', (hashed,)).fetchone()
            if old:
                if old[1:] != (kind, count) or not self._same_edges(old[0], node):
                    raise ValueError('证据 SHA-256 冲突；拒绝合并')
                self.conn.execute('DELETE FROM edges WHERE parent=?', (node,))
                self.conn.execute('DELETE FROM nodes WHERE id=?', (node,))
                node = old[0]
            else:
                self.conn.execute('UPDATE nodes SET hash=? WHERE id=?', (hashed, node))
            self.cache[id(value)] = (value, node, hashed)
            while len(self.cache) > self.cache_size:
                self.cache.popitem(last=False)
            if sequence_key is not None:
                size = sys.getsizeof(sequence_key) + 256
                while self._sequences and self._sequence_bytes + size > _SEQUENCE_CACHE_BYTES:
                    old, _ = self._sequences.popitem(last=False)
                    self._sequence_bytes -= sys.getsizeof(old) + 256
                self._sequences[sequence_key] = (node, hashed)
                self._sequence_bytes += size
            if stable:self.conn.execute('INSERT INTO ecra_identity VALUES (?,?,?)',(id(value),node,hashed))
            return node, hashed
        kind, payload = _scalar(value)
        key=(kind,payload) if len(payload)<=256 else None
        if key is not None and key in self.scalars:
            self.scalars.move_to_end(key)
            return self.scalars[key]
        hasher = _hash_start(kind, len(payload))
        hasher.update(payload)
        hashed = hasher.hexdigest()
        old = self.conn.execute('SELECT id,kind,value,length FROM nodes WHERE hash=?', (hashed,)).fetchone()
        if old:
            if old[1:] != (kind, payload, len(payload)):
                raise ValueError('证据 SHA-256 冲突；拒绝合并')
            node=old[0]
        else:
            node = self.conn.execute('INSERT INTO nodes(hash,kind,value,length) VALUES (?,?,?,?)',
                                     (hashed, kind, payload, len(payload))).lastrowid
        if key is not None:
            self.scalars[key]=(node,hashed)
            while len(self.scalars)>self.cache_size:self.scalars.popitem(last=False)
        return node, hashed

    def _same_edges(self, first, second):
        sql = 'SELECT ordinal,key,child FROM edges WHERE parent=? ORDER BY ordinal'
        return all(a == b for a, b in itertools.zip_longest(self.conn.execute(sql, (first,)),
                                                         self.conn.execute(sql, (second,))))


def _project(connection, dataset, root, *, source=None):
    # Validation may read an immutable source graph into a separate, disposable
    # projection database. Never copy the complete graph merely to check indexes.
    graph = source if source is not None else connection
    version = graph.execute('PRAGMA user_version').fetchone()[0]
    fields = graph.execute('SELECT key,child FROM edges WHERE parent=? ORDER BY ordinal', (root,))
    for relation, array in fields:
        if graph.execute('SELECT kind FROM nodes WHERE id=?', (array,)).fetchone()[0] != 'list':
            continue
        for ordinal, node in graph.execute('SELECT ordinal,child FROM edges WHERE parent=? ORDER BY ordinal', (array,)):
            if graph.execute('SELECT kind FROM nodes WHERE id=?', (node,)).fetchone()[0] != 'object':
                continue
            values = {}
            for key, kind, value in graph.execute(
                    'SELECT e.key,n.kind,n.value FROM edges e JOIN nodes n ON n.id=e.child WHERE e.parent=? '
                    "AND e.key IN ('symbol_id','function_id','caller_function_id','caller','caller_id',"
                    "'callee_function_id','callee','callee_id','qualified_name','name','static_classification',"
                    "'resource_kind','definition_file','definition_line','analysis_coverage')", (node,)):
                if kind not in {'object', 'list'}:
                    values[key] = _decode(kind, value)
            connection.execute('INSERT INTO records VALUES (?,?,?,?,?,?,?,?)',
                (dataset, relation, ordinal, node, values.get('symbol_id'), values.get('function_id'),
                 (values.get('caller_function_id') if version >= 2 else None) or values.get('caller') or values.get('caller_id'),
                 (values.get('callee_function_id') if version >= 2 else None) or values.get('callee') or values.get('callee_id')))
            if dataset == 'facts' and relation == 'variables':
                connection.execute('INSERT INTO symbols VALUES (?,?,?,?,?,?,?,?,?)',
                    (values['symbol_id'], ordinal, node, values.get('qualified_name') or values.get('name') or values['symbol_id'],
                     values.get('static_classification', 'UNKNOWN'), values.get('resource_kind', ''),
                     values.get('definition_file'), values.get('definition_line'), values.get('analysis_coverage')))


_PROJECTION_KEYS = (
    'symbol_id', 'function_id', 'caller_function_id', 'caller', 'caller_id',
    'callee_function_id', 'callee', 'callee_id',
)
_SYMBOL_KEYS = (
    'qualified_name', 'name', 'static_classification', 'resource_kind',
    'definition_file', 'definition_line', 'analysis_coverage',
)


def _projection_rows(graph, array, *, symbols=False):
    """Stream one relation without per-record queries or unused large values.

    Only the outer edge order is material to the projection. LEFT JOIN keeps
    objects with no index fields, including explicit nulls.
    """
    keys = _PROJECTION_KEYS + (_SYMBOL_KEYS if symbols else ())
    placeholders = ','.join('?' for _ in keys)
    cursor = graph.execute(
        'SELECT item.ordinal,item.child,property.key,scalar.kind,scalar.value '
        "FROM edges item JOIN nodes object ON object.id=item.child AND object.kind='object' "
        'LEFT JOIN edges property ON property.parent=item.child '
        f'AND property.key IN ({placeholders}) '
        'LEFT JOIN nodes scalar ON scalar.id=property.child '
        "AND scalar.kind NOT IN ('object','list') "
        'WHERE item.parent=? ORDER BY item.ordinal', (*keys, array))
    cursor.row_factory = None
    ordinal = node = None
    values = {}
    for current, child, key, kind, payload in cursor:
        if current != ordinal:
            if ordinal is not None:
                yield ordinal, node, values
            ordinal, node, values = current, child, {}
        if kind is not None:
            values[key] = _decode(kind, payload)
    if ordinal is not None:
        yield ordinal, node, values


def _validate_projections(conn, progress=None):
    """Compare every index row with authoritative graph edges in order.

    The old verifier rebuilt millions of rows and secondary indexes. The only
    writable database here is a tiny disposable SQLite affinity adapter. This
    retains exact binding, TEXT/INTEGER conversion and constraints for unusual
    typed index values. Normal string/null record IDs need no adapter query.
    """
    version = conn.execute('PRAGMA user_version').fetchone()[0]
    notify = progress or (lambda _: None)
    total = conn.execute('SELECT count(*) FROM records').fetchone()[0]
    processed = 0
    actual_symbols = conn.execute('SELECT * FROM symbols ORDER BY ordinal')
    actual_symbols.row_factory = None
    with closing(sqlite3.connect(':memory:')) as adapter:
        adapter.executescript('''
            CREATE TABLE record_values (
                symbol_id TEXT, function_id TEXT, source_id TEXT, target_id TEXT);
            CREATE TABLE symbols (
                symbol_id TEXT PRIMARY KEY, ordinal INTEGER NOT NULL UNIQUE,
                node INTEGER NOT NULL, name TEXT NOT NULL,
                static_classification TEXT NOT NULL, resource_kind TEXT NOT NULL,
                definition_file TEXT, definition_line INTEGER, analysis_coverage TEXT);
        ''')
        adapter.execute('PRAGMA cache_size=-1024')
        for dataset in ('facts', 'report'):
            root = conn.execute('SELECT node FROM roots WHERE name=?', (dataset,)).fetchone()[0]
            relations = conn.execute(
                'SELECT e.key,e.child FROM edges e JOIN nodes n ON n.id=e.child '
                "WHERE e.parent=? AND n.kind='list' ORDER BY e.ordinal", (root,))
            for relation, array in relations:
                actual = conn.execute(
                    'SELECT * FROM records WHERE dataset=? AND relation=? ORDER BY ordinal',
                    (dataset, relation))
                actual.row_factory = None
                symbols = dataset == 'facts' and relation == 'variables'
                for ordinal, node, values in _projection_rows(conn, array, symbols=symbols):
                    if not isinstance(relation, str):
                        raise ValueError('静态库查询投影关系身份无效')
                    identities = (values.get('symbol_id'), values.get('function_id'),
                        (values.get('caller_function_id') if version >= 2 else None)
                            or values.get('caller') or values.get('caller_id'),
                        (values.get('callee_function_id') if version >= 2 else None)
                            or values.get('callee') or values.get('callee_id'))
                    if any(value is not None and not isinstance(value, str) for value in identities):
                        adapter.execute('DELETE FROM record_values')
                        adapter.execute('INSERT INTO record_values VALUES (?,?,?,?)', identities)
                        identities = adapter.execute('SELECT * FROM record_values').fetchone()
                    rebuilt = (dataset, relation, ordinal, node, *identities)
                    if next(actual, None) != rebuilt:
                        raise ValueError('静态库查询投影与权威证据不一致: records')
                    if symbols:
                        adapter.execute('DELETE FROM symbols')
                        adapter.execute('INSERT INTO symbols VALUES (?,?,?,?,?,?,?,?,?)',
                            (values['symbol_id'], ordinal, node,
                             values.get('qualified_name') or values.get('name') or values['symbol_id'],
                             values.get('static_classification', 'UNKNOWN'), values.get('resource_kind', ''),
                             values.get('definition_file'), values.get('definition_line'),
                             values.get('analysis_coverage')))
                        if next(actual_symbols, None) != adapter.execute('SELECT * FROM symbols').fetchone():
                            raise ValueError('静态库查询投影与权威证据不一致: symbols')
                    processed += 1
                    if processed % 16384 == 0:
                        notify(dict(completed=processed, total=total, unit='records'))
                if next(actual, None) is not None:
                    raise ValueError('静态库查询投影与权威证据不一致: records')
        if processed != total:
            raise ValueError('静态库查询投影与权威证据不一致: records')
        if next(actual_symbols, None) is not None:
            raise ValueError('静态库查询投影与权威证据不一致: symbols')
    notify(dict(completed=processed, total=total, unit='records'))


def publish_scan(path, facts, report, *, scan_id, project_id, profile_id='default', provenance=None,
                 validation_state='UNVERIFIED',compact=None):
    """Publish once, never overwrite a valid archive, including on failure."""
    return _publish(path, lambda writer: writer.put_roots(
        [('facts', facts), ('report', report), ('provenance', provenance or {})]),
        scan_id=scan_id, project_id=project_id, profile_id=profile_id, validation_state=validation_state,compact=compact)


def publish_json_scan(path, facts_path, report_path, *, scan_id, project_id, profile_id='default',
                      provenance=None, provenance_path=None, validation_state='LEGACY_READ_ONLY', progress=lambda _: None):
    """Import complete legacy JSON without restoring the evidence in Python.

    The same ordered typed graph, projections and publication rules are used
    by native scans. This grants no current-source or original-engine proof.
    """
    from .streamed_evidence import read_json
    def build(writer):
        roots = {}
        for name, source in [('facts', facts_path), ('report', report_path)]:
            progress('正在转换完整旧' + ('事实' if name == 'facts' else '报告') + '；剩余量未知')
            roots[name] = read_json(source, writer)
            kind = writer.conn.execute('SELECT kind FROM nodes WHERE id=?', (roots[name][0],)).fetchone()[0]
            if kind != 'object':
                raise ValueError('旧事实/报告根必须是完整对象')
        if provenance is not None and provenance_path is not None:
            raise ValueError('迁移来源不能同时来自对象与JSON文件')
        roots['provenance'] = read_json(provenance_path, writer) if provenance_path is not None else writer.put(provenance or {})
        return roots
    return _publish(path, build, scan_id=scan_id, project_id=project_id,
        profile_id=profile_id, validation_state=validation_state)


@contextmanager
def private_database(folder):
    while True:
        temp = folder/('d' + uuid.uuid4().hex[:12] + '.tmp')
        if (lstat_if_present(temp.with_suffix('.compaction-failed')) is not None
                or any(lstat_if_present(str(temp) + suffix) for suffix in ('-journal', '-wal', '-shm'))):
            continue
        try:
            with publication_io('独占创建数据库', temp), filesystem_path(temp).open('xb'):
                pass
        except FileExistsError:
            continue
        break
    try:
        yield temp
    finally:
        with publication_io('清理数据库暂存', temp):
            filesystem_path(temp).unlink(missing_ok=True)


def _publish(path, build_roots, *, scan_id, project_id, profile_id, validation_state,compact=None):
    if validation_state not in {'UNVERIFIED', 'LEGACY_READ_ONLY', 'STATIC_VALIDATED'}:
        raise ValueError('未知静态快照有效性状态')
    path = Path(path)
    if filesystem_path(path).exists():
        raise FileExistsError(f'扫描快照已存在，拒绝覆盖: {path}')
    filesystem_path(path.parent).mkdir(parents=True, exist_ok=True)
    with private_database(path.parent) as temp:
        from .scan_diagnostics import interruptible_sqlite
        with publication_io('SQLite 写入及校验', temp, path), closing(
                sqlite3.connect(sqlite_uri(temp, 'rw'), uri=True)) as conn, interruptible_sqlite(conn):
            conn.execute('PRAGMA foreign_keys=ON')
            conn.execute('PRAGMA synchronous=FULL')
            # Bounded writer page cache: leave the ordered graph, unique
            # indexes, FULL synchronization and one publication transaction
            # intact. No setting is persisted into existing user databases.
            conn.execute('PRAGMA cache_size=-65536')
            conn.execute('PRAGMA temp_store=FILE')
            conn.executescript(SCHEMA)
            conn.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
            with conn:
                writer = GraphWriter(conn)
                roots = build_roots(writer)
                for name, (node, hashed) in roots.items():
                    conn.execute('INSERT INTO roots VALUES (?,?)', (name, node))
                _project(conn, 'facts', roots['facts'][0])
                _project(conn, 'report', roots['report'][0])
                conn.execute('INSERT INTO projects VALUES (?,?)', (project_id, roots['provenance'][0]))
                conn.execute('INSERT INTO profiles VALUES (?,?)', (profile_id, project_id))
                conn.execute('INSERT INTO scans VALUES (?,?,?,?,?,?)',
                    (scan_id, project_id, profile_id, validation_state, roots['facts'][1], roots['report'][1]))
            # The authority is fully committed here. Only the ensuing complete
            # checks keep the same connection-local cache; writer sync and
            # transaction policy above are unchanged.
            conn.execute('PRAGMA cache_size=-65536')
            if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or list(conn.execute('PRAGMA foreign_key_check')):
                raise ValueError('scan.db 完整性/引用校验失败')
        if compact is not None:
            try:
                compact(temp)
            except BaseException:
                # This private new authority is not referenced or published.
                # Preserve failed compaction for diagnosis; never replace an
                # older published scan or expose a partially checked file.
                os.link(filesystem_path(temp), filesystem_path(temp.with_suffix('.compaction-failed')))
                raise
        # NTFS/ext4 hard-link publication is atomic and exclusive. A crash
        # cannot expose an empty claim file or overwrite an older archive.
        with publication_io('独占发布数据库', temp, path):
            os.link(filesystem_path(temp), filesystem_path(path))
    return roots


def _validate_nodes(conn, *, node_range=None, progress=None):
    """Hash every node/edge in two ordered streams on the caller's snapshot.

    The key set is acceleration only: larger objects use the complete original
    SQL duplicate check. Large strings never enter the metadata row payload.
    """
    from functools import lru_cache
    @lru_cache(maxsize=8192)
    def encoded_edge(key, child_hash):
        raw = key.encode('utf-8', errors='surrogatepass') if key is not None else b''
        return struct.pack('>Q', len(raw)) + raw + bytes.fromhex(child_hash)
    # Tuples avoid four named Row lookups for every edge (hundreds of millions
    # in large scans). The bounded cache only reuses the exact encoded bytes;
    # every edge, including repeated references, still contributes to its hash.
    edge_cursor=conn.cursor();edge_cursor.row_factory=None
    parameters=() if node_range is None else node_range
    edge_where='' if node_range is None else ' WHERE e.parent BETWEEN ? AND ?'
    node_where='' if node_range is None else ' WHERE id BETWEEN ? AND ?'
    edges=iter(edge_cursor.execute('SELECT e.parent,e.ordinal,e.key,n.hash FROM edges e '
                            'LEFT JOIN nodes n ON n.id=e.child'+edge_where+' ORDER BY e.parent,e.ordinal',parameters))
    edge=next(edges,None)
    nodes=conn.execute('SELECT id,hash,kind,length,typeof(value) AS payload_type,'
        'length(value) AS payload_bytes,CASE WHEN typeof(value)=\'blob\' '
        'AND typeof(length)=\'integer\' AND length BETWEEN 0 AND 4096 '
        'AND length(value)<=4096 THEN value ELSE NULL END AS small_payload FROM nodes'+node_where+' ORDER BY id',parameters)
    completed=0
    for node in nodes:
        kind=node['kind'];length=node['length'];ident=node['id']
        if kind not in {'object','list','null','bool','int','float','str'}:
            raise ValueError('未知证据编码类型')
        if type(length) is not int or length<0:
            raise ValueError('证据长度类型损坏')
        if edge is not None and edge[0]<ident:
            raise ValueError('证据边的父节点缺失')
        hasher=_hash_start(kind,length)
        if kind in {'object','list'}:
            if node['payload_type']!='null':
                raise ValueError('容器证据包含未编码的标量数据')
            count=0;keys=set() if kind=='object' else None;sql_keys=False
            while edge is not None and edge[0]==ident:
                if edge[1]!=count:
                    raise ValueError('证据数组顺序/完整性损坏')
                key=edge[2]
                if (kind=='list')!=(key is None) or (kind=='object' and not isinstance(key,str)):
                    raise ValueError('证据容器键类型损坏')
                if edge[3] is None:raise ValueError('证据边的子节点缺失')
                if not isinstance(edge[3],str):raise ValueError('证据边的哈希编码类型损坏')
                if (key is None or len(key)<=1024) and len(edge[3])<=128:
                    hasher.update(encoded_edge(key,edge[3]))
                else:
                    _hash_edge(hasher,key,edge[3])
                if keys is not None:
                    if key in keys:raise ValueError('证据映射键重复')
                    if len(keys)<4096:keys.add(key)
                    else:keys=None;sql_keys=True
                count+=1;edge=next(edges,None)
            if count!=length:raise ValueError('证据段缺失')
            if sql_keys and conn.execute('SELECT 1 FROM edges WHERE parent=? GROUP BY key HAVING count(*)>1 LIMIT 1',(ident,)).fetchone():
                raise ValueError('证据映射键重复')
        else:
            if node['payload_type']!='blob' or node['payload_bytes']!=length:
                raise ValueError('证据标量字节长度/编码类型损坏，拒绝不完整哈希范围')
            if edge is not None and edge[0]==ident:
                raise ValueError('标量证据包含非法容器边')
            if kind!='str' or length<=4096:
                payload=node['small_payload'] if length<=4096 else conn.execute('SELECT value FROM nodes WHERE id=?',(ident,)).fetchone()[0]
                hasher.update(payload)
                if kind=='str':_decode(kind,payload)
                elif _scalar(_decode(kind,payload))!=(kind,payload):
                    raise ValueError('非规范化的证据标量编码')
            else:
                import codecs
                decoder=codecs.getincrementaldecoder('utf-8')(errors='surrogatepass')
                for offset in range(0,length,1024**2):
                    part=conn.execute('SELECT substr(value,?,?) FROM nodes WHERE id=?',(offset+1,1024**2,ident)).fetchone()[0]
                    if len(part)!=min(1024**2,length-offset):raise ValueError('证据标量字节长度损坏')
                    hasher.update(part);decoder.decode(part,final=offset+len(part)==length)
        if hasher.hexdigest()!=node['hash']:raise ValueError('证据哈希校验失败')
        completed+=1
        if progress is not None and completed%8192==0:
            progress(dict(completed=completed))
    if edge is not None:raise ValueError('证据边的父节点缺失')
    if progress is not None:progress(dict(completed=completed))


def _validate_integrity(conn):
    if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
        raise ValueError('静态库损坏或证据引用缺失')


def _validate_foreign_keys(conn):
    if conn.execute('PRAGMA foreign_key_check').fetchone() is not None:
        raise ValueError('静态库损坏或证据引用缺失')


def _validate_identity(conn):
    scan = conn.execute('SELECT * FROM scans').fetchone()
    if scan is None or conn.execute('SELECT count(*) FROM scans').fetchone()[0] != 1:
        raise ValueError('静态库扫描身份缺失/不唯一')
    for name in ('facts', 'report'):
        root = conn.execute('SELECT n.hash FROM roots r JOIN nodes n ON r.node=n.id WHERE r.name=?', (name,)).fetchone()
        if root is None or root[0] != scan[name + '_hash']:
            raise ValueError('静态库权威根与扫描摘要不一致')
    return dict(scan)


class EvidenceProvider:
    """One read-only query protocol for UI and review evidence navigation."""
    def __init__(self, path):
        self.path = Path(path)

    def metadata(self):
        """Small immutable identity query, not an integrity_check per UI page."""
        with closing(connect_readonly(self.path)) as conn:
            rows = list(conn.execute('SELECT * FROM scans'))
            if len(rows) != 1:
                raise ValueError('静态库扫描身份缺失/不唯一')
            return dict(rows[0])

    def validate(self, *, deep=False, cache_kib=524288, progress=None):
        if type(cache_kib) is not int or not 1024<=cache_kib<=524288:
            raise ValueError('完整校验页缓存须为1024–524288KiB；它不是整个进程的内存上限')
        from .scan_diagnostics import interruptible_sqlite
        from .operation_progress import sqlite_progress
        notify = progress or (lambda _: None)
        with closing(connect_readonly(self.path)) as conn, interruptible_sqlite(conn), sqlite_progress(conn, progress):
            # Session-only, demand-allocated page cache for complete checks.
            # Not a process memory cap or a limit on evidence/relationships.
            # Metadata and ordinary paged reads keep their original budget.
            conn.execute(f'PRAGMA cache_size=-{cache_kib}')
            # Keep graph hashes and rebuilt query projections on one read view.
            conn.execute('BEGIN')
            notify(dict(stage='VERIFY_DATABASE', message='校验数据库完整性与证据引用', completed=None, total=None, unit=None))
            _validate_integrity(conn)
            _validate_foreign_keys(conn)
            scan = _validate_identity(conn)
            if deep:
                notify(dict(stage='VERIFY_GRAPH', message='逐项校验完整证据哈希', completed=None, total=None, unit=None))
                _validate_nodes(conn)
                notify(dict(stage='VERIFY_PROJECTIONS', message='逐项核对变量与证据索引', completed=None, total=None, unit=None))
                _validate_projections(conn, progress=progress)
            return dict(scan)

    def load(self, name, path=()):
        """Compatibility reconstruction, intentionally explicit and unbounded.

        Global solvers still need a measured external-memory migration. UI must
        use pages; calling this method is not a low-memory claim.
        """
        with closing(connect_readonly(self.path)) as conn:
            row = conn.execute('SELECT node FROM roots WHERE name=?', (name,)).fetchone()
            if not row:
                raise KeyError(name)
            node = row[0]
            for key in path:
                column = 'ordinal' if type(key) is int else 'key'
                row = conn.execute('SELECT child FROM edges WHERE parent=? AND '+column+'=?', (node, key)).fetchone()
                if row is None:
                    raise KeyError(key)
                node = row[0]
            memo = {}
            def get(node):
                if node in memo:
                    return memo[node]
                kind, value = conn.execute('SELECT kind,value FROM nodes WHERE id=?', (node,)).fetchone()
                if kind not in {'object', 'list'}:
                    result = _decode(kind, value)
                    memo[node] = result
                    return result
                entries = conn.execute('SELECT key,child FROM edges WHERE parent=? ORDER BY ordinal', (node,))
                result = {} if kind == 'object' else []
                memo[node] = result
                for key, child in entries:
                    if kind == 'object':
                        result[key] = get(child)
                    else:
                        result.append(get(child))
                return result
            return get(node)

    def resolve(self, name, path=()):
        """Resolve an exact object key/list ordinal without loading its value."""
        with closing(connect_readonly(self.path)) as conn:
            row = conn.execute('SELECT node FROM roots WHERE name=?', (name,)).fetchone()
            if row is None:
                raise KeyError(name)
            node = row[0]
            for key in path:
                column = 'ordinal' if type(key) is int else 'key'
                row = conn.execute('SELECT child FROM edges WHERE parent=? AND '+column+'=?', (node, key)).fetchone()
                if row is None:
                    raise KeyError(key)
                node = row[0]
            return node

    @staticmethod
    def _bounds(offset, limit):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('分页要求 offset>=0，limit=1–200')

    def symbols(self, *, search='', classification='', offset=0, limit=50):
        self._bounds(offset, limit)
        terms, args = [], []
        if search:
            terms.append("(instr(name,?)>0 OR instr(coalesce(definition_file,''),?)>0 OR instr(symbol_id,?)>0)")
            args.extend([search] * 3)
        if classification:
            terms.append("CASE WHEN "+derived_container_sql('s')+" THEN 'CONTAINER' ELSE s.static_classification END=?")
            args.append(classification)
        where = ' WHERE ' + ' AND '.join(terms) if terms else ''
        with closing(connect_readonly(self.path)) as conn:
            total = conn.execute('SELECT count(*) FROM symbols s' + where, args).fetchone()[0]
            rows = [dict(row) for row in conn.execute('SELECT '+symbol_columns_sql('s',provenance=True)+' FROM symbols s' + where + ' ORDER BY ordinal LIMIT ? OFFSET ?', [*args, limit, offset])]
        return dict(total=total, offset=offset, items=rows, next_offset=offset + len(rows) if offset + len(rows) < total else None)

    def counts(self):
        with closing(connect_readonly(self.path)) as conn:
            return {row[0]: row[1] for row in conn.execute('SELECT static_classification,count(*) FROM (SELECT '+symbol_columns_sql('s')+' FROM symbols s) GROUP BY static_classification')}

    def records(self, relation, *, dataset='facts', symbol_id=None, function_id=None, source_id=None, target_id=None, offset=0, limit=50):
        self._bounds(offset, limit)
        where, args = 'dataset=? AND relation=?', [dataset, relation]
        for key, value in [('symbol_id', symbol_id), ('function_id', function_id), ('source_id', source_id), ('target_id', target_id)]:
            if value is not None:
                where += ' AND ' + key + '=?'
                args.append(value)
        with closing(connect_readonly(self.path)) as conn:
            version=conn.execute('PRAGMA user_version').fetchone()[0]
            if version==1 and dataset=='facts' and relation=='calls':
                # V1 archives retain the engine IDs in authoritative edges,
                # although their original projection missed these two fields.
                where,args='dataset=? AND relation=?',[dataset,relation]
                for column,value in [('symbol_id',symbol_id),('function_id',function_id),('source_id',source_id),('target_id',target_id)]:
                    if value is None:
                        continue
                    if column in {'source_id','target_id'}:
                        key='caller_function_id' if column=='source_id' else 'callee_function_id'
                        # A historical alias projection remains authoritative.
                        # Only absent V1 projections need the engine-field
                        # fallback; matching both would invent a second caller.
                        where+=' AND ('+column+'=? OR ('+column+' IS NULL AND node IN (SELECT e.parent FROM edges e JOIN nodes n ON n.id=e.child '
                        where+="WHERE e.key='"+key+"' AND n.kind='str' AND n.value=?)))"
                        args.extend([value,value.encode('utf-8',errors='surrogatepass')])
                    else:
                        where+=' AND '+column+'=?';args.append(value)
            total = conn.execute('SELECT count(*) FROM records WHERE ' + where, args).fetchone()[0]
            rows = [dict(row) for row in conn.execute('SELECT * FROM records WHERE ' + where + ' ORDER BY ordinal LIMIT ? OFFSET ?', [*args, limit, offset])]
            for row in rows:
                row['summary'] = {field['key']: _decode(field['kind'],field['value']) for field in conn.execute(
                    "SELECT e.key,n.kind,n.value FROM edges e JOIN nodes n ON n.id=e.child WHERE e.parent=? AND n.kind NOT IN ('object','list') AND n.length<=4096",(row['node'],))}
        return dict(total=total, offset=offset, items=rows, next_offset=offset + len(rows) if offset + len(rows) < total else None)

    def archived_source(self, file):
        """Read only archived text references, never arbitrary live files."""
        with closing(connect_readonly(self.path)) as conn:
            root=conn.execute("SELECT e.child FROM roots r JOIN edges e ON e.parent=r.node WHERE r.name='provenance' AND e.key='archived_sources'").fetchone()
            if root is None:
                return dict(available=False,file=file,reason='此归档未包含对应源码文本；原源码不可用。')
            matches=[]
            for row in conn.execute("SELECT e.child FROM edges e JOIN edges f ON f.parent=e.child AND f.key='file' JOIN nodes n ON n.id=f.child WHERE e.parent=? AND n.kind='str' AND n.value=?",(root[0],file.encode('utf-8',errors='surrogatepass'))):
                fields={field[0]:field[1] for field in conn.execute('SELECT key,child FROM edges WHERE parent=?',(row[0],))}
                if 'text' in fields:
                    matches.append(fields)
            if len(matches)!=1:
                return dict(available=False,file=file,reason='归档源码缺失或来源有歧义，不能自动选择。')
            digest_node=matches[0].get('sha256')
            raw_digest=self.node(digest_node).get('value') if digest_node else None
            return dict(available=True,file=file,text_node=matches[0]['text'],sha256=raw_digest,
                        reason='归档文本仅用于查看；精确原始字节与输入哈希仍保留在来源记录中。')

    def node(self, node_id, *, offset=0, limit=50):
        self._bounds(offset, limit)
        with closing(connect_readonly(self.path)) as conn:
            row = conn.execute("SELECT id,hash,kind,length,CASE WHEN kind='str' AND length>16384 THEN NULL ELSE value END AS value FROM nodes WHERE id=?", (node_id,)).fetchone()
            if row is None:
                raise KeyError(node_id)
            result = dict(id=row['id'], hash=row['hash'], kind=row['kind'], total=row['length'])
            if row['kind'] in {'object', 'list'}:
                items = []
                for child in conn.execute("SELECT e.ordinal,e.key,n.id,n.hash,n.kind,n.length,CASE WHEN n.kind='str' AND n.length>16384 THEN NULL ELSE n.value END AS value FROM edges e JOIN nodes n ON n.id=e.child WHERE e.parent=? ORDER BY e.ordinal LIMIT ? OFFSET ?", (node_id, limit, offset)):
                    item = dict(ordinal=child['ordinal'], key=child['key'], id=child['id'], hash=child['hash'], kind=child['kind'], total=child['length'])
                    if child['kind'] not in {'object', 'list'}:
                        # Large strings have their own explicit segment reader.
                        if child['kind'] == 'str' and child['length'] > 16384:
                            item['value'] = None
                        else:
                            item.update(_wire_value(child['kind'], child['value']))
                    items.append(item)
                result.update(items=items, offset=offset, next_offset=offset + len(items) if offset + len(items) < row['length'] else None)
            elif row['kind'] == 'str' and row['length'] > 16384:
                result.update(value=None, segmented=True)
            else:
                result.update(_wire_value(row['kind'], row['value']))
            return result

    def text(self, node_id, *, offset=0, limit=8192):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 16384:
            raise ValueError('文本分段参数无效')
        with closing(connect_readonly(self.path)) as conn:
            row = conn.execute("SELECT kind,length,hash,substr(value,?,?) AS part FROM nodes WHERE id=?", (offset+1,limit,node_id)).fetchone()
            if row is None or row['kind'] != 'str':
                raise KeyError(node_id)
            part = row['part']
            if offset>row['length']:
                raise ValueError('文本分段超出范围')
            # Cursor offsets are UTF-8 byte positions. End at a complete code
            # point; never decode the whole large string into Python memory.
            for trim in range(4):
                try:
                    value = part[:len(part)-trim] if trim else part
                    decoded = value.decode('utf-8',errors='surrogatepass')
                    break
                except UnicodeDecodeError as exc:
                    if exc.start < len(part)-3 or trim==3:
                        raise ValueError('文本游标未处于完整UTF-8字符边界') from exc
            next_offset=offset+len(value)
            if not value and next_offset<row['length']:
                raise ValueError('文本分段预算太小，无法容纳一个完整字符')
            previous=max(0,offset-limit)
            if previous:
                prefix=conn.execute('SELECT substr(value,?,4) FROM nodes WHERE id=?',(previous+1,node_id)).fetchone()[0]
                for byte in prefix:
                    if byte&0xc0 != 0x80:break
                    previous+=1
            return dict(**_wire_value('str',value), total=row['length'], offset=offset, previous_offset=previous if offset else None,
                        hash=row['hash'], offset_unit='UTF8_BYTES',
                        next_offset=next_offset if next_offset<row['length'] else None)

    def roots(self):
        with closing(connect_readonly(self.path)) as conn:
            return [dict(row) for row in conn.execute('SELECT r.name,n.id,n.hash,n.kind,n.length FROM roots r JOIN nodes n ON n.id=r.node ORDER BY r.name')]

    def fingerprint(self, symbol_id):
        with closing(connect_readonly(self.path)) as conn:
            row = conn.execute('SELECT n.hash FROM symbols s JOIN nodes n ON n.id=s.node WHERE s.symbol_id=?', (symbol_id,)).fetchone()
            if not row:
                raise KeyError(symbol_id)
            scan = conn.execute('SELECT facts_hash,report_hash FROM scans').fetchone()
            # Conservative full-scan binding: an unrelated change may require
            # rechecking, but no changed context can inherit a safe decision.
            return hashlib.sha256(('\0'.join([symbol_id, row[0], *scan])).encode()).hexdigest()
