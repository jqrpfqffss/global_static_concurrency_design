"""Instance-owned credentials and preferences, separate from immutable evidence."""
from contextlib import contextmanager
import hashlib
import json
import platform
import secrets
import sqlite3
import uuid

from ..workspace import no_links


class Team:
    def __init__(self, data):
        self.path = no_links(data/'settings/team.db')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Credentials copied to another host must not become valid there. Moving
        # the workspace on the same host preserves users and all evidence IDs.
        machine = platform.node()
        if platform.system() == 'Windows':
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Cryptography') as key:
                machine = winreg.QueryValueEx(key, 'MachineGuid')[0]
        with self.connect() as conn:
            conn.executescript('''CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE IF NOT EXISTS people(id TEXT PRIMARY KEY,name TEXT,role TEXT,secret TEXT,active INTEGER);
                CREATE TABLE IF NOT EXISTS preferences(person TEXT,key TEXT,value TEXT,PRIMARY KEY(person,key));''')
            if not self.get_setting('instance', conn):
                for key, value in dict(instance=uuid.uuid4().hex, audience=uuid.uuid4().hex, name='我的团队', mode='local', port=8765, machine=machine).items():
                    self.set_setting(key, value, conn)
            if self.get_setting('machine', conn) != machine:
                conn.execute('UPDATE people SET active=0')
                self.set_setting('audience',uuid.uuid4().hex,conn)
                self.set_setting('machine', machine, conn)
        with self.connect() as conn:
            identity = [self.path.stat().st_dev, self.path.stat().st_ino]
            previous = self.get_setting('file_identity', conn)
            if previous is not None and previous != identity:
                conn.execute('UPDATE people SET active=0')
                self.set_setting('audience',uuid.uuid4().hex,conn)
            self.set_setting('file_identity', identity, conn)
        self.instance = self.setting('instance')

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def get_setting(key, conn):
        row = conn.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def set_setting(key, value, conn):
        conn.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (key, json.dumps(value, ensure_ascii=True)))

    def setting(self, key):
        with self.connect() as conn:
            return self.get_setting(key, conn)

    def configure(self, payload):
        name = str(payload.get('name', '')).strip()
        mode = payload.get('mode')
        port = payload.get('port')
        if not name or len(name)>100 or mode not in {'local','team'} or type(port) is not int or not 0<=port<=65535:
            raise ValueError('请填写团队名称、使用方式及 0–65535 端口（0 为自动）')
        with self.connect() as conn:
            for key, value in dict(name=name, mode=mode, port=port).items():
                self.set_setting(key, value, conn)
        return self.info()

    def fork(self):
        with self.connect() as conn:
            conn.execute('UPDATE people SET active=0')
            conn.execute('DELETE FROM preferences')
            self.instance = uuid.uuid4().hex
            self.set_setting('instance', self.instance, conn)
            self.set_setting('audience',uuid.uuid4().hex,conn)

    def info(self):
        return dict(instance_id=self.instance, name=self.setting('name'), mode=self.setting('mode'), port=self.setting('port'))

    def people(self):
        with self.connect() as conn:
            return [dict(id=r[0], name=r[1], role=r[2], active=bool(r[3])) for r in
                    conn.execute('SELECT id,name,role,active FROM people ORDER BY rowid')]

    def invite(self, name):
        if not isinstance(name, str) or not name.strip() or len(name)>100:
            raise ValueError('请填写成员姓名，最多 100 字')
        token = secrets.token_urlsafe(32)
        ident = uuid.uuid4().hex
        with self.connect() as conn:
            conn.execute('INSERT INTO people VALUES (?,?,?,?,1)',
                         (ident,name.strip(),'reviewer',hashlib.sha256(token.encode()).hexdigest()))
        return dict(id=ident,name=name.strip(),role='reviewer',token=token)

    def authenticate(self, token):
        with self.connect() as conn:
            row = conn.execute('SELECT id,name,role FROM people WHERE secret=? AND active=1',
                               (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        return dict(id=row[0], name=row[1], role=row[2]) if row else None

    def active(self, ident):
        if ident == 'admin':
            return True
        return any(p['id']==ident and p['active'] for p in self.people())

    def revoke(self, ident):
        with self.connect() as conn:
            conn.execute('UPDATE people SET active=0 WHERE id=?', (ident,))

    def preference(self, person, key, value=None):
        if len(key)>200:
            raise ValueError('个人设置名称过长')
        with self.connect() as conn:
            if value is not None:
                raw = json.dumps(value, ensure_ascii=True)
                if len(raw)>2*1024*1024:
                    raise ValueError('个人设置过大')
                conn.execute('INSERT OR REPLACE INTO preferences VALUES (?,?,?)', (person,key,raw))
            row=conn.execute('SELECT value FROM preferences WHERE person=? AND key=?',(person,key)).fetchone()
            return json.loads(row[0]) if row else None


def member_allowed(path, method):
    """Default-deny administrative routes, including read endpoints with local I/O."""
    import re
    if path in {'/api/bootstrap','/api/scans','/api/history','/api/history/compare','/api/team'}:
        return method=='GET'
    if path.startswith('/api/personal/'):
        return method in {'GET','PUT'}
    if re.fullmatch(r'/api/scans/[^/]+/(symbols/query|excel/preview|excel/jobs|human)',path):
        return method in {'GET','POST'}
    if re.fullmatch(r'/api/excel-jobs(?:/[^/]+(?:/cancel)?)?',path):
        return method in {'GET','POST'}
    if re.fullmatch(r'/api/download/[^/]+(?:/ticket)?',path):
        return method in {'GET','POST'}
    if re.fullmatch(r'/api/scans/[^/]+/(?:coverage/)?position',path):
        return method in {'GET','PUT'}
    if path.startswith('/api/scans/') and method=='GET':
        return not path.endswith('/legacy-file')
    return False
