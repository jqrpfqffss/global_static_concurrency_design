"""Streaming Excel from an immutable scan and a pinned review ledger."""
from contextlib import closing
import json
import sqlite3

from ..scan_store import connect_readonly, _decode
from ..diff_review import DELETED_REVIEW_PREFIX
from .query import QueryService
from .filter_spec import query_options

GROUPS = {
    '定位信息': [('name','变量／字段名'),('symbol_id','对象 ID'),('definition_file','定义文件'),('definition_line','定义行'),
               ('owner_function_id','所属函数'),('kind','存储类别'),('type','C 类型'),('canonical_type','规范类型'),('root_symbol_id','所属根对象')],
    '静态扫描': [('static_classification','原始静态分类'),('current_result','页面汇总结论'),('reason','静态结论摘要'),
               ('read_count','读取数量'),('write_count','写入数量'),('rmw_count','读改写数量'),('contexts','执行上下文'),
               ('nvic','抢占优先级依据'),('protections','保护依据'),('analysis_coverage','覆盖状态'),('unknowns','覆盖缺口')],
    'OpenCode': [('ai_state','运行状态'),('ai_verdict','复核判断（全部项）'),('ai_summary','判断摘要'),('ai_basis','主要依据'),
                ('ai_conditions','触发条件'),('ai_suggestions','已有建议'),('ai_time','复核时间'),('ai_applicability','适用性')],
    '人工确认': [('human_record_decision','人工结论'),('human_comment','确认说明'),('human_reviewer','确认人'),
               ('human_time','确认时间'),('handling_status','处理状态')],
    '追溯信息': [('project_id','工程'),('scan_id','扫描批次'),('source_version','源码版本'),('evidence_side','证据侧'),('result_revision','结果修订标识')],
}
FIELDS = {key:dict(id=key,label=label,group=group,description='来自已归档证据；缺少时显示“未记录”。'+
              ('页面相同的多 finding 汇总规则；不替代人工结论。' if key=='current_result' else ''))
          for group,items in GROUPS.items() for key,label in items}
DEFAULT = ['name','definition_file','definition_line','kind','type','static_classification','current_result',
           'ai_state','ai_verdict','human_record_decision','human_comment','human_reviewer','handling_status']
DETAILS = {'accesses':'访问证据','ai':'OpenCode 复核详情','human':'人工确认历史'}
LABELS = dict(GLOBAL='全局变量',FILE_STATIC='文件内 static',LOCAL_STATIC='函数内 static',current='当前侧',baseline='基准侧',
    SUSPECT='静态疑似',UNKNOWN='无法判断',SAFE_PROVEN='本构建已证明安全',SHARED_NO_REVIEW='共享但无需复核',
    CONTAINER='容器汇总',NON_STORAGE='非存储对象',OUT_OF_BUILD='未进入本构建',INVENTORY='盘点对象',
    PENDING='未复核／待确认',RUNNING='进行中',TECH_FAILED='技术失败',DONE='复核完成',STALE='历史结果过期',
    NOT_QUEUED='未列入复核',CONFIRMED='确认风险',LIKELY='疑似风险',SAFE='当前证据安全',
    REVIEWED_SAFE='OpenCode 确认条件下安全',FALSE_POSITIVE='OpenCode 确认静态误报',NEED_MORE_CONTEXT='无法判断（缺少条件）',
    CONFIRMED_RISK='人工确认有风险',CONFIRMED_SAFE='人工确认无风险',NEED_MORE_EVIDENCE='暂无法确认',
    RECHECK_REQUIRED='需重新确认',CONFLICT='并行确认冲突',TODO='待修复',FIXING='修复中',TO_VERIFY='已修改，待验证',
    CLOSED='已关闭',ACCEPTED_RISK='接受风险')


