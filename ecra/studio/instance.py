"""OS-owned workspace lease; a crashed process cannot leave a permanent lock."""
import json
import os
import socket
from pathlib import Path


class InstanceLease:
    def __init__(self, root):
        folder = Path(root)/'work'
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder/'studio-running.json'
        self.stream = (folder/'studio.lock').open('a+b')
        if os.fstat(self.stream.fileno()).st_size==0:
            self.stream.write(b'0'); self.stream.flush()
        self.stream.seek(0)

    def acquire(self):
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.path.unlink(missing_ok=True)
            return True
        except OSError:
            return False

    def publish(self, value):
        from ..common import write_json
        write_json(self.path,value)

    def existing(self):
        try:
            return json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError,ValueError):
            return None

    def close(self, owned=True):
        if owned:
            self.path.unlink(missing_ok=True)
        self.stream.close()


def lan_addresses():
    import ipaddress
    values = set()
    try:
        values.update(row[4][0] for row in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET))
    except OSError:
        pass
    # UDP connect selects the routed interface without transmitting a packet.
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as probe:
            probe.connect(('192.0.2.1',9)); values.add(probe.getsockname()[0])
    except OSError:
        pass
    return sorted(v for v in values if not ipaddress.ip_address(v).is_loopback and not ipaddress.ip_address(v).is_unspecified)
