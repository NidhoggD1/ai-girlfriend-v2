"""Linux-side lease guardian with pidfd + private PID/mount namespaces.

Never finds/kills processes by saved PID, name, port, or distro. The retained
pidfd targets only the unshare process we created; its namespace dies with it.
"""
import argparse
import ctypes
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time


def atomic_json(path, value):
    path=Path(path);temporary=path.with_suffix('.writing')
    temporary.write_text(json.dumps(value),encoding='utf-8')
    for attempt in range(12):
        try:temporary.replace(path);return
        except PermissionError:
            if attempt==11:raise
            time.sleep(.05)


def lease_valid(value, token, now=None):
    now=time.time() if now is None else now
    return (isinstance(value,dict) and value.get('active') is True and value.get('token')==token
            and isinstance(value.get('expires'),(int,float)) and now<value['expires']<=now+35)


def alive(lease, token):
    for attempt in range(3):
        try:return lease_valid(json.loads(Path(lease).read_text(encoding='utf-8')),token)
        except OSError:
            if attempt==2:return False
            time.sleep(.01)
        except (ValueError,TypeError):return False


def process_identity(pid):
    # starttime is field 22; comm may contain spaces/parentheses.
    stat=Path('/proc/'+str(pid)+'/stat').read_text()
    return {'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            'pid':pid,'starttime':stat.rsplit(')',1)[1].split()[19]}


def namespace_gone(state):
    expected=state.get('namespace_identity')
    if not isinstance(expected,dict):return False
    try:return process_identity(int(expected['pid']))!=expected
    except FileNotFoundError:return True
    except (OSError,KeyError,TypeError,ValueError):return False


def validate_mounts(plan):
    root=Path(plan['project_mount_root']).resolve()
    allowed={'/code/data':'directory','/code/output':'directory','/code/config/config.ini':'file'}
    for mount in plan.get('mounts',[]):
        source=Path(mount['source']).resolve();target=mount['target']
        if target not in allowed or not source.is_relative_to(root):raise ValueError('Mount outside project contract')
        if allowed[target]=='directory' and not source.is_dir():raise ValueError('Missing project data directory')
        if allowed[target]=='file' and not source.is_file():raise ValueError('Missing project config overlay')


def namespace_child(plan):
    if not alive(plan['lease'],plan['token']):return 0
    validate_mounts(plan)
    for mount in plan.get('mounts',[]):
        target=Path(mount['target'])
        if target.suffix!='.ini':target.mkdir(parents=True,exist_ok=True)
        subprocess.run(['/usr/bin/mount','--bind',mount['source'],str(target)],check=True)
        if mount.get('read_only'):
            subprocess.run(['/usr/bin/mount','-o','remount,bind,ro',str(target)],check=True)
    if not alive(plan['lease'],plan['token']):return 0
    env={'PATH':'/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
         'HOME':'/root','USER':'root','LANG':'C.UTF-8','LC_ALL':'C.UTF-8',
         'LD_LIBRARY_PATH':'/usr/lib/wsl/lib:/usr/local/cuda/lib64',
         'PYTHONUNBUFFERED':'1','PYTHONNOUSERSITE':'1','HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1',
         'OMP_NUM_THREADS':'4','OPENBLAS_NUM_THREADS':'4'}
    os.chdir(plan.get('cwd','/code'))
    os.execvpe(plan['command'][0],plan['command'],env)


def supervise(plan_path):
    plan=json.loads(Path(plan_path).read_text(encoding='utf-8'))
    state=Path(plan['state']);child=None;pidfd=None;reason='lease_inactive'
    try:
        if not alive(plan['lease'],plan['token']):return 0
        if not hasattr(os,'pidfd_open') or not hasattr(signal,'pidfd_send_signal'):
            raise RuntimeError('pidfd support is required; no PID-only fallback')
        validate_mounts(plan)
        parent=os.getpid()
        def parent_death():
            # Covers guardian death between the fork and exec of unshare.
            libc=ctypes.CDLL(None,use_errno=True)
            if libc.prctl(1,signal.SIGKILL)!=0:os._exit(125)
            if os.getppid()!=parent:os._exit(125)
        child=subprocess.Popen(['/usr/bin/unshare','--mount','--pid','--fork','--kill-child=SIGKILL',
            '--mount-proc','--propagation','private',sys.executable,str(Path(__file__).resolve()),
            'namespace-child',str(plan_path)],stdin=subprocess.DEVNULL,preexec_fn=parent_death)
        pidfd=os.pidfd_open(child.pid)
        atomic_json(state,{'state':'running','supervisor_pid':os.getpid(),'namespace_owner_pid':child.pid,
                           'namespace_identity':process_identity(child.pid)})
        while child.poll() is None:
            if not alive(plan['lease'],plan['token']):reason='lease_ended';break
            readable,_,_=select.select([sys.stdin],[],[],.25)
            if readable and os.read(sys.stdin.fileno(),1)==b'':reason='host_stdin_closed';break
        else:reason='child_exited'
        return 0
    except BaseException as exc:
        reason=type(exc).__name__+': '+str(exc)
        return 1
    finally:
        if child is not None and child.poll() is None:
            if pidfd is None:
                # Only a just-created, retained Popen is involved. Do not fall
                # back to any externally saved PID or process-group discovery.
                child.terminate()
            else:
                try:signal.pidfd_send_signal(pidfd,signal.SIGTERM)
                except ProcessLookupError:pass
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if pidfd is None:child.kill()
                else:
                    try:signal.pidfd_send_signal(pidfd,signal.SIGKILL)
                    except ProcessLookupError:pass
                child.wait(timeout=5)
        if pidfd is not None:os.close(pidfd)
        atomic_json(state,{'state':'stopped','reason':reason,'child_returncode':child.returncode if child else None})


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['supervise','namespace-child','inspect']);parser.add_argument('plan')
    args=parser.parse_args()
    if args.action=='inspect':
        plan=json.loads(Path(args.plan).read_text(encoding='utf-8'))
        state=json.loads(Path(plan['state']).read_text(encoding='utf-8'))
        print(json.dumps({'namespace_gone':namespace_gone(state)}));raise SystemExit(0)
    if args.action=='supervise':raise SystemExit(supervise(args.plan))
    raise SystemExit(namespace_child(json.loads(Path(args.plan).read_text(encoding='utf-8'))))
