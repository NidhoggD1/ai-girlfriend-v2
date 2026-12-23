"""Acquire the vendor's pinned RTX50 OCI filesystem without Docker Desktop.

crane exports OCI whiteouts correctly. No host extraction, distro import,
image execution, user registry credentials, system PATH or firewall changes.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import time

ROOT=Path(__file__).resolve().parents[1]


def sha256(path):
    h=hashlib.sha256()
    with path.open('rb') as file:
        for block in iter(lambda:file.read(8*1024**2),b''):h.update(block)
    return h.hexdigest()


def main():
    manifest_path=ROOT/'runtime/avatar-preflight/official-5090-image.json'
    metadata=json.loads(manifest_path.read_text(encoding='utf-8'))
    assert metadata['repository']=='guiji2025/duix.avatar-5090'
    assert metadata['digest'].startswith('sha256:') and len(metadata['digest'])==71
    image=metadata['repository']+'@'+metadata['digest']
    tool=ROOT/'runtime/avatar-tools/crane.exe'
    provenance=json.loads(tool.with_name('provenance.json').read_text(encoding='utf-8'))
    assert sha256(tool)==provenance['executable_sha256'],'Tool provenance mismatch'
    out=ROOT/'engine/official-5090';out.mkdir(parents=True,exist_ok=True)
    target=out/'rootfs.tar';partial=out/'rootfs.partial.tar'
    state_path=ROOT/'runtime/avatar-preflight/acquisition-progress.json'
    state={'image':image,'source':metadata['source'],'state':'checking','host_extracted':False,
           'distro_imported':False,'image_executed':False}
    def save():state_path.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    env=os.environ.copy()
    temporary=ROOT/'runtime/avatar-tools/tmp';temporary.mkdir(exist_ok=True)
    config=ROOT/'runtime/avatar-tools/anonymous-config';config.mkdir(exist_ok=True)
    auth=config/'config.json';auth.write_text('{"auths":{}}',encoding='utf-8')
    home=ROOT/'runtime/avatar-tools/empty-home';home.mkdir(exist_ok=True)
    env.update({'TEMP':str(temporary),'TMP':str(temporary),'TMPDIR':str(temporary),
                'DOCKER_CONFIG':str(config),'REGISTRY_AUTH_FILE':str(auth),'HOME':str(home),'USERPROFILE':str(home)})
    try:
        if target.exists():
            record=out/'provenance.json'
            assert record.exists(),'Untracked existing rootfs; not overwritten'
            previous=json.loads(record.read_text(encoding='utf-8'))
            assert previous['image']==image and sha256(target)==previous['rootfs_sha256']
            state['state']='verified_existing';save();print('Pinned existing rootfs verified.');return
        minimum=max(45*1024**3,metadata['compressed_bytes']*4+20*1024**3)
        assert shutil.disk_usage(out).free>=minimum,'Insufficient project-drive headroom for rootfs and WSL import'
        assert not partial.exists(),'Previous partial export retained; inspect before explicitly retrying'
        with (out/'export.log').open('ab') as log:
            process=subprocess.Popen([str(tool),'export','--platform','linux/amd64',image,str(partial)],
                env=env,cwd=ROOT,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            state.update(state='exporting_official_filesystem',pid=process.pid);save()
            last=-1
            while process.poll() is None:
                size=partial.stat().st_size if partial.exists() else 0
                state['exported_bytes']=size;save()
                gib=size//1024**3
                if gib!=last:print('Official avatar rootfs exported',gib,'GiB',flush=True);last=gib
                time.sleep(5)
            assert process.returncode==0,'Official image export failed; see engine/official-5090/export.log'
        state['state']='verifying_filesystem_archive';save()
        paths=[]
        with tarfile.open(partial,'r:') as archive:
            for member in archive:
                name=member.name.removeprefix('./').removeprefix('/')
                if name in ('code/app_local.py','bin/bash','usr/bin/bash') or (
                    name.startswith('code/') and name.endswith(('.pth','.pt','.onnx'))):paths.append(name)
        assert 'code/app_local.py' in paths,'Vendor image API differs; rootfs not activated'
        digest=sha256(partial)
        assert partial.resolve().is_relative_to(ROOT) and target.resolve().is_relative_to(ROOT)
        partial.replace(target)
        image_config=subprocess.run([str(tool),'config',image],env=env,capture_output=True,check=True).stdout
        (out/'image-config.json').write_bytes(image_config)
        record={'image':image,'source':metadata['source'],'rootfs_sha256':digest,'bytes':target.stat().st_size,
                'rootfs_mtime_ns':target.stat().st_mtime_ns,
                'export_tool':provenance,'backend_files':paths,'project_compatibility':'not yet executed or accepted',
                'docker_desktop_installed':False,'user_credentials_used':False}
        (out/'provenance.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        state.update(state='official_rootfs_acquired_not_activated',rootfs_sha256=digest,bytes=target.stat().st_size);save()
        print('Official pinned rootfs acquired and hashed; no distro import or render performed.',flush=True)
    except Exception as exc:
        state.update(state='failed',error=str(exc));save();raise


if __name__=='__main__':main()
