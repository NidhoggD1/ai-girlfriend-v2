"""Read-only Windows avatar prerequisites; never installs, imports or starts WSL."""
import argparse
import json
import re
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]


def restart_pending(record, modified_at, booted_at):
    """A historical 'restart required' is cleared by an actual later boot."""
    if not record.get('restartRequired', False): return False
    return booted_at is None or booted_at < modified_at-5


def windows_boot_time():
    if os.name != 'nt': return None
    import ctypes
    ticks=ctypes.windll.kernel32.GetTickCount64
    ticks.restype=ctypes.c_ulonglong
    ticks.argtypes=[]
    return time.time()-ticks()/1000


def official_source_status(folder):
    archive=folder/'rootfs.tar';metadata=folder/'provenance.json'
    if not archive.is_file() or not metadata.is_file(): return {'state':'not_acquired'}
    try:
        record=json.loads(metadata.read_text(encoding='utf-8'))
        if not re.fullmatch(r'guiji2025/duix\.avatar-5090@sha256:[0-9a-f]{64}',record.get('image','')):
            raise ValueError('Unexpected source image')
        if not re.fullmatch(r'[0-9a-f]{64}',record.get('rootfs_sha256','')):
            raise ValueError('Missing verified archive hash')
        stat=archive.stat()
        unchanged=record.get('bytes')==stat.st_size and record.get('rootfs_mtime_ns')==stat.st_mtime_ns
        return {'state':'acquired_adapter_unverified' if unchanged else 'integrity_recheck_needed',
                'path':str(archive),'image':record['image'],'bytes':stat.st_size,
                'hash_checked_during_acquisition':True,'full_hash_rechecked_by_this_probe':False,
                'metadata_matches_previous_verification':unchanged,'actual_render_verified':False}
    except (OSError,ValueError,TypeError):return {'state':'invalid_provenance'}


def decode_console(data):
    if not data:return ''
    if data.startswith((b'\xff\xfe',b'\xfe\xff')):return data.decode('utf-16',errors='replace').strip()
    if data.count(b'\0')>len(data)//8:return data.decode('utf-16-le',errors='replace').strip()
    return data.decode('utf-8',errors='replace').strip()


def command(args, timeout=15):
    try:
        result=subprocess.run(args,capture_output=True,stdin=subprocess.DEVNULL,timeout=timeout)
        return {'returncode':result.returncode,'stdout':decode_console(result.stdout),
                'stderr':decode_console(result.stderr)}
    except (OSError,subprocess.TimeoutExpired) as exc:
        return {'returncode':None,'stdout':'','stderr':str(exc)}


def classify(*, wsl_ready, archive_present, distro_present, ffmpeg_present, avatar_present, restart_pending):
    blockers=[]
    if restart_pending:blockers.append('restart_then_verify_wsl')
    elif not wsl_ready:blockers.append('wsl_not_ready')
    if not archive_present and not distro_present:blockers.append('matching_engine_image_missing')
    if not ffmpeg_present:blockers.append('ffmpeg_missing')
    if not avatar_present:blockers.append('avatar_source_video_missing')
    return blockers


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    archives=[p for p in (ROOT/'engine/duix-rootfs.tar.gz',ROOT/'engine/duix-rootfs.tar') if p.is_file() and p.stat().st_size>0]
    setup=ROOT/'runtime/wsl-setup/state.json'
    prior=json.loads(setup.read_text(encoding='utf-8-sig')) if setup.exists() else {}
    runtime_setup=ROOT/'runtime/wsl-setup/runtime-state.json'
    runtime=json.loads(runtime_setup.read_text(encoding='utf-8-sig')) if runtime_setup.exists() else {}
    booted_at=windows_boot_time()
    needs_restart=(restart_pending(prior,setup.stat().st_mtime,booted_at) if setup.exists() else False)
    needs_restart=needs_restart or (restart_pending(runtime,runtime_setup.stat().st_mtime,booted_at) if runtime_setup.exists() else False)
    wsl=command(['wsl.exe','--status']) if os.name=='nt' else {'returncode':None,'stdout':'','stderr':'Windows-only avatar route'}
    ready=wsl['returncode']==0
    distros=command(['wsl.exe','--list','--quiet']) if ready else None
    names=[s.strip() for s in (distros or {}).get('stdout','').splitlines() if s.strip()] if distros and distros['returncode']==0 else []
    owned_distro=None
    if ready:
        try:
            sys.path.insert(0,str(ROOT/'app'))
            from wsl_process import verified_distro
            candidate=verified_distro(ROOT)
            if candidate in names:owned_distro=candidate
        except (OSError,ValueError,KeyError,ImportError):pass
    ffmpeg=ROOT/'runtime/ffmpeg/ffmpeg.exe'
    videos=[p for p in (ROOT/'app/heygem-data/input').glob('*.mp4') if p.is_file()]
    with socket.socket() as sock:
        sock.settimeout(.3);port_open=sock.connect_ex(('127.0.0.1',8383))==0
    disk=shutil.disk_usage(ROOT)
    official=official_source_status(ROOT/'engine/official-5090')
    acceptance_path=ROOT/'runtime/avatar-preflight/live/ui-report.json'
    acceptance={}
    if acceptance_path.exists():
        try:acceptance=json.loads(acceptance_path.read_text(encoding='utf-8'))
        except (OSError,ValueError):pass
    accepted=bool(owned_distro and official.get('metadata_matches_previous_verification')
        and acceptance.get('ui_render_verified') and acceptance.get('ui_media_endpoint_verified')
        and acceptance.get('manager_state_after_stop')=='stopped')
    if accepted:
        official.update(state='adapter_real_render_verified',actual_render_verified=True,
                        acceptance_report=str(acceptance_path))
    report={'read_only':True,'windows_primary':True,'system_changed_by_this_probe':False,
            'wsl_status':wsl,'wsl_setup_prior_record':prior,'wsl_runtime_install':runtime,
            'current_restart_pending':needs_restart,'windows_boot_time_unix':booted_at,'distros':names,
            'verified_project_distro':owned_distro,
            'matching_archive_candidates':[{'path':str(p),'bytes':p.stat().st_size,'compatibility':'not verified by filename'} for p in archives],
            'official_rtx50_source':official,
            'project_ffmpeg_present':ffmpeg.is_file(),'project_avatar_video_count':len(videos),
            'renderer_port_8383_open':port_open,'renderer_api_compatibility':'not assessed; port presence is not proof of a project engine',
            'disk_free_gib':round(disk.free/1024**3,2),'original_rootfs_import_min_gib':20,
            'default_source_launcher_avatar':'disabled by default; explicit controller opt-in, user material and activation still required',
            'previous_real_render_verified':accepted,
            'blockers':classify(wsl_ready=ready,archive_present=bool(archives),distro_present=bool(owned_distro),
                                ffmpeg_present=ffmpeg.is_file(),avatar_present=bool(videos),restart_pending=needs_restart),
            'scope_limit':'This is prerequisite inspection, not a successful digital-human render or GPU coexistence acceptance.'}
    if official['state']=='acquired_adapter_unverified' and 'matching_engine_image_missing' in report['blockers']:
        report['blockers'].remove('matching_engine_image_missing')
        report['blockers'].append('official_engine_adapter_not_verified')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'blockers':report['blockers'],'disk_free_gib':report['disk_free_gib'],'ffmpeg':report['project_ffmpeg_present']},ensure_ascii=False))


if __name__=='__main__':main()
