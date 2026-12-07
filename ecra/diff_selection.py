"""Versioned selection contract shared by archive consumers (no graph work)."""
SELECTION_SCOPE = 'DIRECT_EVIDENCE_WITH_ANCESTOR_CONTAINERS_V1'
REQUIRED = frozenset({'summary_schema', 'impact_schema', 'selection_scope',
    'selected_symbol_ids', 'direct_symbol_ids', 'direct_container_ids', 'conservative_symbol_ids',
    'comparison_objects', 'conservative_objects', 'object_accounting',
    'selected_row_count', 'selected_object_count', 'selected_container_count', 'selected_impact_counts', 'selected_static_counts'})
LEGACY_NOTE = 'legacy：此归档采用旧差异选择口径；重新执行差异扫描后才能使用直接差异范围。历史证据和复核记录保留。'


def selection_status(diff, fields=None):
    if (diff.get('summary_schema') or 0) < 12 and (diff.get('impact_schema') or 0) < 2:
        return 'LEGACY'
    missing = REQUIRED - (set(diff.get('_selection_fields', diff)) if fields is None else set(fields))
    if missing:
        raise ValueError('直接差异归档数据不完整，缺少：' + ', '.join(sorted(missing)) + '；请重新差异扫描。')
    if diff['selection_scope'] != SELECTION_SCOPE:
        raise ValueError('不支持的差异 selection_scope；请重新差异扫描。')
    for key in ('selected_row_count', 'selected_object_count', 'selected_container_count'):
        if type(diff.get(key)) is not int or diff[key] < 0:
            raise ValueError('直接差异归档计数不完整：' + key)
    if diff['selected_row_count'] != diff['selected_object_count'] + diff['selected_container_count']:
        raise ValueError('直接差异归档的对象、容器与展示行计数不一致。')
    counts = diff.get('selected_impact_counts')
    if (not isinstance(counts, dict) or set(counts) != {'DEFINITE','UNCERTAIN','EXCLUDED'}
            or any(type(v) is not int or v < 0 for v in counts.values())
            or sum(counts.values()) != diff['selected_object_count']):
        raise ValueError('直接差异归档的对象影响计数不完整。')
    rows = diff.get('selected_static_counts')
    if (not isinstance(rows, dict) or any(type(v) is not int or v < 0 for v in rows.values())
            or sum(rows.values()) != diff['selected_row_count']):
        raise ValueError('直接差异归档的行级静态计数不完整。')
    lists = ('selected_symbol_ids', 'direct_symbol_ids', 'direct_container_ids', 'conservative_symbol_ids')
    if fields is None:
        if any(not isinstance(diff.get(key), list) for key in lists):
            raise ValueError('直接差异归档的选择集合不完整。')
        selected, conservative = set(diff['selected_symbol_ids']), set(diff['conservative_symbol_ids'])
        if (selected != set(diff['direct_symbol_ids']) or selected & conservative
                or len(selected) != diff['selected_row_count']
                or len(set(diff['direct_container_ids'])) != diff['selected_container_count']):
            raise ValueError('直接差异归档的选择集合重叠或计数不一致。')
    elif isinstance(fields, dict) and fields and isinstance(next(iter(fields.values())), dict):
        for key in (*lists, 'comparison_objects', 'conservative_objects', 'object_accounting'):
            if fields[key].get('kind') != 'list':
                raise ValueError('直接差异归档数据不完整：' + key + ' 必须为列表。')
        for key in ('selected_impact_counts', 'selected_static_counts'):
            if fields[key].get('kind') != 'object':
                raise ValueError('直接差异归档数据不完整：' + key + ' 必须为分类计数。')
        if fields['comparison_objects']['total'] != diff['selected_row_count']:
            raise ValueError('直接差异归档的展示行数与清单不一致。')
    return 'DIRECT'


def require_direct(diff, fields=None):
    if selection_status(diff, fields) != 'DIRECT':
        raise ValueError(LEGACY_NOTE)


def selection_notice(diff):
    if selection_status(diff) == 'LEGACY':
        return LEGACY_NOTE
    counts = diff['selected_impact_counts']
    return (f"直接差异 {diff['selected_row_count']} 条：{diff['selected_object_count']} 个对象、"
            f"{diff['selected_container_count']} 个容器。对象影响：明确 {counts['DEFINITE']}，"
            f"直接待核实 {counts['UNCERTAIN']}，可排除 {counts['EXCLUDED']}。"
            f"另有 {len(diff['conservative_symbol_ids'])} 条保守待核实记录，保留在覆盖证据中，"
            '不计入默认直接差异复核范围。底层仍保留完整分析覆盖。')