def spec(value):
    if not isinstance(value,dict) or set(value)-{'scope','query','selected','fields','details'}:
        raise ValueError('导出配置无效')
    result=dict(scope=value.get('scope','filtered'),query=query_options(value.get('query',{})),
                selected=value.get('selected',[]),fields=value.get('fields',DEFAULT),details=value.get('details',[]))
    if result['scope'] not in {'filtered','selected','all'}:
        raise ValueError('请选择当前筛选、已勾选或全部变量')
    if not isinstance(result['fields'],list) or not result['fields'] or any(not isinstance(f,str) or f not in FIELDS for f in result['fields']):
        raise ValueError('请至少选择一个有效导出字段')
    if len(set(result['fields']))!=len(result['fields']):
        raise ValueError('导出字段不能重复')
    if not isinstance(result['details'],list) or any(not isinstance(d,str) or d not in DETAILS for d in result['details']):
        raise ValueError('明细选项无效')
    if not isinstance(result['selected'],list) or len(result['selected'])>200000:
        raise ValueError('勾选对象集合无效')
    for row in result['selected']:
        if not isinstance(row,dict) or set(row)!={'symbol_id','evidence_side'} or not isinstance(row['symbol_id'],str) or row['evidence_side'] not in {'current','baseline'}:
            raise ValueError('请按对象 ID 和证据侧勾选变量')
    if result['scope']=='selected' and not result['selected']:
        raise ValueError('尚未勾选变量，请返回列表选择')
    return result


def rows(query, selection, connection=None):
    options=dict(selection['query']) if selection['scope']=='filtered' else {'diff':'all_sides' if selection['scope']=='all' or any(r['evidence_side']=='baseline' for r in selection['selected']) else ''}
    if selection['scope']=='filtered' and not options.get('diff') and query.selection_metadata():
        options['diff']='selected'
    chosen={(r['symbol_id'],r['evidence_side']) for r in selection['selected']}
    seen=set(); offset=0
    while True:
        page=query.symbols(**options,offset=offset,limit=200,_connection=connection)
        for row in page['items']:
            key=row['symbol_id'],row['evidence_side']
            if selection['scope']!='selected' or key in chosen:
                seen.add(key); yield row,page['result_revision']
        if page['next_offset'] is None:break
        offset=page['next_offset']
    if selection['scope']=='selected' and chosen-seen:
        missing=sorted(chosen-seen)
        raise ValueError('勾选对象已失效或不属于本批次；未替换为同名对象。失效项：'+json.dumps(missing,ensure_ascii=False))


def preview(path, selection):
    selection=spec(selection); count=0; examples=[]; version=None
    query=QueryService(path)
    with closing(connect_readonly(path/'scan.db')) as conn:
        query._attach_human(conn)
        for row,version in rows(query,selection,conn):
            count+=1
            if len(examples)<5:examples.append(row)
    if not count:raise ValueError('没有匹配变量，请调整筛选或勾选范围')
    return dict(count=count,examples=examples,result_revision=version,fields=selection['fields'],details=selection['details'])


def graph_value(conn,node):
    kind,value=conn.execute('SELECT kind,value FROM nodes WHERE id=?',(node,)).fetchone()
    if kind not in {'object','list'}:return _decode(kind,value)
    edges=conn.execute('SELECT key,child FROM edges WHERE parent=? ORDER BY ordinal',(node,)).fetchall()
    return ({k:graph_value(conn,n) for k,n in edges} if kind=='object' else [graph_value(conn,n) for _,n in edges])


def text(value):
    if value is None:return '未记录'
    if isinstance(value,str):return value.encode('utf-8',errors='backslashreplace').decode('utf-8')
    return json.dumps(value,ensure_ascii=False,default=str)


class Sheet:
    def __init__(self,book,name,headers,header_format,cell_format):
        self.book,self.name,self.headers,self.hf,self.cf=book,name,headers,header_format,cell_format
        self.number=0;self.count=0;self.new()
    def new(self):
        self.number+=1
        self.sheet=self.book.add_worksheet(self.name+(str(self.number) if self.number>1 else ''))
        self.sheet.freeze_panes(1,0);self.sheet.set_column(0,len(self.headers)-1,28,self.cf)
        self.sheet.write_row(0,0,self.headers,self.hf);self.row=1
    def add(self,values):
        if self.row>=1048576:self.finish();self.new()
        for column,value in enumerate(values):
            value=text(value)
            if len(value)>32767:raise ValueError('内部文本分段未完成，已阻止截断')
            self.sheet.write_string(self.row,column,value,self.cf)
        self.row+=1;self.count+=1
    def finish(self):
        self.sheet.autofilter(0,0,max(1,self.row-1),len(self.headers)-1)


