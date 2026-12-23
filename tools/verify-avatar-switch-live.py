"""Actual project UI lifecycle/preview; restores prior avatar configuration only."""
import hashlib
import json
from pathlib import Path
import subprocess
import time

import httpx

ROOT=Path(__file__).resolve().parents[1]


def main():
    out=ROOT/'runtime/avatar-switch';out.mkdir(parents=True,exist_ok=True)
    paths=[ROOT/'app/config/avatar.local.json',ROOT/'app/heygem-data/state.json']
    before={p:p.read_bytes() if p.exists() else None for p in paths}
    report={'production_character_selection_changed':False,'paid_api_called':False,'dot_called':False,
            'microphone_used':False,'test':'actual UI backend selection -> local TTS -> Duix -> media -> stop'}
    with httpx.Client(trust_env=False,timeout=210) as c:
        deadline=time.monotonic()+300
        while time.monotonic()<deadline:
            try:
                h=c.get('http://127.0.0.1:7860/health',timeout=3).json()
                if h.get('avatarRuntime') is not None and c.get('http://127.0.0.1:8791/health',timeout=3).json().get('loaded'):break
            except (httpx.HTTPError,ValueError):pass
            time.sleep(1)
        else:raise RuntimeError('Updated UI/TTS not ready')
        initial=c.get('http://127.0.0.1:7860/api/avatar-backend').json()
        assert initial['selected']=='none' and not initial['owned'],'Refusing to alter an already selected backend'
        try:
            rejected=c.put('http://127.0.0.1:7860/api/avatar-backend',json={'backend':'livetalking-musetalk15'})
            assert rejected.status_code==422
            report['experimental_rejection_preserves_selection']=c.get('http://127.0.0.1:7860/api/avatar-backend').json()['selected']=='none'
            started=time.monotonic()
            r=c.put('http://127.0.0.1:7860/api/avatar-backend',json={'backend':'official-wsl-rtx50'});r.raise_for_status()
            assert r.json()['ready'];report['start_seconds']=round(time.monotonic()-started,2)
            print('Owned non-realtime backend ready',flush=True)
            started=time.monotonic()
            r=c.post('http://127.0.0.1:7860/api/avatar-preview');r.raise_for_status();preview=r.json()
            report['preview_seconds']=round(time.monotonic()-started,2)
            assert preview['technicalFixture'] and not preview['selectionChanged']
            media=c.get('http://127.0.0.1:7860'+preview['videoUrl']);media.raise_for_status()
            assert media.headers['content-type'].startswith('video/mp4')
            video=out/'nonrealtime-preview.mp4';video.write_bytes(media.content)
            subprocess.run([str(ROOT/'runtime/ffmpeg/ffmpeg.exe'),'-v','error','-i',str(video),'-f','null','-'],check=True,capture_output=True)
            report.update(preview_verified=True,video_path=str(video),sha256=hashlib.sha256(media.content).hexdigest())
        finally:
            r=c.put('http://127.0.0.1:7860/api/avatar-backend',json={'backend':'none'});r.raise_for_status()
            assert not r.json()['owned'] and r.json()['state']=='off'
            report['stop_acknowledged']=True
            for path,previous in before.items():
                current=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
                old=json.loads(previous) if previous else {}
                if path.name=='state.json':
                    assert {k:v for k,v in current.items() if k!='lipsync_enabled'}=={k:v for k,v in old.items() if k!='lipsync_enabled'},'Concurrent state change; not restoring over it'
                else:assert current=={'enabled':False,'engine':'official-wsl-rtx50'}
                if previous is None:path.unlink(missing_ok=True)
                else:path.write_bytes(previous)
            report['config_restored_exactly']=all((p.read_bytes() if p.exists() else None)==b for p,b in before.items())
            report['project_status']=c.get('http://127.0.0.1:7861/status').json()['state']
            (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':main()
