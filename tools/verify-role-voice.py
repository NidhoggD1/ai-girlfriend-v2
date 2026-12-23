"""Feed only synthetic 16-kHz mono PCM into a dedicated role QA launcher.
No microphone input. A real upstream text request may be made (no retry).
"""
import argparse, asyncio, base64, json, time, wave
from pathlib import Path
import websockets
async def main():
    p=argparse.ArgumentParser()
    p.add_argument('home',type=Path)
    p.add_argument('--allow-test-turn',action='store_true',required=True)
    args=p.parse_args()
    root=Path(__file__).resolve().parents[1]
    if args.home.resolve().parent != (root/'runtime').resolve() or not args.home.name.startswith('role-check-'):
        p.error('requires the dedicated QA runtime folder')
    pcm=(args.home/'question.pcm').read_bytes()
    audio=bytearray(); timeline=[]; reply=[]; heard=[]
    start=time.monotonic()
    async with websockets.connect('ws://127.0.0.1:7860/ws/chat?client_id=role-acceptance&role=1',max_size=2**24,proxy=None) as ws:
        first=json.loads(await ws.recv());assert first['type']=='session.created',first['type']
        async def send():
            for i in range(0,len(pcm),1280):
                await ws.send(json.dumps({'type':'input_audio_buffer.append','audio':base64.b64encode(pcm[i:i+1280]).decode()}))
                await asyncio.sleep(.04)
            await ws.send('{"type":"input_audio_buffer.commit"}')
        task=asyncio.create_task(send())
        try:
            async with asyncio.timeout(105):
                async for raw in ws:
                    e=json.loads(raw);k=e['type']
                    if k not in [v[0] for v in timeline]: timeline.append([k,round(time.monotonic()-start,2)])
                    if k=='conversation.item.input_audio_transcription.completed':heard.append(e.get('transcript',''))
                    if k.endswith('audio_transcript.done'):reply.append(e.get('transcript',''))
                    if k.endswith('audio.delta'):audio.extend(base64.b64decode(e['delta']))
                    if k=='response.done':break
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            report={'events':timeline,'asr':heard,'reply':reply,'pcm_bytes':len(audio)}
            (args.home/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
            print(json.dumps(report,ensure_ascii=False))
    assert any(heard) and any(reply) and len(audio)>3200
    with wave.open(str(args.home/'response.wav'),'wb') as f:
        f.setparams((1,2,16000,0,'NONE','not compressed'));f.writeframes(audio)
if __name__=='__main__':asyncio.run(main())
