"""Real controller stop with an active UI-owned renderer; no saved-PID kills."""
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

import httpx

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'app'))
from owned_process import OwnedProcess
from wsl_process import verified_distro,linux_mount_path


def main():
    config=ROOT/'app/config/avatar.local.json';before=config.read_bytes() if config.exists() else None
    report={'test':'real project controller stop with UI-owned WSL avatar',
            'global_wsl_stop_called':False,'saved_pid_kill_called':False}
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    unrelated=OwnedProcess([sys.executable,'-c',f'import socket,time;s=socket.socket();s.bind(("127.0.0.1",{port}));s.listen();time.sleep(600)'])
    def listening():
        with socket.socket() as s:return s.connect_ex(('127.0.0.1',port))==0
    with httpx.Client(trust_env=False,timeout=210) as c:
        def control(action):
            s=c.get('http://127.0.0.1:7861/status').json();assert Path(s['root']).resolve()==ROOT
            html=c.get('http://127.0.0.1:7861/').text
            token=re.search(r'const token = "([A-Za-z0-9_-]+)"',html).group(1)
            r=c.post('http://127.0.0.1:7861/'+action,headers={'X-Control-Token':token,'Origin':'http://127.0.0.1:7861'});r.raise_for_status()
        try:
            status=c.get('http://127.0.0.1:7860/api/avatar-backend').json();assert status['selected']=='none'
            start=time.time()
            r=c.put('http://127.0.0.1:7860/api/avatar-backend',json={'backend':'official-wsl-rtx50'});r.raise_for_status();assert r.json()['ready']
            assert listening()
            candidates=[]
            for folder in (ROOT/'runtime/avatar-control').iterdir():
                if folder.stat().st_ctime<start-1:continue
                plan=json.loads((folder/'plan.json').read_text())
                if plan['command']==['/usr/bin/python',linux_mount_path(ROOT/'app/avatar_vendor_entry.py')]:candidates.append(folder)
            assert len(candidates)==1,'Ambiguous namespace ownership fixture'
            folder=candidates[0]
            control('stop')
            assert c.get('http://127.0.0.1:7861/status').json()['state']=='stopped'
            assert listening() and unrelated.process.poll() is None
            deadline=time.monotonic()+25;gone=False
            while time.monotonic()<deadline:
                p=subprocess.run(['wsl.exe','-d',verified_distro(ROOT),'--user','root','--exec','/usr/bin/python',
                    linux_mount_path(ROOT/'app/wsl_supervisor.py'),'inspect',linux_mount_path(folder/'plan.json')],
                    capture_output=True,timeout=10)
                if p.returncode==0 and json.loads(p.stdout).get('namespace_gone'):gone=True;break
                time.sleep(.25)
            assert gone,'Owned namespace exit could not be verified'
            report.update(namespace_exit_verified=True,unrelated_listener_preserved=True)
        finally:
            # The only persisted test change was our own selection above.
            if config.exists():
                value=json.loads(config.read_text())
                assert value=={'enabled':True,'engine':'official-wsl-rtx50'},'Concurrent configuration change; not overwriting'
                if before is None:config.unlink()
                else:config.write_bytes(before)
            control('start')
            deadline=time.monotonic()+300
            while time.monotonic()<deadline:
                s=c.get('http://127.0.0.1:7861/status').json()
                if s['state']=='running':break
                time.sleep(2)
            assert s['state']=='running'
            report['project_restored']=True
            report['backend_restored']=c.get('http://127.0.0.1:7860/api/avatar-backend').json()['selected']
            unrelated.stop()
            out=ROOT/'runtime/avatar-switch/project-stop.json'
            out.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
