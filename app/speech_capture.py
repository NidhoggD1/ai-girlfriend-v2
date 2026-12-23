"""Explicit, bounded local test capture. Disabled unless a live consent session exists."""
import json
from pathlib import Path
import re
import threading
import time
import uuid
import wave

ROOT = Path(__file__).resolve().parents[1]
LOCK = threading.Lock()


def capture_pcm(pcm: bytes, metadata: dict, *, root=ROOT):
    with LOCK:
        base = Path(root) / 'runtime/speech-capture'
        try:
            session = json.loads((base/'session.json').read_text(encoding='utf-8'))
            now = time.time()
            if (session.get('enabled') is not True or not re.fullmatch('[a-f0-9]{32}',session['id'])
                    or not 0 < session['expires']-session['started'] <= 900
                    or not session['started'] <= now < session['expires']
                    or type(session['limit']) is not int or not 1 <= session['limit'] <= 6):
                return None
            # No partial files for oversized recordings, no unbounded disk growth.
            if not 0 < len(pcm) <= 30*16000*2 or len(pcm)%2: return None
            directory = base/session['id']
            directory.mkdir(parents=True,exist_ok=True)
            if len(list(directory.glob('*.wav'))) >= session['limit']: return None
            target = directory/(uuid.uuid4().hex+'.wav')
            with wave.open(str(target),'wb') as audio:
                audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(16000);audio.writeframes(pcm)
            details = {k:metadata.get(k) for k in ('turn_id','revision','transcript','language','rms')}
            details.update(created=now,seconds=len(pcm)/32000,sample_rate=16000,source='post-VAD STT input, not raw microphone')
            target.with_suffix('.json').write_text(json.dumps(details,ensure_ascii=False,indent=2),encoding='utf-8')
            return str(target)
        except (OSError,ValueError,KeyError,TypeError):
            # Capture failure must never break conversation or enable recording.
            return None
