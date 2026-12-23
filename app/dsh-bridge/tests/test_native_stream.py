import asyncio
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock

APP=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(APP/'dsh-bridge'),str(APP)]
import httpx
from fastapi import HTTPException
import native_stream
import text_provider
from text_provider import StreamEnd
from fastapi.testclient import TestClient
from types import SimpleNamespace
import server

ASYNC_CLIENT=httpx.AsyncClient


class ByteStream(httpx.AsyncByteStream):
    def __init__(self,frames):self.frames=frames;self.closed=False
    async def __aiter__(self):
        for data in self.frames:yield data
    async def aclose(self):self.closed=True


def sse(text='',finish=None,extra=None):
    delta={'content':text}
    if extra:delta.update(extra)
    return ('data: '+json.dumps({'choices':[{'delta':delta,'finish_reason':finish}]})+'\n\n').encode()


class StreamTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'conversation.json'
        self.lock=threading.Lock();self.lock.acquire();self.complete=Mock()
        self.options={'base_url':'http://127.0.0.1:11434/v1','api_key':'not-used',
                      'auth_mode':'none','model':'qwen3.5:9b','messages':[]}
    def tearDown(self):self.tmp.cleanup()
    def response(self):
        return native_stream.response(lock=self.lock,path=self.path,persona='test',prompt='本轮问题',
            background='',recalled='',options=self.options,on_completed=self.complete)

    async def test_upstream_stream_parser_auth_and_reasoning(self):
        stream=ByteStream([b': ping\n\n',sse(extra={'reasoning_content':'never spoken'}),
                          sse('第一句。'),sse('第二句。','stop'),b'data: [DONE]\n\n'])
        seen=[]
        def upstream(request):
            seen.append(request);return httpx.Response(200,stream=stream)
        with patch.object(text_provider.httpx,'AsyncClient',side_effect=lambda **kw:ASYNC_CLIENT(transport=httpx.MockTransport(upstream),**kw)):
            result=[item async for item in text_provider.generate_stream(**self.options)]
        self.assertEqual(result,['第一句。','第二句。',StreamEnd('stop')])
        self.assertTrue(stream.closed)
        self.assertNotIn('authorization',seen[0].headers)
        self.assertTrue(json.loads(seen[0].content)['stream'])
        self.assertEqual(json.loads(seen[0].content)['reasoning_effort'],'none')

    async def test_no_completion_marker_fails(self):
        stream=ByteStream([sse('partial')])
        with patch.object(text_provider.httpx,'AsyncClient',side_effect=lambda **kw:ASYNC_CLIENT(transport=httpx.MockTransport(lambda req:httpx.Response(200,stream=stream)),**kw)):
            with self.assertRaises(HTTPException):
                _=[x async for x in text_provider.generate_stream(**self.options)]
        self.assertTrue(stream.closed)

    async def test_first_text_before_completion_and_single_commit(self):
        gate=asyncio.Event()
        async def upstream(**kw):
            from reply_policy import NATIVE_REPLY_POLICY
            self.assertEqual(kw['messages'][-2]['content'],NATIVE_REPLY_POLICY)
            self.assertEqual(kw['messages'][-1]['content'],'本轮问题')
            yield '第一句话已经可以说了。'
            await gate.wait()
            yield '后半句。'
            yield StreamEnd('stop')
        with patch.object(native_stream,'generate_stream',side_effect=upstream):
            response=self.response();iterator=response.body_iterator
            await anext(iterator)
            first=await anext(iterator)
            self.assertIn('第一句话',first)
            self.assertFalse(self.path.exists());self.assertTrue(self.lock.locked())
            gate.set();rest=[part async for part in iterator]
        self.assertIn('[DONE]',''.join(rest))
        history=json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(history['turns'],[{'user':'本轮问题','assistant':'第一句话已经可以说了。后半句。'}])
        self.complete.assert_called_once();self.assertFalse(self.lock.locked())

    async def test_calculated_stream_keeps_sse_and_single_commit_without_model(self):
        with patch.object(native_stream,'generate_stream',side_effect=AssertionError('No model for verified totals')):
            response=native_stream.response(lock=self.lock,path=self.path,persona='test',
                prompt='三杯饮料每杯18元再加12元配送费总共多少钱只给总价',background='',recalled='',
                options=self.options,on_completed=self.complete)
            frames=[part async for part in response.body_iterator]
        self.assertIn('66 元',''.join(frames))
        self.assertIn('[DONE]',''.join(frames))
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8'))['turns'][0]['assistant'],'66 元')
        self.complete.assert_called_once();self.assertFalse(self.lock.locked())

    async def test_clock_stream_uses_same_lifecycle_without_model(self):
        with patch.object(native_stream,'generate_stream',side_effect=AssertionError('No model needed')):
            response=native_stream.response(lock=self.lock,path=self.path,persona='test',
                prompt='只给时刻，不要星期几：周六上午九点四十五分开门。',background='',recalled='',
                options=self.options,on_completed=self.complete)
            frames=[part async for part in response.body_iterator]
        self.assertIn('09:45',''.join(frames));self.assertIn('[DONE]',''.join(frames))
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8'))['turns'][0]['assistant'],'09:45')
        self.complete.assert_called_once();self.assertFalse(self.lock.locked())

    async def test_cancel_after_partial_closes_upstream_without_completed_memory(self):
        closed=asyncio.Event()
        async def upstream(**kw):
            try:
                yield '尚未说完。'
                await asyncio.sleep(30)
                yield StreamEnd('stop')
            finally:closed.set()
        with patch.object(native_stream,'generate_stream',side_effect=upstream):
            iterator=self.response().body_iterator
            await anext(iterator);await anext(iterator)
            # next call reaches prefill heartbeat, leaving an upstream read pending
            tick=await anext(iterator);self.assertIn('"delta": {}',tick)
            await iterator.aclose()
        self.assertTrue(closed.is_set());self.assertFalse(self.path.exists())
        self.assertFalse(self.lock.locked());self.complete.assert_not_called()
        journal=json.loads(self.path.with_name('stream-incomplete.json').read_text(encoding='utf-8'))
        self.assertEqual(journal['turns'][0]['status'],'cancelled')

    async def test_length_limit_is_partial_not_completed(self):
        async def upstream(**kw):yield '被截断的半句';yield StreamEnd('length')
        with patch.object(native_stream,'generate_stream',side_effect=upstream):
            frames=[x async for x in self.response().body_iterator]
        self.assertIn('"code": "length"',''.join(frames));self.assertNotIn('[DONE]',''.join(frames))
        self.assertFalse(self.path.exists());self.complete.assert_not_called();self.assertFalse(self.lock.locked())

    async def test_validation_releases_lock(self):
        self.options['model']=''
        with self.assertRaises(HTTPException):self.response()
        self.assertFalse(self.lock.locked())

    async def test_asgi_disconnect_during_prefill_releases_even_before_tokens(self):
        closed=asyncio.Event();disconnect=asyncio.Event()
        async def upstream(**kw):
            try:await asyncio.sleep(30);yield StreamEnd('stop')
            finally:closed.set()
        async def receive():
            await disconnect.wait();return {'type':'http.disconnect'}
        async def send(message):
            if message['type']=='http.response.body':disconnect.set()
        with patch.object(native_stream,'generate_stream',side_effect=upstream):
            await self.response()({'type':'http','asgi':{'spec_version':'2.3'}},receive,send)
        self.assertFalse(self.lock.locked());self.assertFalse(self.path.exists())

    async def test_endpoint_voice_stream_commits_once_and_releases_lock(self):
        async def upstream(**kw):
            self.assertIn('【程序事实',kw['messages'][-2]['content'])
            self.assertIn('当前未实现独立的声音情绪识别',kw['messages'][-2]['content'])
            yield '第一句。';yield '第二句。';yield StreamEnd('stop')
        endpoint_lock=threading.Lock();store=Mock();store.context.return_value=''
        store.embeddings.model_path=Path(self.tmp.name)/'missing'
        with patch.object(server,'_cfg',{'backend':'native','native_home':self.tmp.name}), \
             patch.object(server,'_run_lock',endpoint_lock),patch.object(server,'long_term_store',return_value=store), \
             patch.object(server,'sync_dot_memory',return_value=False), \
             patch.object(native_stream,'generate_stream',side_effect=upstream):
            with TestClient(server.app) as client:
                r=client.post('/v1/chat/completions',headers={'X-Upstream-Base-Url':'http://localhost:11434/v1',
                    'X-Upstream-Auth-Mode':'none','X-Companion-Output-Mode':'voice-only'},
                    json={'model':'qwen3.5:9b','stream':True,'messages':[{'role':'user','content':'问题'}]})
                self.assertEqual(r.status_code,200);self.assertIn('[DONE]',r.text)
        store.record.assert_called_once();self.assertFalse(endpoint_lock.locked())

    async def test_response_not_started_still_releases_on_send_error(self):
        async def send(message):raise OSError('client gone before headers')
        async def receive():await asyncio.sleep(30)
        with self.assertRaises(Exception):
            await self.response()({'type':'http','asgi':{'spec_version':'2.4'}},receive,send)
        self.assertFalse(self.lock.locked());self.assertFalse(self.path.exists())
