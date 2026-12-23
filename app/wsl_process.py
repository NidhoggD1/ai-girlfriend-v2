"""Windows handle + leased Linux PID namespace; never terminates a distro."""
import json
import os
from pathlib import Path, PureWindowsPath
import secrets
import subprocess
import threading
import time

from owned_process import OwnedProcess


def linux_mount_path(value):
    path=PureWindowsPath(str(value))
    if len(path.drive)!=2 or path.drive[1]!=':' or not path.root:
        raise ValueError('Expected absolute drive-letter project path')
    return '/mnt/'+path.drive[0].lower()+'/'+'/'.join(path.parts[1:])


def write_json(path,value):
    path=Path(path);tmp=path.with_suffix('.writing')
    tmp.write_text(json.dumps(value),encoding='utf-8')
    # DrvFS readers / antivirus can briefly deny Windows rename sharing.
    # Retain atomic replacement; do not truncate a live lease in place.
    for attempt in range(12):
        try:tmp.replace(path);return
        except PermissionError:
            if attempt==11:raise
            time.sleep(.05)


def registered_distro_path(name):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Lxss') as key:
        for i in range(winreg.QueryInfoKey(key)[0]):
            with winreg.OpenKey(key,winreg.EnumKey(key,i)) as child:
                if winreg.QueryValueEx(child,'DistributionName')[0]==name:
                    return Path(winreg.QueryValueEx(child,'BasePath')[0].removeprefix('\\\\?\\')).resolve()
    return None


def verified_distro(root):
    root=Path(root).resolve()
    record=json.loads((root/'runtime/avatar-config/distro.json').read_text(encoding='utf-8'))
    target=Path(record['install_root']).resolve()
    if (Path(record['project_root']).resolve()!=root or not record.get('owned_import')
        or not target.is_relative_to(root/'engine') or registered_distro_path(record['distro'])!=target):
        raise ValueError('WSL distro ownership/location mismatch; no adoption')
    return record['distro']


class OwnedWslProcess:
    def __init__(self,root,command,*,mounts=(),cwd='/code',stdout=None,lease_seconds=15):
        if os.name!='nt':raise RuntimeError('This launcher is Windows-only')
        if not 2<=lease_seconds<=30:raise ValueError('Invalid lease window')
        self.root=Path(root).resolve();self.distro=verified_distro(self.root)
        self.folder=self.root/'runtime/avatar-control'/secrets.token_hex(16);self.folder.mkdir(parents=True)
        self.lease=self.folder/'lease.json';self.state_path=self.folder/'state.json'
        self.plan_path=self.folder/'plan.json';self.token=secrets.token_hex(32)
        self.ttl=lease_seconds;self._lock=threading.Lock();self._end=threading.Event();self._active=True
        self.lease_error=None
        self._write_lease(True)
        plan={'lease':linux_mount_path(self.lease),'state':linux_mount_path(self.state_path),'token':self.token,
              'project_mount_root':linux_mount_path(self.root),'command':list(command),'cwd':cwd,
              'mounts':[{'source':linux_mount_path(m['source']),'target':m['target'],'read_only':m.get('read_only',False)} for m in mounts]}
        write_json(self.plan_path,plan)
        helper=linux_mount_path(self.root/'app/wsl_supervisor.py')
        try:
            self._owned=OwnedProcess(['wsl.exe','-d',self.distro,'--user','root','--exec','/usr/bin/python',
                helper,'supervise',linux_mount_path(self.plan_path)],cwd=self.root,
                stdin=subprocess.PIPE,stdout=stdout,stderr=subprocess.STDOUT)
        except BaseException:
            self._write_lease(False);raise
        self.process=self._owned.process
        self._heartbeat=threading.Thread(target=self._keepalive,name='avatar-lease',daemon=True);self._heartbeat.start()

    def _write_lease(self,active):
        write_json(self.lease,{'token':self.token,'active':active,'expires':time.time()+self.ttl if active else 0})

    def _keepalive(self):
        while not self._end.wait(.5):
            with self._lock:
                if not self._active:return
                if self.process.poll() is not None:
                    self._active=False
                    try:self._write_lease(False)
                    except OSError:pass
                    return
                try:
                    self._write_lease(True);self.lease_error=None
                except OSError as exc:
                    # Keep retrying without extending the old on-disk expiry.
                    # Persistent I/O failure therefore fails closed in Linux.
                    self.lease_error=type(exc).__name__

    def state(self):
        try:return json.loads(self.state_path.read_text(encoding='utf-8'))
        except (OSError,ValueError):return {'state':'starting'}

    def reconcile_exit(self):
        """Read-only identity check after an abrupt Windows client/job exit."""
        if self.process.poll() is None:return False
        state=self.state()
        if state.get('state')=='stopped':return True
        if not state.get('namespace_identity'):return False
        try:
            result=subprocess.run(['wsl.exe','-d',self.distro,'--user','root','--exec','/usr/bin/python',
                linux_mount_path(self.root/'app/wsl_supervisor.py'),'inspect',linux_mount_path(self.plan_path)],
                capture_output=True,timeout=10,creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError,subprocess.TimeoutExpired):return False
        try:gone=result.returncode==0 and json.loads(result.stdout).get('namespace_gone') is True
        except (ValueError,UnicodeError):gone=False
        if gone:
            write_json(self.state_path,{'state':'stopped','reason':'namespace_exit_identity_verified',
                                       'namespace_identity':state['namespace_identity']})
        return gone

    def stop(self):
        with self._lock:
            self._active=False;self._end.set()
            try:self._write_lease(False)
            except OSError:pass # stdin EOF / finite lease still stops the namespace
        try:
            if self.process.stdin and not self.process.stdin.closed:self.process.stdin.close()
        except OSError:pass
        self._heartbeat.join(timeout=2)
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            state=self.state()
            if state.get('state')=='stopped':break
            if self.process.poll() is not None and self.reconcile_exit():break
            time.sleep(.1)
        self._owned.stop()
        if self.state().get('state')!='stopped':
            raise RuntimeError('Linux stop acknowledgement missing; inactive lease retained, no distro termination attempted')
