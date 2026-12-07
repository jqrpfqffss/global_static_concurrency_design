"""Durable, owner-scoped Excel queue. Each job owns its entire scratch directory."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid

from ..workspace import no_links
from ..storage_activity import DataActivity
from ..report_package import snapshot
from ..operation_progress import OperationCancelled
from . import excel


class ExcelJobs:
    def __init__(self,data,instance):
        self.data,self.instance=data,instance
        self.folder=no_links(data/'work/excel-jobs');self.folder.mkdir(parents=True,exist_ok=True)
        self.signal=threading.Event();self.stopping=threading.Event()
        with self.connect() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,instance TEXT,owner TEXT,
                operation TEXT,request TEXT,payload TEXT,UNIQUE(instance,owner,operation))''')
            for raw, in conn.execute('SELECT payload FROM jobs').fetchall():
                item=json.loads(raw)
                if item['state'] in {'QUEUED','RUNNING','CANCELLING'}:
                    item.update(state='INTERRUPTED',error='服务已退出；本任务已中断。归档未改变，可重新生成。')
                    self.save(conn,item)
                    # A crash between the atomic rename and the receipt commit
                    # can leave an unpublished file; never retain it as output.
                    no_links(data/'exports'/(item['id']+'.xlsx')).unlink(missing_ok=True)
                self.clean(item['id'])
        self.worker=None
        self.worker_lock=threading.Lock()

    @contextmanager
    def connect(self):
        conn=sqlite3.connect(self.folder/'jobs.db',timeout=10)
        try:
            with conn:yield conn
        finally:conn.close()

    @staticmethod
    def save(conn,item):
        conn.execute('UPDATE jobs SET payload=? WHERE id=?',(json.dumps(item,ensure_ascii=True),item['id']))

    def clean(self,ident):
        if not re.fullmatch('[a-f0-9]{32}',ident):raise ValueError('任务身份无效')
        path=no_links(self.folder/ident)
        if path.exists():shutil.rmtree(path)

    def get(self,ident,person):
        with self.connect() as conn:
            row=conn.execute('SELECT payload FROM jobs WHERE id=? AND instance=?',(ident,self.instance)).fetchone()
        if not row:raise ValueError('此实例不存在该导出任务')
        item=json.loads(row[0])
        if item['owner']!=person['id'] and person['role']!='admin':raise PermissionError('只能访问自己的导出任务')
        return item

    def history(self,person):
        with self.connect() as conn:
            rows=conn.execute('SELECT payload FROM jobs WHERE instance=?'+('' if person['role']=='admin' else ' AND owner=?')+' ORDER BY rowid DESC LIMIT 50',
                              (self.instance,) if person['role']=='admin' else (self.instance,person['id'])).fetchall()
        return dict(items=[json.loads(r[0]) for r in rows])

    def start(self,scan,selection,operation,person,team_name):
        selection=excel.spec(selection)
        contract=excel.QueryService(scan).selection_metadata()
        binding=None
        if contract:
            binding={key:contract['values'].get(key) for key in ('summary_schema','impact_schema','selection_scope')}
            binding['status']=contract['status']
            if selection['scope']=='filtered' and not selection['query'].get('diff'):
                selection['query']['diff']='selected'
        if not isinstance(operation,str) or not 16<=len(operation)<=128:raise ValueError('导出操作 ID 无效')
        request_value=dict(scan=scan.name,spec=selection)
        if binding:request_value['diff_selection']=binding
        request=json.dumps(request_value,sort_keys=True,ensure_ascii=True)
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            old=conn.execute('SELECT request,payload FROM jobs WHERE instance=? AND owner=? AND operation=?',(self.instance,person['id'],operation)).fetchone()
            if old:
                if old[0]!=request:raise ValueError('同一导出操作 ID 包含不同配置')
                return json.loads(old[1])
            item=dict(id=uuid.uuid4().hex,instance=self.instance,owner=person['id'],creator=person['name'],team=team_name,
                      scan_id=scan.name,spec=selection,started=datetime.now(timezone.utc).isoformat(),state='QUEUED',
                      stage='QUEUED',message='已排队，轮到后固定数据快照',completed=0)
            if binding:item['diff_selection']=binding
            conn.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?)',(item['id'],self.instance,person['id'],operation,request,json.dumps(item,ensure_ascii=True)))
        with self.worker_lock:
            if self.worker is None:
                self.worker=threading.Thread(target=self.loop,daemon=True,name="ecra-excel");self.worker.start()
        self.signal.set();return item

    def cancel(self,ident,person):
        self.get(ident,person)
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            item=json.loads(conn.execute('SELECT payload FROM jobs WHERE id=?',(ident,)).fetchone()[0])
            if item['state'] in {'QUEUED','RUNNING'}:
                item.update(state='CANCELLING',message='正在取消此导出')
                self.save(conn,item)
        self.signal.set();return item

    def loop(self):
        while not self.stopping.is_set():
            with self.connect() as conn:
                row=conn.execute("SELECT payload FROM jobs WHERE instance=? AND json_extract(payload,'$.state') IN ('QUEUED','CANCELLING') ORDER BY rowid LIMIT 1",(self.instance,)).fetchone()
            if row:self.run(json.loads(row[0]))
            else:self.signal.wait(.5);self.signal.clear()

    def run(self,item):
        began=time.monotonic(); last=0
        def update(changes):
            nonlocal last
            if self.stopping.is_set():raise OperationCancelled('服务正在停止')
            now=time.monotonic()
            if now-last<.2 and not changes.get('stage'):return
            with self.connect() as conn:
                conn.execute('BEGIN IMMEDIATE')
                saved=json.loads(conn.execute('SELECT payload FROM jobs WHERE id=?',(item['id'],)).fetchone()[0])
                if saved['state']=='CANCELLING':raise OperationCancelled('此任务已取消')
                item.update(changes,elapsed_seconds=round(now-began,2));self.save(conn,item)
            last=now
        work=no_links(self.folder/item['id']); target=no_links(self.data/'exports'/(item['id']+'.xlsx'))
        try:
            update(dict(state='RUNNING',stage='SNAPSHOT',message='固定已提交的人工与 AI 结果快照'))
            work.mkdir(); pinned=work/'snapshot';pinned.mkdir()
            scan=no_links(self.data/'scans'/item['scan_id'])
            with DataActivity(self.data):
                if item.get('diff_selection'):
                    contract=excel.QueryService(scan).selection_metadata()
                    actual={key:contract['values'].get(key) for key in ('summary_schema','impact_schema','selection_scope')}
                    actual['status']=contract['status']
                    if actual!=item['diff_selection']:raise ValueError('差异选择口径已改变，请重新创建导出任务。')
                # Static databases never change after publication. A hard link
                # pins them without duplicating multi-GB scans; fallback copies.
                def pin(source,dest):
                    try:os.link(source,dest)
                    except OSError:shutil.copyfile(source,dest)
                pin(scan/'scan.db',pinned/'scan.db')
                snapshot(scan/'reviews.db',pinned/'reviews.db',progress=lambda _:update({}))
                if item['spec']['scope']=='all' or item['spec']['query'].get('diff') or any(r['evidence_side']=='baseline' for r in item['spec']['selected']):
                    from ..diff_review import DiffReviewEvidence
                    base=DiffReviewEvidence(scan).baseline(require_deleted=False)
                    if base:
                        (pinned/'evidence').mkdir();pin(base.path,pinned/'evidence'/base.path.name)
                item['snapshot_at']=datetime.now(timezone.utc).isoformat()
                pending=work/'output.xlsx'
                receipt=excel.generate(pinned,pending,item['spec'],dict(instance=item['instance'],creator=item['creator'],
                        team=item['team'],snapshot_at=item['snapshot_at']),work,update)
                update(dict(stage='PUBLISHING',message='校验完成，发布下载文件'))
                target.parent.mkdir(exist_ok=True)
                with self.connect() as conn:
                    conn.execute('BEGIN IMMEDIATE')
                    current=json.loads(conn.execute('SELECT payload FROM jobs WHERE id=?',(item['id'],)).fetchone()[0])
                    if current['state']=='CANCELLING':raise OperationCancelled('此任务已取消')
                    os.replace(pending,target)
                    friendly=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',item['team'])[:60]+'-变量导出-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.xlsx'
                    item.update(state='COMPLETE',stage='COMPLETE',message='已生成，可下载或重新下载',completed=receipt['count'],receipt=receipt,
                                result=dict(filename=friendly,download='/api/download/'+target.name,bytes=target.stat().st_size))
                    self.save(conn,item)
        except OperationCancelled as exc:
            item.update(state='INTERRUPTED' if self.stopping.is_set() else 'CANCELLED',error=str(exc))
        except Exception as exc:
            item.update(state='FAILED',error=str(exc))
        finally:
            if item['state']!='COMPLETE':target.unlink(missing_ok=True)
            try:self.clean(item['id'])
            except OSError as exc:item['cleanup_warning']=str(exc)
            item['elapsed_seconds']=round(time.monotonic()-began,2)
            with self.connect() as conn:self.save(conn,item)

    def close(self):
        self.stopping.set();self.signal.set()
        if self.worker:self.worker.join(timeout=15)
