"""Core team acceptance. Uses the repository's isolated workspace fixture."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import time
import uuid

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from ecra.human_reviews import ReviewStore
from ecra.scan_store import EvidenceProvider,publish_scan
from ecra.scan_persistence import append_runtime
from ecra.studio.server import create_app
from ecra.studio.excel import generate,spec


def archive(root,count=125):
    path=root/'scans/same';path.mkdir(parents=True)
    facts=dict(variables=[dict(symbol_id=f'object-{i:05}',name='同名',definition_file='目录/a.c' if i<120 else 'b.c',
                              definition_line=i+1,kind='FILE_STATIC' if i%2 else 'LOCAL_STATIC',type='volatile int *',
                              canonical_type='int *',is_pointer=True,is_volatile=True,static_classification='SUSPECT') for i in range(count)],
               accesses=[dict(symbol_id=f'object-{i:05}',access_id='access-'+str(i),file='访问/irq.c',line=i,access_kind='RMW') for i in range(count)])
    report=dict(findings=[dict(symbol_id=f'object-{i:05}',finding_id='f'+str(i)) for i in range(count)])
    publish_scan(path/'scan.db',facts,report,scan_id='same',project_id='same-project')
    provider=EvidenceProvider(path/'scan.db');store=ReviewStore(path/'reviews.db',provider.metadata())
    return path,provider,store,report


def client(stack,app,token):
    return stack.enter_context(TestClient(app,base_url='http://127.0.0.1:8765',headers={'origin':'http://127.0.0.1:8765','x-ecra-session':token}))


def wait(client,ident):
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        response=client.get('/api/excel-jobs/'+ident);assert response.status_code==200,response.text
        item=response.json()
        if item['state'] in {'COMPLETE','FAILED','CANCELLED','INTERRUPTED'}:return item
        time.sleep(.05)
    raise AssertionError('Excel task timeout')


def test_two_teams_concurrency_permissions_and_retry(tmp_path):
    roots=[tmp_path/'a',tmp_path/'b'];fixtures=[archive(r) for r in roots]
    apps=[create_app(r,token='admin-'+str(i)) for i,r in enumerate(roots)]
    with ExitStack() as stack:
        admins=[client(stack,app,'admin-'+str(i)) for i,app in enumerate(apps)]
        people=[]
        for admin in admins:
            people.append([admin.post('/api/team/people',json={'name':n}).json() for n in ['张工','李工']])
        # Member clients share the app lifespan owned by the admin context.
        members=[[TestClient(app,base_url='http://127.0.0.1:8765',headers={'origin':'http://127.0.0.1:8765','x-ecra-session':p['token']}) for p in group] for app,group in zip(apps,people)]
        a,b=members[0]
        assert members[1][0].get('/api/scans',headers={'x-ecra-session':people[0][0]['token']}).status_code==401
        assert a.post('/api/tasks',json={}).status_code==403
        assert a.get('/api/profiles/directories').status_code==403
        for c,value in [(a,'a'),(b,'b'),(members[1][0],'team-b')]:
            assert c.put('/api/scans/same/position',json={'symbol_id':value}).status_code==200
            c.put('/api/personal/excel',json={'fields':[value]})
        assert a.get('/api/scans/same/position').json()['symbol_id']=='a'
        assert b.get('/api/personal/excel').json()['fields']==['b']
        assert len({c.get('/api/bootstrap').json()['cache_scope'] for c in [a,b,members[1][0]]})==3
        def payload(sid,comment='依据'):
            return dict(symbol_id=sid,fingerprint=fixtures[0][1].fingerprint(sid),decision='CONFIRMED_RISK',
                        reviewer='伪造管理员',comment=comment,expected_heads=[],operation_id=uuid.uuid4().hex)
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda pair:pair[0].post('/api/scans/same/human',json=pair[1]),[(a,payload('object-00000')),(b,payload('object-00001'))]))
        assert [r.status_code for r in results]==[200,200]
        p=payload('object-00002')
        with ThreadPoolExecutor(2) as pool:
            responses=list(pool.map(lambda c:c.post('/api/scans/same/human',json=p),[a,b]))
        assert sorted(r.status_code for r in responses)==[200,409]
        winner=responses.index(next(r for r in responses if r.status_code==200));c=[a,b][winner]
        saved=responses[winner].json()
        assert saved['event']['reviewer']==['张工','李工'][winner]
        assert c.post('/api/scans/same/human',json=p).json()==saved
        assert c.post('/api/scans/same/human',json=dict(p,comment='变更')).status_code==400
        assert len(fixtures[0][2].history('object-00002'))==1
        # Readers do not acquire a RESERVED writer lock.
        with fixtures[0][2].connection() as writer:
            with fixtures[0][2].connection(write=False) as reader:
                assert reader.execute('SELECT count(*) FROM events').fetchone()[0]==3
        admins[0].delete('/api/team/people/'+people[0][0]['id'])
        assert a.get('/api/scans').status_code==401


def test_excel_filtered_selected_text_and_task_ownership(tmp_path):
    path,provider,store,report=archive(tmp_path/'data')
    comment='=1+2\n中文正文 '+('长段落\n'*9000)
    store.append('object-00000',provider.fingerprint('object-00000'),reviewer='原始声明',decision='CONFIRMED_RISK',handling_status='TO_VERIFY',comment=comment)
    append_runtime(path,report,[dict(finding_id='f0',state='TECH_FAILED',error='本次失败',last_success=dict(status='CONFIRMED'))])
    app=create_app(tmp_path/'data',token='admin')
    with ExitStack() as stack:
        admin=client(stack,app,'admin')
        invites=[admin.post('/api/team/people',json={'name':n}).json() for n in ['张工','李工']]
        users=[TestClient(app,base_url='http://127.0.0.1:8765',headers={'origin':'http://127.0.0.1:8765','x-ecra-session':i['token']}) for i in invites]
        a,b=users
        selection=dict(scope='filtered',query={'filters':{'definition_paths':['目录'],'access_paths':['访问'],'features':['is_pointer']}},
                       fields=['name','human_comment','handling_status','ai_state','type'],details=['human','accesses','ai'])
        preview=a.post('/api/scans/same/excel/preview',json=selection)
        assert preview.status_code==200,preview.text
        assert preview.json()['count']==120
        payload=dict(operation_id=uuid.uuid4().hex,spec=selection)
        started=a.post('/api/scans/same/excel/jobs',json=payload)
        assert started.status_code==202,started.text
        ident=started.json()['id']
        assert a.post('/api/scans/same/excel/jobs',json=payload).json()['id']==ident
        assert b.get('/api/excel-jobs/'+ident).status_code==403
        assert b.post('/api/excel-jobs/'+ident+'/cancel').status_code==403
        second=dict(scope='selected',query={},selected=[dict(symbol_id='object-00002',evidence_side='current'),dict(symbol_id='object-00124',evidence_side='current')],fields=['definition_file','name'],details=[])
        other=b.post('/api/scans/same/excel/jobs',json=dict(operation_id=uuid.uuid4().hex,spec=second)).json()
        done=wait(a,ident);assert done['state']=='COMPLETE',done
        done2=wait(b,other['id']);assert done2['state']=='COMPLETE',done2
        assert b.post(done['result']['download']+'/ticket').status_code==403
        ticket=a.post(done['result']['download']+'/ticket').json()['download']
        first=a.get(ticket);assert first.status_code==200
        assert a.get(ticket).content==first.content
        workbook=load_workbook(BytesIO(first.content))
        table=workbook['变量总览']
        assert table.max_row==121
        assert [c.value for c in table[1]]==['变量／字段名','确认说明','处理状态','运行状态','C 类型','对象 ID','证据侧']
        assert table.cell(2,3).value=='已修改，待验证'
        assert table.cell(2,4).value=='技术失败'
        assert all(c.data_type!='f' for sheet in workbook for row in sheet for c in row)
        chunks=[row[5] for row in workbook['长正文'].iter_rows(min_row=2,values_only=True)]
        assert ''.join(chunks)==comment
        assert workbook['访问证据'].max_row==121
        assert table.freeze_panes=='A2' and table.auto_filter.ref
        second_bytes=b.get(done2['result']['download']).content
        book2=load_workbook(BytesIO(second_bytes))
        assert book2['变量总览'].max_row==3
        assert book2.sheetnames==['导出说明与汇总','变量总览']
        assert not (app.state.excel_jobs.folder/ident).exists()
        admin.delete('/api/team/people/'+invites[0]['id'])
        assert a.get(ticket).status_code==410
        interrupted=dict(done2,id=uuid.uuid4().hex,state='RUNNING')
        with app.state.excel_jobs.connect() as conn:
            conn.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?)',(interrupted['id'],interrupted['instance'],
                interrupted['owner'],uuid.uuid4().hex,'{}',json.dumps(interrupted)))
        orphan=app.state.excel_jobs.data/'exports'/(interrupted['id']+'.xlsx')
        orphan.write_bytes(b'uncommitted-output')
    reopened=create_app(tmp_path/'data',token='new-admin')
    with TestClient(reopened,base_url='http://127.0.0.1:8765',headers={
            'origin':'http://127.0.0.1:8765','x-ecra-session':invites[1]['token']}) as restarted:
        restored=restarted.get('/api/excel-jobs/'+other['id']).json()
        assert restored['state']=='COMPLETE'
        assert restarted.get(restored['result']['download']).content==second_bytes
        assert restarted.get('/api/excel-jobs/'+interrupted['id']).json()['state']=='INTERRUPTED'
        assert not orphan.exists()


def test_ledger_upgrade_keeps_old_events_and_exact_schema(tmp_path):
    from ecra.human_reviews import PRE_OPERATION_SCHEMA
    from ecra.report_package import validate_schema,export_report,import_report
    path,provider,store,_=archive(tmp_path/'source',2)
    event=store.append('object-00000',provider.fingerprint('object-00000'),reviewer='旧自报姓名',decision='CONFIRMED_RISK')
    with sqlite3.connect(store.path) as conn:conn.execute('DROP TABLE operations')
    validate_schema(store.path,PRE_OPERATION_SCHEMA)
    upgraded=ReviewStore(store.path,provider.metadata())
    assert upgraded.history()==[event]
    exported=tmp_path/'old.ecra-report';export_report(path,exported)
    result=import_report(exported,tmp_path/'target')
    assert result['scan_id']=='same'


def test_baseline_identity_multifinding_and_missing_fields(tmp_path):
    from ecra.report_package import sha256
    from ecra.studio.query import QueryService
    out=tmp_path/'data/scans/diff';evidence=out/'evidence';evidence.mkdir(parents=True)
    baseline=evidence/'base.db';commit='a'*40
    publish_scan(baseline,dict(variables=[dict(symbol_id='same',name='同名',static_classification='UNKNOWN')]),
                 dict(findings=[]),scan_id='base-'+commit,project_id='p')
    hashed=sha256(baseline);baseline.rename(evidence/hashed)
    facts=dict(variables=[dict(symbol_id='same',name='同名',kind='FILE_STATIC',type='int',static_classification='SUSPECT'),
                          dict(symbol_id='other-tu',name='同名',kind='FILE_STATIC',type='int',static_classification='UNKNOWN')])
    report=dict(findings=[dict(symbol_id='same',finding_id=f) for f in ['f1','f2']],git_diff=dict(
        selected_symbol_ids=['same'],deleted_variables=[dict(symbol_id='same')],pin=dict(base_sha=commit,base_facts_sha256=hashed)))
    publish_scan(out/'scan.db',facts,report,scan_id='diff',project_id='p')
    provider=EvidenceProvider(out/'scan.db');ReviewStore(out/'reviews.db',provider.metadata())
    append_runtime(out,report,[dict(finding_id='f1',state='DONE',status='CONFIRMED'),dict(finding_id='f2',state='DONE',status='REVIEWED_SAFE')])
    query=QueryService(out)
    assert query.symbols(filters={'storage':['FILE_STATIC'],'canonical_types':['未记录']})['total']==2
    assert query.symbols(filters={'ai_validity':['completed']})['total']==1
    assert query.symbols(diff='changes')['total']==2
    # Clearing the page diff filter cannot narrow the explicit "all" scope.
    selection=spec(dict(scope='all',query={},fields=['name','current_result','canonical_type'],details=['ai']))
    target=tmp_path/'both.xlsx'
    receipt=generate(out,target,selection,{},tmp_path,lambda _:None)
    assert receipt['count']==3  # all current objects, including outside the selected diff, plus baseline
    book=load_workbook(target);table=book['变量总览']
    values=list(table.iter_rows(min_row=2,values_only=True))
    assert {(r[-2],r[-1]) for r in values}=={('same','当前侧'),('other-tu','当前侧'),('same','基准侧')}
    assert next(r for r in values if r[-2:] == ('same','当前侧'))[1]=='确认风险'
    assert book['OpenCode 复核详情'].max_row==5  # two current items plus two immutable attempts
    app=create_app(tmp_path/'data',token='admin')
    with TestClient(app,base_url='http://127.0.0.1:8765',headers={
            'origin':'http://127.0.0.1:8765','x-ecra-session':'admin'}) as client:
        job=client.post('/api/scans/diff/excel/jobs',json=dict(operation_id=uuid.uuid4().hex,spec=selection)).json()
        done=wait(client,job['id'])
        assert done['state']=='COMPLETE',done
        assert done['receipt']['count']==3
        exported=load_workbook(BytesIO(client.get(done['result']['download']).content))
        assert exported['变量总览'].max_row==4


def test_workspace_copy_rotates_access_but_keeps_evidence(tmp_path):
    import shutil
    from ecra.studio.team import Team
    path,provider,store,_=archive(tmp_path/'original',2)
    team=Team(tmp_path/'original');person=team.invite('成员')
    shutil.copytree(tmp_path/'original',tmp_path/'copy')
    copied=Team(tmp_path/'copy')
    assert copied.instance==team.instance
    assert copied.authenticate(person['token']) is None
    assert team.authenticate(person['token'])['id']==person['id']
    assert copied.setting('audience')!=team.setting('audience')
    copied.fork();assert copied.instance!=team.instance
    assert EvidenceProvider(tmp_path/'copy/scans/same/scan.db').metadata()==provider.metadata()


def test_text_identity_never_translated_or_numeric(tmp_path):
    out=tmp_path/'data/scans/text';out.mkdir(parents=True)
    publish_scan(out/'scan.db',dict(variables=[dict(symbol_id='123456789012345678901234567890',name='SAFE',
                 type='=C_TYPE',definition_file='中文/SAFE.c',static_classification='UNKNOWN')],accesses=[]),
                 dict(findings=[]),scan_id='text',project_id='PENDING')
    ReviewStore(out/'reviews.db',EvidenceProvider(out/'scan.db').metadata())
    target=tmp_path/'text.xlsx'
    generate(out,target,spec(dict(fields=['symbol_id','name','type','project_id'])),{},tmp_path,lambda _:None)
    table=load_workbook(target)['变量总览']
    assert [c.value for c in table[2]][:4]==['123456789012345678901234567890','SAFE','=C_TYPE','PENDING']
    assert all(c.data_type=='s' for c in table[2])


def test_operation_id_binds_resolved_evidence_side(tmp_path):
    path,provider,store,_=archive(tmp_path/'data',2)
    payload=dict(operation_id=uuid.uuid4().hex,symbol_id='same',expected_heads=[],decision='CONFIRMED_RISK')
    store.submit('same','same-proof',payload,actor='instance:person',reviewer='成员')
    import pytest
    with pytest.raises(ValueError,match='不同内容'):
        store.submit('@deleted:same','same-proof',payload,actor='instance:person',reviewer='成员')
