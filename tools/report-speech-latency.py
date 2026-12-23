"""Read-only server-side voice latency report, without transcripts or recordings.

Soft-end is the VAD log boundary, not the physical end of speech. TTS-ready is
the first synthesis completion, not browser playback. No bridge events are
joined by timestamp alone: they lack a shared turn ID. Revisions whose TTS
logs lack a revision ID remain ambiguous instead of guessing attribution.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
STAMP = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})')
PIPELINE = re.compile(r'\[pipeline (\d+)\]')
CONNECT = re.compile(r'Client connected to pipeline (\d+) \(session ([\w-]+)\)')
TURN = re.compile(r'\bturn=(\S+)')
REV = re.compile(r'\brev=(\d+)')


def field(line, name, cast=float):
    match = re.search(r'\b'+re.escape(name)+r'=([0-9.]+)', line)
    return cast(match.group(1)) if match else None


def report(lines, limit=12):
    sessions = {}; rows = {}; revisions = {}; tts_events = []
    for line in lines:
        stamp = STAMP.match(line)
        if not stamp: continue
        at = datetime.strptime(stamp.group(1), '%Y-%m-%d %H:%M:%S,%f')
        connected = CONNECT.search(line)
        if connected:
            sessions[connected.group(1)] = connected.group(2)
            continue
        pipeline = PIPELINE.search(line); turn = TURN.search(line)
        if not pipeline or not turn: continue
        p = pipeline.group(1); t = turn.group(1).rstrip('),')
        session = sessions.get(p)
        # A partial log lacking the connection boundary cannot distinguish
        # reused turn_1 IDs from different sessions. Leave it uncorrelated.
        if session is None: continue
        identity = (session, p, t)
        rev = REV.search(line)
        if 'speech_timing stage=tts ' in line:
            tts_events.append((identity, int(rev.group(1)) if rev else None,
                               at, field(line, 'elapsed_ms'), field(line, 'audio_ms')))
            continue
        if rev is None: continue
        r = int(rev.group(1)); key = identity + (r,)
        if not ('Speech started (confirmed' in line or 'Speech soft-ended' in line or 'speech_timing stage=stt ' in line):
            continue
        revisions.setdefault(identity, set()).add(r)
        row = rows.setdefault(key, dict(session=session, pipeline=int(p), turn=t, revision=r))
        if 'Speech started (confirmed' in line: row['vad_confirmed_at'] = at
        elif 'Speech soft-ended' in line: row['vad_soft_end_at'] = at
        elif 'speech_timing stage=stt ' in line:
            row['stt_ready_at'] = at
            row['stt_ms'] = field(line, 'elapsed_ms')
            row['input_audio_ms'] = field(line, 'audio_ms')
    for identity, explicit_rev, at, elapsed, audio_ms in tts_events:
        known = revisions.get(identity, set())
        if explicit_rev is not None:
            key = identity+(explicit_rev,)
            if key not in rows: continue
        elif len(known) != 1:
            for r in known: rows[identity+(r,)]['tts_attribution'] = 'ambiguous_revision'
            continue
        else: key = identity+(next(iter(known)),)
        row = rows[key]
        if 'stt_ready_at' not in row or at < row['stt_ready_at']: continue
        # Multiple sentences contribute events; first readiness is not replaced
        # by the end of the last sentence.
        row.setdefault('first_tts_ready_at', at)
        row.setdefault('first_tts_ms', elapsed)
        row.setdefault('first_output_audio_ms', audio_ms)
        row['tts_segments'] = row.get('tts_segments', 0) + 1
    result = []
    for row in rows.values():
        if 'stt_ready_at' not in row: continue
        soft = row.get('vad_soft_end_at'); stt = row['stt_ready_at']; tts = row.get('first_tts_ready_at')
        row['soft_end_to_stt_ready_ms'] = round((stt-soft).total_seconds()*1000) if soft and stt >= soft else None
        row['soft_end_to_first_tts_ready_ms'] = round((tts-soft).total_seconds()*1000) if soft and tts and tts >= soft else None
        row['stt_ready_to_first_tts_ready_ms'] = round((tts-stt).total_seconds()*1000) if tts else None
        for key, value in list(row.items()):
            if isinstance(value, datetime): row[key] = value.isoformat(timespec='milliseconds')
        result.append(row)
    result.sort(key=lambda row: row['stt_ready_at'])
    result = result[-limit:]
    metrics = {}
    for name in ('stt_ms','first_tts_ms','soft_end_to_first_tts_ready_ms'):
        values = [r[name] for r in result if r.get(name) is not None]
        metrics[name] = dict(samples=len(values), median=median(values) if values else None,
                             maximum=max(values) if values else None)
    return dict(schema_version=1, read_only=True, contains_transcripts=False, raw_audio_saved=False,
                limitations=['VAD soft-end is not the physical last spoken sample.',
                             'First TTS-ready is server synthesis completion, not sound reaching the speaker.',
                             'No model TTFT inferred from uncorrelated bridge logs.',
                             'TTS with multiple known turn revisions is not attributed.',
                             'Session boundaries come from logs; this is not cross-process distributed tracing.'],
                metrics=metrics, turns=result)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--log', type=Path, default=ROOT/'app/logs/source-speech.log')
    parser.add_argument('--limit', type=int, default=12)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if not 1 <= args.limit <= 1000: parser.error('limit must be 1..1000')
    with args.log.open(encoding='utf-8', errors='replace') as lines: data = report(lines, args.limit)
    text = json.dumps(data, ensure_ascii=False, indent=2)+'\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding='utf-8')
        print(json.dumps(data['metrics'], ensure_ascii=False))
    else: print(text)


if __name__ == '__main__': main()