def generate(path, destination, selection, receipt, scratch, progress):
    import xlsxwriter
    query=QueryService(path); binding=query.evidence.metadata()
    from ..scan_identity import query as identity_query
    identity=identity_query(query.evidence)
    book=xlsxwriter.Workbook(str(destination),dict(constant_memory=True,tmpdir=str(scratch),strings_to_formulas=False,strings_to_urls=False))
    header=book.add_format(dict(bold=True,bg_color='#DBEAFE',text_wrap=True))
    cell=book.add_format(dict(text_wrap=True,valign='top',num_format='@'))
    sheets={}
    def sheet(name,headers):
        if name not in sheets:sheets[name]=Sheet(book,name,headers,header,cell)
        return sheets[name]
    info=sheet('导出说明与汇总',['项目','内容'])
    columns=list(selection['fields'])
    for key in ('symbol_id','evidence_side'):  # stable cross-sheet association
        if key not in columns:columns.append(key)
    main=sheet('变量总览',[FIELDS[k]['label'] for k in columns])
    details={key:sheet(name,['对象 ID','证据侧','记录类型／字段','记录 ID','段落','正文']) for key,name in DETAILS.items() if key in selection['details']}
    def paragraphs(target,sid,side,kind,ident,value):
        raw=text(value)
        # Preserve every character, including paragraphs, even past Excel's cell limit.
        for index,start in enumerate(range(0,max(1,len(raw)),30000),1):
            target.add([sid,LABELS.get(side,side),kind,ident,index,raw[start:start+30000]])
    count=0;version=None
    try:
        with closing(connect_readonly(path/'scan.db')) as current, closing(sqlite3.connect((path/'reviews.db').resolve().as_uri()+'?mode=ro',uri=True)) as human:
            baseline=None
            try:
                for row,version in rows(query,selection):
                    sid,side=row['symbol_id'],row['evidence_side']
                    conn=current
                    if side=='baseline':
                        if baseline is None:baseline=connect_readonly(query.diff_review.require_baseline(require_deleted=False).path)
                        conn=baseline
                    values=dict(row,project_id=binding['project_id'],scan_id=binding['scan_id'],result_revision=version,source_version=(identity.get('diff') or {}).get('base_sha' if side=='baseline' else 'head_sha') or identity.get('recorded_git_commit'))
                    wanted=set(columns)-set(row)
                    # Read only requested fields, not the complete scan or evidence graph.
                    for key,node in conn.execute('SELECT key,child FROM edges WHERE parent=?',(row['node'],)):
                        if key in wanted:values[key]=graph_value(conn,node)
                    missing_static=[k for k in ('reason','protections','contexts','nvic','unknowns') if k in wanted and values.get(k) is None]
                    collected={k:[] for k in missing_static}
                    if missing_static:
                        for (node,) in conn.execute("SELECT node FROM records WHERE dataset='report' AND relation='findings' AND symbol_id=?",(sid,)):
                            for k,n in conn.execute('SELECT key,child FROM edges WHERE parent=?',(node,)):
                                if k in collected:collected[k].append(graph_value(conn,n))
                        values.update({k:v for k,v in collected.items() if v})
                    key=DELETED_REVIEW_PREFIX+sid if side=='baseline' else sid
                    heads=[json.loads(r[0]) for r in human.execute('SELECT e.payload FROM events e WHERE e.symbol_id=? AND NOT EXISTS(SELECT 1 FROM predecessors p WHERE p.parent_id=e.event_id)',(key,))]
                    for field,source in [('human_comment','comment'),('human_reviewer','reviewer'),('human_time','timestamp')]:
                        values[field]='\n'.join(e[source] for e in heads) or None
                    ai=[];start=0
                    subject=QueryService(path,baseline=side=='baseline')
                    while True:
                        page=subject.symbol_ai(sid,offset=start,limit=200);ai.extend(page['items'])
                        if page['next_offset'] is None:break
                        start=page['next_offset']
                    for field,keys in [('ai_state',['state']),('ai_verdict',['status']),('ai_summary',['summary','reason','error']),
                                       ('ai_basis',['reason','evidence','reasoning','basis']),('ai_conditions',['interleaving','trigger_conditions','conditions','missing_context']),
                                       ('ai_suggestions',['fix','verification','suggestions','recommendations','recommendation']),('ai_time',['timestamp','reviewed_at','finished_at'])]:
                        parts=[LABELS.get(a[k],a[k]) if field in {'ai_state','ai_verdict'} and isinstance(a[k],str) else text(a[k]) for a in ai for k in keys if a.get(k) is not None]
                        values[field]='\n'.join(dict.fromkeys(parts)) or ('未复核' if field in {'ai_state','ai_verdict'} else None)
                    historical_success = side=='current' and any(a.get('state')=='TECH_FAILED' and human.execute(
                        "SELECT 1 FROM ai_events WHERE finding_id=? AND state='DONE' LIMIT 1",(a.get('finding_id'),)).fetchone() for a in ai)
                    if historical_success:values['ai_state']+='（本次失败，但有历史成功记录；详见历史尝试）'
                    values['ai_applicability']='基准批次证据；未套用当前侧 AI' if side=='baseline' else '仅本批次已归档依据；失败、过期和缺少条件不代表安全'
                    if not ai:values['ai_applicability']='未复核，不能推断无风险'
                    counts={'READ':0,'WRITE':0,'RMW':0}
                    if 'accesses' in details or any(k in columns for k in ('read_count','write_count','rmw_count')):
                        for node,ordinal in conn.execute("SELECT node,ordinal FROM records WHERE dataset='facts' AND relation='accesses' AND symbol_id=? ORDER BY ordinal",(sid,)):
                            record=graph_value(conn,node);kind=record.get('access_kind',record.get('kind'))
                            if kind in counts:counts[kind]+=1
                            if 'accesses' in details:paragraphs(details['accesses'],sid,side,'访问',record.get('access_id',ordinal),record)
                    recorded_accesses=conn.execute("SELECT 1 FROM roots r JOIN edges e ON e.parent=r.node WHERE r.name='facts' AND e.key='accesses'").fetchone()
                    values.update(read_count=counts['READ'] if recorded_accesses else None,write_count=counts['WRITE'] if recorded_accesses else None,rmw_count=counts['RMW'] if recorded_accesses else None)
                    if 'ai' in details:
                        for a in ai:paragraphs(details['ai'],sid,side,'当前归档复核项',a.get('finding_id'),a)
                        for a in ai:
                            for seq,payload in human.execute('SELECT sequence,payload FROM ai_events WHERE finding_id=? ORDER BY sequence',(a.get('finding_id'),)) if side=='current' else []:
                                paragraphs(details['ai'],sid,side,'历史复核尝试',seq,json.loads(payload))
                    if 'human' in details:
                        for (payload,) in human.execute('SELECT payload FROM events WHERE symbol_id=? ORDER BY revision,event_id',(key,)):
                            event=json.loads(payload);paragraphs(details['human'],sid,side,'不可变原始事件（姓名按原来源保留）',event['event_id'],event)
                        for (payload,) in human.execute('SELECT payload FROM prior_decisions WHERE symbol_id=?',(key,)):
                            paragraphs(details['human'],sid,side,'跨批次历史依据','prior',json.loads(payload))
                    output=[]
                    for key in columns:
                        value=text(values.get(key))
                        if key in {'kind','static_classification','current_result','human_record_decision','handling_status','evidence_side'}:value=LABELS.get(value,value)
                        if len(value)>30000:
                            paragraphs(sheet('长正文',['对象 ID','证据侧','记录类型／字段','记录 ID','段落','正文']),sid,side,FIELDS[key]['label'],key,value)
                            value='完整内容见“长正文”：'+FIELDS[key]['label']
                        output.append(value)
                    main.add(output);count+=1
                    if count%20==0:progress(dict(stage='WRITING',completed=count,message=f'已写入 {count} 个变量'))
            finally:
                if baseline:baseline.close()
        if not count:raise ValueError('没有匹配变量，请调整范围后重新生成')
        metadata=dict(receipt,project_id=binding['project_id'],scan_id=binding['scan_id'],count=count,result_revision=version,
                      specification=selection,note='一行一个扫描对象；对象 ID＋证据侧自动保留用于明细关联。多访问文件可重叠，变量数量去重。未记录不是无风险；原始静态、AI、人工与处理状态分别表达。')
        contract=query.selection_metadata()
        if contract:
            metadata['diff_selection']={key:contract['values'].get(key) for key in ('summary_schema','impact_schema','selection_scope')}
            metadata['diff_selection']['status']=contract['status']
        for key,value in metadata.items():
            raw=text(value)
            for start in range(0,max(1,len(raw)),30000):info.add([key,raw[start:start+30000]])
        for item in list(sheets.values()):
            info.add(['工作表 '+item.name,dict(rows=item.count,parts=item.number)])
        for item in sheets.values():item.finish()
    finally:
        book.close()
    return metadata
