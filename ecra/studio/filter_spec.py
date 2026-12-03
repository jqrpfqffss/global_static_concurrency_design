"""One validated filter vocabulary for the list, preview and Excel snapshot."""
import json

SIMPLE = {'search','classification','human_decision','handling_status','file','function','context','coverage',
          'ai_state','current_result','review_scope','diff','symbol_id','sort','order'}
MULTI = {'definition_paths','access_paths','storage','types','canonical_types','features',
         'static','human','handling','reviewers','ai_states','ai_verdicts','ai_validity'}


def validate(value):
    if not isinstance(value,dict) or set(value)-MULTI:
        raise ValueError('多选筛选规格无效')
    for key, values in value.items():
        if not isinstance(values,list) or len(values)>200 or any(not isinstance(v,str) or len(v)>2048 for v in values):
            raise ValueError('筛选项必须是最多 200 个文本值')
    return {k:list(dict.fromkeys(v)) for k,v in value.items() if v}


def query_options(spec):
    if not isinstance(spec,dict) or set(spec)-SIMPLE-{'filters'}:
        raise ValueError('查询包含未知条件')
    if any(not isinstance(v,str) for k,v in spec.items() if k!='filters'):
        raise ValueError('查询条件格式无效')
    return dict(spec,filters=validate(spec.get('filters',{})))


def clauses(spec):
    terms,args=[],[]
    def choices(expression, values):
        terms.append(expression+' IN ('+','.join('?' for _ in values)+')');args.extend(values)
    for key,values in validate(spec).items():
        if key in {'static','human','handling'}:
            choices('s.'+{'static':'static_classification','human':'human_record_decision','handling':'handling_status'}[key],values)
        elif key in {'definition_paths','access_paths'}:
            path = "replace(coalesce(s.definition_file,''),'\\','/')" if key=='definition_paths' else "replace(CAST(n.value AS TEXT),'\\','/')"
            condition=[]
            for v in values:
                v=v.replace('\\','/').rstrip('/')
                condition.append(f'({path}=? OR substr({path},1,?)=?)');args.extend([v,len(v)+1,v+'/'])
            inner=' OR '.join(condition)
            terms.append('('+inner+')' if key=='definition_paths' else
                "EXISTS(SELECT 1 FROM records a JOIN edges e ON e.parent=a.node AND e.key='file' JOIN nodes n ON n.id=e.child WHERE a.dataset='facts' AND a.relation='accesses' AND a.symbol_id=s.symbol_id AND ("+inner+'))')
        elif key in {'storage','types','canonical_types','features'}:
            attribute={'storage':'kind','types':'type','canonical_types':'canonical_type'}.get(key)
            if key=='features':
                if set(values)-{'is_pointer','is_array','is_struct','is_volatile','is_const','is_atomic'}:
                    raise ValueError('C 类型特征无效')
                terms.append("EXISTS(SELECT 1 FROM edges e JOIN nodes n ON n.id=e.child WHERE e.parent=s.node AND e.key IN ("+','.join('?' for _ in values)+") AND n.kind='bool' AND CAST(n.value AS TEXT)='1')")
                args.extend(values)
            else:
                terms.append("coalesce((SELECT CAST(n.value AS TEXT) FROM edges e JOIN nodes n ON n.id=e.child WHERE e.parent=s.node AND e.key=?),'未记录') IN ("+','.join('?' for _ in values)+')')
                args.extend([attribute,*values])
        elif key=='reviewers':
            terms.append("EXISTS(SELECT 1 FROM human.events e WHERE e.symbol_id=CASE __ECRA_SIDE__ WHEN 'baseline' THEN '@deleted:' || s.symbol_id ELSE s.symbol_id END AND NOT EXISTS(SELECT 1 FROM human.predecessors p WHERE p.parent_id=e.event_id) AND json_extract(e.payload,'$.reviewer') IN ("+','.join('?' for _ in values)+'))')
            args.extend(values)
        elif key=='ai_validity':
            conditions={
                'completed': "a.state='DONE' AND a.verdict IN ('CONFIRMED','LIKELY','REVIEWED_SAFE','FALSE_POSITIVE','NEED_MORE_CONTEXT')",
                'recheck': "a.state='STALE'",
                'incomplete': "coalesce(a.state,'PENDING') IN ('PENDING','RUNNING')",
                'failed_with_history': "a.state='TECH_FAILED' AND EXISTS(SELECT 1 FROM human.ai_events old WHERE old.finding_id=f.finding_id AND old.state='DONE')",
            }
            if set(values)-conditions.keys():raise ValueError('OpenCode 适用性筛选无效')
            terms.append("EXISTS(SELECT 1 FROM finding_labels f LEFT JOIN ai_verdicts a ON a.finding_id=f.finding_id WHERE f.symbol_id=s.symbol_id AND ("+' OR '.join(conditions[v] for v in values)+'))')
        elif key in {'ai_states','ai_verdicts'}:
            col='ai_state' if key=='ai_states' else 'verdict'
            terms.append("EXISTS(SELECT 1 FROM finding_results f WHERE f.symbol_id=s.symbol_id AND coalesce(f."+col+",'PENDING') IN ("+','.join('?' for _ in values)+'))');args.extend(values)
    return terms,args
