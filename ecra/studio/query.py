"""Shared pagination/counting rules for Studio's three independent dimensions."""
from contextlib import closing, nullcontext
from pathlib import Path

from ..scan_store import EvidenceProvider, connect_readonly
from ..diff_review import BASELINE_IDS, COMPARISON_BASELINE_IDS, DELETED_REVIEW_PREFIX, DiffReviewEvidence
from .current_results import revision

DIFF_CHANGE_LISTS = {
    'files': (['pin', 'files'], {'status', 'old_path', 'new_path', 'comment_only'}),
    'deleted': (['deleted_variables'], {'symbol_id', 'name'}),
    'baseline_only': (['baseline_only_variables'], {'symbol_id', 'name', 'impact_class', 'impact_label'}),
    'accounting': (['object_accounting'], {'object_id', 'symbol_id', 'name', 'evidence_side', 'impact_class', 'impact_label', 'container'}),
    'regional_gaps': (['regional_gaps'], {'side', 'kind', 'source_file', 'tu_id', 'parse_status', 'unidentified_objects_possible', 'note'}),
}

HUMAN_HEADS = """WITH current_heads AS (
 SELECT e.symbol_id,CASE WHEN count(*)>1 THEN 'CONFLICT'
 ELSE min(json_extract(e.payload,'$.decision')) END AS decision,
 CASE WHEN count(*)>1 THEN 'CONFLICT' ELSE min(json_extract(e.payload,'$.handling_status')) END AS handling_status
 FROM human.events e WHERE NOT EXISTS(SELECT 1 FROM human.predecessors p WHERE p.parent_id=e.event_id)
 GROUP BY e.symbol_id), heads AS (
 SELECT c.symbol_id,CASE WHEN c.decision='PENDING' AND EXISTS(
 SELECT 1 FROM human.prior_decisions p WHERE p.symbol_id=c.symbol_id)
 THEN 'RECHECK_REQUIRED' ELSE c.decision END AS decision,c.handling_status FROM current_heads c
 UNION ALL SELECT DISTINCT p.symbol_id,ecra_inherited_decision(p.symbol_id),ecra_inherited_handling(p.symbol_id) FROM human.prior_decisions p
 WHERE NOT EXISTS(SELECT 1 FROM current_heads c WHERE c.symbol_id=p.symbol_id))
"""

BASELINE_HEADS = f"""WITH nodes AS NOT MATERIALIZED (SELECT * FROM baseline.nodes),
 edges AS NOT MATERIALIZED (SELECT * FROM baseline.edges), records AS NOT MATERIALIZED (SELECT * FROM baseline.records),
 symbols AS (SELECT * FROM baseline.symbols WHERE symbol_id IN ({BASELINE_IDS})),
 heads AS (
 SELECT substr(e.symbol_id,{len(DELETED_REVIEW_PREFIX)+1}) AS symbol_id,
 CASE WHEN count(*)>1 THEN 'CONFLICT' ELSE min(json_extract(e.payload,'$.decision')) END AS decision,
 CASE WHEN count(*)>1 THEN 'CONFLICT' ELSE min(json_extract(e.payload,'$.handling_status')) END AS handling_status
 FROM human.events e WHERE e.symbol_id GLOB '{DELETED_REVIEW_PREFIX}*'
 AND NOT EXISTS(SELECT 1 FROM human.predecessors p WHERE p.parent_id=e.event_id) GROUP BY e.symbol_id)
"""


