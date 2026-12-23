import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('speech_latency_report', ROOT/'tools/report-speech-latency.py')
probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)


def line(ms, text):
    return f'2026-10-31 01:00:{ms//1000:02},{ms%1000:03} - [pipeline 0] test - INFO - {text}'


class SpeechLatencyReportTests(unittest.TestCase):
    def test_first_segment_not_last_and_no_transcripts(self):
        data = probe.report([
            line(0, 'Client connected to pipeline 0 (session s1)'),
            line(100, 'Speech soft-ended (turn=turn_1 rev=0)'),
            line(200, 'speech_timing stage=stt turn=turn_1 rev=0 audio_ms=1000 elapsed_ms=90'),
            'USER: private message must not enter a metrics report',
            line(800, 'speech_timing stage=tts turn=turn_1 elapsed_ms=500 audio_ms=2000'),
            line(1500, 'speech_timing stage=tts turn=turn_1 elapsed_ms=400 audio_ms=2000')])
        row = data['turns'][0]
        self.assertEqual(row['soft_end_to_first_tts_ready_ms'], 700)
        self.assertEqual(row['first_tts_ms'], 500)
        self.assertEqual(row['tts_segments'], 2)
        self.assertNotIn('private message', str(data))

    def test_reused_turn_ids_do_not_merge_across_connections(self):
        data = probe.report([
            line(0, 'Client connected to pipeline 0 (session s1)'),
            line(100, 'speech_timing stage=stt turn=turn_1 rev=0 audio_ms=1000 elapsed_ms=90'),
            line(200, 'speech_timing stage=tts turn=turn_1 elapsed_ms=80 audio_ms=1000'),
            line(300, 'Client connected to pipeline 0 (session s2)'),
            line(400, 'speech_timing stage=stt turn=turn_1 rev=0 audio_ms=2000 elapsed_ms=190'),
            line(700, 'speech_timing stage=tts turn=turn_1 elapsed_ms=280 audio_ms=2000')])
        self.assertEqual([r['session'] for r in data['turns']], ['s1', 's2'])
        self.assertEqual([r['first_tts_ms'] for r in data['turns']], [80, 280])

    def test_revision_missing_in_tts_is_not_guessed(self):
        data = probe.report([
            line(0, 'Client connected to pipeline 0 (session s1)'),
            line(100, 'speech_timing stage=stt turn=turn_1 rev=0 audio_ms=1000 elapsed_ms=90'),
            line(200, 'speech_timing stage=stt turn=turn_1 rev=1 audio_ms=2000 elapsed_ms=190'),
            line(300, 'speech_timing stage=tts turn=turn_1 elapsed_ms=280 audio_ms=2000')])
        for row in data['turns']:
            self.assertEqual(row['tts_attribution'], 'ambiguous_revision')
            self.assertNotIn('first_tts_ms', row)

    def test_partial_log_without_session_boundary_stays_uncorrelated(self):
        data = probe.report([line(100, 'speech_timing stage=stt turn=turn_1 rev=0 elapsed_ms=90')])
        self.assertEqual(data['turns'], [])

    def test_explicit_tts_revision_is_not_mixed_with_a_revised_turn(self):
        data=probe.report([
            line(0,'Client connected to pipeline 0 (session s1)'),
            line(100,'speech_timing stage=stt turn=turn_1 rev=0 audio_ms=1000 elapsed_ms=90'),
            line(200,'speech_timing stage=stt turn=turn_1 rev=1 audio_ms=2000 elapsed_ms=190'),
            line(300,'speech_timing stage=tts turn=turn_1 rev=0 elapsed_ms=180 audio_ms=1000'),
            line(500,'speech_timing stage=tts turn=turn_1 rev=1 elapsed_ms=280 audio_ms=2000')])
        self.assertEqual([r['first_tts_ms'] for r in data['turns']],[180,280])


if __name__ == '__main__': unittest.main()
