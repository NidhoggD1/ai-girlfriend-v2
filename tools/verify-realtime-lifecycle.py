"""Real protocol handlers, no microphone, models, network or saved memory.

Run using runtime/voice-env/Scripts/python.exe. Optionally export the actual
server events for the browser consumer regression test via --fixture PATH.
"""
from pathlib import Path
from queue import Queue
import argparse
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app/speech-to-speech/src'))
from openai.types.realtime import ResponseCreateEvent
from speech_to_speech.api.openai_realtime.service import RealtimeService
from speech_to_speech.pipeline.events import AssistantTextEvent

parser = argparse.ArgumentParser()
parser.add_argument('--fixture', type=Path)
args = parser.parse_args()
service = RealtimeService(text_prompt_queue=Queue())
conn = service.register()
pcm = bytes(320)
fixture = []

def text(value):
    return service.dispatch_pipeline_event(conn, AssistantTextEvent(text=value))

def types(events):
    return [e.type for e in events]

def check_turn(events):
    assert types(events).count('response.created') == 1, types(events)
    assert events[0].type == 'response.created'
    response_id = events[0].response.id
    assert response_id
    for event in events[1:]:
        assert getattr(event, 'response_id', None) or getattr(event, 'response', None)
        assert (getattr(event, 'response_id', None) or event.response.id) == response_id
    assert events[-1].type == 'response.done'

# The real failure: a transcript allocates an implicit response before audio.
events = text('语音链路测试。')
assert types(events) == ['response.created', 'response.output_audio_transcript.done']
events += text('第二段。')
events += service.encode_audio_chunk(conn, pcm)
events += service.finish_response(conn)
check_turn(events)
fixture = [e.model_dump(mode='json') for e in events]

# Audio-first and explicit-response paths must not produce duplicate created.
events = service.encode_audio_chunk(conn, pcm) + text('音频先到。') + service.finish_response(conn)
check_turn(events)
created = service.response.handle_response_create(conn, ResponseCreateEvent(type='response.create'))
assert created.type == 'response.created'
events = [created] + text('显式回复。') + service.encode_audio_chunk(conn, pcm) + service.finish_response(conn)
check_turn(events)

# Text-only, cancellation and the next fresh turn retain correct lifecycles.
created = service.response.handle_response_create(conn, ResponseCreateEvent(
    type='response.create', response={'output_modalities': ['text']}))
events = [created] + text('纯文字。') + service.finish_response(conn)
check_turn(events)
assert 'response.output_text.delta' in types(events)
events = text('尚未说完。') + service.response.handle_response_cancel(conn)
check_turn(events)
assert events[-1].response.status == 'cancelled'
events = text('新一轮。') + service.encode_audio_chunk(conn, pcm) + service.finish_response(conn)
check_turn(events)
assert events[0].response.id != fixture[0]['response']['id']
service.unregister(conn)
if args.fixture:
    args.fixture.parent.mkdir(parents=True, exist_ok=True)
    args.fixture.write_text(json.dumps(fixture, ensure_ascii=False), encoding='utf-8')
print('Realtime lifecycle: text-first, audio-first, explicit, text-only, cancel and next turn: PASS')
