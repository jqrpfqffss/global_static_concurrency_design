"""Reproducible two-process team/Excel acceptance; no real OpenCode invocation."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import zipfile
import xml.etree.ElementTree as ET

SOURCE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(SOURCE))
from ecra.scan_store import publish_scan,EvidenceProvider
from ecra.human_reviews import ReviewStore
from ecra.scan_persistence import append_runtime


def request(state,path,method='GET',payload=None,token=None):
    url='http://'+state['authority']
    req=urllib.request.Request(url+path,data=None if payload is None else json.dumps(payload).encode(),method=method,
        headers={'X-ECRA-Session':token or state['token'],'Origin':url,'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=90) as response:
        raw=response.read()
        return json.loads(raw) if 'json' in response.headers.get('Content-Type','') else raw


def memory(pid):
    if os.name!='nt':return None
    class Counters(ctypes.Structure):
        _fields_=[('cb',wintypes.DWORD),('PageFaultCount',wintypes.DWORD)]+[(n,ctypes.c_size_t) for n in
            ('PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage','QuotaPagedPoolUsage','QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage')]
    kernel=ctypes.WinDLL('kernel32',use_last_error=True);psapi=ctypes.WinDLL('psapi',use_last_error=True)
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
    handle=kernel.OpenProcess(0x410,False,pid)
    if not handle:return None
    try:
        data=Counters();data.cb=ctypes.sizeof(data)
        if psapi.GetProcessMemoryInfo(handle,ctypes.byref(data),data.cb):return data.PeakWorkingSetSize
    finally:kernel.CloseHandle(handle)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--objects',type=int,default=4200)
    parser.add_argument('--keep-servers',action='store_true')
    args=parser.parse_args()
    root=SOURCE/'workspace/data-roots'/('team-acceptance-'+uuid.uuid4().hex[:10]);root.mkdir(parents=True)
    report=dict(root=str(root),objects=args.objects,validation='two local server processes; simulated archived AI; no second physical LAN PC; no real OpenCode')
    processes=[];states=[];logs=[]
    try:
        for index in range(2):
            data=root/('team-'+str(index));out=data/'scans/same';out.mkdir(parents=True)
            facts=dict(variables=[dict(symbol_id='s'+str(i),name='同名 static',kind='FILE_STATIC',type='uint64_t',
                     definition_file='中文/a.c' if i<120 else 'src/b.c',definition_line=i+1,static_classification='SUSPECT') for i in range(args.objects)],
                accesses=[dict(symbol_id='s'+str(i),access_id=str(10000000000000000000+i),file='irq/handler.c',line=i+1,access_kind='RMW') for i in range(args.objects)])
            findings=dict(findings=[dict(symbol_id='s'+str(i),finding_id='f'+str(i)) for i in range(args.objects)])
            publish_scan(out/'scan.db',facts,findings,scan_id='same',project_id='same-project')
            ReviewStore(out/'reviews.db',EvidenceProvider(out/'scan.db').metadata())
            receipt=data/'work/session.json';receipt.parent.mkdir(exist_ok=True)
            log=(root/f'server-{index}.log').open('w',encoding='utf-8');logs.append(log)
            cmd=[sys.executable,'-B','-m','ecra.studio','--data-root',str(data),'--mode','team','--team-name','测试团队 '+str(index),
                 '--port',str(18765 if not states else int(states[0]['authority'].split(':')[-1])),'--no-browser','--session-file',str(receipt)]
            process=subprocess.Popen(cmd,cwd=SOURCE,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            processes.append(process)
            deadline=time.monotonic()+45
            while time.monotonic()<deadline:
                if process.poll() is not None:raise RuntimeError('Service exited: '+(root/f'server-{index}.log').read_text(encoding='utf-8'))
                if receipt.exists():
                    state=json.loads(receipt.read_text(encoding='utf-8'))
                    try:request(state,'/api/bootstrap');break
                    except OSError:pass
                time.sleep(.1)
            else:raise TimeoutError('Server startup')
            states.append(state)
        assert states[0]['authority']!=states[1]['authority']
        report['port_conflict_fallback']=True
        duplicate=subprocess.run([sys.executable,'-B','-m','ecra.studio','--data-root',str(root/'team-0'),'--no-browser'],cwd=SOURCE,capture_output=True,timeout=20)
        assert duplicate.returncode==0,duplicate.stderr.decode(errors="replace")
        report['duplicate_launch_reused']=True
        people=[[request(state,'/api/team/people','POST',{'name':name}) for name in ['张工','李工']] for state in states]
        timing=[];saved=[]
        provider=EvidenceProvider(root/'team-0/scans/same/scan.db')
        def save(i):
            payload=dict(symbol_id='s'+str(i),fingerprint=provider.fingerprint('s'+str(i)),decision='CONFIRMED_RISK',
                         comment='=SUM(A1:A2) 中文依据',expected_heads=[],operation_id=uuid.uuid4().hex)
            started=time.monotonic();value=request(states[0],'/api/scans/same/human','POST',payload,people[0][i%2]['token'])
            saved.append(time.monotonic()-started);return value
        for _ in range(5):
            started=time.monotonic();page=request(states[0],'/api/scans/same/symbols?limit=50');timing.append(time.monotonic()-started)
            assert page['total']==args.objects
        with ThreadPoolExecutor(4) as pool:assert len(list(pool.map(save,range(12))))==12
        report['query_seconds']=timing;report['save_seconds']=saved;report['save_errors']=0
        stop=threading.Event();ai_errors=[]
        out=root/'team-0/scans/same'
        def ai_writer():
            n=0
            while not stop.wait(.25):
                try:
                    append_runtime(out,{},[dict(finding_id='f0',state='DONE',status='CONFIRMED',summary='模拟归档更新 '+str(n))]);n+=1
                except Exception as exc:ai_errors.append(str(exc));break
        writer=threading.Thread(target=ai_writer,daemon=True);writer.start()
        started=time.monotonic()
        selection=dict(scope='all',query={},fields=['name','symbol_id','type','ai_state','human_comment','result_revision'],details=['accesses','ai','human'])
        job=request(states[0],'/api/scans/same/excel/jobs','POST',dict(spec=selection,operation_id=uuid.uuid4().hex),people[0][0]['token'])
        second=request(states[0],'/api/scans/same/excel/jobs','POST',dict(spec=dict(selection,scope='filtered',query={'file':'中文'}),operation_id=uuid.uuid4().hex),people[0][1]['token'])
        cancel=request(states[0],'/api/scans/same/excel/jobs','POST',dict(spec=selection,operation_id=uuid.uuid4().hex),people[0][1]['token'])
        request(states[0],'/api/excel-jobs/'+cancel['id']+'/cancel','POST',{},people[0][1]['token'])
        during=save(20);assert during['saved']
        peak=0;space=0
        while time.monotonic()-started<600:
            peak=max(peak,memory(processes[0].pid) or 0)
            folder=root/'team-0/work/excel-jobs'
            sizes=[]
            for file in folder.rglob('*'):
                try:
                    if file.is_file():sizes.append(file.stat().st_size)
                except FileNotFoundError:pass
            space=max(space,sum(sizes))
            completed=[request(states[0],'/api/excel-jobs/'+j['id'],token=people[0][i]['token']) for j,i in [(job,0),(second,1),(cancel,1)]]
            if all(j['state'] in {'COMPLETE','FAILED','CANCELLED','INTERRUPTED'} for j in completed):break
            time.sleep(.25)
        stop.set();writer.join(10)
        assert [j['state'] for j in completed]==['COMPLETE','COMPLETE','CANCELLED'],completed
        assert not ai_errors,ai_errors
        report.update(excel_seconds=completed[0]['elapsed_seconds'],queue_total_seconds=round(time.monotonic()-started,3),
                      peak_process_rss_bytes=peak,peak_job_space_bytes=space,ai_archive_errors=ai_errors,
                      cancelled_isolated=True,save_during_export_seconds=saved[-1])
        for j,i,count in [(completed[0],0,args.objects),(completed[1],1,120)]:
            raw=request(states[0],j['result']['download'],token=people[0][i]['token'])
            destination=root/('代表文件-'+str(i)+'.xlsx');destination.write_bytes(raw)
            with zipfile.ZipFile(destination) as zipped:
                ns={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
                sheet=ET.fromstring(zipped.read('xl/worksheets/sheet2.xml'))
                data_rows=sheet.findall('s:sheetData/s:row',ns)
                assert len(data_rows)==count+1
                assert not sheet.findall('.//s:f',ns)
                revisions={row.findall('s:c',ns)[5].find('s:is/s:t',ns).text for row in data_rows[1:]}
                assert revisions=={j['receipt']['result_revision']}
            assert not (root/'team-0/work/excel-jobs'/j['id']).exists()
        # Crash/restart retains instance, archived evidence and completed downloads.
        before=request(states[1],'/api/bootstrap')['team']['instance_id']
        processes[1].kill();processes[1].wait()
        receipt=root/'team-1/work/session.json'
        receipt.unlink(missing_ok=True)
        log=(root/'restart.log').open('w',encoding='utf-8');logs.append(log)
        process=subprocess.Popen([sys.executable,'-B','-m','ecra.studio','--data-root',str(root/'team-1'),'--no-browser','--session-file',str(receipt)],cwd=SOURCE,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        processes[1]=process
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            if receipt.exists():
                states[1]=json.loads(receipt.read_text(encoding='utf-8'))
                try:
                    assert request(states[1],'/api/bootstrap')['team']['instance_id']==before;break
                except OSError:pass
            time.sleep(.1)
        else:raise TimeoutError('Restart')
        report['crash_restart']=True
        # Same-volume directory rename keeps archive and service identities.
        processes[1].terminate();processes[1].wait(20)
        moved=root/'迁移后的团队'
        (root/'team-1').rename(moved)
        receipt=moved/'work/session.json';receipt.unlink(missing_ok=True)
        log=(root/'moved.log').open('w',encoding='utf-8');logs.append(log)
        process=subprocess.Popen([sys.executable,'-B','-m','ecra.studio','--data-root',str(moved),'--no-browser','--session-file',str(receipt)],
            cwd=SOURCE,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        processes[1]=process
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            if receipt.exists():
                states[1]=json.loads(receipt.read_text(encoding='utf-8'))
                try:
                    assert request(states[1],'/api/bootstrap')['team']['instance_id']==before
                    page=request(states[1],'/api/scans/same/symbols/query','POST',dict(query={},limit=50),people[1][0]['token'])
                    assert page['total']==args.objects
                    break
                except OSError:pass
            time.sleep(.1)
        else:raise TimeoutError('Moved workspace restart')
        report['directory_move_identity_and_member_access']=True
        report['passed']=True
        # Contains local test-only credentials; never copy into public evidence.
        (root/'browser-sessions.json').write_text(json.dumps(dict(states=states,people=people,pids=[p.pid for p in processes])),encoding='utf-8')
    finally:
        if not args.keep_servers or not report.get('passed'):
            for p in processes:
                if p.poll() is None:p.terminate();p.wait(20)
        for log in logs:log.close()
        (root/'acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=True))


if __name__=='__main__':main()
