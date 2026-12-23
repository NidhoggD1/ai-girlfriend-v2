"""UI-owned pluggable avatar lifecycle. Never adopts a port, PID or distro."""
import json
import os
from pathlib import Path
import socket
import threading
import time
import urllib.request

from avatar_config import deployment_settings

BACKENDS=(
    {'id':'none','label':'纯语音／不驱动数字人','realtime':None,'experimental':False,
     'note':'保留现有低延迟语音，不启动数字人模型。'},
    {'id':'official-wsl-rtx50','label':'Duix Avatar · 非实时（整段视频）','realtime':False,'experimental':False,
     'note':'完整回复音频收齐后生成视频；约5秒技术素材曾耗时约27秒。'},
    {'id':'livetalking-musetalk15','label':'LiveTalking + MuseTalk 1.5 · 实时候选（实验，未接入）','realtime':True,'experimental':True,
     'note':'增量音频隔离推理已验证；浏览器WebRTC、显存余量和长期稳定性尚未完成验收，暂不可用于正式对话。'},
)


def start_owned_duix(root,stdout):
    from wsl_process import OwnedWslProcess,linux_mount_path
    root=Path(root).resolve()
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1',8383))==0:
            raise ValueError('8383已占用；未接管或停止该服务。')
    overlay=root/'runtime/avatar-config/config.ini'
    if not overlay.is_file():raise ValueError('缺少已准备的数字人配置覆盖。')
    data=root/'app/heygem-data';output=root/'app/output'
    data.mkdir(parents=True,exist_ok=True);output.mkdir(parents=True,exist_ok=True)
    return OwnedWslProcess(root,['/usr/bin/python',linux_mount_path(root/'app/avatar_vendor_entry.py')],
        stdout=stdout,mounts=[{'source':data,'target':'/code/data'},
        {'source':output,'target':'/code/output'},
        {'source':overlay,'target':'/code/config/config.ini','read_only':True}])


class AvatarRuntime:
    def __init__(self,root):
        self.root=Path(root).resolve();self._lock=threading.RLock();self._transition=threading.Lock()
        self.owner=None;self.log=None;self.selected='none';self.state='off';self.error='';self._closing=False

    def options(self):
        ready=False;reason='需要已验证的Windows专用WSL环境。'
        if os.name=='nt':
            try:
                from wsl_process import verified_distro
                verified_distro(self.root)
                ready=(self.root/'runtime/avatar-config/config.ini').is_file()
            except (OSError,ValueError,KeyError):pass
        result=[]
        for item in BACKENDS:
            available=item['id']=='none' or (item['id']=='official-wsl-rtx50' and ready)
            result.append(dict(item,available=available,unavailableReason='' if available else
                ('实验后端尚未完成正式接入。' if item['experimental'] else reason)))
        return result

    def is_ready(self):
        with self._lock:
            return (self.state=='ready' and self.selected=='official-wsl-rtx50'
                    and self.owner is not None and self.owner.process.poll() is None)

    def status(self):
        with self._lock:
            state=self.state;error=self.error
            if state=='ready' and self.owner and self.owner.process.poll() is not None:
                state='error';error='数字人进程已退出；请关闭后重试，未自动切换其他后端。'
            return {'selected':self.selected,'state':state,'ready':self.is_ready(),'error':error,
                    'owned':self.owner is not None,'options':self.options()}

    def _save(self,identifier):
        path=self.root/'app/config/avatar.local.json';path.parent.mkdir(parents=True,exist_ok=True)
        value={'enabled':identifier!='none','engine':'official-wsl-rtx50' if identifier=='none' else identifier}
        from wsl_process import write_json
        write_json(path,value)

    def _stop_owner(self):
        with self._lock:owner=self.owner
        if owner:
            owner.stop() # keep the retained owner if stop acknowledgement fails
            with self._lock:self.owner=None
        if self.log:self.log.close();self.log=None

    def select(self,identifier,persist=True):
        option=next((x for x in self.options() if x['id']==identifier),None)
        if not option:raise ValueError('未知数字人后端。')
        if not option['available']:raise ValueError(option['unavailableReason'])
        with self._transition:
            if self._closing:raise RuntimeError('项目正在停止。')
            if identifier==self.selected and ((identifier=='none' and self.owner is None and self.state=='off') or self.is_ready()):
                if persist:self._save(identifier)
                return self.status()
            if identifier=='none':
                with self._lock:self.state='stopping'
                try:self._stop_owner()
                except Exception as exc:
                    with self._lock:self.state='error';self.error=str(exc)
                    raise
                if persist:self._save(identifier)
                with self._lock:self.selected='none';self.state='off';self.error=''
                return self.status()
            with self._lock:self.state='starting';self.error=''
            try:
                self._stop_owner()
                logs=self.root/'app/logs';logs.mkdir(parents=True,exist_ok=True)
                self.log=(logs/'ui-avatar.log').open('ab')
                self.owner=start_owned_duix(self.root,self.log)
                opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                deadline=time.monotonic()+180
                while time.monotonic()<deadline:
                    if self._closing:raise RuntimeError('项目正在停止。')
                    if self.owner.process.poll() is not None:raise RuntimeError('数字人启动失败，详见ui-avatar.log。')
                    try:
                        with opener.open('http://127.0.0.1:8383/easy/query?code=project-readiness',timeout=1) as r:
                            if json.load(r).get('code')==10004:break
                    except (OSError,ValueError):pass
                    time.sleep(.25)
                else:raise RuntimeError('数字人API启动超时。')
                if persist:self._save(identifier)
                with self._lock:self.selected=identifier;self.state='ready'
            except Exception as exc:
                try:self._stop_owner()
                finally:
                    with self._lock:self.state='error';self.error=str(exc)
                raise
            return self.status()

    def restore(self):
        try:
            settings=deployment_settings(self.root)
            if settings['enabled']:self.select(settings['engine'],persist=False)
        except Exception as exc:
            with self._lock:self.state='error';self.error=str(exc)

    def close(self):
        self._closing=True
        with self._transition:
            with self._lock:self.state='stopping'
            self._stop_owner()
            with self._lock:self.state='off';self.selected='none'
