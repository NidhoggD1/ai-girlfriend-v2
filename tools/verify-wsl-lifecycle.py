"""Owned disposable namespace fixtures only; no renderer or distro shutdown."""
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
from wsl_process import OwnedWslProcess, linux_mount_path


def wait_for(test,timeout=25):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        if test():return
        time.sleep(.1)
    raise AssertionError('Fixture timed out')


def main():
    out=ROOT/'runtime/avatar-preflight/lifecycle';out.mkdir(parents=True,exist_ok=True)
    processes=[];results={}
    def fixture(name,ttl=15):
        marker=out/(name+'.heartbeat')
        marker.unlink(missing_ok=True)
        child="import pathlib,time; p=pathlib.Path("+repr(linux_mount_path(marker))+"); exec('while True:\\n p.write_text(str(time.time()))\\n time.sleep(.1)')"
        command=['/usr/bin/python','-c',"import subprocess,time; subprocess.Popen(['/usr/bin/python','-c',"+repr(child)+"]); time.sleep(300)"]
        log=(out/(name+'.log')).open('w',encoding='utf-8')
        p=OwnedWslProcess(ROOT,command,cwd='/tmp',stdout=log,lease_seconds=ttl)
        processes.append((p,log))
        wait_for(lambda:marker.exists())
        assert p.state().get('state')=='running',p.state()
        return p,marker
    def stopped(p,marker):
        wait_for(lambda:p.state().get('state')=='stopped')
        before=marker.read_text();time.sleep(.6)
        assert marker.read_text()==before,'Descendant still writing after stop'
    try:
        a,ma=fixture('normal-a');b,mb=fixture('unrelated-b')
        a.stop();stopped(a,ma)
        old=mb.read_text();time.sleep(.6)
        assert old!=mb.read_text() and b.process.poll() is None
        results['normal_stop_preserves_other_namespace']=True
        b.stop();stopped(b,mb)
        c,mc=fixture('lease-expiry',2)
        c._end.set();c._heartbeat.join(2) # simulate loss of host heartbeats
        stopped(c,mc);results['lease_expiry_kills_descendants']=True;c.stop()
        d,md=fixture('host-job-exit')
        d._owned.stop() # only the retained Windows job owned by this fixture
        wait_for(d.reconcile_exit)
        stopped(d,md);results['host_job_exit_kills_descendants']=True;d.stop()
        results['passed']=True
    finally:
        for p,log in reversed(processes):
            try:p.stop()
            finally:log.close()
        (out/'results.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
    print(json.dumps(results))


if __name__=='__main__':main()