class QueryService:
    def __init__(self, scan_path, *, baseline=False):
        self.path = Path(scan_path)
        self.diff_review = DiffReviewEvidence(self.path)
        self.is_baseline = baseline
        # A surviving object's base proof is readable. Human submissions remain
        # limited to selected baseline-only objects and use the original rules.
        self.evidence = self.diff_review.require_baseline(require_deleted=False) if baseline else self.diff_review.current
        self._selection_metadata = None

    def selection_metadata(self):
        if self._selection_metadata is None:
            from ..diff_selection import selection_status
            try:
                node = self.diff_review.current.resolve('report', ['git_diff'])
            except KeyError:
                return None
            fields = {row['key']: row for row in self.diff_review.current.node(node, limit=200)['items']}
            values = {key: row.get('value') for key, row in fields.items()}
            for key in ('selected_impact_counts', 'selected_static_counts'):
                if fields.get(key, {}).get('kind') == 'object':
                    values[key] = {row['key']: row.get('value') for row in
                        self.diff_review.current.node(fields[key]['id'], limit=32)['items']}
            self._selection_metadata = dict(status=selection_status(values, fields), fields=fields, values=values)
        return self._selection_metadata

    def _attach_human(self, conn):
        from ..review_inheritance import inherited_state
        conn.execute('ATTACH DATABASE ? AS human',((self.path/'reviews.db').resolve().as_uri()+'?mode=ro',))
        conn.execute('BEGIN')
        states={}
        def state(sid):
            if sid not in states:
                rows=conn.execute('SELECT * FROM human.prior_decisions WHERE symbol_id=?',(sid,)).fetchall()
                states[sid]=inherited_state(rows,self.evidence)
            return states[sid]
        conn.create_function('ecra_inherited_decision',1,lambda sid:state(sid)['decision'])
        conn.create_function('ecra_inherited_handling',1,lambda sid:state(sid)['handling_status'])

    def symbols(self, *, reviews=None, search='', classification='', human_decision='', handling_status='',
                file='',function='',context='',coverage='',ai_state='',current_result='',review_scope='all',diff='',symbol_id='',sort='priority',order='asc',offset=0, limit=50,
                focus_symbol='',focus_side='current',filters=None,_connection=None):
        self.evidence._bounds(offset, limit)
        sorts={
            'priority':["CASE s.current_result WHEN 'CONFIRMED' THEN 0 WHEN 'LIKELY' THEN 1 WHEN 'UNKNOWN' THEN 2 ELSE 3 END"],
            'name':['s.name COLLATE BINARY'],
            'definition':["coalesce(s.definition_file,'') COLLATE BINARY",'coalesce(s.definition_line,0)'],
            'review_priority':["CASE WHEN s.requires_human_review=0 THEN 6 ELSE CASE s.human_record_decision WHEN 'PENDING' THEN 0 WHEN 'RECHECK_REQUIRED' THEN 1 "
                "WHEN 'CONFLICT' THEN 2 WHEN 'NEED_MORE_EVIDENCE' THEN 3 WHEN 'CONFIRMED_RISK' THEN 4 "
                "WHEN 'CONFIRMED_SAFE' THEN 5 ELSE 6 END END"]}
        if not isinstance(sort,str) or sort not in sorts or order not in {'asc','desc'}:
            raise ValueError('列表排序只接受风险/名称/定义位置/待办优先级和升序/降序')
        ordering=','.join(field+' '+order.upper() for field in sorts[sort])+',s.ordinal ASC,s.evidence_side'
        from .filter_spec import clauses
        terms, args = clauses(filters or {})
        if symbol_id:
            terms.append('s.symbol_id=?');args.append(symbol_id)
        if search:
            terms.append("(instr(s.name,?)>0 OR instr(coalesce(s.definition_file,''),?)>0 OR instr(s.symbol_id,?)>0)")
            args.extend([search]*3)
        if classification:
            terms.append('s.static_classification=?'); args.append(classification)
        if human_decision:
            terms.append(('s.confirmation_state' if human_decision=='PENDING' else 's.human_record_decision')+'=?');args.append(human_decision)
        if handling_status:
            terms.append("s.handling_status=?");args.append(handling_status)
        if file:
            terms.append("instr(coalesce(s.definition_file,''),?)>0");args.append(file)
        if coverage:
            terms.append('s.analysis_coverage=?');args.append(coverage)
        if function:
            terms.append("EXISTS(SELECT 1 FROM records a WHERE a.dataset='facts' AND a.relation='accesses' AND a.symbol_id=s.symbol_id AND instr(coalesce(a.function_id,''),?)>0)")
            args.append(function)
        if context:
            terms.append("EXISTS(SELECT 1 FROM records a JOIN edges c ON c.parent=a.node AND c.key='contexts' JOIN edges i ON i.parent=c.child JOIN nodes n ON n.id=i.child WHERE a.dataset='facts' AND a.relation='accesses' AND a.symbol_id=s.symbol_id AND n.kind='str' AND n.value=?)")
            args.append(context.encode('utf-8',errors='surrogatepass'))
        if current_result:
            allowed={'CONFIRMED','LIKELY','UNKNOWN','SAFE','SHARED_NO_REVIEW','CONTAINER','OUT_OF_BUILD','NON_STORAGE','INVENTORY','RISK'}
            if current_result not in allowed:raise ValueError('当前结论筛选无效')
            if current_result=='RISK':terms.append("s.current_result IN ('CONFIRMED','LIKELY')")
            else:terms.append('s.current_result=?');args.append(current_result)
        if review_scope not in {'all','pending','required'}:raise ValueError('人工待办范围无效')
        if review_scope=='pending':terms.append('s.needs_human_confirmation=1')
        elif review_scope=='required':terms.append('s.requires_human_review=1')
        if ai_state:
            if ai_state=='NOT_QUEUED':terms.append('NOT EXISTS(SELECT 1 FROM finding_results f WHERE f.symbol_id=s.symbol_id)')
            elif ai_state in {'CONFIRMED','LIKELY','REVIEWED_SAFE','FALSE_POSITIVE','NEED_MORE_CONTEXT'}:
                terms.append('EXISTS(SELECT 1 FROM finding_results f WHERE f.symbol_id=s.symbol_id AND f.verdict=?)');args.append(ai_state)
            elif ai_state in {'PENDING','DONE','TECH_FAILED','STALE','RUNNING'}:
                terms.append("EXISTS(SELECT 1 FROM finding_results f WHERE f.symbol_id=s.symbol_id AND coalesce(f.ai_state,'PENDING')=?)");args.append(ai_state)
            else:raise ValueError('OpenCode状态筛选无效')
        with (closing(connect_readonly(self.path/'scan.db')) if _connection is None else nullcontext(_connection)) as conn:
            if _connection is None:self._attach_human(conn)
            source, values = self._result_rows(conn, terms, args, diff)
            total = conn.execute('SELECT count(*) FROM ('+source+')', values).fetchone()[0]
            if focus_symbol:
                if focus_side not in {'current','baseline'}:
                    raise ValueError('保存位置的证据侧必须为当前或基准。')
                ranked = ('SELECT s.symbol_id,s.evidence_side,row_number() OVER (ORDER BY '+ordering+
                          ') - 1 AS position FROM ('+source+') s')
                row = conn.execute('SELECT position FROM ('+ranked+') WHERE symbol_id=? AND evidence_side=?',
                                   [*values,focus_symbol,focus_side]).fetchone()
                # A signed or removed object may no longer be in the filtered queue.
                offset = (row[0] // limit) * limit if row else 0
            rows = [dict(row) for row in conn.execute('SELECT s.* FROM ('+source+') s ORDER BY '+ordering+' LIMIT ? OFFSET ?',
                [*values,limit,offset])]
            applied_revision = revision(conn)
            if reviews is not None:
                baseline = None
                for row in rows:
                    sid = row['symbol_id']
                    if row['evidence_side'] == 'baseline':
                        baseline = baseline or self.diff_review.require_baseline(require_deleted=False)
                        key, fingerprint = DELETED_REVIEW_PREFIX+sid, baseline.fingerprint(sid)
                    else:
                        key, fingerprint = sid, self.evidence.fingerprint(sid)
                    row['human'] = reviews.current(key, fingerprint, _connection=conn)
        try:
            subjects = list({row['symbol_id'] for row in rows})
            contract = self.selection_metadata()
            details_scope = ('conservative' if diff=='conservative' else 'selected' if diff in {'selected','direct','changes','baseline','deleted'} else 'all') if contract and contract['status']=='DIRECT' else 'selected'
            page = self.diff_objects(symbols=subjects, limit=200, scope=details_scope)
            objects = list(page['items'])
            while page['next_offset'] is not None:
                page = self.diff_objects(symbols=subjects, limit=200, offset=page['next_offset'], scope=details_scope)
                objects.extend(page['items'])
            details = {(row['symbol_id'], row['evidence_side']): row for row in objects}
            for row in rows:
                row['diff_change'] = details.get((row['symbol_id'], row['evidence_side']))
        except KeyError:
            pass  # Ordinary and legacy scans have no comparison row contract.
        return dict(total=total,items=rows,offset=offset,sort=sort,order=order,result_revision=applied_revision,
            next_offset=offset+len(rows) if offset+len(rows)<total else None)

    def _result_rows(self, conn, terms, args, diff):
        from .current_results import projection
        if diff not in {'', 'selected', 'direct', 'conservative', 'changes', 'deleted', 'baseline', 'excluded', 'all_sides'}:
            raise ValueError('Git 差异筛选范围无效')
        contract = self.selection_metadata() if diff else None
        if diff == 'direct' and (not contract or contract['status'] != 'DIRECT'):
            from ..diff_selection import LEGACY_NOTE
            raise ValueError(LEGACY_NOTE)
        modern = bool(contract and contract['status'] == 'DIRECT')
        def rows(cte, side, filters):
            where = (' WHERE '+' AND '.join(filters)).replace('__ECRA_SIDE__', "'"+side+"'") if filters else ''
            return f"SELECT * FROM ({cte} SELECT s.*, '{side}' AS evidence_side FROM current_results s{where})"

        sources, values = [], []
        if diff not in {'deleted', 'baseline'}:
            filters, current_args = list(terms), list(args)
            if diff and diff!='all_sides':
                try:
                    key = ('conservative_symbol_ids' if diff=='conservative' else
                           'excluded_symbol_ids' if diff=='excluded' else 'selected_symbol_ids')
                    root = self.evidence.resolve('report',['git_diff',key])
                    filters.append("s.symbol_id IN (SELECT CAST(n.value AS TEXT) FROM edges e JOIN nodes n ON n.id=e.child WHERE e.parent=?)")
                    current_args.append(root)
                except KeyError as exc:
                    raise ValueError('此扫描没有 Git 差异选择证据') from exc
            sources.append(rows(projection(HUMAN_HEADS), 'current', filters))
            values.extend(current_args)
        if diff in {'changes', 'deleted', 'baseline', 'all_sides'} or modern and diff in {'selected', 'direct', 'conservative'}:
            scoped = modern and diff in {'selected', 'direct', 'changes', 'conservative', 'all_sides'}
            baseline_ids = COMPARISON_BASELINE_IDS if scoped else BASELINE_IDS
            try:
                baseline_node = (self.evidence.resolve('report', ['git_diff',
                    'object_accounting' if diff=='all_sides' else 'conservative_objects' if diff == 'conservative' else 'comparison_objects']) if scoped else
                    self.diff_review.deleted_node() if diff=='deleted' else self.diff_review.reviewable_node())
            except KeyError:
                baseline_node = None  # Legacy archives can have no baseline-only inventory.
            has_baseline_rows = False
            if baseline_node is not None:
                if conn.execute('SELECT kind FROM nodes WHERE id=?', (baseline_node,)).fetchone()[0] != 'list':
                    raise ValueError('Git 基准侧对象清单格式无效')
                has_baseline_rows = bool(conn.execute('SELECT EXISTS(SELECT 1 FROM ('+baseline_ids+'))',
                                                     (baseline_node,)).fetchone()[0])
            # Verifying a multi-GB baseline is necessary only when consuming
            # its selected objects. A current-only list must stay cheap.
            baseline = self.diff_review.baseline(require_deleted=diff=='deleted') if has_baseline_rows else None
            if scoped and has_baseline_rows and baseline is None:
                raise ValueError('直接差异归档缺少所需基准数据库；不能省略基准行或回退全量，请重新差异扫描。')
            if baseline is not None:
                if not any(row[1]=='baseline' for row in conn.execute('PRAGMA database_list')):
                    conn.execute('ATTACH DATABASE ? AS baseline', (baseline.path.as_uri()+'?mode=ro',))
                sources.append(rows(projection(BASELINE_HEADS.replace(BASELINE_IDS, baseline_ids), include_ai=False), 'baseline', terms))
                values.extend([baseline_node, *args])
        if not sources:
            sources.append(rows(projection(HUMAN_HEADS), 'current', ['0']))
        return ' UNION ALL '.join(sources), values


    def diff_summary(self):
        try:node=self.evidence.resolve('report',['git_diff'])
        except KeyError:return None
        fields={row['key']:row for row in self.evidence.node(node,limit=200)['items']}
        result=dict(node=node)
        contract = self.selection_metadata()
        from ..diff_selection import LEGACY_NOTE
        result['selection_status'] = contract['status']
        result['selection_scope'] = contract['values'].get('selection_scope') if contract['status']=='DIRECT' else 'LEGACY'
        if contract['status'] == 'LEGACY':
            result['selection_note'] = LEGACY_NOTE
        else:
            for key in ('selected_row_count', 'selected_object_count', 'selected_container_count', 'summary_schema'):
                result[key] = fields[key]['value']
            for key in ('selected_impact_counts', 'selected_static_counts'):
                result[key] = contract['values'][key]
        for key in ('publication', 'full_verification'):
            if fields.get(key, {}).get('kind') == 'object':
                result[key] = {row['key']: row.get('value') for row in
                    self.evidence.node(fields[key]['id'], limit=20)['items'] if row['kind'] not in {'object', 'list'}}
        if 'full_verification' not in result:
            result['full_verification'] = dict(state='NOT_RECORDED')
        if fields.get('comparison_objects', {}).get('kind') == 'list':
            result['comparison_object_count'] = fields['comparison_objects']['total']
        from ..diff_impact import IMPACT_SCHEMA
        result['impact_schema'] = fields.get('impact_schema', {}).get('value')
        result['impact_accounting_status'] = ('AVAILABLE' if result['impact_schema'] == IMPACT_SCHEMA else 'LEGACY_EVIDENCE')
        if fields.get('impact_counts', {}).get('kind') == 'object':
            result['impact_counts'] = {item['key']: item.get('value') for item in
                self.evidence.node(fields['impact_counts']['id'], limit=10)['items']}
        for key in ('identified_object_count', 'container_count', 'identified_objects_accounted', 'real_object_inventory_complete'):
            if key in fields:
                result[key] = fields[key].get('value')
        if 'regional_gaps' in fields:
            result['regional_gap_count'] = fields['regional_gaps']['total']
        from ..diff_risk import COMPARISON_SCHEMA
        result['comparison_schema'] = fields.get('comparison_schema', {}).get('value')
        result['risk_comparison_status'] = ('AVAILABLE' if result['comparison_schema'] == COMPARISON_SCHEMA
                                             else 'LEGACY_EVIDENCE')
        if result['risk_comparison_status'] == 'LEGACY_EVIDENCE':
            result['risk_comparison_note'] = '此归档缺少对象存在性和风险证明字段；旧变化标签不能作为新增或修复证明，请重新扫描。'
        elif fields.get('change_counts', {}).get('kind') == 'object':
            # Fixed-depth, small enum/counter records; never restore a report
            # or its potentially large impact collections for this endpoint.
            counts = {}
            for row in self.evidence.node(fields['change_counts']['id'], limit=32)['items']:
                if row['kind'] == 'object':
                    counts[row['key']] = {item['key']: item.get('value') for item in
                        self.evidence.node(row['id'], limit=64)['items']}
                else:
                    counts[row['key']] = row.get('value')
            result['change_counts'] = counts
        for key in ('fallback_level','impact_coverage','selection_basis','note'):
            if key in fields and 'value' in fields[key]:result[key]=fields[key]['value']
        if 'pin' in fields:
            pin = {row['key']: row for row in self.evidence.node(fields['pin']['id'], limit=200)['items']}
            result['pin'] = {key: pin[key]['value'] for key in ('base_ref', 'current_ref', 'head_sha', 'base_sha', 'include_uncommitted')
                             if key in pin and 'value' in pin[key]}
            if pin.get('files', {}).get('kind') == 'list':
                result['file_count'] = pin['files']['total']
        if fields.get('deleted_variables', {}).get('kind') == 'list':
            result['deleted_variable_count'] = fields['deleted_variables']['total']
            if result['deleted_variable_count']:
                result['deleted_evidence_available'] = self.diff_review.baseline() is not None
        if fields.get('baseline_only_variables', {}).get('kind') == 'list':
            result['baseline_only_variable_count'] = fields['baseline_only_variables']['total']
        if fields.get('fallback_reasons', {}).get('kind') == 'list':
            result['fallback_reasons'] = [row['value'] for row in self.evidence.node(fields['fallback_reasons']['id'], limit=20)['items']
                                          if row.get('value')]
        for key in ('selected_symbol_ids','conservative_symbol_ids','definite_symbol_ids','excluded_symbol_ids'):
            result[key+'_count']=fields[key]['total'] if key in fields else None
        return result

    def diff_changes(self, kind, *, offset=0, limit=25, impact='', risk='', event='', scope='selected'):
        if scope not in {'selected', 'direct', 'conservative', 'all'}:
            raise ValueError('Git 差异 scope 仅支持 selected / direct / conservative / all')
        if scope == 'direct':
            contract = self.selection_metadata()
            if not contract or contract['status'] != 'DIRECT':
                from ..diff_selection import LEGACY_NOTE
                raise ValueError(LEGACY_NOTE)
        if kind == 'objects':
            return self.diff_objects(offset=offset, limit=limit, impact=impact, risk=risk, event=event, scope=scope)
        if kind in {'deleted', 'baseline_only'}:
            contract = self.selection_metadata()
            if contract and contract['status'] == 'DIRECT':
                return self.diff_objects(offset=offset, limit=limit, impact=impact, risk=risk,
                    event='DELETED' if kind == 'deleted' else event, scope=scope, side='baseline')
        if kind not in DIFF_CHANGE_LISTS:
            raise ValueError('Git 差异明细仅支持变更文件、删除/基准对象、完整影响归账和区域性缺口')
        path, keys = DIFF_CHANGE_LISTS[kind]
        node = self.evidence.resolve('report', ['git_diff', *path])
        page = self.evidence.node(node, offset=offset, limit=limit)
        items = []
        for item in page['items']:
            fields = self.evidence.node(item['id'], limit=20)['items']
            values = {row['key']: row.get('display_json', row.get('value')) for row in fields if row['key'] in keys}
            items.append(dict(values, node=item['id'], ordinal=item['ordinal']))
        return dict(items=items, total=page['total'], offset=offset, next_offset=page['next_offset'])

    def diff_objects(self, *, offset=0, limit=25, impact='', risk='', event='', symbols=None, scope='selected', side=''):
        """Page compact selected rows; full proofs stay in their owning evidence nodes."""
        self.evidence._bounds(offset, limit)
        if scope not in {'selected', 'direct', 'conservative', 'all'}:
            raise ValueError('Git 差异 scope 仅支持 selected / direct / conservative / all')
        contract = self.selection_metadata()
        if scope == 'direct' and (not contract or contract['status'] != 'DIRECT'):
            from ..diff_selection import LEGACY_NOTE
            raise ValueError(LEGACY_NOTE)
        collection = {'conservative': 'conservative_objects', 'all': 'object_accounting'}.get(scope, 'comparison_objects')
        node = self.evidence.resolve('report', ['git_diff', collection])
        fields = ('symbol_id', 'name', 'evidence_side', 'impact_class', 'impact_label', 'object_event',
                  'base_classification', 'head_classification', 'risk_case', 'risk_code', 'risk_label', 'container')
        terms, args = ['r.parent=?'], [node]
        for key, value in [('impact_class', impact), ('risk_case' if risk.startswith('R0') else 'risk_code', risk), ('object_event', event), ('evidence_side', side)]:
            if value:
                terms.append('EXISTS(SELECT 1 FROM edges e JOIN nodes v ON v.id=e.child WHERE e.parent=r.child AND e.key=? AND CAST(v.value AS TEXT)=?)')
                args.extend([key, value])
        if symbols is not None:
            if not symbols:
                return dict(items=[],total=0,offset=offset,next_offset=None)
            terms.append("EXISTS(SELECT 1 FROM edges e JOIN nodes v ON v.id=e.child WHERE e.parent=r.child AND e.key='symbol_id' AND CAST(v.value AS TEXT) IN ("+','.join('?' for _ in symbols)+'))')
            args.extend(symbols)
        sql = ' FROM edges r WHERE '+' AND '.join(terms)
        with closing(connect_readonly(self.evidence.path)) as conn:
            total = conn.execute('SELECT count(*)'+sql, args).fetchone()[0]
            rows = conn.execute('SELECT r.child,r.ordinal'+sql+' ORDER BY r.ordinal LIMIT ? OFFSET ?', [*args, limit, offset]).fetchall()
        items = []
        for record, ordinal in rows:
            values = {row['key']: row.get('value') for row in self.evidence.node(record, limit=25)['items'] if row['key'] in fields}
            path_node = self.evidence.resolve('report', ['git_diff', collection, ordinal, 'impact_path'])
            path = [row['value'] for row in self.evidence.node(path_node, limit=8)['items']]
            values.update(node=record, ordinal=ordinal, impact_node=self.evidence.resolve('report', ['git_diff', *path]))
            items.append(values)
        return dict(items=items,total=total,offset=offset,next_offset=offset+len(items) if offset+len(items)<total else None)

    def current_summary(self, *, diff='', include_diff=False):
        from .current_results import summary
        with closing(connect_readonly(self.path/'scan.db')) as conn:
            self._attach_human(conn)
            source, args = self._result_rows(conn, [], [], diff)
            result = summary(conn, source, args, include_static=bool(diff))
            if include_diff:
                source, args = self._result_rows(conn, [], [], 'changes')
                result['diff_results'] = summary(conn, source, args, include_static=True)
            return result

    def human_counts(self):return self.current_summary()['human_counts']

    def result_revision(self):
        with closing(connect_readonly(self.path/'scan.db')) as conn:
            self._attach_human(conn)
            return dict(result_revision=revision(conn))

    def symbol_ai(self,symbol_id,*,offset=0,limit=20):
        import json
        from ..scan_persistence import failure_detail
        from .current_results import AI_CTE, EMPTY_AI
        self.evidence._bounds(offset,limit)
        with closing(connect_readonly(self.evidence.path)) as conn:
            self._attach_human(conn)
            cte='WITH '+(EMPTY_AI if self.is_baseline else AI_CTE)+", labels AS (SELECT CAST(n.value AS TEXT) AS finding_id,f.ordinal FROM records f JOIN edges e ON e.parent=f.node AND e.key='finding_id' JOIN nodes n ON n.id=e.child WHERE f.dataset='report' AND f.relation IN ('findings','review_safe_samples') AND f.symbol_id=? GROUP BY n.value) "
            source=' FROM labels l LEFT JOIN ai_verdicts a ON a.finding_id=l.finding_id'
            total=conn.execute(cte+'SELECT count(*)'+source,[symbol_id]).fetchone()[0]
            rows=[]
            for fid,payload in conn.execute(cte+'SELECT l.finding_id,a.payload'+source+' ORDER BY l.ordinal LIMIT ? OFFSET ?',[symbol_id,limit,offset]):
                try:
                    row = json.loads(payload) if payload else dict(finding_id=fid,state='PENDING',status=None)
                    if not isinstance(row,dict) or row.get('finding_id') != fid:
                        raise ValueError('AI 事件身份不一致')
                except ValueError as exc:
                    row = dict(finding_id=fid,state='TECH_FAILED',error=f'复核收据损坏：{exc}')
                rows.append(failure_detail(row))
            return dict(items=rows,total=total,offset=offset,result_revision=revision(conn),
                        next_offset=offset+len(rows) if offset+len(rows)<total else None)

    def symbol_functions(self, symbol_id, *, offset=0, limit=50):
        self.evidence._bounds(offset,limit)
        with closing(connect_readonly(self.evidence.path)) as conn:
            where="dataset='facts' AND relation='accesses' AND symbol_id=? AND function_id IS NOT NULL"
            total=conn.execute('SELECT count(DISTINCT function_id) FROM records WHERE '+where,(symbol_id,)).fetchone()[0]
            functions=[row[0] for row in conn.execute('SELECT function_id FROM records WHERE '+where+
                ' GROUP BY function_id ORDER BY min(ordinal) LIMIT ? OFFSET ?',(symbol_id,limit,offset))]
        items=[dict(function_id=ident,definitions=self.evidence.records('functions',function_id=ident)['items']) for ident in functions]
        return dict(items=items,total=total,offset=offset,next_offset=offset+len(items) if offset+len(items)<total else None)

    def call_neighbors(self, function_id, *, direction='upstream', offset=0, limit=50):
        if direction not in {'upstream','downstream'}:
            raise ValueError('调用方向无效')
        page=self.evidence.records('calls',offset=offset,limit=limit,
            **({'target_id':function_id} if direction=='upstream' else {'source_id':function_id}))
        for item in page['items']:
            row=item['summary']
            # The validated projection already applies the historical alias
            # precedence. V1 lacked these columns' values, so retain its
            # authoritative engine-field fallback without changing the data.
            ident=item.get('source_id' if direction=='upstream' else 'target_id') or row.get(
                'caller_function_id' if direction=='upstream' else 'callee_function_id')
            item['neighbor_id']=ident
            item['definitions']=self.evidence.records('functions',function_id=ident)['items'] if ident else []
        return dict(page,function_id=function_id,direction=direction)
